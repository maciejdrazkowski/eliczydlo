
"""Parsowanie i formatowanie kwot wpisywanych/wyświetlanych przez
człowieka.

Granica cienkiego klienta przebiega dokładnie tu: GUI (kreator faktury,
przyszłe okna) podaje napis wpisany przez użytkownika i dostaje z
powrotem `Decimal` gotowy do złożenia w `PozycjaFaktury` — sama nigdy
nie parsuje ani nie formatuje kwot własnym kodem (:
"GUI podaje napisy i odbiera napisy albo gotowe struktury").

Akceptowany zapis: polski, z przecinkiem jako separatorem dziesiętnym i
spacją (zwykłą albo niełamliwą ` `, którą wstawia np. kopiowanie z
arkusza kalkulacyjnego) jako separatorem tysięcy — np. `"1 234,56"`.
Kropka jako separator dziesiętny jest też dopuszczona (`"1234.56"`),
bo tak zapisuje kwoty dzisiejsze CLI (`decimal.Decimal(str)`).

Zaokrąglenie do grosza jest spójne z `faktury.model._zaokr`
(`ROUND_HALF_UP`) — ta sama reguła obowiązuje wszędzie, gdzie kwota
wchodzi do dokumentu finansowego.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_GROSZ = Decimal("0.01")

#: Spacje traktowane jako separator tysięcy: zwykła i niełamliwa.
_SEPARATORY_TYSIECY = (" ", " ")


def kwota_groszy(grosze: int) -> Decimal:
    """Kwota z groszy (liczba całkowita, jak w bazie) jako `Decimal` w złotych. Widoki (okno, strona)
    nie importują `decimal`, więc zamianę robi ta funkcja, a nie ekran."""
    return Decimal(grosze) / 100


#: Kropka i trzy cyfry po niezerowej części całkowitej („1.500”): tysiące albo ułamek, program nie zgaduje.
_KROPKA_TYSIECY = re.compile(r"[-+]?[1-9]\d{0,2}\.\d{3}")


def parsuj_kwote(tekst: str) -> Decimal:
    """Zamienia napis wpisany przez użytkownika na `Decimal`.

    Dopuszczone: przecinek albo kropka jako separator dziesiętny,
    dowolna liczba spacji (zwykłych i niełamliwych) jako separator
    tysięcy — wycinane przed parsowaniem, więc `"1 234,56"`,
    `"1 234,56"` i `"1234.56"` dają ten sam wynik. Cokolwiek
    innego (litery, więcej niż jeden przecinek/kropka, puste pole)
    kończy się `NieprawidloweDaneError`. Zapis „1.500” też: to 1500 albo 1,5.
    """
    if not isinstance(tekst, str):
        raise NieprawidloweDaneError(
            f"Kwota musi być tekstem, otrzymano {type(tekst).__name__}.", kod="kwoty.nieprawidlowa_kwota"
        )

    oczyszczony = tekst.strip()
    for separator in _SEPARATORY_TYSIECY:
        oczyszczony = oczyszczony.replace(separator, "")

    if not oczyszczony:
        raise NieprawidloweDaneError("Podaj kwotę — pole nie może być puste.", kod="kwoty.nieprawidlowa_kwota")

    if _KROPKA_TYSIECY.fullmatch(oczyszczony):
        raise NieprawidloweDaneError(
            f"„{tekst}” można czytać na dwa sposoby. Tysiące wpisz bez kropki "
            f"(„{oczyszczony.replace('.', '')}”), a ułamek z przecinkiem („{oczyszczony.replace('.', ',')}”).",
            kod="kwoty.nieprawidlowa_kwota",
        )
    oczyszczony = oczyszczony.replace(",", ".")

    wartosc: Decimal | None
    try:
        # `Decimal` czyta też „1e5” i „1_000”, a to nie są zapisy kwoty.
        wartosc = None if set(oczyszczony) & set("eE_") else Decimal(oczyszczony)
    except InvalidOperation:
        wartosc = None
    #: `Decimal` przyjmuje też „NaN” i „Infinity”; kwota ma być liczbą skończoną.
    if wartosc is None or not wartosc.is_finite():
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną kwotą. Wpisz liczbę, np. "
            "„1 234,56” albo „1234.56”.", kod="kwoty.nieprawidlowa_kwota"
        )

    return wartosc


def formatuj_kwote(kwota: Decimal) -> str:
    """Zamienia `Decimal` na napis do pokazania człowiekowi: przecinek
    jako separator dziesiętny, zawsze dwa miejsca po przecinku,
    zaokrąglenie do grosza `ROUND_HALF_UP` (spójnie z
    `faktury.model._zaokr`)."""
    zaokraglona = kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return str(zaokraglona).replace(".", ",")


_ODSTEP_TYSIECY = "\u00a0"


def formatuj_kwote_z_waluta(kwota: Decimal, waluta: str | None) -> str:
    """Kwota z oznaczeniem waluty faktury: `zł` dla PLN (także przy pustym kodzie), w innej walucie jej kod ISO.
    Napis dla człowieka, więc tysiące idą z odstępem jak w `formatuj_kwote_z_odstepem`."""
    kod = (waluta or "").strip().upper()
    oznaczenie = "zł" if kod in ("", "PLN") else kod
    return f"{formatuj_kwote_z_odstepem(kwota)} {oznaczenie}"


def formatuj_kwote_z_odstepem(kwota: Decimal) -> str:
    """Jak `formatuj_kwote`, z niełamliwym odstępem między tysiącami: `8 064,00`. Dla napisów dla człowieka,
    w których kwota stoi w zdaniu. Dane do pliku i porównania zostają przy `formatuj_kwote`."""
    tekst = formatuj_kwote(kwota)
    calosc, przecinek, grosze = tekst.partition(",")
    znak = "-" if calosc.startswith("-") else ""
    cyfry = calosc.lstrip("-")
    grupy: list[str] = []
    while len(cyfry) > 3:
        grupy.insert(0, cyfry[-3:])
        cyfry = cyfry[:-3]
    grupy.insert(0, cyfry)
    return znak + _ODSTEP_TYSIECY.join(grupy) + przecinek + grosze


def _liczba_procentowa(tekst: str) -> Decimal:
    """Liczba procentów z napisu (`"20"`, `"20%"`, `"20,5"`) jako `Decimal` bez zmiany jednostki."""
    if not isinstance(tekst, str):
        raise NieprawidloweDaneError(
            f"Wartość procentowa musi być tekstem, otrzymano {type(tekst).__name__}.", kod="kwoty.nieprawidlowa_kwota"
        )

    oczyszczony = tekst.strip()
    if oczyszczony.endswith("%"):
        oczyszczony = oczyszczony[:-1].strip()

    try:
        return parsuj_kwote(oczyszczony)
    except NieprawidloweDaneError:
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną wartością procentową. Wpisz liczbę, "
            "np. „20” albo „20,5”.", kod="kwoty.nieprawidlowa_kwota"
        )


def parsuj_procent(tekst: str) -> Decimal:
    """Zamienia napis wpisany jako procent (np. `"20"`, `"20%"`,
    `"20,5"`) na ułamek `Decimal` (`0.20`, `0.205`). Używa tego stawka
    amortyzacji rocznej środka trwałego, która wymaga ułamka w przedziale
    (0, 1] (`kpir.srodki_trwale.przyjmij_srodek_trwaly`). Proporcje odliczenia
    VAT mają osobną funkcję: `parsuj_proporcje_procent`.

    Liczba bez znaku % poniżej 1 jest dwuznaczna: `0,2` mogłoby znaczyć 0,2 %
    albo 20 %. Program tego nie zgaduje i odmawia.

    Ten sam wzorzec granicy cienkiego klienta co `parsuj_kwote`: GUI podaje napis wpisany przez użytkownika i
    dostaje z powrotem gotowy `Decimal` — dzielenie przez 100 jest
    konwersją jednostki (procent -> ułamek), nie regułą księgową, więc
    mieszka tutaj, po tej samej stronie granicy co `parsuj_kwote`."""
    liczba = _liczba_procentowa(tekst)
    if "%" not in tekst and Decimal("0") < liczba < Decimal("1"):
        raise NieprawidloweDaneError(
            f"Stawka „{tekst.strip()}” bez znaku % to mniej niż 1 %. Wpisz procent: 20 to 20 %, czyli „20” albo „20%”.",
            kod="kwoty.proporcja_dwuznaczna",
        )
    return liczba / Decimal("100")


def parsuj_proporcje_procent(tekst: str) -> Decimal:
    """Proporcja odliczenia VAT wpisana jako procent (`"50"`, `"50%"`) na ułamek `Decimal` (`0.5`).

    Liczba bez znaku % poniżej 1 jest dwuznaczna: `0,5` to pół procenta, a nie połowa odliczenia.
    Program tego nie zgaduje i odmawia, zamiast przeliczyć ją na 0,005 po cichu."""
    surowy = tekst.strip()
    liczba = _liczba_procentowa(surowy)
    if "%" not in surowy and Decimal("0") < liczba < Decimal("1"):
        raise NieprawidloweDaneError(
            f"Proporcja „{surowy}” bez znaku % to mniej niż 1 %. Wpisz procent, np. „50” albo "
            "„50%”: „0,5” to pół procenta, a nie połowa odliczenia.",
            kod="kwoty.proporcja_dwuznaczna",
        )
    return liczba / Decimal("100")


def parsuj_proporcje_ulamek(tekst: str) -> Decimal:
    """Proporcja odliczenia VAT w dekrecie i w regule zakupu, tak jak `--proporcja` w CLI
    (`ksiegi dekret zakup`, `reguly zapisz`): ułamek 0 < p < 1. `0,5` albo `0.5` to 50%,
    `50%` też to 50%. Liczba bez znaku % spoza przedziału (0, 1) to odmowa, bo `50` nie jest
    ułamkiem i CLI takiej wartości też nie przepuszcza."""
    surowy = tekst.strip()
    if surowy.endswith("%"):
        return _liczba_procentowa(surowy) / Decimal("100")
    ulamek = _liczba_procentowa(surowy)
    if not Decimal("0") < ulamek < Decimal("1"):
        raise NieprawidloweDaneError(
            f"Proporcja odliczenia {tekst!r} nie leży w przedziale 0 < p < 1. Podaj ułamek, np. 0,5 "
            "(to 50%), albo procent ze znakiem %, np. 50%.",
            kod="kwoty.proporcja_zakresu",
        )
    return ulamek


def parsuj_liste_id(tekst: str) -> tuple[int, ...]:
    """Numery id z pola formularza, np. `7, 9` albo `7 9`: jak `--zaliczka ID` w CLI, każdy numer osobno.
    Pusty napis to pusta lista. Fragment, który nie jest liczbą całkowitą, to odmowa, zanim cokolwiek pójdzie
    do dekretu."""
    czesci = tekst.replace(",", " ").split()
    try:
        return tuple(int(czesc) for czesc in czesci)
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Numery id podaj liczbami oddzielonymi przecinkiem, a w polu jest {tekst.strip()!r}.",
            kod="kwoty.lista_id",
        ) from blad


def parsuj_udzial_procent(tekst: str) -> Decimal:
    """Zamienia napis wpisany jako udział w procentach (np. `"50"`, `"49,5%"`) na liczbę procentów
    `Decimal` (`50`, `49.5`), bez zamiany na ułamek. Usługa dywidendy przyjmuje udział w procentach
    i sama przelicza go na punkty bazowe, więc `parsuj_procent` tu nie pasuje."""
    return _liczba_procentowa(tekst)


def formatuj_procent(ulamek: Decimal) -> str:
    """Odwrotność `parsuj_procent` — zamienia ułamek `Decimal` (np.
    `0.20` ze `srodek_trwaly.stawka_amortyzacji_roczna`) na napis
    procentowy do pokazania człowiekowi (np. `"20,00%"`). Mnożenie przez
    100 jest tą samą konwersją jednostki co w `parsuj_procent`, po tej
    samej stronie granicy cienkiego klienta — GUI (ekran Środki trwałe)
    dostaje gotowy napis, nigdy nie mnoży `Decimal` samo."""
    return f"{formatuj_kwote(ulamek * Decimal('100'))}%"


_JEDNOSCI = ("", "jeden", "dwa", "trzy", "cztery", "pięć", "sześć", "siedem", "osiem", "dziewięć")
_NASTKI = (
    "dziesięć", "jedenaście", "dwanaście", "trzynaście", "czternaście",
    "piętnaście", "szesnaście", "siedemnaście", "osiemnaście", "dziewiętnaście",
)
_DZIESIATKI = (
    "", "", "dwadzieścia", "trzydzieści", "czterdzieści", "pięćdziesiąt",
    "sześćdziesiąt", "siedemdziesiąt", "osiemdziesiąt", "dziewięćdziesiąt",
)
_SETKI = (
    "", "sto", "dwieście", "trzysta", "czterysta", "pięćset",
    "sześćset", "siedemset", "osiemset", "dziewięćset",
)
#: Formy liczebnika (1 / 2–4 / 5 i więcej) dla kolejnych rzędów tysiąca:
#: złote, tysiące, miliony, miliardy.
_RZEDY = (
    ("złoty", "złote", "złotych"),
    ("tysiąc", "tysiące", "tysięcy"),
    ("milion", "miliony", "milionów"),
    ("miliard", "miliardy", "miliardów"),
)


def forma_liczebnika(n: int, formy: tuple[str, str, str]) -> str:
    """Forma rzeczownika dla liczby `n`: `formy` to (1, 2–4, 5 i więcej). Dla złotych:
    „1 złoty”, „2–4 złote” (ale „12–14 złotych”), reszta „złotych”."""
    if n == 1:
        return formy[0]
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return formy[1]
    return formy[2]


def _do_tysiaca(n: int) -> list[str]:
    setki, reszta = divmod(n, 100)
    dziesiatki, jednosci = divmod(reszta, 10)
    slowa = [_SETKI[setki]]
    if dziesiatki == 1:
        slowa.append(_NASTKI[jednosci])
    else:
        slowa += [_DZIESIATKI[dziesiatki], _JEDNOSCI[jednosci]]
    return [s for s in slowa if s]


def kwota_slownie(kwota: Decimal) -> str:
    """Kwota słownie w zapisie z polskich faktur: złote słowami, grosze
    ułamkiem — `Decimal("738.00")` daje „siedemset trzydzieści osiem
    złotych 00/100”. Zaokrąglenie do grosza jak w `formatuj_kwote`.
    Rząd z jedynką bez „jeden” („tysiąc”, nie „jeden tysiąc”)."""
    zaokraglona = kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)
    if zaokraglona < 0:
        return f"minus {kwota_slownie(-zaokraglona)}"
    zlote = int(zaokraglona)
    grosze = int((zaokraglona - zlote) * 100)
    if zlote >= 1000 ** len(_RZEDY):
        raise ValueError(f"Kwota {zaokraglona} jest poza zakresem zapisu słownego.")
    slowa: list[str] = []
    for rzad in reversed(range(len(_RZEDY))):
        grupa = zlote // 1000**rzad % 1000
        if grupa == 0:
            continue
        if rzad > 0 and grupa == 1:
            slowa.append(_RZEDY[rzad][0])
            continue
        slowa += _do_tysiaca(grupa)
        if rzad > 0:
            slowa.append(forma_liczebnika(grupa, _RZEDY[rzad]))
    slowa = slowa or ["zero"]
    return f"{' '.join(slowa)} {forma_liczebnika(zlote, _RZEDY[0])} {grosze:02d}/100"


def liczba_dziesietna(tekst: str, pole: str) -> Decimal:
    """Liczba z pola formularza: przecinek albo kropka, bez spacji. Zła wartość to odmowa,
    nie zero (program nie zgaduje wpisu). Bez zaokrąglenia do grosza: kurs NBP ma cztery
    miejsca po przecinku."""
    try:
        return Decimal(tekst.strip().replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” nie jest liczbą: {tekst!r}.\nCO ZROBIĆ: wpisz liczbę, np. 12,5.",
            kod="ksiegi.zle_liczba",
        ) from blad
