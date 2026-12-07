"""Rozwiązywanie modułu stawek podatkowych dla danego roku (
: "Wiele lat podatkowych").

Stawki są zakodowane per rok w plikach `podatki/stawki_{rok}.py` (2026,
2027). `podatki.obliczenia`, `podatki.deklaracja`, `podatki.pit36_roczny`,
`podatki.pit36l_roczny`, `podatki.danina_solidarnosciowa`,
`podatki.skladka_roczna` i `uslugi.podatki` NIE importują `stawki_{rok}`
wprost — rozstrzygają moduł stawek WYŁĄCZNIE przez
`pobierz_modul_stawek(rok)` niżej i przekazują jego stałe jawnie w dół
łańcucha wyliczeń. Selektor roku podatkowego w Ustawieniach GUI pozwala
wybrać dowolny rok, a wybór roku bez modułu `stawki_{rok}` nie może
wywrócić ekranu wyjątkiem technicznym — `podatki.brak_stawek_dla_roku` jest
wyjątkiem DOMENOWYM z komunikatem pod odbiorcę w oknie, który GUI łapie
i pokazuje jako informację, nie awarię.

Ten moduł tylko ROZWIĄZUJE nazwę modułu na obiekt modułu (import
dynamiczny) — nie interpretuje ani nie kopiuje żadnej stawki, więc nie
jest kolejnym miejscem, w którym trzeba pamiętać o aktualizacji co roku.

## Moduł może istnieć tylko z kompletem reguł

Każdy `stawki_{rok}.py` jest widokiem na rejestr (`rejestr_regul`) i czyta
go przy imporcie. Gdy na dzień odczytu rejestru brakuje którejś reguły
(kwoty ZUS albo obwieszczenia Ministra Finansów nie są jeszcze ogłoszone),
import modułu kończy się `podatki.brak_reguly`. Ten moduł zamienia go na
`podatki.brak_stawek_dla_roku` z nazwą brakującej reguły i jej źródłem: rok bez
kompletu reguł jest dla programu rokiem BEZ stawek, a brakujące pole nie
dostaje wartości z innego roku. Dzięki temu `czy_dostepne(rok)` odpowiada
„nie" także dla roku z niekompletnym rejestrem, zanim jakiekolwiek
wyliczenie sięgnie po stawkę, której nie zna.

Moduł niesie stawki OSOBY FIZYCZNEJ (PIT, składka zdrowotna, minimum). Stawki
spółki nie idą przez moduł: CIT czyta `podatki.cit` wprost z rejestru, a limit
zwolnienia z VAT `uslugi.zwolnienie_vat.limit_roku` — bo brak jednej stawki PIT
zamknąłby moduł także spółce, która PIT nie płaci.

## Gotowość roku na miesiące

`gotowosc_roku(rok)` odpowiada na pytanie zadawane w grudniu: „czy
program policzy KAŻDY miesiąc roku R+1?". Rejestr jest pytany o pierwszy
dzień każdego miesiąca, bo minimum składki zmienia się 1 lutego (rok
składkowy), a limit odliczenia 1 stycznia (rok kalendarzowy) — jeden dzień
próbny na rok pokazałby tylko połowę obrazu."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import importlib
import importlib.util
from dataclasses import dataclass
from datetime import date
from types import ModuleType

from eliczydlo.podatki import rejestr_regul


def pobierz_modul_stawek(rok: int) -> ModuleType:
    """Zwraca moduł `eliczydlo.podatki.stawki_{rok}` dla danego roku.

    Podnosi `podatki.brak_stawek_dla_roku` (komunikat pod odbiorcę w oknie),
    jeśli taki moduł nie istnieje albo rejestr nie zna którejś z reguł, których
    moduł szuka przy imporcie — w obu przypadkach komunikat nazywa rok i
    mówi, czego brakuje i skąd to wziąć. Wywołujący (CLI albo GUI)
    decyduje, jak to pokazać (GUI: komunikat zamiast wyjątku na ekranie)."""
    nazwa_modulu = f"eliczydlo.podatki.stawki_{rok}"
    try:
        return importlib.import_module(nazwa_modulu)
    except ModuleNotFoundError as e:
        if e.name != nazwa_modulu:
            # ModuleNotFoundError może pochodzić z importu WEWNĄTRZ
            # istniejącego modułu stawek (inna przyczyna) — nie mylić
            # tego z brakiem samego modułu stawek.
            raise
        raise PodatkiError(_komunikat_braku_modulu(rok, nazwa_modulu), kod="podatki.brak_stawek_dla_roku") from e
    except PodatkiError as e:
        if e.kod != "podatki.brak_reguly":
            # Inna odmowa domenowa z importu modułu stawek nie jest brakiem
            # stawek: idzie dalej w swoim komunikacie.
            raise
        raise PodatkiError(
            f"Brak zakodowanych stawek podatkowych dla roku {rok}: moduł "
            f"{nazwa_modulu} istnieje, ale rejestr reguł nie zna na dzień "
            f"jego odczytu jednej z wartości, których szuka. {e} Ekrany "
            "zależne od stawek (Podatki, VAT i JPK) są dla tego roku "
            "niedostępne, dopóki brakująca reguła nie trafi do "
            "podatki/rejestr_regul.py.", kod="podatki.brak_stawek_dla_roku"
        ) from e


def _komunikat_braku_modulu(rok: int, nazwa_modulu: str) -> str:
    """Odmowa dla roku bez modułu stawek, z inwentarzem tego, czego w rejestrze
    na ten rok brakuje.

    Samo „moduł nie istnieje" zostawiałoby pytanie „a co do niego wpisać";
    inwentarz braków odpowiada na nie tymi samymi regułami, którymi program
    liczy, więc nie starzeje się osobno od rejestru."""
    komunikat = (
        f"Brak zakodowanych stawek podatkowych dla roku {rok} "
        f"(moduł {nazwa_modulu} nie istnieje). Ekrany zależne od "
        "stawek (Podatki, VAT i JPK) są dla tego roku niedostępne, "
        "dopóki ktoś nie doda pliku podatki/stawki_"
        f"{rok}.py z aktualnymi na ten rok kwotami przepisowymi."
    )
    braki = braki_roku(rok)
    if braki:
        komunikat += (
            " Rejestr reguł nie zna na ten rok: "
            + "; ".join(brak.opis() for brak in braki)
            + "."
        )
    return komunikat


def czy_dostepne(rok: int) -> bool:
    """Predykat bez wyjątku — Ustawienia GUI używają tego do
    pokazania statusu przy selektorze roku bez łapania wyjątku na
    ścieżce, którą i tak trzeba by od razu zignorować."""
    try:
        pobierz_modul_stawek(rok)
    except PodatkiError:
        return False
    return True


@dataclass(frozen=True)
class BrakKluczaWRoku:
    """Klucz rejestru, którego program nie zna w którymś miesiącu roku.

    `miesiace` to numery miesięcy (1–12), w których pierwszy dzień nie ma
    zakodowanej wartości; `gdzie_szukac` mówi, z jakiego aktu ją wziąć."""

    klucz: str
    miesiace: tuple[int, ...]

    def opis(self) -> str:
        return f"{self.klucz} ({rejestr_regul.gdzie_szukac(self.klucz)})"

    def zakres(self, rok: int) -> str:
        """Miesiące braku w zapisie programu `RRRR-MM`; ciągłe zwężone
        do zakresu „od do", żeby rok bez trzech reguł nie wypisywał
        trzydziestu pozycji."""
        if len(self.miesiace) > 1 and self.miesiace == tuple(
            range(self.miesiace[0], self.miesiace[-1] + 1)
        ):
            return f"{rok}-{self.miesiace[0]:02d} do {rok}-{self.miesiace[-1]:02d}"
        return ", ".join(f"{rok}-{m:02d}" for m in self.miesiace)


def opis_brakow_roku(rok: int, braki: tuple[BrakKluczaWRoku, ...]) -> str:
    """Lista braków w zdaniu: „klucz (gdzie szukać) — nieznane w miesiącach …”, po średnikach."""
    return "; ".join(
        f"{brak.opis()} — nieznane w miesiącach {brak.zakres(rok)}" for brak in braki
    )


@dataclass(frozen=True)
class GotowoscRoku:
    """Czy program policzy każdy miesiąc `rok` stawkami osoby fizycznej."""

    rok: int
    #: Czy plik `podatki/stawki_{rok}.py` istnieje (bez importu).
    modul_istnieje: bool
    #: Czy `pobierz_modul_stawek(rok)` daje moduł: plik istnieje i rejestr
    #: zna wszystkie jego pola na dzień odczytu (1 lipca).
    modul_dostepny: bool
    #: Klucze rejestru nieznane w choć jednym miesiącu roku, alfabetycznie.
    braki: tuple[BrakKluczaWRoku, ...]

    @property
    def kompletna(self) -> bool:
        return self.modul_dostepny and not self.braki

    def opis_brakow(self) -> str:
        """Zdanie o brakach dla człowieka; puste, gdy roku braków nie ma.

        „brak modułu” tylko gdy pliku nie ma. Gdy plik jest, a moduł się nie
        ładuje, przyczyną jest pole rejestru czytane przy imporcie: ten klucz
        jest w `braki`, więc nazwała go lista, nie plik."""
        if self.kompletna:
            return ""
        czesci: list[str] = []
        if not self.modul_istnieje:
            czesci.append(f"brak modułu stawek podatki/stawki_{self.rok}.py")
        elif not self.modul_dostepny and not self.braki:
            czesci.append(f"moduł stawek podatki/stawki_{self.rok}.py nie daje się załadować")
        if self.braki:
            czesci.append(opis_brakow_roku(self.rok, self.braki))
        return "; ".join(czesci)


def braki_roku(rok: int) -> tuple[BrakKluczaWRoku, ...]:
    """Klucze rejestru, których program nie zna w którymś miesiącu roku.

    Rejestr jest pytany o PIERWSZY DZIEŃ każdego miesiąca: minimum składki
    i jej podstawa zmieniają się 1 lutego, limit odliczenia 1 stycznia, a
    pytanie o jeden dzień w roku (choćby środka) mówiłoby tylko o połowie
    roku. Klucz nieznany w żadnym miesiącu się nie pojawia; klucz spoza
    zakresu rejestru sprzed jego początków nie dotyczy roku, który dopiero
    nadejdzie, więc go tu nie odfiltrowano."""
    miesiace_klucza: dict[str, list[int]] = {}
    for miesiac in range(1, 13):
        for klucz in rejestr_regul.brakujace(date(rok, miesiac, 1)):
            miesiace_klucza.setdefault(klucz, []).append(miesiac)
    return tuple(
        BrakKluczaWRoku(klucz=klucz, miesiace=tuple(miesiace))
        for klucz, miesiace in sorted(miesiace_klucza.items())
    )


def gotowosc_roku(rok: int) -> GotowoscRoku:
    """Moduł stawek i rejestr razem: czy rok jest policzalny od stycznia do
    grudnia, a jeśli nie, to czego brakuje."""
    return GotowoscRoku(
        rok=rok,
        modul_istnieje=importlib.util.find_spec(f"eliczydlo.podatki.stawki_{rok}") is not None,
        modul_dostepny=czy_dostepne(rok),
        braki=braki_roku(rok),
    )
