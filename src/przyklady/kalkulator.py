"""Przelicza rachunek z pliku przykładu bez silnika eLiczydła i porównuje z zapisem."""

from collections.abc import Mapping
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext

from przyklady.format import KWOTA_NAPISU, KrokRachunku, OdmowaPrzykladu, Przyklad, WartoscPrzykladu, rozwin_pole_odmowy

type Wartosc = WartoscPrzykladu

# Wnioski, których prawdziwość sprawdza druga sesja. Maszyna widzi tylko źródła i podstawy.
_WNIOSKI_Z_ZRODLEM = frozenset({"ustal", "zero"})
_WNIOSKI = _WNIOSKI_Z_ZRODLEM | {"jeden"}
_Z_PARAMETREM = frozenset({"porownaj", "porownaj_dni", "zaokraglij", "przesun"})


class _Blad(Exception):
    """Błąd jednego kroku. Treść dopisuje się do komunikatu z polem kroku."""


def sprawdz_rachunek(p: Przyklad) -> tuple[str, ...]:
    """Zwraca błędy rachunku przykładu. Pusta krotka znaczy, że przykład jest zgodny."""
    bledy: list[str] = []
    kroki: dict[str, Wartosc] = {}
    for krok in p.rachunek:
        pole = f"rachunek.{krok.krok}"
        try:
            obliczone = _krok(p, kroki, krok)
        except _Blad as blad:
            bledy.append(f"{p.id}: {pole}: {blad}")
            continue
        kroki[krok.krok] = obliczone
        if not _rowne(obliczone, krok.wynik):
            bledy.append(
                f"{p.id}: {pole}.wynik: wyliczono {obliczone}, zapisano {krok.wynik}"
            )

    for klucz, kwota in p.oczekiwane.kwoty:
        if klucz not in kroki or not _rowne(kroki[klucz], kwota):
            bledy.append(_niezgodnosc(p, f"wynik.{klucz}", kroki, klucz, kwota))
    for klucz, wartosc in p.oczekiwane.ustalenia:
        if klucz not in kroki or not _rowne(kroki[klucz], wartosc):
            bledy.append(_niezgodnosc(p, f"ustalenia.{klucz}", kroki, klucz, wartosc))

    odmowa = p.oczekiwane.odmowa
    if odmowa is not None:
        bledy.extend(_bledy_odmowy(p, kroki, odmowa))

    bledy.extend(_bledy_danych(p))

    if p.sprawdzenie is not None:
        s = p.sprawdzenie.oczekiwane
        if (
            dict(s.kwoty) != dict(p.oczekiwane.kwoty)
            or dict(s.ustalenia) != dict(p.oczekiwane.ustalenia)
            or _klucz_odmowy(s.odmowa) != _klucz_odmowy(odmowa)
        ):
            bledy.append(f"{p.id}: sprawdzenie: wynik różni się od zapisu autora")
    return tuple(bledy)


def _niezgodnosc(
    p: Przyklad, pole: str, kroki: Mapping[str, Wartosc], klucz: str, zapisano: object
) -> str:
    wyliczono = kroki[klucz] if klucz in kroki else "brak kroku"
    return f"{p.id}: {pole}: wyliczono {wyliczono}, zapisano {zapisano}"


def _bledy_odmowy(
    p: Przyklad, kroki: Mapping[str, Wartosc], odmowa: OdmowaPrzykladu
) -> list[str]:
    bledy: list[str] = []
    for ref in odmowa.z:
        pole = _pole_danych(ref)
        if pole is not None and pole in p.brak:
            continue
        try:
            _zrodlo(p, kroki, ref)
        except _Blad as blad:
            bledy.append(f"{p.id}: odmowa.z: {ref}: {blad}")
    if odmowa.pole is not None:
        bledy.extend(_bledy_pola_odmowy(p, odmowa.pole))
    return bledy


def _bledy_pola_odmowy(p: Przyklad, pole: str) -> list[str]:
    """Pole odmowy jest ścieżką w danych, np. `koszty.0.rodzaj`.

    Ostatni klucz tabeli może nie mieć wpisu, bo to brak odpowiedzi. Czy pole istnieje w dataclassie i dopuszcza brak,
    sprawdza `uruchom`, bo kalkulator nie zna typów reguły.
    """
    sciezka = list(rozwin_pole_odmowy(p.dane, p.brak, pole))
    if len(sciezka) == 1 and sciezka[0] in p.brak:
        return []
    try:
        _wartosc_sciezki(p, sciezka)
    except _Blad as blad:
        if _brak_odpowiedzi_w_tabeli(p, sciezka):
            return []
        return [f"{p.id}: odmowa.pole: {pole}: {blad}"]
    return []


def _brak_odpowiedzi_w_tabeli(p: Przyklad, sciezka: list[str]) -> bool:
    """Ostatniego klucza nie ma w tabeli, która istnieje. Pole bez wpisu w liście nie jest brakiem odpowiedzi."""
    if len(sciezka) < 2:
        return False
    try:
        rodzic = _wartosc_sciezki(p, sciezka[:-1])
    except _Blad:
        return False
    return isinstance(rodzic, Mapping) and sciezka[-1] not in rodzic


def _bledy_danych(p: Przyklad) -> list[str]:
    """Każde pole [dane] wchodzi do z albo do pominiete. Odmowa, której z wskazuje brak, to wyjątek."""
    odmowa = p.oczekiwane.odmowa
    odmowa_z = odmowa.z if odmowa is not None else ()
    if any(_pole_danych(ref) in p.brak for ref in odmowa_z):
        return []
    uzyte = {
        pole
        for ref in (*(r for k in p.rachunek for r in k.z), *odmowa_z)
        if (pole := _pole_danych(ref)) is not None
    }
    uzyte |= {pominieta.pole.split(".")[0] for pominieta in p.pominiete}
    if odmowa is not None and odmowa.pole is not None:
        # Pole odmowy nazywa pole danych, więc jego głowa też je używa. Po rozwinięciu to już `polecenie`.
        uzyte.add(rozwin_pole_odmowy(p.dane, p.brak, odmowa.pole)[0])
    return [
        f"{p.id}: dane.{pole}: pole nie jest w z, w pominiete ani w brak"
        for pole in p.dane
        if pole not in uzyte
    ]


def _pole_danych(ref: str) -> str | None:
    czesci = ref.split(".")
    return czesci[1] if len(czesci) >= 2 and czesci[0] == "dane" else None


def _krok(p: Przyklad, kroki: Mapping[str, Wartosc], krok: KrokRachunku) -> Wartosc:
    nazwa, _, parametr = krok.dzialanie.partition(":")
    if nazwa in _WNIOSKI:
        if not krok.podstawy:
            raise _Blad(f"podstawy: wniosek {nazwa} wymaga podstawy")
        if nazwa in _WNIOSKI_Z_ZRODLEM and not krok.z:
            raise _Blad(f"z: wniosek {nazwa} wymaga źródeł")
    zrodla = [_zrodlo(p, kroki, ref) for ref in krok.z]
    if nazwa == "ustal":
        # Wniosek zapisany w przykładzie jest sprawdzany przez drugą sesję.
        return krok.wynik
    if parametr and nazwa not in _Z_PARAMETREM:
        raise _Blad(f"działanie {nazwa} nie przyjmuje parametru")
    return _wylicz(nazwa, parametr, zrodla, p.dni_wolne)


def _zrodlo(p: Przyklad, kroki: Mapping[str, Wartosc], ref: str) -> Wartosc:
    czesci = ref.split(".")
    if czesci == ["na_dzien"]:
        return p.na_dzien
    if len(czesci) == 2 and czesci[0] == "fakt":
        for fakt in p.fakty:
            if fakt.id == czesci[1]:
                return fakt.wartosc
        raise _Blad(f"nie ma faktu {czesci[1]}")
    if len(czesci) == 2 and czesci[0] == "okres":
        for okres in p.okresy:
            if okres.id == czesci[1]:
                return okres.wartosc
        raise _Blad(f"nie ma okresu {czesci[1]}")
    if len(czesci) >= 2 and czesci[0] == "dane":
        return _dana(p, czesci[1:])
    if len(czesci) >= 2 and czesci[0] == "krok":
        klucz = ".".join(czesci[1:])
        if klucz not in kroki:
            raise _Blad(f"krok {klucz} nie jest policzony wcześniej")
        return kroki[klucz]
    raise _Blad(f"nieznane źródło {ref}")


def _dana(p: Przyklad, sciezka: list[str]) -> Wartosc:
    biezaca = _wartosc_sciezki(p, sciezka)
    if isinstance(biezaca, str) and KWOTA_NAPISU.fullmatch(biezaca):
        # W rachunku napis z liczbą jest kwotą. Pole typu str w regule nie wchodzi do rachunku, więc go nie czyta.
        return Decimal(biezaca)
    if isinstance(biezaca, Decimal | bool | date | str):
        return biezaca
    if isinstance(biezaca, tuple):
        raise _Blad(f"{'.'.join(sciezka)} wskazuje listę, a nie wartość")
    raise _Blad(f"{'.'.join(sciezka)} wskazuje tabelę, a nie wartość")


def _wartosc_sciezki(p: Przyklad, sciezka: list[str]) -> object:
    """Wartość pola danych albo jego elementu: indeks listy albo klucz tabeli. Pole z `brak` nie ma wartości."""
    glowna, *reszta = sciezka
    if glowna in p.brak:
        raise _Blad(f"pole {glowna} jest w brak i nie ma wartości")
    if glowna not in p.dane:
        raise _Blad(f"pola {glowna} nie ma w [dane]")
    biezaca: object = p.dane[glowna]
    for czesc in reszta:
        if isinstance(biezaca, tuple):
            if not (czesc.isdigit() and int(czesc) < len(biezaca)):
                raise _Blad(f"indeks {czesc} poza listą {glowna}")
            biezaca = biezaca[int(czesc)]
        elif isinstance(biezaca, Mapping):
            if czesc not in biezaca:
                raise _Blad(f"pola {czesc} nie ma w wierszu {glowna}")
            biezaca = biezaca[czesc]
        else:
            raise _Blad(f"{glowna} nie ma pola {czesc}")
    return biezaca


def _wylicz(nazwa: str, parametr: str, args: list[Wartosc], dni_wolne: tuple[date, ...]) -> Wartosc:
    match nazwa:
        case "przyjmij":
            _argumenty(nazwa, args, 1)
            return args[0]
        case "jeden":
            _argumenty(nazwa, args, 0)
            return Decimal(1)
        case "zero":
            return Decimal(0)
        case "suma":
            # Suma z jedną pozycją jest dozwolona, bo silnik sumuje też listę z jedną pozycją. Pusta lista to błąd.
            if not args:
                raise _Blad("suma: brak źródeł")
            wynik = _kwota(args[0])
            for skladnik in args[1:]:
                wynik += _kwota(skladnik)
            return wynik
        case "iloczyn":
            # Iloczyn mnoży wszystkie źródła, np. kwotę, stawkę i dni, tak jak `Rachunek.iloczyn` w silniku.
            if len(args) < 2:
                raise _Blad(f"iloczyn: oczekiwano co najmniej 2 źródeł, jest {len(args)}")
            wynik = _kwota(args[0])
            for czynnik in args[1:]:
                wynik *= _kwota(czynnik)
            return wynik
        case "roznica" | "iloraz":
            _argumenty(nazwa, args, 2)
            return _dzialanie_kwot(nazwa, _kwota(args[0]), _kwota(args[1]))
        case "mniejsza" | "wieksza":
            # Mniejsza albo większa z co najmniej dwóch źródeł, jak `Rachunek.mniejsza` i `Rachunek.wieksza` w silniku.
            if len(args) < 2:
                raise _Blad(f"{nazwa}: oczekiwano co najmniej 2 źródeł, jest {len(args)}")
            kwoty = [_kwota(arg) for arg in args]
            return min(kwoty) if nazwa == "mniejsza" else max(kwoty)
        case "zaokraglij":
            _argumenty(nazwa, args, 1)
            return _zaokraglij(parametr, _kwota(args[0]))
        case "porownaj":
            _argumenty(nazwa, args, 2)
            return _relacja(parametr, _porzadek(_kwota(args[0]), _kwota(args[1])))
        case "porownaj_dni":
            _argumenty(nazwa, args, 2)
            return _relacja(parametr, _porzadek(_data(args[0]), _data(args[1])))
        case "dni":
            _argumenty(nazwa, args, 2)
            return Decimal((_data(args[1]) - _data(args[0])).days + 1)
        case "przesun":
            _argumenty(nazwa, args, 2)
            return _przesun(parametr, _data(args[0]), _calkowita(args[1]), dni_wolne)
        case "dzien_miesiaca":
            _argumenty(nazwa, args, 3)
            return _dzien_miesiaca(
                _data(args[0]), _calkowita(args[1]), _calkowita(args[2])
            )
        case "data_roku":
            _argumenty(nazwa, args, 4)
            return _data_roku(
                _data(args[0]), _calkowita(args[1]), _calkowita(args[2]), _calkowita(args[3])
            )
        case "nastepny_roboczy" | "poprzedni_roboczy":
            _argumenty(nazwa, args, 1)
            return _najblizszy_roboczy(_data(args[0]), dni_wolne, 1 if nazwa == "nastepny_roboczy" else -1)
        case "koniec_roku":
            _argumenty(nazwa, args, 1)
            return date(_data(args[0]).year, 12, 31)
        case "koniec_miesiaca":
            _argumenty(nazwa, args, 1)
            dzien = _data(args[0])
            return date(dzien.year, dzien.month, _ostatni_dzien(dzien.year, dzien.month))
        case "poczatek_nastepnego_miesiaca":
            _argumenty(nazwa, args, 1)
            dzien = _data(args[0])
            return _pierwszy_nastepnego(dzien.year, dzien.month)
        case _:
            raise _Blad(f"nieznane działanie {nazwa}")


def _argumenty(nazwa: str, args: list[Wartosc], ile: int) -> None:
    if len(args) != ile:
        raise _Blad(f"{nazwa}: oczekiwano {ile} źródeł, jest {len(args)}")


def _kwota(v: Wartosc) -> Decimal:
    if isinstance(v, Decimal):
        return v
    raise _Blad(f"oczekiwano kwoty, jest {v}")


def _data(v: Wartosc) -> date:
    if isinstance(v, date):
        return v
    raise _Blad(f"oczekiwano daty, jest {v}")


def _calkowita(v: Wartosc) -> int:
    if isinstance(v, Decimal) and v == v.to_integral_value():
        return int(v)
    raise _Blad(f"oczekiwano liczby całkowitej, jest {v}")


def _dzialanie_kwot(nazwa: str, a: Decimal, b: Decimal) -> Decimal:
    match nazwa:
        case "roznica":
            return a - b
        case "iloraz":
            if b == 0:
                raise _Blad("dzielenie przez zero")
            # Iloraz zachowuje 28 cyfr znaczących, bez zaokrąglenia do groszy.
            with localcontext() as kontekst:
                kontekst.prec = 28
                kontekst.rounding = ROUND_HALF_EVEN
                return a / b
        case _:
            raise _Blad(f"nieznane działanie na dwóch kwotach: {nazwa}")


def _zaokraglij(parametr: str, kwota: Decimal) -> Decimal:
    """Zaokrąglenia z przepisów, każde liczone według opisu reguły, a nie według silnika."""
    match parametr:
        case "ZLOTY_OD_50_GR" | "JEDNOSC_OD_POLOWY":
            return kwota.quantize(Decimal(1), rounding=ROUND_HALF_UP)
        case "GROSZ_OD_POLOWY":
            # Połowa grosza idzie w górę od zera, więc minus 0,005 daje minus 0,01.
            return kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        case "GROSZ_W_GORE" | "PROCENT_W_GORE":
            # Procent zapisany jako ułamek zaokrągla się do pełnego procentu, czyli do 0,01 ułamka.
            return kwota.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
        case "GROSZ_W_DOL":
            return kwota.quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
        case "DZIESIEC_GROSZY_W_DOL":
            krok = Decimal("0.10")
            return (kwota / krok).to_integral_value(rounding=ROUND_FLOOR) * krok
        case "TYSIAC_ZL_OD_POLOWY":
            return (kwota / 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP) * 1000
        case "SETNA_PROCENTA_OD_POLOWY":
            return kwota.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        case _:
            raise _Blad(f"zaokrąglenie {parametr} nie jest w kalkulatorze")


def _porzadek(a: Decimal | date, b: Decimal | date) -> int:
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return (a > b) - (a < b)
    if isinstance(a, date) and isinstance(b, date):
        return (a > b) - (a < b)
    raise _Blad("porównanie różnych typów")


def _relacja(parametr: str, porzadek: int) -> bool:
    match parametr:
        case "WIEKSZE":
            return porzadek > 0
        case "MNIEJSZE":
            return porzadek < 0
        case "ROWNE":
            return porzadek == 0
        case "NIE_MNIEJSZE":
            return porzadek >= 0
        case "NIE_WIEKSZE":
            return porzadek <= 0
        case _:
            raise _Blad(f"nieznana relacja {parametr}")


def _przesun(jednostka: str, dzien: date, liczba: int, dni_wolne: tuple[date, ...]) -> date:
    """Liczy od dnia z przepisu bez tego dnia, jak `przesun` w kontrakcie."""
    match jednostka:
        case "DNI":
            return dzien + timedelta(days=liczba)
        case "TYGODNIE":
            return dzien + timedelta(weeks=liczba)
        case "MIESIACE":
            return _dodaj_miesiace(dzien, liczba)
        case "LATA":
            return _dodaj_miesiace(dzien, 12 * liczba)
        case "DNI_ROBOCZE":
            krok = timedelta(days=1 if liczba >= 0 else -1)
            pozostalo = abs(liczba)
            biezacy = dzien
            while pozostalo:
                biezacy += krok
                if _roboczy(biezacy, dni_wolne):
                    pozostalo -= 1
            return biezacy
        case _:
            raise _Blad(f"nieznana jednostka przesunięcia {jednostka}")


def _dodaj_miesiace(dzien: date, miesiace: int) -> date:
    """Brakujący dzień miesiąca zastępuje ostatnim dniem tego miesiąca."""
    rok, miesiac0 = divmod(dzien.year * 12 + (dzien.month - 1) + miesiace, 12)
    miesiac = miesiac0 + 1
    return date(rok, miesiac, min(dzien.day, _ostatni_dzien(rok, miesiac)))


def _dzien_miesiaca(dzien: date, miesiace: int, numer: int) -> date:
    if not 1 <= numer <= 31:
        raise _Blad(f"dzień miesiąca {numer} poza zakresem")
    pierwszy = _dodaj_miesiace(dzien.replace(day=1), miesiace)
    return date(
        pierwszy.year,
        pierwszy.month,
        min(numer, _ostatni_dzien(pierwszy.year, pierwszy.month)),
    )


def _data_roku(dzien: date, lata: int, miesiac: int, numer: int) -> date:
    if not (1 <= miesiac <= 12 and 1 <= numer <= 31):
        raise _Blad(f"miesiąc {miesiac} albo dzień {numer} poza zakresem")
    rok = dzien.year + lata
    return date(rok, miesiac, min(numer, _ostatni_dzien(rok, miesiac)))


def _najblizszy_roboczy(dzien: date, dni_wolne: tuple[date, ...], kierunek: int) -> date:
    """Dzień z przepisu liczy się, gdy jest roboczy."""
    krok = timedelta(days=kierunek)
    while not _roboczy(dzien, dni_wolne):
        dzien += krok
    return dzien


def _roboczy(dzien: date, dni_wolne: tuple[date, ...]) -> bool:
    return dzien.weekday() < 5 and dzien not in dni_wolne


def _ostatni_dzien(rok: int, miesiac: int) -> int:
    return (_pierwszy_nastepnego(rok, miesiac) - timedelta(days=1)).day


def _pierwszy_nastepnego(rok: int, miesiac: int) -> date:
    return date(rok + 1, 1, 1) if miesiac == 12 else date(rok, miesiac + 1, 1)


def _rowne(a: object, b: object) -> bool:
    """Porównanie z typem: `True` nie równa się `1`, a data nie równa się napisowi."""
    return type(a) is type(b) and a == b


def _klucz_odmowy(odmowa: OdmowaPrzykladu | None) -> tuple[str, str | None] | None:
    return None if odmowa is None else (odmowa.kod, odmowa.pole)
