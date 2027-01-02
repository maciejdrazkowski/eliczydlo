"""Odczyt faktów, okresów i tabel przepisów z plików `dane/<modul>.toml`.

Plik modułu wczytuje się dopiero przy pierwszym kluczu z jego przedrostkiem,
żeby start programu nie czytał wszystkich modułów. Każdy wpis ma wersje z
oknem dat. Ten sam dzień dają `wartosc`, `wartosci` i `obowiazuje`, więc
odmowy też idą jedną drogą.
"""

import hashlib
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from eliczydlo.przepisy.gramatyka import sprawdz_jednostke
from eliczydlo.przepisy.terminy import Przesuniecie, Wzor, policz, przesun, przesuniecie_z_tekstu, wzor_z_danych
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc, WierszTabeli

KATALOG_DANYCH = Path(__file__).parent / "dane"
AKTY_PLIK = Path(__file__).parent / "akty.toml"

# Lista modułów jest zamknięta. Nazwa pliku to przedrostek kluczy, które w nim leżą.
MODULY = frozenset(
    {"rdzen", "pit", "ryczalt", "kpir", "vat", "faktury", "bank", "place", "zus", "ksiegi", "cit", "pcc", "ordynacja", "doradca"}
)
_KLUCZ = re.compile(r"([a-z0-9_]+)\.[a-z0-9_]+")
_RODZAJE = ("fakt", "okres", "tabela", "termin")


@dataclass(frozen=True, slots=True)
class _Wersja:
    okno: Okno
    od_rodzaj: str
    podstawy: tuple[Podstawa, ...]
    koniec: str | None


@dataclass(frozen=True, slots=True)
class _WersjaFaktu(_Wersja):
    wartosc: Decimal


@dataclass(frozen=True, slots=True)
class _Fakt:
    klucz: str
    nazwa: str
    jednostka: Jednostka
    gdzie_szukac: str
    wersje: tuple[_WersjaFaktu, ...]


@dataclass(frozen=True, slots=True)
class _Okres:
    klucz: str
    nazwa: str
    gdzie_szukac: str
    wersje: tuple[_Wersja, ...]


@dataclass(frozen=True, slots=True)
class _WersjaTabeli(_Wersja):
    wiersze: tuple[WierszTabeli, ...]


@dataclass(frozen=True, slots=True)
class _Tabela:
    klucz: str
    nazwa: str
    jednostka_progu: Jednostka | None
    gdzie_szukac: str
    wersje: tuple[_WersjaTabeli, ...]


@dataclass(frozen=True, slots=True)
class _WersjaTerminu(_Wersja):
    wzor: Wzor
    przesuniecie: Przesuniecie
    najwczesniej: Wzor | None


@dataclass(frozen=True, slots=True)
class _Termin:
    klucz: str
    nazwa: str
    gdzie_szukac: str
    wersje: tuple[_WersjaTerminu, ...]


def _tekst(r: Mapping[str, object], pole: str) -> str:
    wartosc = r.get(pole)
    if not isinstance(wartosc, str):
        raise ValueError(f"pole {pole} musi być napisem, jest {wartosc!r}")
    return wartosc


def _tekst_opt(r: Mapping[str, object], pole: str) -> str | None:
    if pole not in r:
        return None
    return _tekst(r, pole)


def _data(r: Mapping[str, object], pole: str) -> date:
    wartosc = r.get(pole)
    # datetime dziedziczy po date, a w TOML data bez godziny to właśnie date
    if not isinstance(wartosc, date) or isinstance(wartosc, datetime):
        raise ValueError(f"pole {pole} musi być datą, jest {wartosc!r}")
    return wartosc


def _data_opt(r: Mapping[str, object], pole: str) -> date | None:
    if pole not in r:
        return None
    return _data(r, pole)


def _tablice(r: Mapping[str, object], pole: str) -> list[Mapping[str, object]]:
    wartosc = r.get(pole, [])
    if not isinstance(wartosc, list):
        raise ValueError(f"pole {pole} musi być listą tabel")
    wynik: list[Mapping[str, object]] = []
    for element in wartosc:
        if not isinstance(element, dict):
            raise ValueError(f"pole {pole} zawiera element, który nie jest tabelą")
        wynik.append(element)
    return wynik


def _podstawy(w: Mapping[str, object]) -> tuple[Podstawa, ...]:
    return tuple(
        Podstawa(eli=_tekst(p, "eli"), jednostka=_tekst(p, "jednostka"))
        for p in _tablice(w, "podstawy")
    )


def _wersja(w: Mapping[str, object]) -> _Wersja:
    return _Wersja(
        okno=Okno(od=_data(w, "od"), do=_data_opt(w, "do")),
        od_rodzaj=_tekst(w, "od_rodzaj"),
        podstawy=_podstawy(w),
        koniec=_tekst_opt(w, "koniec"),
    )


def _wersja_faktu(w: Mapping[str, object]) -> _WersjaFaktu:
    # Liczba jest napisem, bo TOML nie ma kwoty w Decimal i float by ją zaokrąglił.
    return _WersjaFaktu(
        okno=Okno(od=_data(w, "od"), do=_data_opt(w, "do")),
        od_rodzaj=_tekst(w, "od_rodzaj"),
        podstawy=_podstawy(w),
        koniec=_tekst_opt(w, "koniec"),
        wartosc=Decimal(_tekst(w, "wartosc")),
    )


def _slownik(r: Mapping[str, object], pole: str) -> Mapping[str, object]:
    wartosc = r.get(pole)
    if not isinstance(wartosc, dict):
        raise ValueError(f"pole {pole} musi być tabelą TOML, jest {wartosc!r}")
    return wartosc


def _wersja_terminu(w: Mapping[str, object]) -> _WersjaTerminu:
    return _WersjaTerminu(
        okno=Okno(od=_data(w, "od"), do=_data_opt(w, "do")),
        od_rodzaj=_tekst(w, "od_rodzaj"),
        podstawy=_podstawy(w),
        koniec=_tekst_opt(w, "koniec"),
        wzor=wzor_z_danych(_slownik(w, "wzor")),
        przesuniecie=przesuniecie_z_tekstu(_tekst(w, "przesuniecie")),
        najwczesniej=wzor_z_danych(_slownik(w, "najwczesniej")) if "najwczesniej" in w else None,
    )


def _posortowane[W: _Wersja](wersje: list[W], klucz: str) -> tuple[W, ...]:
    posortowane = tuple(sorted(wersje, key=lambda w: w.okno.od))
    # Okno bez końca musi być ostatnie, bo inaczej nie wiadomo, która wersja obowiązuje po nim.
    for poprzednia, nastepna in zip(posortowane, posortowane[1:]):
        if poprzednia.okno.do is None or nastepna.okno.od <= poprzednia.okno.do:
            raise ValueError(f"okna wersji {klucz} zachodzą na siebie")
    return posortowane


# Pola wiersza tabeli poza kolumnami. Każde inne pole wiersza to błąd zapisu, a nie cicha kolumna.
_POLA_WIERSZA = frozenset(
    {"kod", "nazwa", "do", "do_wlacznie", "symbol", "wezszy_niz_rodzaj", "reszta", "wyjatki"}
)


def _liczba(r: Mapping[str, object], pole: str) -> Decimal:
    # Liczba jest napisem, bo float zaokrągliłby kwotę tak samo jak przy wartości faktu.
    tekst = _tekst(r, pole)
    try:
        liczba = Decimal(tekst)
    except InvalidOperation:
        raise ValueError(f"pole {pole} musi być liczbą zapisaną napisem, jest {tekst!r}") from None
    if not liczba.is_finite():
        raise ValueError(f"pole {pole} musi być skończoną liczbą, jest {tekst!r}")
    return liczba


def _bool(r: Mapping[str, object], pole: str, domyslna: bool) -> bool:
    if pole not in r:
        return domyslna
    wartosc = r[pole]
    if not isinstance(wartosc, bool):
        raise ValueError(f"pole {pole} musi być wartością logiczną, jest {wartosc!r}")
    return wartosc


def _jednostka(tekst: str) -> Jednostka:
    try:
        return Jednostka[tekst]
    except KeyError:
        raise ValueError(f"nieznana jednostka {tekst}") from None


def _jednostka_opt(r: Mapping[str, object], pole: str) -> Jednostka | None:
    tekst = _tekst_opt(r, pole)
    return None if tekst is None else _jednostka(tekst)


def _napisy(r: Mapping[str, object], pole: str) -> tuple[str, ...]:
    wartosc = r.get(pole, [])
    if not isinstance(wartosc, list):
        raise ValueError(f"pole {pole} musi być listą napisów")
    wynik: list[str] = []
    for element in wartosc:
        if not isinstance(element, str):
            raise ValueError(f"pole {pole} zawiera element, który nie jest napisem")
        wynik.append(element)
    return tuple(wynik)


# Klucz granicy wiersza to `<klucz>/<kod>/ponad` albo `/do`. Kolumna o tej nazwie zajęłaby ten sam klucz.
_GRANICE_WIERSZA = frozenset({"ponad", "do"})


def _kolumny(r: Mapping[str, object], klucz: str) -> dict[str, Jednostka]:
    surowe = r.get("kolumny", {})
    if not isinstance(surowe, dict):
        raise ValueError(f"tabela {klucz}: kolumny muszą być tabelą TOML")
    kolumny: dict[str, Jednostka] = {}
    for nazwa, jednostka in surowe.items():
        if not isinstance(nazwa, str) or nazwa in _POLA_WIERSZA or nazwa in _GRANICE_WIERSZA or "/" in nazwa:
            raise ValueError(f"tabela {klucz} ma kolumnę o złej nazwie: {nazwa!r}")
        if not isinstance(jednostka, str):
            raise ValueError(f"kolumna {nazwa} tabeli {klucz} musi mieć jednostkę napisem")
        kolumny[nazwa] = _jednostka(jednostka)
    return kolumny


def _wiersze(
    klucz: str,
    nazwa: str,
    jednostka_progu: Jednostka | None,
    kolumny: Mapping[str, Jednostka],
    surowe: Sequence[Mapping[str, object]],
    okno: Okno,
    podstawy: tuple[Podstawa, ...],
) -> tuple[WierszTabeli, ...]:
    """Wiersze tabeli z walidacją zapisu.

    Tabela progów ma `do` w każdym wierszu poza ostatnim, bo dolną granicę odczyt bierze
    z poprzedniego wiersza, więc dziura w zapisie nie ma jak się wczytać. Tabela kodów
    nie ma granic, a jej wiersze różnią się kodem.
    """
    if not surowe:
        raise ValueError(f"tabela {klucz} nie ma wierszy")
    kody: set[str] = set()
    wiersze: list[WierszTabeli] = []
    ponad: Decimal | None = None
    for i, r in enumerate(surowe):
        kod = _tekst(r, "kod")
        if kod in kody:
            raise ValueError(f"tabela {klucz} ma dwa wiersze z kodem {kod}")
        kody.add(kod)
        nieznane = set(r) - _POLA_WIERSZA - set(kolumny)
        if nieznane:
            raise ValueError(f"wiersz {kod} tabeli {klucz} ma nieznane pola: {sorted(nieznane)}")
        ostatni = i == len(surowe) - 1
        do: Decimal | None = None
        if jednostka_progu is None:
            if "do" in r:
                raise ValueError(f"tabela kodów {klucz} nie ma granic, a wiersz {kod} podaje do")
        elif ostatni:
            if "do" in r:
                raise ValueError(f"ostatni wiersz tabeli {klucz} nie może mieć do")
        else:
            if "do" not in r:
                raise ValueError(f"wiersz {kod} tabeli {klucz} nie ma do, a nie jest ostatni")
            do = _liczba(r, "do")
        if do is None and "do_wlacznie" in r:
            raise ValueError(f"wiersz {kod} tabeli {klucz} ma do_wlacznie bez do")
        if do is not None and ponad is not None and do <= ponad:
            raise ValueError(f"tabela {klucz}: do wiersza {kod} nie jest większe od poprzedniego")
        wartosci: list[Wartosc] = []
        for kolumna, jednostka in kolumny.items():
            if kolumna not in r:
                raise ValueError(f"wiersz {kod} tabeli {klucz} nie ma kolumny {kolumna}")
            wartosci.append(
                Wartosc(
                    klucz=f"{klucz}/{kod}/{kolumna}",
                    nazwa=nazwa,
                    wartosc=_liczba(r, kolumna),
                    jednostka=jednostka,
                    okno=okno,
                    podstawy=podstawy,
                )
            )
        if jednostka_progu is not None:
            if ponad is not None:
                wartosci.append(
                    Wartosc(
                        klucz=f"{klucz}/{kod}/ponad",
                        nazwa=nazwa,
                        wartosc=ponad,
                        jednostka=jednostka_progu,
                        okno=okno,
                        podstawy=podstawy,
                    )
                )
            if do is not None:
                wartosci.append(
                    Wartosc(
                        klucz=f"{klucz}/{kod}/do",
                        nazwa=nazwa,
                        wartosc=do,
                        jednostka=jednostka_progu,
                        okno=okno,
                        podstawy=podstawy,
                    )
                )
        wiersze.append(
            WierszTabeli(
                kod=kod,
                nazwa=_tekst(r, "nazwa"),
                ponad=ponad,
                do=do,
                do_wlacznie=_bool(r, "do_wlacznie", True),
                wartosci=tuple(wartosci),
                symbol=_tekst_opt(r, "symbol") or "",
                wezszy_niz_rodzaj=_bool(r, "wezszy_niz_rodzaj", False),
                reszta=_bool(r, "reszta", False),
                wyjatki=_napisy(r, "wyjatki"),
            )
        )
        ponad = do
    return tuple(wiersze)


def _wersja_tabeli(
    w: Mapping[str, object],
    klucz: str,
    nazwa: str,
    jednostka_progu: Jednostka | None,
    kolumny: Mapping[str, Jednostka],
) -> _WersjaTabeli:
    okno = Okno(od=_data(w, "od"), do=_data_opt(w, "do"))
    podstawy = _podstawy(w)
    return _WersjaTabeli(
        okno=okno,
        od_rodzaj=_tekst(w, "od_rodzaj"),
        podstawy=podstawy,
        koniec=_tekst_opt(w, "koniec"),
        wiersze=_wiersze(
            klucz, nazwa, jednostka_progu, kolumny, _tablice(w, "wiersze"), okno, podstawy
        ),
    )


# Walidacja zapisu przed odczytem. Błąd w pliku to błąd programu, nie odmowa, więc
# nieznane pole, brak pola albo zła wartość zatrzymuje wczytanie całego modułu.
_POLA_FAKTU = frozenset({"klucz", "nazwa", "jednostka", "czytaj_na", "odnawiane", "gdzie_szukac", "wersja"})
_WYMAGANE_FAKTU = frozenset({"klucz", "nazwa", "jednostka", "czytaj_na", "odnawiane"})
_POLA_TABELI = frozenset(
    {"klucz", "nazwa", "jednostka_progu", "kolumny", "czytaj_na", "odnawiane", "gdzie_szukac", "wersja"}
)
_WYMAGANE_TABELI = frozenset({"klucz", "nazwa", "kolumny", "czytaj_na", "odnawiane"})
_POLA_OKRESU_I_TERMINU = frozenset({"klucz", "nazwa", "gdzie_szukac", "wersja"})
_WYMAGANE_OKRESU_I_TERMINU = frozenset({"klucz", "nazwa"})
_POLA_WERSJI = frozenset(
    {"od", "do", "od_rodzaj", "od_podstawa", "odczytano_z", "zrodlo", "koniec", "koniec_zalezy_od", "podstawy", "zbior"}
)
_WYMAGANE_WERSJI = frozenset({"od", "od_rodzaj", "podstawy"})
_RODZAJE_OD = frozenset({"wprowadzony", "przepis", "znany_od"})
_KONCE = frozenset({"nastepna_wartosc", "uchylony"})
_ODNAWIANE = frozenset({"nie", "rok_kalendarzowy", "rok_skladkowy", "rok_od_marca", "polrocze", "kwartal"})
_CZYTAJ_NA = frozenset(
    {
        "dzien_zdarzenia",
        "koniec_okresu",
        "poczatek_roku_podatkowego",
        "koniec_roku_podatkowego",
        "poczatek_roku_obrotowego",
        "dzien_bilansowy",
    }
)


@dataclass(frozen=True, slots=True)
class _Akty:
    """Wykaz z `akty.toml`: podstawa wskazuje akt bazowy, a `odczytano_z` tekst z `eli_tekstu`.

    `stan_prawny` to dzień, na który zbiór jest aktualny, i pochodzi z góry pliku.
    """

    stan_prawny: date
    bazowe: frozenset[str]
    teksty: frozenset[str]


def _czytaj_akty() -> _Akty:
    with AKTY_PLIK.open("rb") as plik:
        dane = tomllib.load(plik)
    stan_prawny = _data(dane, "stan_prawny")
    bazowe: set[str] = set()
    teksty: set[str] = set()
    for akt in _tablice(dane, "akt"):
        eli = _tekst(akt, "eli")
        if eli in bazowe:
            raise ValueError(f"akt {eli} występuje w akty.toml dwa razy")
        bazowe.add(eli)
        teksty.update(_tekst(tekst, "eli_tekstu") for tekst in _tablice(akt, "tekst"))
    # Zbiór nie może podawać stanu prawnego późniejszego niż najstarsze sprawdzenie aktu, bo
    # część aktów byłaby wtedy zapisana jako sprawdzona w dniu, w którym jej nie sprawdzono.
    sprawdzone = [s for akt in _tablice(dane, "akt") if (s := _data_opt(akt, "sprawdzono")) is not None]
    if sprawdzone and stan_prawny > min(sprawdzone):
        raise ValueError(f"stan_prawny {stan_prawny} jest późniejszy niż najstarsze sprawdzono {min(sprawdzone)}")
    return _Akty(stan_prawny=stan_prawny, bazowe=frozenset(bazowe), teksty=frozenset(teksty))


def _pola(r: Mapping[str, object], dozwolone: frozenset[str], wymagane: frozenset[str]) -> None:
    for pole in r:
        if pole not in dozwolone:
            raise ValueError(f"nieznane pole {pole}")
    for pole in sorted(wymagane):
        if pole not in r:
            raise ValueError(f"brak pola {pole}")


def _wartosc_z(r: Mapping[str, object], pole: str, dozwolone: frozenset[str]) -> str:
    wartosc = _tekst(r, pole)
    if wartosc not in dozwolone:
        raise ValueError(f"pole {pole} ma nieznaną wartość {wartosc!r}")
    return wartosc


def _sprawdz_klucz(r: Mapping[str, object], modul: str) -> None:
    klucz = _tekst(r, "klucz")
    dopasowanie = _KLUCZ.fullmatch(klucz)
    if dopasowanie is None or dopasowanie.group(1) != modul:
        raise ValueError(f"klucz {klucz} nie należy do pliku {modul}.toml")


def _sprawdz_podstawe(p: Mapping[str, object], akty: _Akty) -> None:
    _pola(p, frozenset({"eli", "jednostka"}), frozenset({"eli", "jednostka"}))
    eli = _tekst(p, "eli")
    if eli not in akty.bazowe:
        raise ValueError(f"akt {eli} nie jest aktem bazowym z akty.toml")
    sprawdz_jednostke(eli, _tekst(p, "jednostka"))


def _sprawdz_wersje(
    w: Mapping[str, object],
    dodatkowe: frozenset[str],
    wymagane_dodatkowe: frozenset[str],
    akty: _Akty,
) -> None:
    _pola(w, _POLA_WERSJI | dodatkowe, _WYMAGANE_WERSJI | wymagane_dodatkowe)
    od = _data(w, "od")
    do = _data_opt(w, "do")
    if do is not None and do < od:
        raise ValueError(f"wersja kończy się przed początkiem: od {od} do {do}")
    od_rodzaj = _wartosc_z(w, "od_rodzaj", _RODZAJE_OD)
    if od_rodzaj in ("wprowadzony", "przepis") and "od_podstawa" not in w:
        raise ValueError(f"od_rodzaj {od_rodzaj} wymaga od_podstawa")
    if "od_podstawa" in w:
        _sprawdz_podstawe(_slownik(w, "od_podstawa"), akty)
    odczytano_z = _tekst_opt(w, "odczytano_z")
    if od_rodzaj == "znany_od" and odczytano_z is None:
        raise ValueError("od_rodzaj znany_od wymaga odczytano_z")
    if odczytano_z is not None and odczytano_z not in akty.teksty:
        raise ValueError(f"odczytano_z {odczytano_z} nie jest eli_tekstu z akty.toml")
    koniec = _tekst_opt(w, "koniec")
    if do is not None and koniec is None:
        raise ValueError("wersja z do wymaga koniec")
    # Koniec opisuje, co dzieje się po `do`. Bez `do` nie ma po czym, więc wpis z samym końcem wczytałby się jako bezterminowy.
    if do is None and koniec is not None:
        raise ValueError("wersja bez do nie może mieć koniec")
    if koniec is not None and koniec not in _KONCE:
        raise ValueError(f"koniec ma nieznaną wartość {koniec!r}")
    if "koniec_zalezy_od" in w:
        zalezy = _slownik(w, "koniec_zalezy_od")
        _pola(zalezy, frozenset({"opis", "fraza"}), frozenset({"opis", "fraza"}))
        _tekst(zalezy, "opis")
        _tekst(zalezy, "fraza")
    if "zrodlo" in w:
        _sprawdz_zrodlo(_slownik(w, "zrodlo"))
    _napisy(w, "zbior")
    podstawy = _tablice(w, "podstawy")
    if not podstawy:
        raise ValueError("wersja nie ma podstawy")
    for p in podstawy:
        _sprawdz_podstawe(p, akty)


def _sprawdz_zrodlo(z: Mapping[str, object]) -> None:
    # Źródło daty spoza ELI ma dokładnie trzy pola: skąd, adres i kiedy odczytano.
    _pola(z, frozenset({"nazwa", "adres", "odczytano"}), frozenset({"nazwa", "adres", "odczytano"}))
    _tekst(z, "nazwa")
    _tekst(z, "adres")
    _data(z, "odczytano")


def _sprawdz_wzor(w: Mapping[str, object]) -> None:
    typ = w.get("typ")
    if typ == "tego_dnia":
        dozwolone = frozenset({"typ"})
    elif typ == "dzien_miesiaca":
        dozwolone = frozenset({"typ", "miesiecy_po", "dzien"})
    elif typ == "data_roku":
        dozwolone = frozenset({"typ", "lat_po", "miesiac", "dzien"})
    else:
        # Nieznany typ odrzuca `wzor_z_danych`, a tu liczba pasuje do wszystkich odstępów.
        dozwolone = frozenset({"typ", "liczba"})
    _pola(w, dozwolone, frozenset({"typ"}))


def _sprawdz_gdzie_szukac(r: Mapping[str, object], wersje: Sequence[Mapping[str, object]], odnawiane: str) -> None:
    # Odmowa ma wskazówkę, gdy wpis nie ma wersji, kończy się albo odnawia się co rok.
    wymagane = not wersje or "do" in wersje[-1] or odnawiane != "nie"
    if wymagane and not _tekst_opt(r, "gdzie_szukac"):
        raise ValueError("brak gdzie_szukac, a wpis tego wymaga")


def _sprawdz_wpis(rodzaj: str, r: Mapping[str, object], modul: str, akty: _Akty) -> None:
    _sprawdz_klucz(r, modul)
    wersje = sorted(_tablice(r, "wersja"), key=lambda w: _data(w, "od"))
    odnawiane = "nie"
    if rodzaj == "fakt":
        _pola(r, _POLA_FAKTU, _WYMAGANE_FAKTU)
        _wartosc_z(r, "czytaj_na", _CZYTAJ_NA)
        odnawiane = _wartosc_z(r, "odnawiane", _ODNAWIANE)
        _jednostka(_tekst(r, "jednostka"))
        for w in wersje:
            _sprawdz_wersje(w, frozenset({"wartosc"}), frozenset({"wartosc"}), akty)
            _liczba(w, "wartosc")
    elif rodzaj == "tabela":
        _pola(r, _POLA_TABELI, _WYMAGANE_TABELI)
        _wartosc_z(r, "czytaj_na", _CZYTAJ_NA)
        odnawiane = _wartosc_z(r, "odnawiane", _ODNAWIANE)
        for w in wersje:
            _sprawdz_wersje(w, frozenset({"wiersze"}), frozenset({"wiersze"}), akty)
    elif rodzaj == "termin":
        _pola(r, _POLA_OKRESU_I_TERMINU, _WYMAGANE_OKRESU_I_TERMINU)
        for w in wersje:
            _sprawdz_wersje(
                w,
                frozenset({"wzor", "przesuniecie", "najwczesniej"}),
                frozenset({"wzor", "przesuniecie"}),
                akty,
            )
            _sprawdz_wzor(_slownik(w, "wzor"))
            if "najwczesniej" in w:
                _sprawdz_wzor(_slownik(w, "najwczesniej"))
    else:
        _pola(r, _POLA_OKRESU_I_TERMINU, _WYMAGANE_OKRESU_I_TERMINU)
        for w in wersje:
            _sprawdz_wersje(w, frozenset(), frozenset(), akty)
    if odnawiane != "nie" and any("do" not in w for w in wersje):
        raise ValueError(f"odnawiane {odnawiane} wymaga do w każdej wersji")
    _sprawdz_gdzie_szukac(r, wersje, odnawiane)


def _sprawdz_plik(nazwa: str, modul: str, dane: Mapping[str, object], akty: _Akty) -> None:
    for rodzaj in dane:
        if rodzaj not in _RODZAJE:
            raise ValueError(f"nieznany rodzaj wpisu w {nazwa}: {rodzaj}")
    for rodzaj in _RODZAJE:
        for r in _tablice(dane, rodzaj):
            try:
                _sprawdz_wpis(rodzaj, r, modul, akty)
            except ValueError as blad:
                raise ValueError(f"{nazwa}, klucz {r.get('klucz')!r}: {blad}") from blad


def _czytaj_plik(sciezka: Path, akty: _Akty) -> dict[str, _Fakt | _Okres | _Tabela | _Termin]:
    modul = sciezka.stem
    if modul not in MODULY:
        raise ValueError(f"plik {sciezka.name} nie nazywa modułu z listy")
    with sciezka.open("rb") as plik:
        dane = tomllib.load(plik)
    _sprawdz_plik(sciezka.name, modul, dane, akty)
    wpisy: dict[str, _Fakt | _Okres | _Tabela | _Termin] = {}
    for r in _tablice(dane, "fakt"):
        klucz = _tekst(r, "klucz")
        if klucz in wpisy:
            raise ValueError(f"klucz {klucz} występuje dwa razy w {sciezka.name}")
        wersje_faktu = [_wersja_faktu(w) for w in _tablice(r, "wersja")]
        wpisy[klucz] = _Fakt(
            klucz=klucz,
            nazwa=_tekst(r, "nazwa"),
            jednostka=Jednostka[_tekst(r, "jednostka")],
            gdzie_szukac=_tekst_opt(r, "gdzie_szukac") or "",
            wersje=_posortowane(wersje_faktu, klucz),
        )
    for r in _tablice(dane, "okres"):
        klucz = _tekst(r, "klucz")
        if klucz in wpisy:
            raise ValueError(f"klucz {klucz} występuje dwa razy w {sciezka.name}")
        wersje_okresu = [_wersja(w) for w in _tablice(r, "wersja")]
        wpisy[klucz] = _Okres(
            klucz=klucz,
            nazwa=_tekst(r, "nazwa"),
            gdzie_szukac=_tekst_opt(r, "gdzie_szukac") or "",
            wersje=_posortowane(wersje_okresu, klucz),
        )
    for r in _tablice(dane, "tabela"):
        klucz = _tekst(r, "klucz")
        if klucz in wpisy:
            raise ValueError(f"klucz {klucz} występuje dwa razy w {sciezka.name}")
        nazwa = _tekst(r, "nazwa")
        jednostka_progu = _jednostka_opt(r, "jednostka_progu")
        kolumny = _kolumny(r, klucz)
        wersje_tabeli = [
            _wersja_tabeli(w, klucz, nazwa, jednostka_progu, kolumny) for w in _tablice(r, "wersja")
        ]
        wpisy[klucz] = _Tabela(
            klucz=klucz,
            nazwa=nazwa,
            jednostka_progu=jednostka_progu,
            gdzie_szukac=_tekst_opt(r, "gdzie_szukac") or "",
            wersje=_posortowane(wersje_tabeli, klucz),
        )
    for r in _tablice(dane, "termin"):
        klucz = _tekst(r, "klucz")
        if klucz in wpisy:
            raise ValueError(f"klucz {klucz} występuje dwa razy w {sciezka.name}")
        wersje_terminu = [_wersja_terminu(w) for w in _tablice(r, "wersja")]
        wpisy[klucz] = _Termin(
            klucz=klucz,
            nazwa=_tekst(r, "nazwa"),
            gdzie_szukac=_tekst_opt(r, "gdzie_szukac") or "",
            wersje=_posortowane(wersje_terminu, klucz),
        )
    return wpisy


def _wersja_dnia[W: _Wersja](wersje: Sequence[W], dzien: date) -> W | None:
    for wersja in wersje:
        if wersja.okno.zawiera(dzien):
            return wersja
    return None


def _granica(wersje: Sequence[_Wersja], dzien: date) -> _Wersja | None:
    """Wersja, która tłumaczy brak wartości: przed wprowadzeniem albo po uchyleniu."""
    if not wersje:
        return None
    pierwsza = wersje[0]
    if dzien < pierwsza.okno.od and pierwsza.od_rodzaj == "wprowadzony":
        return pierwsza
    ostatnia = wersje[-1]
    if ostatnia.okno.do is not None and dzien > ostatnia.okno.do and ostatnia.koniec == "uchylony":
        return ostatnia
    return None


def _wersja_terminu_na_dzien(wpis: _Termin, klucz: str, dzien: date) -> _WersjaTerminu:
    # Jedna droga wyboru wersji dla `termin` i `wzor_terminu`, bo rozjechane wybory psują opis terminu.
    wersja = _wersja_dnia(wpis.wersje, dzien)
    if wersja is None:
        raise _odmowa_dnia(klucz, wpis.gdzie_szukac, wpis.wersje, dzien)
    return wersja


def _wartosc(klucz: str, fakt: _Fakt, wersja: _WersjaFaktu) -> Wartosc:
    return Wartosc(
        klucz=klucz,
        nazwa=fakt.nazwa,
        wartosc=wersja.wartosc,
        jednostka=fakt.jednostka,
        okno=wersja.okno,
        podstawy=wersja.podstawy,
    )


def _odmowa_braku(klucz: str, gdzie_szukac: str, wersje: Sequence[_Wersja], dzien: date) -> Odmowa:
    # Odmowa niesie podstawy ostatniej znanej wersji, żeby użytkownik widział, skąd wzięła się wartość.
    return Odmowa(
        kod="przepisy.brak_wartosci",
        komunikat=f"Nie znamy przepisu {klucz} na dzień {dzien.isoformat()}.",
        co_dalej=gdzie_szukac or "Sprawdź akt, który określa tę wartość, i jego datę wejścia w życie.",
        przepisy=wersje[-1].podstawy if wersje else (),
    )


def _odmowa_dnia(klucz: str, gdzie_szukac: str, wersje: Sequence[_Wersja], dzien: date) -> Odmowa:
    granica = _granica(wersje, dzien)
    if granica is None:
        return _odmowa_braku(klucz, gdzie_szukac, wersje, dzien)
    return Odmowa(
        kod="przepisy.nie_obowiazuje",
        komunikat=f"Przepis {klucz} nie obowiązywał na dzień {dzien.isoformat()}.",
        co_dalej="Sprawdź, czy przepis obowiązywał w tym dniu.",
        przepisy=granica.podstawy,
    )


_ELI = re.compile(r"[A-Z]+/[0-9]{4}/[0-9]+")
# Punkt, litera i tiret są częścią ustępu, więc brzmienie szuka się też bez nich.
_OGON_JEDNOSTKI = re.compile(r" (?:lit\. [a-z]+|tiret [0-9]+|pkt [0-9]+[a-ząćęłńóśźż]*)$")


@dataclass(frozen=True, slots=True)
class _WersjaBrzmienia:
    okno: Okno
    eli_tekstu: str
    stan_prawny: date
    sha256: str
    tresc: str


def _wersja_brzmienia(w: Mapping[str, object], klucz: str, sciezka: Path) -> _WersjaBrzmienia:
    tresc = _tekst(w, "tresc")
    sha256 = _tekst(w, "sha256")
    # Suma pilnuje, że tekst w pliku jest dokładnie tym, który sprawdzono w akcie.
    if hashlib.sha256(tresc.encode("utf-8")).hexdigest() != sha256:
        raise ValueError(f"suma sha256 nie zgadza się z treścią {klucz} w {sciezka.name}")
    return _WersjaBrzmienia(
        okno=Okno(od=_data(w, "od"), do=_data_opt(w, "do")),
        eli_tekstu=_tekst(w, "eli_tekstu"),
        stan_prawny=_data(w, "stan_prawny"),
        sha256=sha256,
        tresc=tresc,
    )


def _czytaj_jednostki(sciezka: Path, eli: str) -> dict[str, tuple[_WersjaBrzmienia, ...]]:
    with sciezka.open("rb") as plik:
        dane = tomllib.load(plik)
    for rodzaj in dane:
        if rodzaj != "jednostka":
            raise ValueError(f"nieznany rodzaj wpisu w {sciezka.name}: {rodzaj}")
    wynik: dict[str, tuple[_WersjaBrzmienia, ...]] = {}
    for r in _tablice(dane, "jednostka"):
        klucz = _tekst(r, "jednostka")
        sprawdz_jednostke(eli, klucz)
        if klucz in wynik:
            raise ValueError(f"jednostka {klucz} występuje dwa razy w {sciezka.name}")
        wersje = sorted(
            (_wersja_brzmienia(w, klucz, sciezka) for w in _tablice(r, "wersja")),
            key=lambda w: w.okno.od,
        )
        for wczesniejsza, pozniejsza in zip(wersje, wersje[1:]):
            koniec = wczesniejsza.okno.do
            if koniec is None or koniec >= pozniejsza.okno.od:
                raise ValueError(f"wersje {klucz} w {sciezka.name} nakładają się albo nie mają końca")
        wynik[klucz] = tuple(wersje)
    return wynik


def _klucz_jednostki(jednostka: str, jednostki: Mapping[str, object]) -> str | None:
    klucz = jednostka
    while True:
        if klucz in jednostki:
            return klucz
        ogon = _OGON_JEDNOSTKI.search(klucz)
        if ogon is None:
            return None
        klucz = klucz[: ogon.start()]


class ZbiorPrzepisow:
    """Fakty i okresy przepisów; moduły czyta leniwie z katalogu."""

    def __init__(self, katalog: Path) -> None:
        akty = _czytaj_akty()
        self.stan_prawny: date = akty.stan_prawny
        self._akty = akty
        self._katalog = katalog
        self._moduly: dict[str, dict[str, _Fakt | _Okres | _Tabela | _Termin]] = {}
        self._brzmienia: dict[str, dict[str, tuple[_WersjaBrzmienia, ...]]] = {}

    def _wpis(self, klucz: str) -> _Fakt | _Okres | _Tabela | _Termin:
        modul = klucz.partition(".")[0]
        if modul not in MODULY:
            raise KeyError(f"nieznany klucz przepisu: {klucz}")
        if modul not in self._moduly:
            sciezka = self._katalog / f"{modul}.toml"
            if not sciezka.is_file():
                raise KeyError(f"nieznany klucz przepisu: {klucz}")
            self._moduly[modul] = _czytaj_plik(sciezka, self._akty)
        try:
            return self._moduly[modul][klucz]
        except KeyError:
            raise KeyError(f"nieznany klucz przepisu: {klucz}") from None

    def _fakt(self, klucz: str) -> _Fakt:
        wpis = self._wpis(klucz)
        if not isinstance(wpis, _Fakt):
            raise KeyError(f"{klucz} to nie fakt; użyj innej metody")
        return wpis

    def _tabela(self, klucz: str) -> _Tabela:
        wpis = self._wpis(klucz)
        if not isinstance(wpis, _Tabela):
            raise KeyError(f"{klucz} to nie tabela; użyj innej metody")
        return wpis

    def _termin(self, klucz: str) -> _Termin:
        wpis = self._wpis(klucz)
        if not isinstance(wpis, _Termin):
            raise KeyError(f"{klucz} to nie termin; użyj innej metody")
        return wpis

    def wzor_terminu(self, klucz: str, dzien: date) -> tuple[Wzor, Przesuniecie, Wzor | None]:
        """Wzór, przesunięcie i najwcześniej wersji terminu obowiązującej `dzien`.

        Wersję wybiera ta sama funkcja co w `termin`, więc opis i policzony termin nie mogą się rozjechać.
        Brak wersji na `dzien` to `Odmowa` z tym samym kodem co w `termin`.
        """
        wersja = _wersja_terminu_na_dzien(self._termin(klucz), klucz, dzien)
        return wersja.wzor, wersja.przesuniecie, wersja.najwczesniej

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        """Termin od zdarzenia. Wersję wybiera `wersja_na`, a gdy go nie ma, dzień zdarzenia."""
        wpis = self._termin(klucz)
        dzien = zdarzenie if wersja_na is None else wersja_na
        wersja = _wersja_terminu_na_dzien(wpis, klucz, dzien)
        ustawowo = policz(wersja.wzor, zdarzenie)
        return Termin(
            klucz=klucz,
            nazwa=wpis.nazwa,
            najwczesniej=None if wersja.najwczesniej is None else policz(wersja.najwczesniej, zdarzenie),
            dzien_ustawowy=ustawowo,
            dzien=przesun(ustawowo, wersja.przesuniecie),
            podstawy=wersja.podstawy,
        )

    def klucze(self) -> tuple[str, ...]:
        for sciezka in sorted(self._katalog.glob("*.toml")):
            if sciezka.stem not in self._moduly:
                self._moduly[sciezka.stem] = _czytaj_plik(sciezka, self._akty)
        return tuple(sorted(k for wpisy in self._moduly.values() for k in wpisy))

    def wersje(self, klucz: str) -> tuple[Okno, ...]:
        wersje: Sequence[_Wersja] = self._wpis(klucz).wersje
        return tuple(w.okno for w in wersje)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        fakt = self._fakt(klucz)
        wersja = _wersja_dnia(fakt.wersje, dzien)
        if wersja is None:
            raise _odmowa_dnia(klucz, fakt.gdzie_szukac, fakt.wersje, dzien)
        return _wartosc(klucz, fakt, wersja)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        tabela = self._tabela(klucz)
        wersja = _wersja_dnia(tabela.wersje, dzien)
        if wersja is None:
            raise _odmowa_dnia(klucz, tabela.gdzie_szukac, tabela.wersje, dzien)
        return Tabela(
            klucz=klucz,
            nazwa=tabela.nazwa,
            jednostka_progu=tabela.jednostka_progu,
            wiersze=wersja.wiersze,
            okno=wersja.okno,
            podstawy=wersja.podstawy,
        )

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        """Kolejne okna wartości pokrywające okres; dziura w okresie to odmowa."""
        fakt = self._fakt(klucz)
        wynik: list[Wartosc] = []
        dzien = okres.od
        while dzien <= okres.do:
            wersja = _wersja_dnia(fakt.wersje, dzien)
            if wersja is None:
                raise _odmowa_dnia(klucz, fakt.gdzie_szukac, fakt.wersje, dzien)
            wynik.append(_wartosc(klucz, fakt, wersja))
            if wersja.okno.do is None:
                break
            dzien = wersja.okno.do + timedelta(days=1)
        return tuple(wynik)

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        wpis = self._wpis(klucz)
        wersje: Sequence[_Wersja] = wpis.wersje
        wersja = _wersja_dnia(wersje, dzien)
        if wersja is not None:
            return Stosowanie(
                klucz=klucz,
                nazwa=wpis.nazwa,
                obowiazuje=True,
                okno=wersja.okno,
                podstawy=wersja.podstawy,
            )
        granica = _granica(wersje, dzien)
        if granica is not None:
            return Stosowanie(
                klucz=klucz,
                nazwa=wpis.nazwa,
                obowiazuje=False,
                okno=None,
                podstawy=granica.podstawy,
            )
        raise _odmowa_braku(klucz, wpis.gdzie_szukac, wersje, dzien)

    def _jednostki_aktu(self, eli: str) -> dict[str, tuple[_WersjaBrzmienia, ...]]:
        # Plik jednostek leży obok `dane/`, w `przepisy/jednostki/`, i nazywa się jak ELI z myślnikami.
        if _ELI.fullmatch(eli) is None:
            raise Odmowa(
                kod="przepisy.zly_eli",
                komunikat=f"ELI {eli} nie ma formy RODZAJ/RRRR/POZ.",
                co_dalej="Podaj ELI w formie DU/RRRR/POZ albo MP/RRRR/POZ, np. DU/2004/535.",
            )
        if eli not in self._brzmienia:
            sciezka = self._katalog.parent / "jednostki" / f"{eli.replace('/', '-')}.toml"
            self._brzmienia[eli] = _czytaj_jednostki(sciezka, eli) if sciezka.is_file() else {}
        return self._brzmienia[eli]

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        jednostki = self._jednostki_aktu(podstawa.eli)
        klucz = _klucz_jednostki(podstawa.jednostka, jednostki)
        if klucz is not None:
            for wersja in jednostki[klucz]:
                if wersja.okno.zawiera(dzien):
                    return Brzmienie(
                        podstawa=podstawa,
                        jednostka=klucz,
                        tresc=wersja.tresc,
                        eli_tekstu=wersja.eli_tekstu,
                        stan_prawny=wersja.stan_prawny,
                        sha256=wersja.sha256,
                    )
        raise Odmowa(
            kod="przepisy.brak_brzmienia",
            komunikat=f"Nie mamy treści {podstawa.jednostka} z {podstawa.eli} na dzień {dzien.isoformat()}.",
            co_dalej="Wczytaj tekst aktu i zapisz treść tej jednostki w przepisy/jednostki.",
            przepisy=(podstawa,),
        )


def wczytaj(katalog: Path | None = None) -> ZbiorPrzepisow:
    return ZbiorPrzepisow(KATALOG_DANYCH if katalog is None else katalog)
