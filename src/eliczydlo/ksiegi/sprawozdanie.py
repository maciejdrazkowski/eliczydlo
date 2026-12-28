"""Bilans i rachunek zysków i strat — mapowanie konta na pozycję jako
DANE, kontrola aktywa = pasywa.

Zakres:

    Mapowanie konto → pozycja sprawozdania jako dane. Bilans i RZiS z
    kontrolą aktywa = pasywa. Wydruk do `20_BIEZACE/`.

Wariant RZiS i numer załącznika NIE są argumentami tego modułu — bierze
je z polityki rachunkowości. Cytat z 

    program ma tę uchwałę odnotować (data, treść, zakres uproszczeń) i
    odmówić generowania sprawozdania w wariancie, którego uchwały nie
    ma, zamiast wybierać wariant domyślnie.

## Mapowanie jest plikiem, a nie kodem

`sprawozdanie_zal5.csv` leży obok tego modułu, dokładnie jak
`plan_kont_wzorcowy.csv`. Cytat z akapit „koszt cofnięcia":
„zmiana wariantu to dołożenie zespołu 5 i drugiego mapowania konto →
pozycja RZiS. Dziennik, plan kont i księga główna nie są ruszane —
mapowanie jest z założenia danymi, a nie kodem, właśnie po to".
Przełączenie na załącznik nr 1 albo na wariant kalkulacyjny jest więc
WYMIANĄ PLIKU, nie przepisaniem generatora.

Kolumny pliku:

* `czesc` — `aktywa`, `pasywa` albo `rzis`;
* `pozycja`, `tytul` — oznaczenie i nazwa pozycji sprawozdania;
* `konta` — numery kont syntetycznych rozdzielone średnikiem;
* `strona` — `Wn`, `Ma` albo `obie`: KTÓRĄ STRONĘ salda ta pozycja
  bierze. To jest sedno obsługi kont dwustronnych: konto 200 stoi w
  aktywach jako należność, gdy ma saldo Wn, i w pasywach jako
  zobowiązanie, gdy ma saldo Ma — a rozstrzyga się to per ANALITYKA
  (`200.<NIP>`), nie per konto syntetyczne, bo jeden odbiorca może być
  dłużnikiem, gdy drugi ma nadpłatę. Zwinięcie ich do syntetyki przed
  rozdziałem stron pokazałoby różnicę zamiast dwóch pozycji;
* `znak` — `1` albo `-1`: jak saldo (liczone ZE ZNAKIEM, Wn dodatnie)
  wchodzi do wartości pozycji. Pozycje pasywów mają `-1`, żeby kapitał
  o saldzie Ma wyszedł liczbą dodatnią;
* `wplyw` — tylko dla `rzis`: `przychod` albo `koszt`.

## Konto 860 i pozycja „Zysk (strata) netto"

Pozycja „Zysk (strata) netto" jest JEDYNĄ pozycją bilansu, która nie
jest sumą sald kont — bierze się z RZiS. Powód nie jest estetyczny:

* przed przeksięgowaniem wyniku konto 860 jest puste, a wynik siedzi
  rozproszony na kontach wynikowych, których bilans nie zawiera;
* po przeksięgowaniu 860 ma saldo równe wynikowi — ale dekret, który je
  tam przeniósł, jest CZYNNOŚCIĄ ZAMKNIĘCIA tego roku, a nie operacją
  gospodarczą roku.

Dlatego sprawozdanie okresu POMIJA dekret przeksięgowania wyniku tego
okresu (wskazuje go pieczęć `zamkniecie_okresu.dekret_wyniku_id`), a
wynik bierze z RZiS. Jedna reguła daje wtedy identyczne sprawozdanie
przed zamknięciem i po nim — a to jest własność, bez której „bilans
próbny" i „bilans" byłyby dwoma różnymi dokumentami z tych samych ksiąg.

W roku NASTĘPNYM ten sam dekret nie jest już pomijany (pieczęć tamtego
roku wskazuje inny), więc saldo 860 wchodzi do bilansu okresu drugiego
jako „Zysk (strata) z lat ubiegłych" — i tak właśnie jest w mapowaniu.

## Każde konto z saldem musi mieć pozycję

`sprawdz` odmawia, gdy jakieś konto z niezerowym saldem nie trafiło do
żadnej pozycji albo trafiło do więcej niż jednej. Bez tej kontroli
niekompletne mapowanie dawałoby bilans, który się DOMYKA — bo brakujące
konto znika z obu stron naraz tylko wtedy, gdy ma parę; częściej znika z
jednej i różnicę widać dopiero w sumie, a wtedy nie wiadomo, którego
konta brakuje. Konta pozabilansowe (090, 091) są z tej kontroli
wyłączone z definicji: nie należą ani do bilansu, ani do RZiS.

## Rok poprzedni, pozycje zerowe i „w tym"

Pełne sprawozdanie na ostatni dzień okresu ma kolumnę roku poprzedniego
(art. 47 ust. 1): ten sam wydruk liczony na koniec poprzedniego okresu
ksiąg tą samą drogą. Pierwszy okres ksiąg nie ma roku porównawczego i
wtedy kolumny nie ma (`kwota_poprzedni` jest `None`). Bilans próbny w
środku roku takiej kolumny nie dostaje.

Pozycja zerowa w obu kolumnach znika (art. 50 ust. 3). Brak roku
poprzedniego liczy się przy tym jak zero.

Wiersze „w tym" są częścią pozycji nadrzędnej, nie osobną pozycją: nie
wchodzą do sumy. Ich konta są w `_wtym_dla`, nie w pliku mapowania (ta sama kwota,
tylko z podziału konta), a konto własne wskazane jako konto wzorcowe z wierszem „w tym” dostaje wiersz razem z nim. Część emerytalna
konta 405 wskazuje polityka rachunkowości, bo to spółka wybiera
analitykę składki; bez takiego wskazania przy kwocie na koncie 405
sprawozdanie odmawia.
"""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import art233, plan_kont, polityka, zamkniecie
from eliczydlo.ksiegi.model import (
    STATUSY_W_KSIEGACH,
    OkresObrotowy,
    konto_syntetyczne,
    na_grosze,
    okres_dla_daty,
    z_groszy,
)

CzescSprawozdania = Literal["aktywa", "pasywa", "rzis"]
StronaPozycji = Literal["Wn", "Ma", "obie"]
Wplyw = Literal["przychod", "koszt"]

#: Mapowanie dla załącznika nr 5 (jednostka mała) i wariantu
# porównawczego — rekomendacje i. Plik, nie stała w kodzie:
#: przełączenie na inny załącznik ma być wymianą pliku.
MAPOWANIE_ZAL5 = Path(__file__).parent / "sprawozdanie_zal5.csv"

#: Załączniki, dla których program liczy pozycje. Mikro (zał. 4) bierze te same pozycje zał. 5,
#: a e-Sprawozdanie sumuje je do pozycji zał. 4.
ZALACZNIKI_MAPOWANE: tuple[str, ...] = ("4", "5")

#: Kredyty i pożyczki do spłaty w ciągu 12 miesięcy od dnia bilansowego (art. 3 ust. 1 pkt 22 ustawy
#: o rachunkowości) i kredyty dłuższe. Konto wybiera jednostka, bo terminu spłaty nie ma w zapisach.
KONTO_KREDYTY_KROTKOTERMINOWE = "138"
KONTO_KREDYTY_DLUGOTERMINOWE = "139"
#: Należności z tytułu dostaw i usług (B.II.A aktywów) i zobowiązania wobec dostawców (B.III.B pasywów).
KONTO_NALEZNOSCI_DOSTAWY = "200"
KONTO_ZOBOWIAZANIA_DOSTAWY = "210"
#: Kasa, rachunki i środki w drodze (B.III aktywów): to, co zał. 5 nazywa środkami pieniężnymi.
KONTA_SRODKI_PIENIEZNE = ("100", "130", "131", "149")

#: Oznaczenie i tytuł pozycji wyniku netto w pasywach. Jedyna pozycja
#: bilansu spoza pliku mapowania — uzasadnienie w nagłówku modułu.
POZYCJA_WYNIK_NETTO = "A.VI"
TYTUL_WYNIK_NETTO = "Zysk (strata) netto"

#: Konto ubezpieczeń społecznych (B.V). Każda kwota na nim wymaga
#: wskazanej w polityce analityki z częścią emerytalną.
KONTO_UBEZPIECZEN = "405"
#: Konto wartości sprzedanych towarów i materiałów (B.VI „w tym").
KONTO_WARTOSC_SPRZEDANYCH = "730"

_ZERO = Decimal("0")
#: Końcówka oznaczenia wiersza, który jest częścią pozycji nadrzędnej.
_W_TYM = " w tym"
_STATUSY_SQL = ", ".join("?" for _ in STATUSY_W_KSIEGACH)
_POLA_MAPOWANIA = ("czesc", "pozycja", "tytul", "konta", "strona", "znak", "wplyw")


@dataclass(frozen=True)
class ReguleMapowania:
    """Jeden wiersz pliku mapowania."""

    czesc: CzescSprawozdania
    pozycja: str
    tytul: str
    konta: tuple[str, ...]
    strona: StronaPozycji
    znak: int
    wplyw: Wplyw | None

    def obejmuje(self, konto: str, saldo_groszy: int) -> bool:
        """Czy ta reguła bierze to konto przy tym saldzie.

        Sprawdzane są dwie rzeczy naraz — przynależność do syntetyki i
        strona salda — bo konto dwustronne należy do dwóch pozycji, a
        jego SALDO tylko do jednej."""
        if konto_syntetyczne(konto) not in self.konta:
            return False
        if self.strona == "obie":
            return True
        return (self.strona == "Wn") == (saldo_groszy > 0)


@dataclass(frozen=True)
class WierszSprawozdania:
    pozycja: str
    tytul: str
    kwota: Decimal
    #: Ta sama pozycja za rok poprzedni. `None`, gdy okres jest pierwszym
    #: okresem ksiąg albo sprawozdanie liczy się na dzień w środku roku.
    kwota_poprzedni: Decimal | None


@dataclass(frozen=True)
class KontroleRoku:
    """Sumy jednego roku dla obu kontroli: bilansu i wyniku."""

    suma_aktywow: Decimal
    suma_pasywow: Decimal
    wynik_netto: Decimal
    wynik_z_sald: Decimal

    def rozbieznosci(self) -> list[str]:
        """Opisy niezgodności; pusta lista znaczy, że roku się domyka."""
        rozbiezne: list[str] = []
        if self.suma_aktywow != self.suma_pasywow:
            rozbiezne.append(
                f"aktywa {self.suma_aktywow} ≠ pasywa {self.suma_pasywow} "
                f"(różnica {self.suma_aktywow - self.suma_pasywow})"
            )
        if self.wynik_netto != self.wynik_z_sald:
            rozbiezne.append(
                f"wynik z pozycji RZiS {self.wynik_netto} ≠ wynik z sald kont "
                f"wynikowych {self.wynik_z_sald} (różnica "
                f"{self.wynik_netto - self.wynik_z_sald}) — to znaczy, że "
                "któreś konto wynikowe ma w pliku mapowania odwrotny znak albo "
                "odwrotny wpływ (konto POMINIĘTE w mapowaniu odbija się "
                "wcześniej, o odmowę `ksiegi.sprawozdanie_niepelne`)"
            )
        return rozbiezne


@dataclass(frozen=True)
class Sprawozdanie:
    """Bilans i rachunek zysków i strat na dzień.

    `wynik_netto` jest tą samą liczbą, co pozycja `A.VI` pasywów — nie
    jest kopią, tylko źródłem: pozycja bierze się stąd, a nie z salda
    konta (uzasadnienie w nagłówku modułu)."""

    okres: OkresObrotowy
    na_dzien: date
    zalacznik: polityka.ZalacznikSprawozdania
    wariant_rzis: polityka.WariantRzis
    polityka_id: int
    aktywa: tuple[WierszSprawozdania, ...]
    pasywa: tuple[WierszSprawozdania, ...]
    rzis: tuple[WierszSprawozdania, ...]
    wynik_netto: Decimal
    #: Wynik policzony DRUGĄ drogą: wprost z sald kont wynikowych, bez
    #: udziału mapowania. Równość z `wynik_netto` jest kontrolą samego
    #: mapowania — pozycja RZiS zapomniana w pliku rozbija ją natychmiast.
    wynik_z_sald: Decimal
    #: Okres poprzedni, z którego pochodzi kolumna roku poprzedniego;
    #: `None` przy pierwszym okresie ksiąg i przy dniu w środku roku.
    okres_poprzedni: OkresObrotowy | None
    kontrole_poprzedniego: KontroleRoku | None

    @property
    def suma_aktywow(self) -> Decimal:
        # Wiersz „w tym” jest częścią swojej pozycji, więc do sumy nie wchodzi drugi raz.
        return sum((w.kwota for w in self.aktywa if not w.pozycja.endswith(_W_TYM)), start=_ZERO)

    @property
    def suma_pasywow(self) -> Decimal:
        # Wiersz „w tym” jest częścią swojej pozycji, więc do sumy nie wchodzi drugi raz.
        return sum((w.kwota for w in self.pasywa if not w.pozycja.endswith(_W_TYM)), start=_ZERO)

    @property
    def uwagi(self) -> tuple[str, ...]:
        """Czego czytający nie zobaczy po samych kwotach: układ mikro, termin spłaty kredytów
        i strata przewyższająca kapitał (KSH art. 233 § 1) w bilansie rocznym."""
        uwagi: list[str] = []
        if self.zalacznik == "4":
            uwagi.append(
                "Pozycje są w układzie załącznika nr 5, a e-Sprawozdanie sumuje je do pozycji załącznika nr 4."
            )
        if any(w.pozycja == "B.II" for w in self.pasywa):
            uwagi.append(
                f"Zobowiązania długoterminowe (B.II) biorą się z konta {KONTO_KREDYTY_DLUGOTERMINOWE}. Część kredytu "
                "do spłaty w ciągu 12 miesięcy od dnia bilansowego przeksięguj na konto "
                f"{KONTO_KREDYTY_KROTKOTERMINOWE} (art. 3 ust. 1 pkt 22 ustawy o rachunkowości)."
            )
        # KSH art. 233 dotyczy bilansu rocznego, czyli dnia zamknięcia okresu, a nie dowolnego dnia w roku.
        if self.na_dzien == self.okres.data_do:
            ostrzezenie = art233.z_pasywow((w.pozycja, w.kwota) for w in self.pasywa)
            if ostrzezenie is not None:
                uwagi.append(ostrzezenie)
        return tuple(uwagi)

    @property
    def zgadza_sie(self) -> bool:
        """Obie kontrole naraz, dla roku bieżącego i poprzedniego. Właściwość,
        a nie metoda, żeby ekran mógł zapytać o stan bez ryzyka, że dostanie
        wyjątek zamiast widoku — ta sama zasada, co przy
        `ZestawienieObrotowISald.zgadza_sie`."""
        return not self._rozbieznosci()

    def _rozbieznosci(self) -> list[str]:
        rozbiezne = KontroleRoku(
            self.suma_aktywow, self.suma_pasywow, self.wynik_netto, self.wynik_z_sald
        ).rozbieznosci()
        if self.kontrole_poprzedniego is not None:
            rozbiezne += [
                f"rok poprzedni: {r}"
                for r in self.kontrole_poprzedniego.rozbieznosci()
            ]
        return rozbiezne

    def sprawdz(self) -> None:
        """Odmawia, gdy któraś z kontroli nie przechodzi, także w roku
        poprzednim.

        Komunikat wymienia WSZYSTKIE niezgodności, nie pierwszą z brzegu:
        różnica bilansowa i różnica wyniku mają różne przyczyny (pierwsza
        w księgach, druga w pliku mapowania), a naprawianie ich po
        jednej zamienia jedną awarię w dwie."""
        rozbiezne = self._rozbieznosci()
        if rozbiezne:
            raise KsiegiError(
                "Sprawozdanie się nie domyka — " + "; ".join(rozbiezne) + ".", kod="ksiegi.sprawozdanie_niezgodne"
            )


def wczytaj_mapowanie(sciezka: Path = MAPOWANIE_ZAL5) -> tuple[ReguleMapowania, ...]:
    """Wczytuje plik mapowania i sprawdza jego spójność.

    Sprawdzane są trzy rzeczy, każda dlatego, że jej złamanie byłoby
    ciche: komplet i nazwy kolumn, dopuszczalne wartości `czesc`,
    `strona`, `znak` i `wplyw` oraz jeden tytuł na jedno oznaczenie
    pozycji. Dwa różne tytuły pod `B.II` dałyby sprawozdanie, w którym
    ta sama pozycja nazywa się raz tak, raz inaczej — zależnie od
    kolejności wierszy w pliku."""
    with sciezka.open("r", encoding="utf-8", newline="") as f:
        czytnik = csv.DictReader(f)
        naglowki = tuple(czytnik.fieldnames or ())
        if naglowki != _POLA_MAPOWANIA:
            raise KsiegiError(
                f"Plik mapowania {sciezka} ma nagłówek {naglowki}, oczekiwano "
                f"{_POLA_MAPOWANIA}.", kod="ksiegi.mapowanie_niepoprawne"
            )
        reguly: list[ReguleMapowania] = []
        tytuly: dict[tuple[str, str], str] = {}
        for nr, wiersz in enumerate(czytnik, start=2):
            czesc = (wiersz["czesc"] or "").strip()
            strona = (wiersz["strona"] or "").strip()
            znak_txt = (wiersz["znak"] or "").strip()
            wplyw_txt = (wiersz["wplyw"] or "").strip()
            pozycja = (wiersz["pozycja"] or "").strip()
            tytul = (wiersz["tytul"] or "").strip()
            konta = tuple(
                k.strip() for k in (wiersz["konta"] or "").split(";") if k.strip()
            )
            if czesc not in ("aktywa", "pasywa", "rzis"):
                raise KsiegiError(
                    f"{sciezka}, wiersz {nr}: „{czesc}” nie jest częścią "
                    "sprawozdania (aktywa, pasywa, rzis).", kod="ksiegi.mapowanie_niepoprawne"
                )
            if strona not in ("Wn", "Ma", "obie"):
                raise KsiegiError(
                    f"{sciezka}, wiersz {nr}: „{strona}” nie jest stroną "
                    "pozycji (Wn, Ma, obie).", kod="ksiegi.mapowanie_niepoprawne"
                )
            if znak_txt not in ("1", "-1"):
                raise KsiegiError(
                    f"{sciezka}, wiersz {nr}: znak „{znak_txt}” — dozwolone są "
                    "wyłącznie 1 i -1.", kod="ksiegi.mapowanie_niepoprawne"
                )
            if not pozycja or not tytul or not konta:
                raise KsiegiError(
                    f"{sciezka}, wiersz {nr}: pozycja, tytuł i lista kont są "
                    "wymagane. Pozycja bez kont nie jest pozycją mapowania — "
                    "jest pozycją wyliczaną, a takich w pliku nie ma.", kod="ksiegi.mapowanie_niepoprawne"
                )
            wplyw: Wplyw | None
            if czesc == "rzis":
                if wplyw_txt not in ("przychod", "koszt"):
                    raise KsiegiError(
                        f"{sciezka}, wiersz {nr}: pozycja RZiS musi mieć wpływ "
                        "„przychod” albo „koszt” — bez tego nie da się z niej "
                        "policzyć wyniku.", kod="ksiegi.mapowanie_niepoprawne"
                    )
                wplyw = "przychod" if wplyw_txt == "przychod" else "koszt"
            else:
                if wplyw_txt:
                    raise KsiegiError(
                        f"{sciezka}, wiersz {nr}: pozycja bilansu nie ma wpływu "
                        "na wynik — kolumna `wplyw` należy wyłącznie do RZiS.", kod="ksiegi.mapowanie_niepoprawne"
                    )
                wplyw = None
            klucz = (czesc, pozycja)
            if tytuly.setdefault(klucz, tytul) != tytul:
                raise KsiegiError(
                    f"{sciezka}, wiersz {nr}: pozycja {pozycja} występuje pod "
                    f"dwoma tytułami („{tytuly[klucz]}” i „{tytul}”).", kod="ksiegi.mapowanie_niepoprawne"
                )
            czesc_typ: CzescSprawozdania = (
                "aktywa" if czesc == "aktywa" else "pasywa" if czesc == "pasywa" else "rzis"
            )
            strona_typ: StronaPozycji = (
                "Wn" if strona == "Wn" else "Ma" if strona == "Ma" else "obie"
            )
            reguly.append(
                ReguleMapowania(
                    czesc=czesc_typ,
                    pozycja=pozycja,
                    tytul=tytul,
                    konta=konta,
                    strona=strona_typ,
                    znak=int(znak_txt),
                    wplyw=wplyw,
                )
            )
    if not reguly:
        raise KsiegiError(f"Plik mapowania {sciezka} jest pusty.", kod="ksiegi.mapowanie_niepoprawne")
    return tuple(reguly)


def _nazwy_wzorcowe() -> dict[str, str]:
    """Numer i nazwa konta z planu wzorcowego. Nazwa rozstrzyga tylko dla numerów z `_NUMERY_Z_NAZWA`."""
    return {w["numer"]: w["nazwa"] for w in plan_kont.wczytaj_seed()}


#: Numery, przy których nazwa konta rozstrzyga, czy jest wzorcowe: jednostka zakłada własne konta pod tymi
#: numerami (np. 246 „Pożyczki dla pracowników”, 821 „Zaliczka własna”), a plan mapuje je na inne pozycje.
#: Konto 138 i 802 ma w planie wzorcowym i w migracji 0434 tę samą nazwę co w programie, więc wzorcowe konto
#: nie wymaga wskazania, a konto o innej nazwie wymaga. Pozostałe numery mapuje się po samym numerze, tak jak
#: na scal-08, więc zmiana nazwy w planie wzorcowym (np. 139) nie odbiera pozycji sprawozdania.
_NUMERY_Z_NAZWA: frozenset[str] = frozenset({"138", "246", "802", "821"})


def _jest_wzorcowe(konto: plan_kont.Konto) -> bool:
    """Czy konto jest wzorcowe, czyli wiąże je plik mapowania. Dla numerów spoza `_NUMERY_Z_NAZWA` liczy się sam
    numer. Dla 138, 246, 802 i 821 liczy się też nazwa: konto własne o tym numerze nie idzie tam po numerze."""
    if konto.numer not in _NUMERY_Z_NAZWA:
        return True
    return _nazwy_wzorcowe().get(konto.numer) == konto.nazwa


def przypisz_konto(conn: sqlite3.Connection, *, numer: str, jak: str) -> None:
    """Konto dodane przez jednostkę idzie w sprawozdaniu do tych samych pozycji co konto wzorcowe `jak`.

    Wskazuje się konto, a nie pozycję: konto dwustronne ma dwie pozycje, a stronę, znak i wpływ na wynik
    niesie już mapowanie. Przypisanie dotyczy całej syntetyki, analityka idzie za nią. Konto własne, którego
    numer plik mapowania wiąże z innym kontem wzorcowym (np. 246), też dostaje to wskazanie; konto wzorcowe
    zostaje na swojej pozycji."""
    reguly = wczytaj_mapowanie()
    znane = {konto for r in reguly for konto in r.konta}
    with transakcja(conn):
        konto = plan_kont.konto(conn, numer)
        if konto is None:
            raise KsiegiError(f"W planie kont nie ma konta „{numer}”.", kod="ksiegi.konto_nieznane")
        if konto.analityczne:
            raise KsiegiError(
                f"Konto {numer} jest analityczne i idzie w sprawozdaniu tam, gdzie konto "
                f"{konto_syntetyczne(numer)}. Pozycję wskaż dla konta syntetycznego.",
                kod="ksiegi.mapowanie_niepoprawne",
            )
        if konto.rodzaj == "pozabilansowe":
            raise KsiegiError(
                f"Konto {numer} jest pozabilansowe, więc nie wchodzi do bilansu ani do RZiS.",
                kod="ksiegi.mapowanie_niepoprawne",
            )
        if numer in znane and _jest_wzorcowe(konto):
            raise KsiegiError(
                f"Konto {numer} ma już pozycję w sprawozdaniu, bo należy do planu wzorcowego.",
                kod="ksiegi.mapowanie_niepoprawne",
            )
        czesci = {r.czesc for r in reguly if jak in r.konta}
        if not czesci:
            raise KsiegiError(
                f"Konto wzorcowe „{jak}” nie ma pozycji w sprawozdaniu. Wskaż jedno z kont: "
                + ", ".join(sorted(znane))
                + ".",
                kod="ksiegi.mapowanie_niepoprawne",
            )
        if ("rzis" in czesci) != (konto.rodzaj == "wynikowe"):
            raise KsiegiError(
                f"Konto {numer} jest {konto.rodzaj}, a konto wzorcowe {jak} należy do "
                f"{'rachunku zysków i strat' if 'rzis' in czesci else 'bilansu'}. Wskaż konto tego samego rodzaju.",
                kod="ksiegi.mapowanie_niepoprawne",
            )
        if jak == numer:
            # Konto własne o numerze wzorcowym jest samą swoją pozycją. CHECK z migracji 0295 nie przyjmuje własnego
            # numeru w `sprawozdanie_jak`, więc wskazanie niesie znacznik `sprawozdanie_wzorcowe` (migracja 0355).
            conn.execute(
                "UPDATE konto SET sprawozdanie_jak = NULL, sprawozdanie_wzorcowe = 1 WHERE numer = ?", (numer,)
            )
        else:
            conn.execute(
                "UPDATE konto SET sprawozdanie_jak = ?, sprawozdanie_wzorcowe = 0 WHERE numer = ?", (jak, numer)
            )
        core_dziennik.zapisz(
            conn,
            operacja="konto_w_sprawozdaniu",
            encja="konto",
            dane_przed={"numer": numer, "sprawozdanie_jak": konto.sprawozdanie_jak},
            dane_po={"numer": numer, "sprawozdanie_jak": jak},
        )


def _konta_jednostki(conn: sqlite3.Connection) -> dict[str, str]:
    """Konto własne jednostki -> konto wzorcowe, z którym idzie w sprawozdaniu."""
    return {k.numer: k.sprawozdanie_jak for k in plan_kont.konta(conn) if k.sprawozdanie_jak is not None}


def _konta_wiersza(konta: tuple[str, ...], jak: dict[str, str]) -> tuple[str, ...]:
    """Konta reguły z pliku albo wiersza „w tym” po uwzględnieniu kont jednostki (`jak` z `_konta_jednostki`).

    Konto własne dochodzi tam, gdzie jest jego konto wzorcowe. Konto wskazane jako inne niż jego numer wychodzi
    z miejsca, które wiąże z nim ten numer, więc kwota nie wchodzi dwa razy."""
    zostaja = tuple(k for k in konta if jak.get(k, k) == k)
    return zostaja + tuple(numer for numer, wzor in jak.items() if wzor in konta and numer not in zostaja)


def _z_kontami_jednostki(
    conn: sqlite3.Connection, reguly: tuple[ReguleMapowania, ...]
) -> tuple[ReguleMapowania, ...]:
    """Reguły z pliku poszerzone o konta jednostki.

    Konto ze wskazaniem `sprawozdanie_jak` idzie do pozycji konta wzorcowego `jak` (`_konta_wiersza`). Konto bez
    wskazania, którego numer plik wiąże z innym kontem wzorcowym, nie jest przejmowane po cichu: program odmawia
    i podaje, jak je wskazać (`ksiegi konto sprawozdanie`)."""
    znane = {konto for r in reguly for konto in r.konta}
    wzorcowe = _nazwy_wzorcowe()
    for konto in plan_kont.konta(conn):
        if (
            konto.sprawozdanie_jak is None
            and not konto.analityczne
            and konto.rodzaj != "pozabilansowe"
            and konto.numer in znane
            and not _jest_wzorcowe(konto)
        ):
            raise KsiegiError(
                f"Konto {konto.numer} („{konto.nazwa}”) ma numer, który plan mapuje na "
                f"„{wzorcowe.get(konto.numer, '?')}” w zał. 5. Program nie przejmuje go po cichu. Wskaż pozycję: "
                f"`ksiegi konto sprawozdanie --numer {konto.numer} --jak <konto wzorcowe tej pozycji>`. "
                f"Gdy to konto ma być wzorcowym kontem {konto.numer} („{wzorcowe.get(konto.numer, '?')}”), "
                f"wpisz `--jak {konto.numer}`.",
                kod="ksiegi.numer_zajety",
            )
    jak = _konta_jednostki(conn)
    return tuple(replace(r, konta=_konta_wiersza(r.konta, jak)) for r in reguly)


def _wtym_z_kontami_jednostki(conn: sqlite3.Connection, wtym: tuple[_WTym, ...]) -> tuple[_WTym, ...]:
    """Wiersze „w tym” poszerzone o konta własne, których konto wzorcowe ma wiersz „w tym”.

    Konto własne liczy się do wiersza tak samo jak konto wzorcowe: jego kwota trafia i do pozycji
    nadrzędnej, i do wiersza „w tym”, więc przypisanie konta z wierszem „w tym” nie wymaga osobnej drogi."""
    jak = _konta_jednostki(conn)
    return tuple(replace(w, konta=_konta_wiersza(w.konta, jak)) for w in wtym)


@dataclass(frozen=True)
class _SaldoKonta:
    numer: str
    rodzaj: str
    #: Saldo narastające od początku ksiąg — podstawa bilansu.
    saldo_groszy: int
    #: Obroty netto samego okresu — podstawa RZiS.
    obroty_groszy: int


@dataclass(frozen=True)
class _WTym:
    """Wiersz „w tym": część kwoty pozycji nadrzędnej, po tej analityce
    albo koncie, które ta część jest. Konto syntetyczne obejmuje też swoją
    analitykę; kilka kont to kilka składników (np. środki trwałe to 010 bez 070)."""

    czesc: CzescSprawozdania
    pozycja: str
    oznaczenie: str
    tytul: str
    konta: tuple[str, ...]


@dataclass(frozen=True)
class _Kolumna:
    """Wartości jednego dnia bilansowego albo jednego okresu RZiS, w
    groszach. Pozycje są kluczowane parą (część, oznaczenie pozycji)."""

    pozycje: dict[tuple[str, str], int]
    w_tym: dict[str, int]
    wynik_netto: Decimal
    wynik_z_sald: Decimal

    def suma(self, czesc: str) -> Decimal:
        return z_groszy(sum((v for (c, _), v in self.pozycje.items() if c == czesc), 0))

    def kontrole(self) -> KontroleRoku:
        return KontroleRoku(
            suma_aktywow=self.suma("aktywa"),
            suma_pasywow=self.suma("pasywa") + self.wynik_netto,
            wynik_netto=self.wynik_netto,
            wynik_z_sald=self.wynik_z_sald,
        )


def _salda(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    na_dzien: date,
    pomin_dekret_id: int | None,
) -> list[_SaldoKonta]:
    """Salda kont ze znakiem (Wn dodatnie) w dwóch odmianach naraz.

    Bilans potrzebuje salda NARASTAJĄCEGO (aktywa i pasywa są stanem na
    dzień), a RZiS obrotów SAMEGO OKRESU (przychody i koszty są ruchem
    roku). Jedno zapytanie, bo to ten sam zbiór zapisów, tylko inaczej
    ograniczony datą — dwa zapytania rozjechałyby się przy pierwszej
    zmianie warunku statusu.
    """
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"""
        SELECT z.konto_numer AS numer,
               k.rodzaj AS rodzaj,
               COALESCE(SUM(CASE z.strona WHEN 'Wn' THEN z.kwota_grosze
                                          ELSE -z.kwota_grosze END), 0) AS saldo_g,
               COALESCE(SUM(CASE WHEN d.data_operacji >= ?
                   THEN (CASE z.strona WHEN 'Wn' THEN z.kwota_grosze
                                       ELSE -z.kwota_grosze END)
                   ELSE 0 END), 0) AS obroty_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN konto AS k ON k.numer = z.konto_numer
         WHERE d.status IN ({_STATUSY_SQL})
           AND d.data_operacji <= ?
           AND d.id <> COALESCE(?, -1)
         GROUP BY z.konto_numer, k.rodzaj
         ORDER BY z.konto_numer
        """,
        (
            okres.data_od.isoformat(),
            *STATUSY_W_KSIEGACH,
            na_dzien.isoformat(),
            pomin_dekret_id,
        ),
    ).fetchall()
    return [
        _SaldoKonta(
            numer=str(w["numer"]),
            rodzaj=str(w["rodzaj"]),
            saldo_groszy=int(w["saldo_g"]),
            obroty_groszy=int(w["obroty_g"]),
        )
        for w in wiersze
    ]


def _dopasuj(
    reguly: tuple[ReguleMapowania, ...],
    *,
    konto: str,
    wartosc_groszy: int,
    czesci: tuple[CzescSprawozdania, ...],
) -> ReguleMapowania:
    """Jedyna reguła obejmująca to konto przy tym saldzie — albo odmowa."""
    pasujace = [
        r
        for r in reguly
        if r.czesc in czesci and r.obejmuje(konto, wartosc_groszy)
    ]
    if len(pasujace) == 1:
        return pasujace[0]
    strona = "Wn" if wartosc_groszy > 0 else "Ma"
    if not pasujace and konto_syntetyczne(konto) in {k for r in reguly for k in r.konta}:
        # Konto jest w planie wzorcowym albo przypisane do konta wzorcowego, więc przypisanie już jest. Saldo po
        # stronie, której pozycja nie bierze, pochodzi z zapisów: przypisanie konta go nie usunie.
        raise KsiegiError(
            f"Konto {konto} ma saldo {z_groszy(wartosc_groszy)} po stronie {strona}, a jego pozycja sprawozdania "
            "bierze saldo po stronie przeciwnej. Przypisanie konta nic tu nie zmieni: popraw zapisy, które dały "
            "to saldo (dekret albo storno), a potem sprawdź, czy saldo stoi po właściwej stronie.",
            kod="ksiegi.sprawozdanie_niepelne",
        )
    if not pasujace:
        raise KsiegiError(
            f"Konto {konto} ma saldo {z_groszy(wartosc_groszy)} po stronie "
            f"{strona}, a plik mapowania nie przypisuje go do żadnej pozycji "
            "sprawozdania. Sprawozdanie z pominiętym kontem domyka się albo "
            "nie domyka zależnie od tego, czy pominięte konto miało parę — "
            "więc pominięcia nie da się zobaczyć po samych sumach. Wskaż "
            f"w planie kont, jak które konto wzorcowe idzie w sprawozdaniu konto {konto_syntetyczne(konto)}: przycisk "
            "„Konto w sprawozdaniu” w oknie, ta sama sekcja na stronie albo `ksiegi konto sprawozdanie`.", kod="ksiegi.sprawozdanie_niepelne"
        )
    pozycje = ", ".join(f"{r.czesc} {r.pozycja}" for r in pasujace)
    raise KsiegiError(
        f"Konto {konto} przy saldzie po stronie {strona} pasuje do kilku "
        f"pozycji sprawozdania ({pozycje}). Ta sama kwota weszłaby do "
        "sprawozdania dwa razy.", kod="ksiegi.sprawozdanie_niepelne"
    )


def _obejmuje(numer: str, konto: str) -> bool:
    """Czy numer konta leży w tym koncie albo w jego analityce."""
    return numer == konto or numer.startswith(konto + ".")


def _wtym_dla(polityka_okresu: polityka.PolitykaRachunkowosci) -> tuple[_WTym, ...]:
    wynik = [
        _WTym(
            czesc="aktywa",
            pozycja="A.II",
            oznaczenie="A.II.1 w tym",
            tytul="– środki trwałe",
            konta=("010", "070"),
        ),
        _WTym(
            czesc="aktywa",
            pozycja="A.II",
            oznaczenie="A.II.2 w tym",
            tytul="– środki trwałe w budowie",
            konta=("080",),
        ),
        _WTym(
            czesc="aktywa",
            pozycja="B.II",
            oznaczenie="B.II.A w tym",
            tytul="a) z tytułu dostaw i usług",
            konta=(KONTO_NALEZNOSCI_DOSTAWY,),
        ),
        _WTym(
            czesc="aktywa",
            pozycja="B.III",
            oznaczenie="B.III.A w tym",
            tytul="a) krótkoterminowe aktywa finansowe",
            konta=KONTA_SRODKI_PIENIEZNE,
        ),
        _WTym(
            czesc="aktywa",
            pozycja="B.III",
            oznaczenie="B.III.A.1 w tym",
            tytul="– środki pieniężne w kasie i na rachunkach",
            konta=KONTA_SRODKI_PIENIEZNE,
        ),
        _WTym(
            czesc="pasywa",
            pozycja="B.II",
            oznaczenie="B.II w tym",
            tytul="w tym: z tytułu kredytów i pożyczek",
            konta=(KONTO_KREDYTY_DLUGOTERMINOWE,),
        ),
        _WTym(
            czesc="pasywa",
            pozycja="B.III",
            oznaczenie="B.III w tym",
            tytul="w tym: z tytułu kredytów i pożyczek",
            konta=(KONTO_KREDYTY_KROTKOTERMINOWE,),
        ),
        _WTym(
            czesc="pasywa",
            pozycja="B.III",
            oznaczenie="B.III.B w tym",
            tytul="b) z tytułu dostaw i usług",
            konta=(KONTO_ZOBOWIAZANIA_DOSTAWY,),
        ),
        _WTym(
            czesc="rzis",
            pozycja="B.VI",
            oznaczenie="B.VI w tym",
            tytul="w tym: wartość sprzedanych towarów",
            konta=(KONTO_WARTOSC_SPRZEDANYCH,),
        ),
    ]
    if polityka_okresu.konto_emerytalne is not None:
        wynik.insert(
            0,
            _WTym(
                czesc="rzis",
                pozycja="B.V",
                oznaczenie="B.V w tym",
                tytul="w tym: emerytalne",
                konta=(polityka_okresu.konto_emerytalne,),
            ),
        )
    return tuple(wynik)


def _z_listy_na_koncie(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    koniec: date,
    konto: str,
    konto_emerytalne: str,
    pomin_dekret_id: int | None,
) -> int:
    """Kwota na `konto` pochodząca z dekretów list płac, w groszach ze znakiem (Wn dodatnie).

    Do listy wchodzi jej dekret, gdy ma zapis na analityce emerytalnej (`konto_emerytalne`) albo gdy suma składki
    emerytalnej płatnika na pozycjach tej listy wynosi zero: wtedy kwota na `konto` nie kryje części, której brakuje.
    Storno dekretu listy czyści `lista_plac.dekret_id`, więc taki dekret i jego storno nie są tu widoczne i znoszą się
    w saldzie. Storna wybranych dekretów wchodzą razem z nimi. Filtr (status, okres, pominięty dekret) jest ten sam co
    w `_salda`."""
    dekrety = [
        int(w[0])
        for w in conn.execute(
            "SELECT dekret_id FROM lista_plac WHERE dekret_id IS NOT NULL ORDER BY dekret_id"
        ).fetchall()
    ]
    wybrane: list[int] = []
    for dekret_id in dekrety:
        ma_analityke = conn.execute(
            "SELECT 1 FROM zapis WHERE dekret_id = ? AND konto_numer = ? LIMIT 1",
            (dekret_id, konto_emerytalne),
        ).fetchone() is not None
        emerytalne = sum(
            (
                Decimal(str(w[0]))
                for w in conn.execute(
                    "SELECT p.emerytalne_platnika FROM pozycja_listy_plac AS p "
                    "JOIN lista_plac AS l ON l.id = p.lista_plac_id WHERE l.dekret_id = ?",
                    (dekret_id,),
                ).fetchall()
            ),
            Decimal("0"),
        )
        if ma_analityke or emerytalne == 0:
            wybrane.append(dekret_id)
    if not wybrane:
        return 0
    miejsca = ", ".join("?" for _ in wybrane)
    wiersz = conn.execute(
        f"""
        SELECT COALESCE(SUM(CASE z.strona WHEN 'Wn' THEN z.kwota_grosze ELSE -z.kwota_grosze END), 0)
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE z.konto_numer = ?
           AND (d.id IN ({miejsca}) OR d.storno_do_dekretu_id IN ({miejsca}))
           AND d.status IN ({_STATUSY_SQL})
           AND d.data_operacji >= ?
           AND d.data_operacji <= ?
           AND d.id <> COALESCE(?, -1)
        """,
        (
            konto,
            *wybrane,
            *wybrane,
            *STATUSY_W_KSIEGACH,
            okres.data_od.isoformat(),
            koniec.isoformat(),
            pomin_dekret_id,
        ),
    ).fetchone()
    return int(wiersz[0])


def _kolumna(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    koniec: date,
    reguly: tuple[ReguleMapowania, ...],
    polityka_okresu: polityka.PolitykaRachunkowosci,
) -> _Kolumna:
    pieczec_okresu = zamkniecie.pieczec(conn, okres.id)
    pomin = (
        None
        if pieczec_okresu is None or pieczec_okresu["dekret_wyniku_id"] is None
        else int(pieczec_okresu["dekret_wyniku_id"])
    )
    salda = _salda(conn, okres=okres, na_dzien=koniec, pomin_dekret_id=pomin)
    wtym = _wtym_z_kontami_jednostki(conn, _wtym_dla(polityka_okresu))

    pozycje: dict[tuple[str, str], int] = {}
    w_tym: dict[str, int] = {}
    przychody_groszy = 0
    koszty_groszy = 0
    wynikowe_groszy = 0
    na_samym_405_groszy = 0
    for saldo in salda:
        if saldo.rodzaj == "pozabilansowe":
            # Konta pozabilansowe nie należą ani do bilansu, ani do RZiS
            # — doliczone gdziekolwiek rozbiłyby równość aktywa = pasywa.
            continue
        if saldo.rodzaj == "wynikowe":
            wartosc = saldo.obroty_groszy
            czesci: tuple[CzescSprawozdania, ...] = ("rzis",)
        else:
            wartosc = saldo.saldo_groszy
            czesci = ("aktywa", "pasywa")
        if wartosc == 0:
            continue
        # Kwota na koncie ubezpieczeń bez wskazanej analityki emerytalnej
        # nie ma gdzie trafić w wierszu „w tym" — wpisanie zera byłoby
        # twierdzeniem, którego księgi nie potwierdzają.
        if polityka_okresu.konto_emerytalne is None and _obejmuje(
            saldo.numer, KONTO_UBEZPIECZEN
        ):
            raise KsiegiError(
                f"Konto {saldo.numer} ma kwotę, a polityka rachunkowości nie "
                "wskazuje analityki z częścią emerytalną. Wiersz „w tym: "
                "emerytalne” nie ma czym się wypełnić, a zero byłoby "
                "nieprawdą. Ustal politykę z `--konto-emerytalne 405.<analityka>`.",
                kod="ksiegi.brak_analityki_emerytalnej",
            )
        if saldo.numer == KONTO_UBEZPIECZEN:
            na_samym_405_groszy += wartosc
        regula = _dopasuj(
            reguly, konto=saldo.numer, wartosc_groszy=wartosc, czesci=czesci
        )
        klucz = (regula.czesc, regula.pozycja)
        pozycje[klucz] = pozycje.get(klucz, 0) + regula.znak * wartosc
        if regula.czesc == "rzis":
            wynikowe_groszy += wartosc
            if regula.wplyw == "przychod":
                przychody_groszy += regula.znak * wartosc
            else:
                koszty_groszy += regula.znak * wartosc
        for w in wtym:
            if (w.czesc, w.pozycja) == klucz and any(_obejmuje(saldo.numer, k) for k in w.konta):
                w_tym[w.oznaczenie] = w_tym.get(w.oznaczenie, 0) + regula.znak * wartosc

    # Składka emerytalna jest w „w tym” tylko z analityki z polityki. Kwota na samym koncie 405 nie wie,
    # która jej część jest składką, więc program odmawia. Kwota na innych analitykach 405 nie jest składką
    # emerytalną i wiersz „w tym” pokazuje zero.
    # Kwota na samym 405 z dekretów list płac jest znana co do części: lista zapisuje składkę emerytalną na
    # analitykę z polityki, a resztę składek płatnika na 405. Ręczny zapis na 405 tej znajomości nie ma.
    z_listy_groszy = 0
    if polityka_okresu.konto_emerytalne is not None:
        z_listy_groszy = _z_listy_na_koncie(
            conn,
            okres=okres,
            koniec=koniec,
            konto=KONTO_UBEZPIECZEN,
            konto_emerytalne=polityka_okresu.konto_emerytalne,
            pomin_dekret_id=pomin,
        )
        reczne_groszy = na_samym_405_groszy - z_listy_groszy
        if na_samym_405_groszy != 0 and reczne_groszy != 0:
            raise KsiegiError(
                f"Na koncie {KONTO_UBEZPIECZEN} bez analityki jest kwota, której program nie umie rozdzielić: saldo samego "
                f"405 bez analityki to {formatuj_kwote(z_groszy(na_samym_405_groszy))} zł, a z listy płac pochodzi {formatuj_kwote(z_groszy(z_listy_groszy))} zł. "
                "Wiersz „w tym: emerytalne” nie wie, która jej część jest składką. Przeksięguj tę kwotę z 405 na analitykę: "
                f"składkę emerytalną na {polityka_okresu.konto_emerytalne}, resztkę na inną analitykę.",
                kod="ksiegi.sprawozdanie_niepelne",
            )

    return _Kolumna(
        pozycje=pozycje,
        w_tym=w_tym,
        wynik_netto=z_groszy(przychody_groszy - koszty_groszy),
        wynik_z_sald=z_groszy(-wynikowe_groszy),
    )


def _polityka_sprawozdania(
    conn: sqlite3.Connection, dzien: date
) -> polityka.PolitykaRachunkowosci:
    """Polityka dnia, o ile program ma dla niej mapowanie — albo odmowa."""
    polityka_okresu = polityka.obowiazujaca(conn, dzien)
    if polityka_okresu.zalacznik_sprawozdania not in ZALACZNIKI_MAPOWANE:
        raise KsiegiError(
            f"Polityka rachunkowości wskazuje załącznik nr "
            f"{polityka_okresu.zalacznik_sprawozdania}, a program ma mapowanie "
            f"dla załączników {', '.join(ZALACZNIKI_MAPOWANE)}. Przełączenie jest "
            "wymianą pliku mapowania, nie zmianą programu — ale plik dla tego "
            "załącznika musi najpierw powstać.", kod="ksiegi.wariant_bez_mapowania"
        )
    if polityka_okresu.wariant_rzis != "porownawczy":
        raise KsiegiError(
            f"Polityka rachunkowości wskazuje wariant RZiS "
            f"„{polityka_okresu.wariant_rzis}”, a program ma mapowanie wyłącznie "
            "dla wariantu porównawczego (: wariant kalkulacyjny "
            "wymaga zespołu 5, którego plan kont tej spółki nie zawiera).", kod="ksiegi.wariant_bez_mapowania"
        )
    return polityka_okresu


def _wiersz(
    oznaczenie: str,
    tytul: str,
    kwota: Decimal,
    kwota_poprzedni: Decimal | None,
) -> WierszSprawozdania:
    return WierszSprawozdania(
        pozycja=oznaczenie,
        tytul=tytul,
        kwota=kwota,
        kwota_poprzedni=kwota_poprzedni,
    )


def _wiersze(
    czesc: CzescSprawozdania,
    *,
    reguly: tuple[ReguleMapowania, ...],
    biezaca: _Kolumna,
    poprzednia: _Kolumna | None,
    uklad_wtym: tuple[_WTym, ...],
) -> list[WierszSprawozdania]:
    def _poprz(klucz: tuple[str, str]) -> Decimal | None:
        if poprzednia is None:
            return None
        return z_groszy(poprzednia.pozycje.get(klucz, 0))

    widziane: list[str] = []
    wynik: list[WierszSprawozdania] = []
    for r in reguly:
        if r.czesc != czesc or r.pozycja in widziane:
            continue
        widziane.append(r.pozycja)
        wynik.append(
            _wiersz(
                r.pozycja,
                r.tytul,
                z_groszy(biezaca.pozycje.get((czesc, r.pozycja), 0)),
                _poprz((czesc, r.pozycja)),
            )
        )
        for w in uklad_wtym:
            if (w.czesc, w.pozycja) != (czesc, r.pozycja):
                continue
            wynik.append(
                _wiersz(
                    w.oznaczenie,
                    w.tytul,
                    z_groszy(biezaca.w_tym.get(w.oznaczenie, 0)),
                    None
                    if poprzednia is None
                    else z_groszy(poprzednia.w_tym.get(w.oznaczenie, 0)),
                )
            )
    return wynik


def _bez_zer(wiersze: list[WierszSprawozdania]) -> tuple[WierszSprawozdania, ...]:
    """Pozycja zerowa w każdej kolumnie znika; brak roku poprzedniego nie podtrzymuje wiersza."""
    return tuple(
        w
        for w in wiersze
        if w.kwota != 0 or (w.kwota_poprzedni is not None and w.kwota_poprzedni != 0)
    )


def _wymagaj_wyniku_poprzedniego_zamknietego(
    conn: sqlite3.Connection, poprzedni: OkresObrotowy, *, reguly: tuple[ReguleMapowania, ...]
) -> None:
    """Okres wcześniejszy bez pieczęci nie ma wyniku przeksięgowanego na 860. Bilans okresu
    następnego wtedy nie wykazuje tego wyniku i nie domyka się o jego kwotę, więc program
    odmawia zamiast wydać bilans, który wygląda na uszkodzony."""
    wynik = _kolumna(
        conn,
        okres=poprzedni,
        koniec=poprzedni.data_do,
        reguly=reguly,
        polityka_okresu=_polityka_sprawozdania(conn, poprzedni.data_do),
    ).wynik_netto
    if wynik == 0:
        return
    raise KsiegiError(
        f"Wynik okresu „{poprzedni.nazwa}” ({wynik} zł) nie jest jeszcze przeniesiony "
        "na konto 860, bo ten okres nie jest zamknięty. Bilans okresu następnego bez tego wyniku "
        "nie domyka się o tę kwotę, więc sprawozdania nie wydaję. Zamknij poprzedni okres "
        f"(`ksiegi zamknij --okres {poprzedni.id} --zatwierdzono <data zatwierdzenia>` albo, bez daty, "
        "`--bez-zatwierdzenia` przy okresie przed likwidacją lub upadłością), a potem sporządź sprawozdanie.",
        kod="ksiegi.poprzedni_okres_niezamkniety",
    )


def sporzadz(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    na_dzien: date | None = None,
    sciezka_mapowania: Path = MAPOWANIE_ZAL5,
) -> Sprawozdanie:
    """Bilans i RZiS okresu — wariant i załącznik z polityki rachunkowości.

    `na_dzien` domyślnie ostatnim dniem okresu; wcześniejszy dzień daje
    bilans próbny w środku roku, liczony dokładnie tak samo. Ta sama
    droga dla obu jest celem, nie skutkiem ubocznym: „bilans próbny" i
    „bilans" mają być tym samym dokumentem na dwie różne daty, a nie
    dwoma generatorami, które wolno rozjechać. Kolumnę roku poprzedniego
    dostaje tylko dokument na koniec okresu.
    """
    koniec = okres.data_do if na_dzien is None else na_dzien
    if koniec < okres.data_od or koniec > okres.data_do:
        raise NieprawidloweDaneError(
            f"Dzień {koniec.isoformat()} leży poza okresem obrotowym "
            f"„{okres.nazwa}” ({okres.data_od.isoformat()}–"
            f"{okres.data_do.isoformat()}).",
            kod="ksiegi.data_poza_okresem",
        )
    polityka_okresu = _polityka_sprawozdania(conn, koniec)
    reguly = _z_kontami_jednostki(conn, wczytaj_mapowanie(sciezka_mapowania))
    poprzedni = okres_dla_daty(conn, okres.data_od - timedelta(days=1))
    if poprzedni is not None and not zamkniecie.czy_zamkniety(conn, poprzedni.id):
        _wymagaj_wyniku_poprzedniego_zamknietego(conn, poprzedni, reguly=reguly)
    biezaca = _kolumna(
        conn,
        okres=okres,
        koniec=koniec,
        reguly=reguly,
        polityka_okresu=polityka_okresu,
    )

    okres_poprzedni: OkresObrotowy | None = None
    poprzednia: _Kolumna | None = None
    if koniec == okres.data_do:
        okres_poprzedni = poprzedni
    polityka_poprzednia: polityka.PolitykaRachunkowosci | None = None
    if okres_poprzedni is not None:
        polityka_poprzednia = _polityka_sprawozdania(conn, okres_poprzedni.data_do)
        poprzednia = _kolumna(
            conn,
            okres=okres_poprzedni,
            koniec=okres_poprzedni.data_do,
            reguly=reguly,
            polityka_okresu=polityka_poprzednia,
        )

    # Układ „w tym” bierze się z obu polityk: pozycja, która była tylko w
    # roku poprzednim, też ma wiersz. Wartości każdej kolumny liczy się
    # wg jej własnej polityki (w `_kolumna`).
    uklad_wtym = _wtym_dla(polityka_okresu)
    if polityka_poprzednia is not None:
        znane = {w.oznaczenie for w in uklad_wtym}
        uklad_wtym += tuple(
            w for w in _wtym_dla(polityka_poprzednia) if w.oznaczenie not in znane
        )

    aktywa = _wiersze(
        "aktywa", reguly=reguly, biezaca=biezaca, poprzednia=poprzednia, uklad_wtym=uklad_wtym
    )
    pasywa = _wiersze(
        "pasywa", reguly=reguly, biezaca=biezaca, poprzednia=poprzednia, uklad_wtym=uklad_wtym
    )
    rzis = _wiersze(
        "rzis", reguly=reguly, biezaca=biezaca, poprzednia=poprzednia, uklad_wtym=uklad_wtym
    )

    # Wynik netto wchodzi do pasywów wśród pozycji kapitału własnego
    # (oznaczenia „A.…”), a nie na koniec listy: w załączniku nr 5 zysk
    # netto jest pozycją kapitału własnego, więc doklejony po
    # zobowiązaniach czytałby się jak zobowiązanie. Stoi przed A.VII
    # (odpisy z zysku netto), które są za nim w załączniku.
    wiersz_wyniku = _wiersz(
        POZYCJA_WYNIK_NETTO,
        TYTUL_WYNIK_NETTO,
        biezaca.wynik_netto,
        None if poprzednia is None else poprzednia.wynik_netto,
    )
    kapitalowe = [i for i, w in enumerate(pasywa) if w.pozycja.startswith("A.")]
    # Oznaczenia „A.…” porządkują się leksykograficznie zgodnie z numeracją rzymską (A.V < A.VI < A.VII).
    za_wynikiem = [i for i in kapitalowe if pasywa[i].pozycja > POZYCJA_WYNIK_NETTO]
    wstaw = za_wynikiem[0] if za_wynikiem else (kapitalowe[-1] + 1 if kapitalowe else len(pasywa))
    pasywa.insert(wstaw, wiersz_wyniku)

    return Sprawozdanie(
        okres=okres,
        na_dzien=koniec,
        zalacznik=polityka_okresu.zalacznik_sprawozdania,
        wariant_rzis=polityka_okresu.wariant_rzis,
        polityka_id=polityka_okresu.id,
        aktywa=_bez_zer(aktywa),
        pasywa=_bez_zer(pasywa),
        rzis=_bez_zer(rzis),
        wynik_netto=biezaca.wynik_netto,
        wynik_z_sald=biezaca.wynik_z_sald,
        okres_poprzedni=okres_poprzedni,
        kontrole_poprzedniego=None if poprzednia is None else poprzednia.kontrole(),
    )


def wymagaj_roku_poprzedniego(
    spr: Sprawozdanie, *, poczatek_spolki: date | None, data_z_configu: bool, data_krs: date | None
) -> None:
    """Bilans i RZiS na koniec okresu mają kolumnę roku poprzedniego (art. 46 ust. 1 i art. 47 ust. 1
    ustawy o rachunkowości). Gdy okresu poprzedniego nie ma w księgach, kolumna jest pusta.
    Pusta kolumna jest zerem tylko w spółce, która powstała w tym okresie. Gdy data powstania
    nie jest znana albo spółka istniała przed początkiem okresu, program odmawia i nie wpisuje zer.
    `data_z_configu` mówi, że ta data pochodzi z `data_rozpoczecia` w configu, a nie z KRS. `data_krs` to
    najwcześniejszy wpis KRS (`None`, gdy go nie ma). Odmowa radzi poprawkę configu tylko wtedy, gdy zmiana
    configu może usunąć odmowę: nie ma wpisu KRS albo wpis KRS jest w okresie lub po nim."""
    okres = spr.okres
    if spr.okres_poprzedni is not None or spr.na_dzien != okres.data_do:
        return
    if poczatek_spolki is None:
        raise KsiegiError(
            f"Okres „{okres.nazwa}” nie ma okresu poprzedniego w księgach, a nie wiadomo, kiedy "
            "spółka powstała: brak wpisu do KRS i brak data_rozpoczecia w [dzialalnosc] configu. "
            "Program nie zgaduje, czy kolumna roku poprzedniego ma być zerowa. Wpisz jedno z tych danych.",
            kod="ksiegi.brak_daty_powstania",
        )
    if poczatek_spolki < okres.data_od:
        if not data_z_configu:
            zrodlo = "Data pochodzi z wpisu KRS, więc zmiana data_rozpoczecia w [dzialalnosc] configu jej nie usuwa."
        elif data_krs is not None and data_krs < okres.data_od:
            zrodlo = (
                "Data pochodzi z data_rozpoczecia w [dzialalnosc] configu, ale wpis KRS z "
                f"{data_krs.isoformat()} też jest przed okresem, więc zmiana data_rozpoczecia jej nie usunie: "
                "wpis KRS z tej daty utrzymuje odmowę."
            )
        else:
            zrodlo = (
                "Data pochodzi z data_rozpoczecia w [dzialalnosc] configu. Jeśli jest błędna, popraw "
                "data_rozpoczecia w configu i sprawdź sprawozdanie ponownie."
            )
        raise KsiegiError(
            f"Spółka istnieje od {poczatek_spolki.isoformat()}, a w księgach nie ma okresu poprzedniego "
            f"przed „{okres.nazwa}” ({okres.data_od.isoformat()}). Kolumna roku poprzedniego "
            "(art. 46 ust. 1 i art. 47 ust. 1 ustawy o rachunkowości) nie może być zerowa, a program "
            "nie ma danych roku poprzedniego, więc tego sprawozdania nie sporządzi. "
            "Nie otwieraj okresu wcześniejszego niż polityka rachunkowości, żeby obejść tę odmowę: "
            "okresu nie da się w programie usunąć, a kolejne sprawozdania mogą wyjść z zerami albo z błędnym bilansem. "
            "Sprawozdanie za ten rok sporządź poza programem, z roku poprzedniego, według zatwierdzonego "
            "sprawozdania za rok poprzedni. Dane bieżące są w `ksiegi obroty --okres N --csv`. "
            + zrodlo,
            kod="ksiegi.brak_okresu_poprzedniego",
        )


#: Wielkości, po których liczy się status jednostki (art. 3 ust. 1 pkt 1a i 1b
#: i art. 64 ust. 1 pkt 4): aktywa, przychody netto i średnioroczne zatrudnienie
#: w etatach. Wartości progów przychodzą od wołającego z rejestru reguł; ten
#: moduł nie zna żadnej liczby z przepisu.
@dataclass(frozen=True)
class DaneProgow:
    aktywa: Decimal
    przychody: Decimal
    zatrudnienie: Decimal


@dataclass(frozen=True)
class Progi:
    aktywa: Decimal
    przychody: Decimal
    zatrudnienie: Decimal


KategoriaJednostki = Literal["mikro", "mala", "inna", "nieustalona"]

_POZYCJA_PRZYCHODOW_NETTO = "A.I"


def aktywa_i_przychody(sprawozdanie: Sprawozdanie, *, poprzedni: bool) -> tuple[Decimal, Decimal]:
    """Suma aktywów bilansu i przychody netto ze sprzedaży roku bieżącego albo
    poprzedniego. Pozycja zerowa znikła ze sprawozdania (`_bez_zer`), więc brak
    wiersza to zero, a brak kwoty roku poprzedniego to też zero."""

    def kwota(w: WierszSprawozdania) -> Decimal:
        wartosc = w.kwota_poprzedni if poprzedni else w.kwota
        return _ZERO if wartosc is None else wartosc

    aktywa = sum(
        (kwota(w) for w in sprawozdanie.aktywa if not w.pozycja.endswith(_W_TYM)), start=_ZERO
    )
    przychody = sum(
        (kwota(w) for w in sprawozdanie.rzis if w.pozycja == _POZYCJA_PRZYCHODOW_NETTO),
        start=_ZERO,
    )
    return aktywa, przychody


def przekroczenia(dane: DaneProgow, progi: Progi) -> int:
    """Ile z trzech wielkości PRZEKRACZA próg. Próg równy wartości to nie przekroczenie."""
    return (
        (dane.aktywa > progi.aktywa)
        + (dane.przychody > progi.przychody)
        + (dane.zatrudnienie > progi.zatrudnienie)
    )


def spelnienia(dane: DaneProgow, progi: Progi) -> int:
    """Ile z trzech wielkości osiąga próg (co najmniej równą wartość)."""
    return (
        (dane.aktywa >= progi.aktywa)
        + (dane.przychody >= progi.przychody)
        + (dane.zatrudnienie >= progi.zatrudnienie)
    )


def _trzyma(lata: tuple[DaneProgow, ...], progi: Progi, trzyma_pierwszego: bool | None) -> bool:
    """Czy status z progu `progi` trzyma się w ostatnim roku ciągu.

    Status się traci, gdy w roku i w poprzedzającym przekroczono co najmniej dwie wielkości, a nabywa, gdy w obu
    latach przekroczono najwyżej jedną. `trzyma_pierwszego` to stan najstarszego
    roku ciągu, podany przez człowieka; `None` znaczy, że to pierwszy rok działalności, więc ocenia się go sam."""
    pierwszy, *reszta = lata
    przekroczyl = przekroczenia(pierwszy, progi) >= 2
    trzyma = (not przekroczyl) if trzyma_pierwszego is None else trzyma_pierwszego
    for dane in reszta:
        przekroczyl_teraz = przekroczenia(dane, progi) >= 2
        if trzyma:
            trzyma = not (przekroczyl_teraz and przekroczyl)
        else:
            trzyma = not przekroczyl_teraz and not przekroczyl
        przekroczyl = przekroczyl_teraz
    return trzyma


def kategoria_jednostki(
    lata: tuple[DaneProgow, ...],
    *,
    mikro: Progi,
    mala: Progi,
    status_pierwszego: KategoriaJednostki | None,
) -> KategoriaJednostki:
    """Status z art. 3 ust. 1 pkt 1a i 1b ustawy o rachunkowości, liczony kolejno przez `lata` od najstarszego roku
    do bieżącego. `status_pierwszego` to status najstarszego roku ciągu, podany przez człowieka, albo `None`,
    gdy ciąg zaczyna się od początku działalności i jego pierwszy rok ocenia się sam. Wołający, który nie zna
    statusu, nie woła tej funkcji."""
    if not lata:
        raise ValueError("Brak lat, na których liczy się status jednostki.")
    trzyma_mikro: bool | None = None
    trzyma_mala: bool | None = None
    if status_pierwszego is not None:
        trzyma_mikro = status_pierwszego == "mikro"
        trzyma_mala = status_pierwszego in ("mikro", "mala")
    if _trzyma(lata, mikro, trzyma_mikro):
        return "mikro"
    if _trzyma(lata, mala, trzyma_mala):
        return "mala"
    return "inna"


def pewnie_co_najmniej_mala(biezacy: DaneProgow, poprzedni: DaneProgow | None, *, mala: Progi) -> bool:
    """Czy jednostka jest co najmniej mała bez znajomości statusu roku poprzedniego: progów małej nie przekroczono
    ani w tym roku, ani w poprzedzającym. Wtedy mała jednostka trzyma się albo nabywa status niezależnie od tego
    statusu, więc zał. 5 jest właściwy, a zał. 4 nie ma pewnej podstawy."""
    if przekroczenia(biezacy, mala) >= 2:
        return False
    return poprzedni is None or przekroczenia(poprzedni, mala) < 2


def obowiazek_badania(poprzedni: DaneProgow | None, badanie: Progi) -> bool:
    """Art. 64 ust. 1 pkt 4: w poprzedzającym roku obrotowym spełnione co najmniej
    dwa z trzech warunków. Bez roku poprzedniego warunku nie da się spełnić."""
    if poprzedni is None:
        return False
    return spelnienia(poprzedni, badanie) >= 2
