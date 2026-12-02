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
"""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from eliczydlo.ksiegi import polityka, zamkniecie
from eliczydlo.ksiegi.model import (
    STATUSY_W_KSIEGACH,
    OkresObrotowy,
    konto_syntetyczne,
    z_groszy,
)

CzescSprawozdania = Literal["aktywa", "pasywa", "rzis"]
StronaPozycji = Literal["Wn", "Ma", "obie"]
Wplyw = Literal["przychod", "koszt"]

#: Mapowanie dla załącznika nr 5 (jednostka mała) i wariantu
# porównawczego — rekomendacje i. Plik, nie stała w kodzie:
#: przełączenie na inny załącznik ma być wymianą pliku.
MAPOWANIE_ZAL5 = Path(__file__).parent / "sprawozdanie_zal5.csv"

#: Oznaczenie i tytuł pozycji wyniku netto w pasywach. Jedyna pozycja
#: bilansu spoza pliku mapowania — uzasadnienie w nagłówku modułu.
POZYCJA_WYNIK_NETTO = "A.VI"
TYTUL_WYNIK_NETTO = "Zysk (strata) netto"

_ZERO = Decimal("0")
_STATUSY_SQL = ", ".join("?" for _ in STATUSY_W_KSIEGACH)
_POLA_MAPOWANIA = ("czesc", "pozycja", "tytul", "konta", "strona", "znak", "wplyw")


class MapowanieNiepoprawneError(RuntimeError):
    """Plik mapowania konto → pozycja jest niespójny.

    To nie jest błąd użytkownika: plik mapowania jest dostarczany z
    programem albo podstawiany świadomie. Odmowa pada przy WCZYTANIU, a
    nie przy pierwszej rozbieżnej sumie — sprawozdanie policzone z
    połowy mapowania byłoby dokumentem, który wygląda poprawnie."""


class SprawozdanieNiepelneError(RuntimeError):
    """Konto z niezerowym saldem nie trafiło do dokładnie jednej pozycji.

    Odmowa, nie ostrzeżenie: pozycja, do której nikt nie doliczył
    salda, jest liczbą mniejszą niż prawda, a sprawozdanie z taką
    liczbą jest dokumentem składanym do rejestru."""


class SprawozdanieNiezgodneError(RuntimeError):
    """Aktywa nie równają się pasywom albo wynik z RZiS nie zgadza się z
    saldami kont wynikowych.

    Tak samo jak przy `obroty_salda.ZestawienieNiezgodneError`: to nie
    jest stan do poprawienia wpisem, tylko dowód, że coś ominęło
    zatwierdzenie dekretu albo że odczyt liczy źle."""


class WariantBezMapowaniaError(RuntimeError):
    """Polityka rachunkowości wskazuje wariant sprawozdania, dla którego
    program nie ma pliku mapowania."""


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

    @property
    def suma_aktywow(self) -> Decimal:
        return sum((w.kwota for w in self.aktywa), start=_ZERO)

    @property
    def suma_pasywow(self) -> Decimal:
        return sum((w.kwota for w in self.pasywa), start=_ZERO)

    @property
    def zgadza_sie(self) -> bool:
        """Obie kontrole naraz. Właściwość, a nie metoda, żeby ekran mógł
        zapytać o stan bez ryzyka, że dostanie wyjątek zamiast widoku —
        ta sama zasada, co przy `ZestawienieObrotowISald.zgadza_sie`."""
        return (
            self.suma_aktywow == self.suma_pasywow
            and self.wynik_netto == self.wynik_z_sald
        )

    def sprawdz(self) -> None:
        """Odmawia, gdy któraś z dwóch kontroli nie przechodzi.

        Komunikat wymienia OBIE niezgodności, nie pierwszą z brzegu:
        różnica bilansowa i różnica wyniku mają różne przyczyny (pierwsza
        w księgach, druga w pliku mapowania), a naprawianie ich po
        jednej zamienia jedną awarię w dwie."""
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
                "wcześniej, o SprawozdanieNiepelneError)"
            )
        if rozbiezne:
            raise SprawozdanieNiezgodneError(
                "Sprawozdanie się nie domyka — " + "; ".join(rozbiezne) + "."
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
            raise MapowanieNiepoprawneError(
                f"Plik mapowania {sciezka} ma nagłówek {naglowki}, oczekiwano "
                f"{_POLA_MAPOWANIA}."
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
                raise MapowanieNiepoprawneError(
                    f"{sciezka}, wiersz {nr}: „{czesc}” nie jest częścią "
                    "sprawozdania (aktywa, pasywa, rzis)."
                )
            if strona not in ("Wn", "Ma", "obie"):
                raise MapowanieNiepoprawneError(
                    f"{sciezka}, wiersz {nr}: „{strona}” nie jest stroną "
                    "pozycji (Wn, Ma, obie)."
                )
            if znak_txt not in ("1", "-1"):
                raise MapowanieNiepoprawneError(
                    f"{sciezka}, wiersz {nr}: znak „{znak_txt}” — dozwolone są "
                    "wyłącznie 1 i -1."
                )
            if not pozycja or not tytul or not konta:
                raise MapowanieNiepoprawneError(
                    f"{sciezka}, wiersz {nr}: pozycja, tytuł i lista kont są "
                    "wymagane. Pozycja bez kont nie jest pozycją mapowania — "
                    "jest pozycją wyliczaną, a takich w pliku nie ma."
                )
            wplyw: Wplyw | None
            if czesc == "rzis":
                if wplyw_txt not in ("przychod", "koszt"):
                    raise MapowanieNiepoprawneError(
                        f"{sciezka}, wiersz {nr}: pozycja RZiS musi mieć wpływ "
                        "„przychod” albo „koszt” — bez tego nie da się z niej "
                        "policzyć wyniku."
                    )
                wplyw = "przychod" if wplyw_txt == "przychod" else "koszt"
            else:
                if wplyw_txt:
                    raise MapowanieNiepoprawneError(
                        f"{sciezka}, wiersz {nr}: pozycja bilansu nie ma wpływu "
                        "na wynik — kolumna `wplyw` należy wyłącznie do RZiS."
                    )
                wplyw = None
            klucz = (czesc, pozycja)
            if tytuly.setdefault(klucz, tytul) != tytul:
                raise MapowanieNiepoprawneError(
                    f"{sciezka}, wiersz {nr}: pozycja {pozycja} występuje pod "
                    f"dwoma tytułami („{tytuly[klucz]}” i „{tytul}”)."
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
        raise MapowanieNiepoprawneError(f"Plik mapowania {sciezka} jest pusty.")
    return tuple(reguly)


@dataclass(frozen=True)
class _SaldoKonta:
    numer: str
    rodzaj: str
    #: Saldo narastające od początku ksiąg — podstawa bilansu.
    saldo_groszy: int
    #: Obroty netto samego okresu — podstawa RZiS.
    obroty_groszy: int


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
    if not pasujace:
        raise SprawozdanieNiepelneError(
            f"Konto {konto} ma saldo {z_groszy(wartosc_groszy)} po stronie "
            f"{strona}, a plik mapowania nie przypisuje go do żadnej pozycji "
            "sprawozdania. Sprawozdanie z pominiętym kontem domyka się albo "
            "nie domyka zależnie od tego, czy pominięte konto miało parę — "
            "więc pominięcia nie da się zobaczyć po samych sumach. Dopisz "
            "konto do pliku mapowania."
        )
    pozycje = ", ".join(f"{r.czesc} {r.pozycja}" for r in pasujace)
    raise SprawozdanieNiepelneError(
        f"Konto {konto} przy saldzie po stronie {strona} pasuje do kilku "
        f"pozycji sprawozdania ({pozycje}). Ta sama kwota weszłaby do "
        "sprawozdania dwa razy."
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
    dwoma generatorami, które wolno rozjechać.
    """
    koniec = okres.data_do if na_dzien is None else na_dzien
    if koniec < okres.data_od or koniec > okres.data_do:
        raise ValueError(
            f"Dzień {koniec.isoformat()} leży poza okresem obrotowym "
            f"„{okres.nazwa}” ({okres.data_od.isoformat()}–"
            f"{okres.data_do.isoformat()})."
        )
    polityka_okresu = polityka.obowiazujaca(conn, koniec)
    if polityka_okresu.zalacznik_sprawozdania != "5":
        raise WariantBezMapowaniaError(
            f"Polityka rachunkowości wskazuje załącznik nr "
            f"{polityka_okresu.zalacznik_sprawozdania}, a program ma mapowanie "
            "wyłącznie dla załącznika nr 5 (jednostka mała). Przełączenie jest "
            "wymianą pliku mapowania, nie zmianą programu — ale plik dla tego "
            "załącznika musi najpierw powstać."
        )
    if polityka_okresu.wariant_rzis != "porownawczy":
        raise WariantBezMapowaniaError(
            f"Polityka rachunkowości wskazuje wariant RZiS "
            f"„{polityka_okresu.wariant_rzis}”, a program ma mapowanie wyłącznie "
            "dla wariantu porównawczego (: wariant kalkulacyjny "
            "wymaga zespołu 5, którego plan kont tej spółki nie zawiera)."
        )

    reguly = wczytaj_mapowanie(sciezka_mapowania)
    pieczec_okresu = zamkniecie.pieczec(conn, okres.id)
    pomin = (
        None
        if pieczec_okresu is None or pieczec_okresu["dekret_wyniku_id"] is None
        else int(pieczec_okresu["dekret_wyniku_id"])
    )

    salda = _salda(conn, okres=okres, na_dzien=koniec, pomin_dekret_id=pomin)

    wartosci: dict[tuple[str, str], int] = {}
    przychody_groszy = 0
    koszty_groszy = 0
    wynikowe_groszy = 0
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
        regula = _dopasuj(
            reguly, konto=saldo.numer, wartosc_groszy=wartosc, czesci=czesci
        )
        klucz = (regula.czesc, regula.pozycja)
        wartosci[klucz] = wartosci.get(klucz, 0) + regula.znak * wartosc
        if regula.czesc == "rzis":
            wynikowe_groszy += wartosc
            if regula.wplyw == "przychod":
                przychody_groszy += regula.znak * wartosc
            else:
                koszty_groszy += regula.znak * wartosc

    wynik_netto = z_groszy(przychody_groszy - koszty_groszy)
    wynik_z_sald = z_groszy(-wynikowe_groszy)

    def _wiersze(czesc: CzescSprawozdania) -> list[WierszSprawozdania]:
        widziane: list[str] = []
        wynik: list[WierszSprawozdania] = []
        for r in reguly:
            if r.czesc != czesc or r.pozycja in widziane:
                continue
            widziane.append(r.pozycja)
            kwota = z_groszy(wartosci.get((czesc, r.pozycja), 0))
            wynik.append(
                WierszSprawozdania(pozycja=r.pozycja, tytul=r.tytul, kwota=kwota)
            )
        return wynik

    aktywa = _wiersze("aktywa")
    pasywa = _wiersze("pasywa")
    rzis = _wiersze("rzis")

    # Wynik netto wchodzi do pasywów za ostatnią pozycją kapitału
    # własnego (oznaczenia „A.…”), a nie na koniec listy: w załączniku
    # nr 5 zysk netto jest pozycją kapitału własnego, więc doklejony po
    # zobowiązaniach czytałby się jak zobowiązanie.
    wiersz_wyniku = WierszSprawozdania(
        pozycja=POZYCJA_WYNIK_NETTO, tytul=TYTUL_WYNIK_NETTO, kwota=wynik_netto
    )
    ostatni_kapitalowy = [
        i for i, w in enumerate(pasywa) if w.pozycja.startswith("A.")
    ]
    wstaw = ostatni_kapitalowy[-1] + 1 if ostatni_kapitalowy else len(pasywa)
    pasywa.insert(wstaw, wiersz_wyniku)

    return Sprawozdanie(
        okres=okres,
        na_dzien=koniec,
        zalacznik=polityka_okresu.zalacznik_sprawozdania,
        wariant_rzis=polityka_okresu.wariant_rzis,
        polityka_id=polityka_okresu.id,
        aktywa=tuple(aktywa),
        pasywa=tuple(pasywa),
        rzis=tuple(rzis),
        wynik_netto=wynik_netto,
        wynik_z_sald=wynik_z_sald,
    )
