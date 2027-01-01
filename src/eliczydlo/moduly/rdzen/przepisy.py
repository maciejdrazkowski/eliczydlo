"""Przepis dla użytkownika: wartość, brzmienie, termin i braki wartości na rok.

Liczb tu nie ma. Wszystko czyta się z danych przepisów, a ekran i CLI tylko pokazują wynik.
Zastrzeżenie pod wynikiem daje `silnik.zastrzezenie.tekst_zastrzezenia`, a nie ten moduł.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.przepisy.terminy import (
    DataRoku,
    DzienMiesiaca,
    JednostkaOdstepu,
    Odstep,
    Przesuniecie,
    TegoDnia,
    Wzor,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Przepisy, Tabela, Wartosc, WierszTabeli

# Kody odmów tego modułu. Spis modułów wpisuje je do listy odmów programu, a strażnik granic sprawdza, że każda odmowa z nich korzysta.
KODY_ODMOW: tuple[str, ...] = (
    "rdzen.przepis_wejscie",
    "rdzen.przepis_nieznany",
    "przepisy.nie_obowiazuje",
)

_MIESIACE = (
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
)
_FORMY_MIESIECY = ("miesiąc", "miesiące", "miesięcy")
_FORMY_LAT = ("rok", "lata", "lat")
_FORMY_ODSTEPU: dict[JednostkaOdstepu, tuple[str, str, str]] = {
    JednostkaOdstepu.DNI: ("dzień", "dni", "dni"),
    JednostkaOdstepu.DNI_ROBOCZE: ("dzień roboczy", "dni robocze", "dni roboczych"),
    JednostkaOdstepu.DNI_POWSZEDNIE: ("dzień powszedni", "dni powszednie", "dni powszednich"),
    JednostkaOdstepu.TYGODNIE: ("tydzień", "tygodnie", "tygodni"),
    JednostkaOdstepu.MIESIACE: ("miesiąc", "miesiące", "miesięcy"),
    JednostkaOdstepu.LATA: ("rok", "lata", "lat"),
}


@dataclass(frozen=True, slots=True)
class PokazPrzepis:
    klucz: str | None
    eli: str | None
    jednostka: str | None
    dzien: date


@dataclass(frozen=True, slots=True)
class WynikPrzepisu:
    nazwa: str
    wartosci: tuple[Wartosc, ...]
    termin_opis: str
    brzmienia: tuple[Brzmienie, ...]
    braki_brzmien: tuple[Podstawa, ...]
    odmowa: OpisOdmowy | None
    stan_prawny: date
    # Wiersze tabeli jako zdania, jeden na wiersz. Pusta krotka, gdy wynik nie jest tabelą.
    tabela_opis: tuple[str, ...] = ()
    # Prawda, gdy okres obowiązuje na dzień pytania.
    obowiazuje: bool = False

    @property
    def brzmienie(self) -> str:
        """Treści zapisanych brzmień i braki, osobnym polem wyniku, nie w zdaniu: tekst ustawy ma wiele akapitów."""
        czesci = [
            f"{b.podstawa.jednostka} ({b.podstawa.eli}), stan prawny {b.stan_prawny:%d.%m.%Y}:\n{b.tresc}"
            for b in self.brzmienia
        ]
        czesci.extend(f"Brak treści {p.jednostka} ({p.eli}) na ten dzień." for p in self.braki_brzmien)
        return "\n\n".join(czesci) if czesci else "Brak zapisanej treści na ten dzień."


@dataclass(frozen=True, slots=True)
class BrakiRoku:
    rok: int


# Pole `dotyczy` zostaje w kontrakcie odczytu braków. Dane przepisów nie opisują jeszcze, czego brak dotyczy, więc napis jest pusty.
@dataclass(frozen=True, slots=True)
class BrakPrzepisu:
    klucz: str
    nazwa: str
    od: date
    dotyczy: str
    gdzie_szukac: str


@dataclass(frozen=True, slots=True)
class WynikBrakow:
    rok: int
    braki: tuple[BrakPrzepisu, ...]
    stan_prawny: date


@dataclass(frozen=True, slots=True)
class _Odczyt:
    nazwa: str | None
    wartosci: tuple[Wartosc, ...]
    podstawy: tuple[Podstawa, ...]
    odmowa: OpisOdmowy | None
    czy_termin: bool
    tabela_opis: tuple[str, ...] = ()
    obowiazuje: bool = False


def pokaz_przepis(k: Kontekst, p: PokazPrzepis) -> WynikPrzepisu:
    if p.klucz is not None and p.eli is None and p.jednostka is None:
        return _pokaz_klucz(k, p.klucz, p.dzien)
    if p.klucz is None and p.eli is not None and p.jednostka is not None:
        return _pokaz_podstawe(k.przepisy, Podstawa(eli=p.eli, jednostka=p.jednostka), p.dzien)
    # Brak wskazania albo dwa sposoby naraz to błąd wejścia, więc nie ma czego pokazać.
    raise Odmowa(
        kod="rdzen.przepis_wejscie",
        komunikat="Wskaż przepis albo kluczem, albo parą ELI i jednostka, nie oboma naraz i nie żadnym.",
        co_dalej="Podaj klucz przepisu albo ELI razem z jednostką.",
    )


def braki_przepisow(k: Kontekst, p: BrakiRoku) -> WynikBrakow:
    zbior = _zbior(k)
    braki: list[BrakPrzepisu] = []
    for klucz in zbior.klucze():
        znaleziony = _pierwszy_brak(zbior, klucz, p.rok)
        if znaleziony is None:
            continue
        od, odmowa = znaleziony
        braki.append(
            BrakPrzepisu(
                klucz=klucz,
                nazwa=_nazwa_z_danych(zbior, klucz),
                od=od,
                dotyczy="",
                gdzie_szukac=odmowa.co_dalej,
            )
        )
    return WynikBrakow(rok=p.rok, braki=tuple(braki), stan_prawny=k.przepisy.stan_prawny)


def _pokaz_podstawe(przepisy: Przepisy, podstawa: Podstawa, dzien: date) -> WynikPrzepisu:
    brzmienia, braki = _brzmienia(przepisy, (podstawa,), dzien)
    return WynikPrzepisu(
        nazwa=f"{podstawa.eli}, {podstawa.jednostka}",
        wartosci=(),
        termin_opis="",
        brzmienia=brzmienia,
        braki_brzmien=braki,
        odmowa=None,
        stan_prawny=przepisy.stan_prawny,
    )


def _pokaz_klucz(k: Kontekst, klucz: str, dzien: date) -> WynikPrzepisu:
    przepisy = k.przepisy
    odczyt = _odczyt(przepisy, klucz, dzien)
    brzmienia, braki = _brzmienia(przepisy, odczyt.podstawy, dzien)
    nazwa = odczyt.nazwa
    if nazwa is None:
        nazwa = _nazwa_z_danych(_zbior(k), klucz)
    termin_opis = _opis_terminu(_zbior(k), klucz, dzien) if odczyt.czy_termin else ""
    return WynikPrzepisu(
        nazwa=nazwa,
        wartosci=odczyt.wartosci,
        termin_opis=termin_opis,
        brzmienia=brzmienia,
        braki_brzmien=braki,
        odmowa=odczyt.odmowa,
        stan_prawny=przepisy.stan_prawny,
        tabela_opis=odczyt.tabela_opis,
        obowiazuje=odczyt.obowiazuje,
    )


def _odczyt(przepisy: Przepisy, klucz: str, dzien: date) -> _Odczyt:
    # Rodzaj wpisu poznaje się po tym, która metoda go przyjmie. Zła metoda daje KeyError,
    # a nieznany klucz daje KeyError we wszystkich, więc ostatnia próba ustala, że go nie ma.
    try:
        wartosc = przepisy.wartosc(klucz, dzien)
    except Odmowa as odmowa:
        return _Odczyt(None, (), odmowa.przepisy, odmowa.opis(), czy_termin=False)
    except KeyError:
        pass
    else:
        return _Odczyt(wartosc.nazwa, (wartosc,), wartosc.podstawy, None, czy_termin=False)
    try:
        tabela = przepisy.tabela(klucz, dzien)
    except Odmowa as odmowa:
        return _Odczyt(None, (), odmowa.przepisy, odmowa.opis(), czy_termin=False)
    except KeyError:
        pass
    else:
        return _Odczyt(
            tabela.nazwa, (), tabela.podstawy, None, czy_termin=False, tabela_opis=_opis_tabeli(tabela)
        )
    try:
        termin = przepisy.termin(klucz, dzien)
    except Odmowa as odmowa:
        return _Odczyt(None, (), odmowa.przepisy, odmowa.opis(), czy_termin=True)
    except KeyError:
        pass
    else:
        return _Odczyt(termin.nazwa, (), termin.podstawy, None, czy_termin=True)
    try:
        stosowanie = przepisy.obowiazuje(klucz, dzien)
    except Odmowa as odmowa:
        return _Odczyt(None, (), odmowa.przepisy, odmowa.opis(), czy_termin=False)
    except KeyError as blad:
        raise Odmowa(
            kod="rdzen.przepis_nieznany",
            komunikat=f"Nie ma przepisu o kluczu {klucz}.",
            co_dalej="Sprawdź klucz albo wybierz przepis z listy.",
        ) from blad
    if stosowanie.obowiazuje:
        return _Odczyt(stosowanie.nazwa, (), stosowanie.podstawy, None, czy_termin=False, obowiazuje=True)
    nieobowiazuje = Odmowa(
        kod="przepisy.nie_obowiazuje",
        komunikat=f"Przepis {klucz} nie obowiązywał na dzień {dzien.isoformat()}.",
        co_dalej="Sprawdź, czy przepis obowiązywał w tym dniu.",
        przepisy=stosowanie.podstawy,
    )
    return _Odczyt(stosowanie.nazwa, (), stosowanie.podstawy, nieobowiazuje.opis(), czy_termin=False)


def _brzmienia(
    przepisy: Przepisy, podstawy: tuple[Podstawa, ...], dzien: date
) -> tuple[tuple[Brzmienie, ...], tuple[Podstawa, ...]]:
    brzmienia: list[Brzmienie] = []
    braki: list[Podstawa] = []
    for podstawa in dict.fromkeys(podstawy):
        try:
            brzmienia.append(przepisy.brzmienie(podstawa, dzien))
        except Odmowa as odmowa:
            # Brak treści nie psuje wyniku: pokazuje się wartość, a podstawa wraca na listę braków.
            if odmowa.kod != "przepisy.brak_brzmienia":
                raise
            braki.append(podstawa)
    return tuple(brzmienia), tuple(braki)


def _pierwszy_brak(zbior: ZbiorPrzepisow, klucz: str, rok: int) -> tuple[date, Odmowa] | None:
    # Brak zaczyna się 1 stycznia albo dzień po końcu okna, więc tylko te dni trzeba sprawdzić.
    poczatek = date(rok, 1, 1)
    koniec = date(rok, 12, 31)
    kandydaci = {poczatek}
    for okno in zbior.wersje(klucz):
        if okno.do is not None:
            kolejny = okno.do + timedelta(days=1)
            if poczatek <= kolejny <= koniec:
                kandydaci.add(kolejny)
    for dzien in sorted(kandydaci):
        odmowa = _brak_dnia(zbior, klucz, dzien)
        if odmowa is not None:
            return dzien, odmowa
    return None


def _brak_dnia(zbior: ZbiorPrzepisow, klucz: str, dzien: date) -> Odmowa | None:
    try:
        zbior.obowiazuje(klucz, dzien)
    except Odmowa as odmowa:
        if odmowa.kod == "przepisy.brak_wartosci":
            return odmowa
        raise
    return None


def _nazwa_z_danych(zbior: ZbiorPrzepisow, klucz: str) -> str:
    # Nazwę niesie wpis, a odczytuje ją odpowiedź na dzień, w którym wpis obowiązuje.
    # Gdy wpisu nie ma żadnego okna, zostaje klucz, bo nic innego w danych nie ma.
    okna = zbior.wersje(klucz)
    if not okna:
        return klucz
    return zbior.obowiazuje(klucz, okna[0].od).nazwa


def _opis_tabeli(tabela: Tabela) -> tuple[str, ...]:
    # Każdy wiersz to zdanie z nazwą i kolumnami. Progi są kolumnami `ponad` i `do`, więc mieszczą się w wartościach wiersza.
    return tuple(_opis_wiersza(wiersz) for wiersz in tabela.wiersze)


def _opis_wiersza(wiersz: WierszTabeli) -> str:
    # Kolumna to ostatni człon klucza wartości, np. `stawka`, a jej jednostkę niesie sama wartość.
    kolumny = "; ".join(
        f"{wartosc.klucz.rpartition('/')[2]} {wartosc_tekst(wartosc.wartosc, wartosc.jednostka)}"
        for wartosc in wiersz.wartosci
    )
    opis = f"{wiersz.nazwa} (kod {wiersz.kod})"
    return f"{opis}: {kolumny}." if kolumny else f"{opis}."


def _opis_terminu(zbior: ZbiorPrzepisow, klucz: str, dzien: date) -> str:
    # `wzor_terminu` wybiera wersję tą samą drogą co `termin`, więc opis zgadza się z policzonym terminem.
    try:
        wzor, przesuniecie, najwczesniej = zbior.wzor_terminu(klucz, dzien)
    except Odmowa:
        # Pokaz woła to tylko po udanym `termin` na ten dzień, więc ta gałąź nie wystąpi. Gdyby wystąpiła,
        # zostaje pusty opis, jak dotąd, bo wynik dla użytkownika nie może zmienić się w odmowę przez sam opis.
        return ""
    return _opis_wzoru(wzor, przesuniecie, najwczesniej)


def _opis_wzoru(wzor: Wzor, przesuniecie: Przesuniecie, najwczesniej: Wzor | None) -> str:
    zdanie = f"{_opis_dnia(wzor)}; {_opis_przesuniecia(przesuniecie)}"
    if najwczesniej is not None:
        zdanie += f"; najwcześniej {_opis_dnia(najwczesniej)}"
    return zdanie[:1].upper() + zdanie[1:] + "."


def _opis_dnia(wzor: Wzor) -> str:
    match wzor:
        case DzienMiesiaca(miesiecy_po=miesiecy, dzien=dzien):
            kiedy = "ostatniego dnia" if dzien is None else f"{dzien}. dnia"
            if miesiecy == 0:
                return f"{kiedy} miesiąca zdarzenia"
            return f"{kiedy} miesiąca, {miesiecy} {_odmiana(miesiecy, _FORMY_MIESIECY)} po zdarzeniu"
        case DataRoku(lat_po=lata, miesiac=miesiac, dzien=dzien):
            kiedy = "ostatni dzień" if dzien is None else str(dzien)
            data = f"{kiedy} {_MIESIACE[miesiac - 1]}"
            if lata == 0:
                return f"{data} roku zdarzenia"
            return f"{data} roku, {lata} {_odmiana(lata, _FORMY_LAT)} po roku zdarzenia"
        case Odstep(jednostka=jednostka, liczba=liczba, wstecz=wstecz):
            kierunek = "przed zdarzeniem" if wstecz else "po zdarzeniu"
            return f"{liczba} {_odmiana(liczba, _FORMY_ODSTEPU[jednostka])} {kierunek}"
        case TegoDnia():
            return "dzień zdarzenia"
        case _:
            raise ValueError(f"Nieznany wzór terminu: {wzor!r}.")


def _opis_przesuniecia(przesuniecie: Przesuniecie) -> str:
    match przesuniecie:
        case Przesuniecie.NASTEPNY_ROBOCZY:
            return "gdy wypada w dzień niebędący dniem roboczym, przesuwa się na następny dzień roboczy"
        case Przesuniecie.POPRZEDNI_ROBOCZY:
            return "gdy wypada w dzień niebędący dniem roboczym, przesuwa się na poprzedni dzień roboczy"
        case Przesuniecie.BRAK:
            return "bez przesunięcia na dzień roboczy"
        case _:
            raise ValueError(f"Nieznane przesunięcie terminu: {przesuniecie!r}.")


def _odmiana(liczba: int, formy: tuple[str, str, str]) -> str:
    # Polska odmiana: 1 bierze pierwszą formę, 2 do 4 drugą, reszta trzecią, z wyjątkiem 12 do 14.
    if liczba == 1:
        return formy[0]
    if liczba % 10 in (2, 3, 4) and liczba % 100 not in (12, 13, 14):
        return formy[1]
    return formy[2]


def _zbior(k: Kontekst) -> ZbiorPrzepisow:
    # Listy kluczy, okien i wzorów nie ma w protokole. Inny odczyt to błąd programu, nie odmowa dla użytkownika.
    przepisy = k.przepisy
    if not isinstance(przepisy, ZbiorPrzepisow):
        raise ValueError("Braki i wzór terminu czyta się z ZbiorPrzepisow, a kontekst ma inny odczyt przepisów.")
    return przepisy
