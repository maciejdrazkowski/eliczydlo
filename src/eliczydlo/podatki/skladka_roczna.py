"""Roczne rozliczenie składki zdrowotnej — liniowiec, ZUS DRA.

To NIE jest to samo co roczne rozliczenie PIT (`podatki.pit36l_roczny`) i
nie wolno tego mylić, bo obie liczby nazywają się „rozliczenie roczne", a
mają inny okres, inną podstawę i inny dokument:

| | PIT-36L (`pit36l_roczny`) | składka zdrowotna (ten moduł) |
|---|---|---|
| okres | rok kalendarzowy | rok SKŁADKOWY 1.02 – 31.01 |
| dokument | zeznanie do US, do 30.04 | ZUS DRA za KWIECIEŃ, do 20.05 |
| porównuje | podatek należny vs zaliczki | składkę roczną vs sumę składek miesięcznych |

## Skąd biorą się liczby

**Suma składek miesięcznych** — składki należne za każdy miesiąc roku
składkowego, po jednej na miesiąc podlegania (art. 81 ust. 2i/2j). Liczone
przez `deklaracja.skladka_za_miesiac_wg_profilu` — tej samej
funkcji, która rozstrzyga formę opodatkowania NA TEN miesiąc i dopiero
wtedy woła `skladka_za_miesiac`/`skladka_za_miesiac_skala` — więc ten sam
miesiąc nie może mieć w programie dwóch różnych kwot ANI dwóch różnych
stóp (ekran 14 czytał stopę osobno, zawsze liniową — 4,9% niezależnie od
profilu — dokładnie ta niespójność, którą zamyka). Rok składkowy
przechodzi przez granicę roku kalendarzowego — styczeń następnego roku
należy JESZCZE do rozliczanego roku składkowego i wchodzi do sumy, chyba że jest na ryczałcie
(`_styczen_na_ryczalcie`). Kto
zsumuje tylko luty–grudzień, zaniży sumę i wyliczy dopłatę, której nie ma.

`wylicz` niżej — rozliczenie ROCZNE — liczy `max(stawka × podstawa; 9% × minimum)`.
Stawka to 4,9% dla podatku liniowego (art. 79a ust. 1) i 9% dla skali
(art. 79 ust. 1). Minimalna podstawa liczy miesiące z art. 81 ust. 2b (rok kalendarzowy
dochodu) i jest liczona tak samo dla obu form. Rok z formą mieszaną albo ryczałtem
nadal odmawia.

**Składka roczna** — `max(4,9% × roczna podstawa; 9% × minimalna roczna
podstawa)` (art. 79a ust. 1 dla liniowego, art. 79 ust. 1 dla skali). Dwie różne stawki w jednym wzorze i to
jest miejsce, w którym najłatwiej się pomylić: progu minimalnego NIE liczy
się stawką 4,9%.

**Roczna podstawa** to dochód za rok KALENDARZOWY (art. 81 ust. 2), nie za
rok składkowy. Dla roku składkowego 02.2026–01.2027 jest to dochód
01.01–31.12.2026. Dochód stycznia 2027 do tej podstawy nie wchodzi — on
zasili składkę za luty 2027, czyli następny rok składkowy.

**Minimalna roczna podstawa** — liczba miesięcy podlegania w tym roku
KALENDARZOWYM razy minimalne wynagrodzenie z pierwszego dnia roku
składkowego (art. 81 ust. 2b).

## Sporny punkt, którego program nie rozstrzyga po cichu

Przy pierwszym, niepełnym roku składkowym liczba składek miesięcznych i
liczba miesięcy w minimum rocznym mogą się różnić. Działalność od
14.07.2026 (przykład) daje SIEDEM składek w roku składkowym (VII.2026 – I.2027) i
SZEŚć miesięcy podlegania w roku kalendarzowym 2026 (VII–XII). Ustawa mówi o tym
dwa razy różnie: art. 81 ust. 2b liczy „miesiące podlegania ubezpieczeniu zdrowotnemu
w roku kalendarzowym, za który ustalany był dochód", a art. 79a ust. 1 pkt 2, który dotyczy
podatku liniowego, liczy „miesiące w roku składkowym". Oba przepisy są w ustawie,
więc żaden z wariantów nie jest tylko poradnikiem.

Program liczy wg art. 81 ust. 2b i dla liniowego podaje wynik wariantu z art. 79a ust. 1 pkt 2
obok, ale tylko wtedy, gdy oba warianty faktycznie dają różną składkę roczną
(minimum wiąże jedynie przy niskim dochodzie — przy wysokim obie drogi
prowadzą do tej samej kwoty i wypisywanie „rozbieżności", która niczego
nie zmienia, byłoby hałasem). Rozstrzygnięcie należy do właściciela;
kalkulator ZUS i interpretacja indywidualna to droga do niego.

## Czego ten moduł NIE robi

Nie wysyła niczego do ZUS i nie zna stanu konta płatnika. Nie decyduje o
zwrocie nadpłaty: zwrot za lata do 2026 wymaga wniosku RZS-R
złożonego w terminie (art. 81 ust. 2m–2o). Od rozliczenia za 2027 zwrot
idzie z urzędu (ustawa z 19.11.2026, Dz.U. 2026 poz. 1713), a zaległości składkowe
pochłaniają go w pierwszej kolejności (ust. 2q).
"""

from __future__ import annotations

from eliczydlo.bledy import KpirError, PodatkiError
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.kpir import kolumny, zamkniecie_roku
from eliczydlo.podatki import (
    deklaracja,
    momenty,
    rejestr_regul,
    skladki_spoleczne,
    stawki,
    wplaty,
)
from eliczydlo.terminarz.model import (
    przesun_na_dzien_roboczy,
    termin_wniosku_o_zwrot_skladki_zdrowotnej,
)

#: Rok składkowy zaczyna się 1 lutego i kończy 31 stycznia roku
#: następnego — art. 81 ust. 2 ustawy o świadczeniach opieki zdrowotnej.
MIESIAC_POCZATKU_ROKU_SKLADKOWEGO = 2

# Grosze, zaokrąglenie w górę od połowy — § 5 ust. 2 rozporządzenia
#: Rady Ministrów z 21.09.2017 (Dz.U. 2017 poz. 1831, t.j. Dz.U. 2022 poz. 1771).
#: Podstawy wymiaru NIE zaokrągla się do pełnych złotych: to reguła z
#: ustawy o PIT i do składki zdrowotnej się nie stosuje.
_GROSZE = Decimal("0.01")


@dataclass(frozen=True)
class SkladkaMiesieczna:
    #: Miesiąc, ZA który składka jest należna ('YYYY-MM').
    miesiac: str
    #: Miesiąc, z którego pochodzi dochód będący podstawą (art. 81 ust. 2c).
    miesiac_podstawy: str
    dochod_podstawy: Decimal
    skladka: Decimal
    #: Stopa, którą FAKTYCZNIE policzono `skladka` (4,9% liniowy / 9%
    # skala —). Niesiona jawnie razem z kwotą, żeby żaden wołający
    #: nie musiał jej odczytywać osobno: dwa niezależne odczyty tej samej
    #: rzeczy — jeden dla liczby, drugi dla etykiety — to dokładnie ten
    # defekt, który zamyka (`uslugi.podatki.dane_skladki_zdrowotnej`
    #: miała własny, niezależny odczyt stopy, zawsze liniowy).
    stopa: Decimal
    #: Klucz `rejestr_regul`, którym FAKTYCZNIE policzono `stopa` — patrz
    #: `deklaracja.SkladkaZaMiesiacWgProfilu.stopa_klucz`. Niesiony do
    #: ekranu 14, żeby karta „Jak obliczono składkę?” mogła pokazać
    #: źródło stawki (link „Pokaż źródła”) bez samodzielnego rozstrzygania
    #: formy po raz kolejny.
    stopa_klucz: str
    #: Forma opodatkowania, dla której `skladka`/`stopa` zostały policzone
    # — niesiona, żeby `wylicz` niżej mogła odmówić rozliczenia
    #: ROCZNEGO, zamiast po cichu zmieszać sumę miesięczną liczoną wg
    #: profilu ze wzorem rocznym, który jest dziś WYŁĄCZNIE liniowy
    #: (art. 79a ust. 1 pkt 2, patrz docstring modułu).
    forma: str
    #: True, gdy ten miesiąc jeszcze nie minął. Kwota jest wtedy
    #: PROJEKCJĄ przy założeniu zerowego dochodu — nie faktem.
    projekcja: bool


@dataclass(frozen=True)
class RozliczenieRoczneSkladki:
    #: Rok, w którym rok składkowy się ZACZYNA: 2026 znaczy 02.2026–01.2027.
    rok_skladkowy: int
    okres_od: date
    okres_do: date
    miesiace: tuple[SkladkaMiesieczna, ...]
    suma_skladek_naleznych: Decimal
    #: Z ewidencji `podatki.wplaty`, po OKRESIE którego dotyczy wpłata.
    #: Nie wchodzi do rozliczenia — służy do pokazania zaległości.
    suma_skladek_zaplaconych: Decimal
    #: Rok kalendarzowy, z którego bierze się roczna podstawa wymiaru.
    rok_dochodu: int
    roczna_podstawa: Decimal
    #: Składki społeczne właściciela zapłacone w roku dochodu (kasowo), odjęte od
    #: dochodu przed `roczna_podstawa` (art. 81 ust. 2 ustawy o świadczeniach).
    skladki_spoleczne_odliczone: Decimal
    #: Miesiące roku dochodu, za które składka społeczna nie jest zapłacona w całości. Odlicza się tylko
    #: wpłacone kwoty; zeznanie PIT za ten rok za zaległość odmawia, a wydruk i DRA ją pokazują.
    skladki_niezaplacone: tuple[str, ...]
    #: Przychód ze zbycia składników majątku za rok dochodu — art. 14
    #: ust. 2 pkt 1 i 19 ustawy o PIT. Wyłączony z `roczna_podstawa`,
    #: chyba że `zbycie_wliczone`.
    przychod_zbycia_majatku: Decimal
    #: Odpowiadający mu koszt (wartość niezamortyzowana, art. 23 ust. 1
    #: pkt 1 ustawy o PIT) — wyłączony tak samo jak przychód.
    koszt_zbycia_majatku: Decimal
    #: `True`, gdy właściciel ŚWIADOMIE doliczył zbycie do podstawy
    #: rocznej na podstawie art. 81 ust. 2ze. Wymaga oświadczenia w
    #: dokumencie rozliczeniowym — patrz `formatuj_wydruk`.
    zbycie_wliczone: bool
    miesiecy_podlegania_w_roku_dochodu: int
    minimalna_roczna_podstawa: Decimal
    skladka_od_dochodu: Decimal
    skladka_od_minimum: Decimal
    skladka_roczna: Decimal
    #: Suma składek miesięcznych minus składka roczna. Dodatnia to
    #: NADPŁATA (art. 81 ust. 2i), ujemna to DOPŁATA (ust. 2j).
    roznica: Decimal
    #: Wariant sporny: minimum liczone z miesięcy roku SKŁADKOWEGO,
    #: jak pisze art. 79a ust. 1 pkt 2. Ten przepis dotyczy podatku liniowego,
    #: więc dla skali wariantu nie ma (`None`). Patrz docstring modułu.
    miesiecy_podlegania_w_roku_skladkowym: int
    skladka_roczna_wariant_zus: Decimal | None
    wersja_regul: str
    #: Forma opodatkowania całego roku: 'skala' albo 'liniowy' (ryczałt i zmiana formy odmawiają wyżej).
    forma_roku: str
    #: Styczeń R+1 jest na ryczałcie i wypadł z sumy składek miesięcznych (patrz `_styczen_na_ryczalcie`).
    styczen_na_ryczalcie: bool = False

    @property
    def rozbieznosc_interpretacyjna(self) -> bool:
        """Czy spór o liczbę miesięcy zmienia tu cokolwiek w pieniądzach. Wariantu nie ma dla skali."""
        return (
            self.skladka_roczna_wariant_zus is not None
            and self.skladka_roczna != self.skladka_roczna_wariant_zus
        )

    @property
    def kierunek(self) -> str:
        if self.roznica > 0:
            return "nadpłata"
        if self.roznica < 0:
            return "dopłata"
        return "zero"

    @property
    def kwota(self) -> Decimal:
        return abs(self.roznica)

    @property
    def termin_rozliczenia(self) -> date:
        """20 maja roku następującego po roku dochodu, przesunięty na dzień
        roboczy.

        Rozliczenie roczne wykazuje się w dokumencie za miesiąc, w którym
        upywa termin złożenia zeznania — czyli za KWIECIEŃ, składanym do
        20 maja (art. 81 ust. 2k u.ś.o.z. w związku z art. 47 ust. 1 pkt 4
        u.s.u.s.). Gdy 20 maja przypada w sobotę, niedzielę albo święto, termin
        przesuwa się na następny dzień roboczy (art. 12 § 5 Ordynacji podatkowej,
        art. 31 i 32 u.s.u.s.). Nie za grudzień."""
        return przesun_na_dzien_roboczy(date(self.rok_dochodu + 1, 5, 20))

    @property
    def termin_wniosku(self) -> date | None:
        """Termin RZS-R o zwrot nadpłaty, gdy rozliczenie wyszło na plus. `None`, gdy wniosku za ten rok
        już nie ma: od 17.09.2027 zwrot idzie z urzędu (art. 81 ust. 2m). Brak reguły na ten dzień odmawia (`wartosc`)."""
        termin = termin_wniosku_o_zwrot_skladki_zdrowotnej(self.rok_dochodu)
        if rejestr_regul.wartosc(rejestr_regul.ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R, termin) != 1:
            return None
        return termin


def granice_roku_skladkowego(rok_skladkowy: int) -> tuple[date, date]:
    """Pierwszy i ostatni dzień roku składkowego zaczynającego się w
    lutym `rok_skladkowy`."""
    return (
        date(rok_skladkowy, MIESIAC_POCZATKU_ROKU_SKLADKOWEGO, 1),
        date(rok_skladkowy + 1, 1, 31),
    )


def miesiace_roku_skladkowego(rok_skladkowy: int) -> tuple[str, ...]:
    """Dwanaście miesięcy 'YYYY-MM' od lutego do stycznia włącznie."""
    luty_grudzien = tuple(f"{rok_skladkowy:04d}-{m:02d}" for m in range(2, 13))
    return luty_grudzien + (f"{rok_skladkowy + 1:04d}-01",)


def rok_skladkowy_dla(miesiac: str) -> int:
    """Rok składkowy, do którego należy miesiąc 'YYYY-MM'.

    Styczeń należy do roku składkowego zaczętego w POPRZEDNIM roku
    kalendarzowym — to jest cała pułapka tego pojęcia."""
    rok, mies = (int(x) for x in miesiac.split("-"))
    return rok - 1 if mies < MIESIAC_POCZATKU_ROKU_SKLADKOWEGO else rok


def _miesiace_objete(
    rok_skladkowy: int, data_rozpoczecia: date, data_zakonczenia: date | None
) -> list[str]:
    """Miesiące roku składkowego, w których działalność miała tytuł do ubezpieczenia: od miesiąca startu
    do miesiąca zakończenia (jeśli jest)."""
    miesiac_startowy = data_rozpoczecia.strftime("%Y-%m")
    miesiac_koncowy = data_zakonczenia.strftime("%Y-%m") if data_zakonczenia is not None else "9999-12"
    return [m for m in miesiace_roku_skladkowego(rok_skladkowy) if miesiac_startowy <= m <= miesiac_koncowy]


def _styczen_na_ryczalcie(
    conn: sqlite3.Connection, rok_skladkowy: int, data_rozpoczecia: date, objete: list[str]
) -> bool:
    """Czy styczeń R+1, ostatni miesiąc roku składkowego R, jest na ryczałcie. Taki styczeń wypada z sumy
    roku R: ryczałt nie ma składki miesięcznej w tym module, a jego wpłatę zalicza rozliczenie ryczałtu R+1
    (`uslugi.ryczalt.rozliczenie_zdrowotnej_roku`, art. 81 ust. 2e). Zostawienie go w sumie R liczyłoby ją dwa razy
    i odmawiałoby roku R przez formę, która go nie dotyczy. Start w tym stycznia nie wchodzi w ten wyjątek:
    wtedy nie ma roku dochodu R, więc zostaje odmowa formy."""
    styczen = f"{rok_skladkowy + 1:04d}-01"
    if styczen not in objete or data_rozpoczecia >= date(rok_skladkowy + 1, 1, 1):
        return False
    return deklaracja.forma_w_okresie(conn, styczen, data_rozpoczecia) == "ryczalt"


def skladki_miesieczne(
    conn: sqlite3.Connection,
    *,
    rok_skladkowy: int,
    data_rozpoczecia: date,
    dzis: date,
    data_zakonczenia: date | None = None,
    do_miesiaca: str | None = None,
) -> tuple[SkladkaMiesieczna, ...]:
    """Składki należne za miesiące roku składkowego, od miesiąca `data_rozpoczecia`.

    Miesiące roku składkowego wcześniejsze niż miesiąc `data_rozpoczecia` są
    pomijane — przed rozpoczęciem działalności nie było tytułu do
    ubezpieczenia, więc nie ma za nie składki (a nie: jest zerowa).

    Miesiące po końcu działalności (wpis przekształcenia albo `data_zakonczenia` z configu, patrz
    `kpir.zamkniecie_roku.koniec_dzialalnosci`) są pomijane z tego samego powodu: tytuł ustał, więc składki za
    nie nie ma.

    `do_miesiaca` ogranicza wynik do miesięcy do tego włącznie. Miesiące późniejsze nie są liczone
    wcale, więc odmowa za przyszły miesiąc (brak tytułu jeszcze wpisanego) nie blokuje miesięcy
    wcześniejszych. Bez niego liczy cały rok składkowy.

    `dzis` jest parametrem, a nie odczytem zegara w środku: wynik ma być
    powtarzalny w teście i ma dać się policzyć „na dzień", a nie tylko na
    teraz. Miesiące późniejsze niż `dzis` dostają `projekcja=True`."""
    objete = _miesiace_objete(
        rok_skladkowy, data_rozpoczecia, zamkniecie_roku.koniec_dzialalnosci(conn, data_zakonczenia)
    )
    if do_miesiaca is not None:
        objete = [m for m in objete if m <= do_miesiaca]
    if not objete:
        # Rok składkowy w całości przed rozpoczęciem działalności. Wyjście
        # PRZED odczytem stawek: modułu stawek na tamten rok może nie być,
        # a brak stawek to zupełnie inna wiadomość niż „nie było wtedy
        # jeszcze firmy" i nie wolno jej tu podstawić.
        return ()
    if _styczen_na_ryczalcie(conn, rok_skladkowy, data_rozpoczecia, objete):
        objete = [m for m in objete if m != f"{rok_skladkowy + 1:04d}-01"]

    biezacy_miesiac = dzis.strftime("%Y-%m")

    wynik: list[SkladkaMiesieczna] = []
    # Początek działalności to miesiąc startowy. Narastający dochód i składki z kartoteki liczą się od
    # niego, nie od początku roku: miesiące przed startem nie mają tytułu do ubezpieczenia i nie są odmową.
    # Dzień startu, a nie pierwszy dzień miesiąca: profil zaczynający się w połowie miesiąca startu obowiązuje
    # od tego dnia, a przed nim nie ma formy opodatkowania.
    for miesiac in objete:
        w = deklaracja.skladka_za_miesiac_wg_profilu(
            conn, miesiac, od_dzialalnosci=data_rozpoczecia
        )
        wynik.append(
            SkladkaMiesieczna(
                miesiac=miesiac,
                miesiac_podstawy=w.miesiac_podstawy,
                dochod_podstawy=w.dochod_podstawy,
                skladka=w.skladka,
                stopa=w.stopa,
                stopa_klucz=w.stopa_klucz,
                forma=w.forma,
                projekcja=miesiac > biezacy_miesiac,
            )
        )
    return tuple(wynik)


def _wpisy_zbycia_roku(conn: sqlite3.Connection, rok: int) -> tuple[dict[int, Decimal], set[int]]:
    """Wpisy KPiR roku `rok`, które niosą zbycie składnika majątku: przychód
    wyłączony z podstawy przez `wylaczenie_ze_skladki` (po `kpir_wpis_id`, także
    faktura, z której zbycie wzięło przychód) oraz wpis kosztowy zbycia z
    `srodek_trwaly.kpir_wpis_zbycia_id`. Zwraca `({wpis: przychód wyłączony},
    {wpisy kosztowe zbycia})`."""
    przychod_wyl: dict[int, Decimal] = {}
    for wpis_id, przychod in conn.execute(
        "SELECT kpir_wpis_id, przychod FROM wylaczenie_ze_skladki "
        "WHERE rok = ? AND kpir_wpis_id IS NOT NULL",
        (rok,),
    ).fetchall():
        przychod_wyl[wpis_id] = przychod_wyl.get(wpis_id, Decimal("0")) + Decimal(przychod)
    koszt_zbycia = {
        w[0]
        for w in conn.execute(
            "SELECT kpir_wpis_zbycia_id FROM srodek_trwaly WHERE kpir_wpis_zbycia_id IS NOT NULL"
        ).fetchall()
    }
    return przychod_wyl, koszt_zbycia


def _ma_identyfikator_kontrahenta(kol5: str | None) -> bool:
    """Kol. 5 to kod kraju i identyfikator podatkowy (dla PL: „PL” + NIP). Sam kod
    kraju oznacza kontrahenta bez identyfikatora, czyli osobę, która nie prowadzi
    działalności."""
    return kol5 is not None and len(kol5.strip()) > 2


def _ocena_sprzedazy_kasowej(
    *,
    seria: str | None,
    data_wystawienia: str | None,
    data_sprzedazy: str | None,
    usluga_budowlana: int | None,
    nabywca_rodzaj_id: str,
    podmiot_powiazany: int | None,
) -> tuple[str, str]:
    """Czy sprzedaż dla przedsiębiorcy z NIP wchodzi do metody kasowej (art. 14c ust. 4 i 5 PIT).

    Zwraca `(ocena, powód)`. `zostaje`: przychód zostaje w podstawie przy „tak”. `wychodzi`:
    jest poza art. 14c, więc wychodzi z podstawy jak przy „nie”. `brak_faktury`,
    `brak_daty`, `brak_powiazania`, `inna_faktura`: program nie ma danej, od której zależy
    wynik, i odmawia. `inna_faktura` (korekta albo faktura zaliczkowa) rozstrzyga odpowiedź o wpisie
    (`zawieszenie_wpis_kasowy`), którą `_przychod_i_koszt_zawieszony` przyjmuje zamiast oceny.

    Kolejność ma znaczenie. Faktura spóźniona wyłącza przychód bez względu na powiązanie,
    więc odpowiedź o powiązaniu trzeba mieć dopiero wtedy, gdy termin jest dobry.
    Termin z ust. 4 pkt 2 to termin wystawienia z art. 106i ust. 1 i 3 ustawy o VAT. Termin
    zapłaty takim terminem nie jest. Zapłatę przed dostawą (art. 106i ust. 2 VAT) program
    nie rejestruje, więc tej części nie sprawdza."""
    if seria is None:
        return "brak_faktury", "przychód nie wynika z faktury wpisanej w KPiR (art. 14c ust. 4 pkt 2 PIT)"
    if seria != "FV":
        return (
            "inna_faktura",
            "korekta albo faktura zaliczkowa: program nie rozstrzyga ich metody i terminu",
        )
    if data_wystawienia is None or data_sprzedazy is None:
        return "brak_daty", "brak daty wystawienia albo sprzedaży na fakturze"
    termin = momenty.termin_wystawienia_faktury(
        date.fromisoformat(data_sprzedazy),
        usluga_budowlana=bool(usluga_budowlana),
        nabywca_rodzaj_id=nabywca_rodzaj_id,
    )
    if date.fromisoformat(data_wystawienia) > termin:
        return "wychodzi", ""
    if podmiot_powiazany is None:
        return (
            "brak_powiazania",
            "brak odpowiedzi, czy kontrahent jest podmiotem powiązanym (art. 23m ust. 1 pkt 4 PIT)",
        )
    if podmiot_powiazany:
        return "wychodzi", ""
    return "zostaje", ""


def _przychod_i_koszt_zawieszony(conn: sqlite3.Connection, rok: int) -> tuple[Decimal, Decimal]:
    """`(przychód, koszt)` KPiR roku `rok` z okresów zawieszenia, które art. 81 ust. 2zd
    pkt 1 ustawy o świadczeniach wyłącza z podstawy rocznej. Zwracane kwoty to te,
    które WYCHODZĄ z podstawy: przychód się odejmuje, koszt dodaje z powrotem.

    Przynależność wpisu do zawieszenia wyznacza jego data. Odpis amortyzacyjny ma
    datę pierwszego dnia swojego miesiąca, więc należy do zawieszenia tylko wtedy,
    gdy ten pierwszy dzień leży w zawieszeniu. Zawieszenie od 2.09 nie obejmuje
    odpisu za wrzesień (1.09), a zawieszenie od 1.09 go obejmuje.

    Zbycie składników majątku z tych dni tu NIE wchodzi: wyłącza je pkt 3, a
    `_sumy_zbycia_majatku_roku` odejmuje je raz, w całości. Gdyby wpis zbycia
    trafił tu też, koszt zbycia wróciłby do podstawy dwa razy.

    Odpowiedź „nie” wyłącza z podstawy cały przychód i koszt okresu.

    Odpowiedź „tak” (metoda kasowa, art. 14c PIT) zostawia w podstawie:
    - koszty okresu poza odpisami: art. 22 ust. 4a i 4b PIT potrąca tylko koszty
      kasowe, a ust. 4a wyłącza z nich koszty z ust. 8, czyli odpisy amortyzacyjne.
      Program nie rozdziela pozostałych kosztów na kasowe i niekasowe, więc przyjmuje
      je jako kasowe. Odpis wychodzi z podstawy zawsze;
    - przychody z art. 14c ust. 4 i 5 PIT: z transakcji z przedsiębiorcą, udokumentowane
      fakturą, bez podmiotów powiązanych. Przychód od kontrahenta bez identyfikatora
      (osoba nieprowadząca działalności) albo wpis, który nie jest sprzedażą, nie spełnia
      ust. 4 i wychodzi z podstawy jak przy „nie”. Przychód przedsiębiorcy z NIP
      ocenia `_ocena_sprzedazy_kasowej`: faktura z KPiR (seria i daty, ust. 4 pkt 2), termin
      wystawienia i odpowiedź o powiązaniu kontrahenta (ust. 5 pkt 1). Brak którejkolwiek
      z tych danych to odmowa z nazwą polecenia, które ją uzupełnia, a nie zgadnięcie.

    Okres bez odpowiedzi z przychodem albo kosztem poza zbyciem to odmowa: program
    nie wie, czy to metoda kasowa, a od tego zależy kwota."""
    przychod_wyl, koszt_zbycia = _wpisy_zbycia_roku(conn, rok)
    wiersze = conn.execute(
        "SELECT w.id, w.lp, w.kol5_id_podatkowy_kraj, w.zrodlo_typ, "
        "w.kol11_razem_przychod, w.kol12_zakup_towarow, "
        "w.kol13_koszty_uboczne_zakupu, w.kol16_razem_wydatki, w.data_zdarzenia, "
        "COALESCE(n.kwota, '0') AS natura, "
        "EXISTS (SELECT 1 FROM okres_zawieszenia AS z "
        "WHERE w.data_zdarzenia BETWEEN z.od AND COALESCE(z.do, '9999-12-31') "
        "AND z.przychody_kasowe = 1) AS kasowe, "
        "EXISTS (SELECT 1 FROM okres_zawieszenia AS z "
        "WHERE w.data_zdarzenia BETWEEN z.od AND COALESCE(z.do, '9999-12-31') "
        "AND z.przychody_kasowe IS NULL) AS bez_odpowiedzi, "
        "f.seria, f.data_wystawienia, f.data_sprzedazy, f.usluga_budowlana, f.nabywca_rodzaj_id, "
        "kp.podmiot_powiazany, zk.kasowy AS odpowiedz_wpisu "
        "FROM kpir_wpis AS w "
        "LEFT JOIN faktura_sprzedazy AS f ON w.zrodlo_typ = 'faktura_sprzedazy' AND f.id = w.zrodlo_id "
        "LEFT JOIN kontrahent_powiazany AS kp ON kp.identyfikator = w.kol5_id_podatkowy_kraj "
        "LEFT JOIN wynagrodzenie_natura AS n ON n.kpir_wpis_id = w.id "
        "LEFT JOIN zawieszenie_wpis_kasowy AS zk ON zk.kpir_wpis_id = w.id "
        "WHERE w.rok = ? AND EXISTS (SELECT 1 FROM okres_zawieszenia AS z "
        "WHERE w.data_zdarzenia BETWEEN z.od AND COALESCE(z.do, '9999-12-31'))",
        (rok,),
    ).fetchall()
    wykluczony_przychod = Decimal("0")
    wykluczony_koszt = Decimal("0")
    nieustalone: list[tuple[str, str, Decimal, str, str, int]] = []
    for (
        wpis_id,
        lp,
        kol5,
        zrodlo_typ,
        kol11,
        kol12,
        kol13,
        kol16,
        data_zdarzenia,
        natura,
        kasowe,
        bez_odpowiedzi,
        seria,
        data_wystawienia,
        data_sprzedazy,
        usluga_budowlana,
        nabywca_rodzaj_id,
        podmiot_powiazany,
        odpowiedz_wpisu,
    ) in wiersze:
        przychod_wpisu = Decimal(kol11) - przychod_wyl.get(wpis_id, Decimal("0"))
        koszt_wpisu = (
            Decimal("0")
            if wpis_id in koszt_zbycia
            else kolumny.koszty_do_dochodu(Decimal(kol12), Decimal(kol13), Decimal(kol16), Decimal(natura))
        )
        if bez_odpowiedzi and (przychod_wpisu != 0 or koszt_wpisu != 0):
            zawieszenie = conn.execute(
                "SELECT id, od, do FROM okres_zawieszenia "
                "WHERE ? BETWEEN od AND COALESCE(do, '9999-12-31')",
                (data_zdarzenia,),
            ).fetchone()
            okres = (
                f"nr {zawieszenie[0]}, od {zawieszenie[1]} "
                f"do {zawieszenie[2] or 'odwołania'}"
            )
            raise PodatkiError(
                f"Okres zawieszenia {okres} ma wpisy w KPiR, a program nie wie, czy "
                "przychody i koszty z tego okresu są rozliczane metodą kasową (art. 14c "
                "i art. 22 ust. 4a–4b ustawy o PIT). Od tego zależy, czy zostają w podstawie "
                "składki (art. 81 ust. 2zd pkt 1 ustawy o świadczeniach opieki zdrowotnej). "
                "Rozstrzygnij "
                f"poleceniem: podatki zawieszenie ustaw-kasowe --id {zawieszenie[0]} "
                "--przychody-kasowe tak|nie",
                kod="podatki.zawieszenie_metoda_kasowa_nierozstrzygnieta",
            )
        if not kasowe:
            wykluczony_przychod += przychod_wpisu
            wykluczony_koszt += koszt_wpisu
            continue
        # Odpowiedź „tak”: koszty zostają w podstawie, z wyjątkiem odpisów (ust. 8),
        # których art. 22 ust. 4a nie obejmuje.
        if zrodlo_typ == "odpis_amortyzacyjny":
            wykluczony_koszt += koszt_wpisu
        if przychod_wpisu == 0:
            continue
        # Sprzedaż dla przedsiębiorcy z NIP: o jej wejściu do art. 14c rozstrzyga faktura
        # (seria, daty), termin i powiązanie kontrahenta. Wszystko inne (bez NIP, nie sprzedaż)
        # jest poza art. 14c już z samych danych wpisu.
        if zrodlo_typ == "faktura_sprzedazy" and _ma_identyfikator_kontrahenta(kol5):
            ocena, powod = _ocena_sprzedazy_kasowej(
                seria=seria,
                data_wystawienia=data_wystawienia,
                data_sprzedazy=data_sprzedazy,
                usluga_budowlana=usluga_budowlana,
                nabywca_rodzaj_id=nabywca_rodzaj_id,
                podmiot_powiazany=podmiot_powiazany,
            )
            if ocena == "inna_faktura" and odpowiedz_wpisu is not None:
                # Seria korekty albo faktury zaliczkowej nie mówi o metodzie, więc odpowiedź o wpisie ją zastępuje.
                ocena = "zostaje" if odpowiedz_wpisu else "wychodzi"
            if ocena == "wychodzi":
                wykluczony_przychod += przychod_wpisu
            elif ocena != "zostaje":
                nieustalone.append(
                    (str(data_zdarzenia), kol5 or "", przychod_wpisu, powod, ocena, wpis_id)
                )
        else:
            wykluczony_przychod += przychod_wpisu
    if nieustalone:
        zaw_ids: set[int] = set()
        opisy: list[str] = []
        bez_powiazania: set[str] = set()
        wpisy_bez_odpowiedzi: set[int] = set()
        for data, kontrahent, kwota, powod, ocena, wpis_id in nieustalone:
            if ocena == "inna_faktura":
                wpisy_bez_odpowiedzi.add(wpis_id)
            zawieszenie = conn.execute(
                "SELECT id FROM okres_zawieszenia WHERE ? BETWEEN od AND COALESCE(do, '9999-12-31')",
                (data,),
            ).fetchone()
            zaw_ids.add(zawieszenie[0])
            if ocena == "brak_powiazania":
                bez_powiazania.add(kontrahent)
            opisy.append(f"{data}, kontrahent {kontrahent}, przychód {kwota} zł ({powod})")
        polecenia = " albo ".join(
            f"podatki zawieszenie ustaw-kasowe --id {zaw} --przychody-kasowe nie"
            for zaw in sorted(zaw_ids)
        )
        powiazania = ""
        if bez_powiazania:
            polecenia_powiazan = " albo ".join(
                f"podatki zawieszenie kontrahent-powiazany --identyfikator {kontrahent} "
                "--podmiot-powiazany tak|nie"
                for kontrahent in sorted(bez_powiazania)
            )
            powiazania = f"Powiązanie kontrahenta ustawia się poleceniem: {polecenia_powiazan}. "
        rozstrzygniecia = ""
        if wpisy_bez_odpowiedzi:
            polecenia_wpisow = " albo ".join(
                f"podatki zawieszenie wpis-kasowy --kpir {wpis} --kasowy tak|nie"
                for wpis in sorted(wpisy_bez_odpowiedzi)
            )
            rozstrzygniecia = (
                f"Korektę albo fakturę zaliczkową rozstrzyga odpowiedź o wpisie: {polecenia_wpisow}. "
            )
        raise PodatkiError(
            "Okres zawieszenia ma przychody od przedsiębiorców z NIP. Metoda kasowa "
            "obejmuje je tylko wtedy, gdy spełniają art. 14c ust. 4–5 PIT, a program nie "
            "wie, czy przychód jest udokumentowany fakturą, czy kontrahent nie jest podmiotem "
            "powiązanym (ust. 5 pkt 1) i czy faktura jest wystawiona w terminie (ust. 4 pkt 2). "
            "Do ustalenia: "
            + "; ".join(opisy)
            + ". "
            + powiazania
            + rozstrzygniecia
            + "Przy odpowiedzi „tak” roczna podstawa nie zostanie policzona, dopóki to nie "
            f"będzie ustalone. Odpowiedź „nie” wyłącza te przychody z podstawy: {polecenia}.",
            kod="podatki.zawieszenie_kasowe_nieustalone",
        )
    return wykluczony_przychod, wykluczony_koszt


def _sumy_zbycia_majatku_roku(
    conn: sqlite3.Connection, rok: int
) -> tuple[Decimal, Decimal]:
    """`(przychód, koszt)` ze zbycia składników majątku za CAŁY rok
    kalendarzowy — te same kwoty, które `podatki.deklaracja` odejmuje od
    podstawy miesięcznej, tylko zsumowane rocznie."""
    rows = conn.execute(
        "SELECT przychod, koszt FROM wylaczenie_ze_skladki WHERE rok = ?",
        (rok,),
    ).fetchall()
    return (
        sum((Decimal(r[0]) for r in rows), Decimal("0")),
        sum((Decimal(r[1]) for r in rows), Decimal("0")),
    )


def _zgodnosc_konca_roku(conn: sqlite3.Connection, rok: int, data_zakonczenia: date | None) -> None:
    """Koniec działalności w roku dochodu jest jeden. Źródła: remanent końcowy (PIT, odliczenie składek społecznych,
    a z wpisem przekształcenia dzień wpisu minus 1), wpis przekształcenia i `data_zakonczenia` z configu. Gdy się
    różnią, rozliczenie liczy składki do innego miesiąca niż odliczenie, więc program odmawia i podaje obie daty.
    Bez wpisu i bez configu koniec to 31.12; remanent przed 31.12 bez daty końca to odmowa, a nie zgadywanie.
    Koniec w późniejszym roku nie skraca roku dochodu, więc dla niego też liczy się grudzień. Porównuje się
    miesiące, bo miesiącami liczą się składki i odliczenie."""
    try:
        koniec_remanentu = zamkniecie_roku.ostatni_dzien_jdg(conn, rok)
        koniec_zrodla = zamkniecie_roku.koniec_dzialalnosci(conn, data_zakonczenia)
    except KpirError as blad:
        raise PodatkiError(str(blad), kod="podatki.rozliczenie_niemozliwe") from blad
    if koniec_zrodla is None:
        if koniec_remanentu == date(rok, 12, 31):
            return
        raise PodatkiError(
            f"Remanent końcowy za {rok} jest na {koniec_remanentu.isoformat()}, a data zakończenia działalności "
            "w configu brak. Odliczenie składek społecznych i PIT liczą do miesiąca remanentu, miesiące "
            "podlegania i składki zdrowotne do daty z configu, więc wynik byłby z dwóch różnych końców roku. "
            "Popraw jedno z nich: spis z natury na dzień zakończenia albo [dzialalnosc] data_zakonczenia "
            "w config.toml.",
            kod="podatki.rozliczenie_niemozliwe",
        )
    if min(koniec_zrodla, date(rok, 12, 31)).strftime("%Y-%m") == koniec_remanentu.strftime("%Y-%m"):
        return
    zrodlo = "w configu" if data_zakonczenia is not None else "z wpisu przekształcenia"
    raise PodatkiError(
        f"Remanent końcowy za {rok} jest na {koniec_remanentu.isoformat()}, a koniec działalności {zrodlo} "
        f"to {koniec_zrodla.isoformat()}. Odliczenie składek społecznych i PIT liczą do miesiąca remanentu, "
        "a miesiące podlegania i składki zdrowotne do końca z configu albo wpisu, więc wynik byłby z dwóch "
        "różnych końców roku. Popraw jedno z nich: spis z natury na dzień zakończenia (wpisu) albo "
        "[dzialalnosc] data_zakonczenia w config.toml.",
        kod="podatki.rozliczenie_niemozliwe",
    )


def wylicz(
    conn: sqlite3.Connection,
    *,
    rok_skladkowy: int,
    data_rozpoczecia: date,
    dzis: date,
    wlicz_zbycie_majatku: bool = False,
    data_zakonczenia: date | None = None,
) -> RozliczenieRoczneSkladki:
    """Rozliczenie roczne składki zdrowotnej za rok składkowy.

    `rok_skladkowy` to rok, w którym rok składkowy się ZACZYNA: 2026
    znaczy okres 01.02.2026 – 31.01.2027.

    Odmawia, gdy okres jeszcze trwa albo gdy rok dochodu nie jest domknięty
    remanentami. Wyliczenie rozliczenia rocznego z niedokończonego roku nie
    jest „przybliżeniem" — jest liczbą, która wygląda jak dopłata do
    zapłacenia, a nią nie jest."""
    okres_od, okres_do = granice_roku_skladkowego(rok_skladkowy)
    if dzis <= okres_do:
        raise PodatkiError(
            f"Rok składkowy {okres_od.isoformat()} – {okres_do.isoformat()} "
            f"jeszcze trwa (dziś {dzis.isoformat()}). Rozliczenie roczne "
            "składki liczy się po jego zakończeniu; podgląd składek "
            "miesięcznych jest dostępny osobno.", kod="podatki.rozliczenie_niemozliwe"
        )

    try:
        miesiace = skladki_miesieczne(
            conn,
            rok_skladkowy=rok_skladkowy,
            data_rozpoczecia=data_rozpoczecia,
            dzis=dzis,
            data_zakonczenia=data_zakonczenia,
        )
    except KpirError as blad:
        raise PodatkiError(str(blad), kod="podatki.rozliczenie_niemozliwe") from blad
    if not miesiace:
        raise PodatkiError(
            f"Działalność zaczyna się {data_rozpoczecia.isoformat()}, czyli po końcu "
            f"roku składkowego {rok_skladkowy}/{rok_skladkowy + 1} — nie ma "
            "czego rozliczać.", kod="podatki.rozliczenie_niemozliwe"
        )

    # Jedna forma w całym roku: stawka dochodowa zależy od formy (4,9% dla
    # liniowego, 9% dla skali), a suma miesięczna jest już policzona wg tej
    # samej formy. Mieszanka dałaby jedną stawkę na podstawę liczoną z
    # dwóch form, więc odmowa.
    #
    # Formę rozstrzyga rok kalendarzowy dochodu, od którego liczy się roczna podstawa (art. 81 ust. 2).
    # Styczeń następnego roku należy do roku składkowego tylko sumą składek: zmiana formy od 1 stycznia
    # nie zmienia rozliczenia roku poprzedniego.
    miesiace_roku_dochodu = [m for m in miesiace if m.miesiac[:4] == f"{rok_skladkowy:04d}"]
    formy_wystepujace = {m.forma for m in miesiace_roku_dochodu or miesiace}
    if formy_wystepujace not in ({"liniowy"}, {"skala"}):
        raise PodatkiError(
            f"Rok składkowy {rok_skladkowy}/{rok_skladkowy + 1} obejmuje "
            f"formę/formy opodatkowania {sorted(formy_wystepujace)!r}. Roczne "
            "rozliczenie składki liczy się dla jednej formy w roku: liniowy "
            "(art. 79a ust. 1 pkt 2) albo skala (art. 79 ust. 1). Ryczałt i "
            "zmiana formy w trakcie roku są poza tym rozliczeniem.",
            kod="podatki.forma_opodatkowania_nieobslugiwana",
        )
    forma_roku = next(iter(formy_wystepujace))

    # Roczna podstawa to dochód za rok KALENDARZOWY, w którym rok składkowy
    # się zaczął (art. 81 ust. 2). `waliduj_kompletnosc_roku` (— ten
    # sam defekt, który /`pit36_roczny` już unikał od początku, a 
    # wcześniej zamknął w `pit36l_roczny`) wymaga OBU remanentów I każdego
    # miesiąca roku FORMALNIE ZAMKNIĘTEGO — wcześniej sprawdzano tu
    # wyłącznie oba remanenty (`dochod_roczny` sam), więc rok z zapomnianym,
    # niezamkniętym miesiącem przechodził jako kompletny i liczył roczną
    # podstawę od niepełnego dochodu, cicho. Jeden `except` łapie oba
    # źródła `kpir.rok_niekompletny`, bo obie funkcje rzucają ten sam typ.
    rok_dochodu = rok_skladkowy
    try:
        zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok_dochodu)
        roczna_podstawa = zamkniecie_roku.dochod_roczny(conn, rok_dochodu)
    except KpirError as blad:
        raise PodatkiError(
            f"Rok {rok_dochodu} nie jest domknięty, a roczna podstawa wymiaru "
            f"bierze się z jego dochodu: {blad}", kod="podatki.rozliczenie_niemozliwe"
        ) from blad
    _zgodnosc_konca_roku(conn, rok_dochodu, data_zakonczenia)
    # Przychody i koszty z dni zawieszenia wychodzą z podstawy rocznej (art. 81 ust. 2zd
    # pkt 1 ustawy o zdrowotnej). Odejmuje się je tu, nie w `dochod_roczny`, bo ten liczy
    # dochod podatkowy, w którym te kwoty zostają.
    przychod_zawieszony, koszt_zawieszony = _przychod_i_koszt_zawieszony(conn, rok_dochodu)
    roczna_podstawa = roczna_podstawa - przychod_zawieszony + koszt_zawieszony

    # Zbycie składników majątku wychodzi z podstawy rocznej tak samo jak z
    # miesięcznej (art. 81 ust. 2zd pkt 3 — odesłanie obejmuje ust. 2 i 2b
    # razem z ust. 2c). `dochod_roczny` liczy dochód PODATKOWY, w którym
    # obie kwoty zostają, więc odejmuje się je tutaj: przychód w dół,
    # koszt z powrotem w górę.
    przychod_zbycia, koszt_zbycia = _sumy_zbycia_majatku_roku(conn, rok_dochodu)
    if not wlicz_zbycie_majatku:
        roczna_podstawa = roczna_podstawa - przychod_zbycia + koszt_zbycia
    # Składki społeczne opłacone w roku dochodu pomniejszają roczną podstawę
    # (art. 81 ust. 2 ustawy o świadczeniach opieki zdrowotnej), kasowo.
    # Ten sam koniec roku co w PIT (remanent końcowy, `waliduj_kompletnosc_roku` wyżej już go wymaga).
    # Bez `miesiac_koncowy` zakres sięgał grudnia i odmawiał za miesiące po zakończeniu działalności.
    miesiace_roku = skladki_spoleczne.miesiace_zakresu_roku(
        rok=rok_dochodu,
        miesiac_startowy=zamkniecie_roku.miesiac_startowy_roku(conn, rok_dochodu),
        miesiac_koncowy=zamkniecie_roku.miesiac_koncowy_roku(conn, rok_dochodu),
    )
    skladki_niezaplacone = tuple(
        miesiac
        for miesiac, _naleznosc, _zaplacone in skladki_spoleczne.niezaplacone_miesiace(
            conn, rok=rok_dochodu, miesiace=miesiace_roku, data_zakonczenia=data_zakonczenia
        )
    )
    skladki_spoleczne_odliczone = skladki_spoleczne.odliczenie_z_wplat_w_roku(
        conn, rok=rok_dochodu, data_zakonczenia=data_zakonczenia
    )
    roczna_podstawa = roczna_podstawa - skladki_spoleczne_odliczone
    roczna_podstawa = max(roczna_podstawa, Decimal("0"))

    miesiecy_w_roku_dochodu = skladki_spoleczne.miesiace_podlegania_w_roku(
        conn, rok_dochodu, data_zakonczenia=zamkniecie_roku.koniec_dzialalnosci(conn, data_zakonczenia)
    )
    podstawa_minimalna_miesieczna = rejestr_regul.wartosc(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, okres_od
    )
    stawka_liniowa = rejestr_regul.wartosc(rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA, okres_od)
    stawka_ogolna = rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, okres_od
    )
    stawka_dochodu = stawka_ogolna if forma_roku == "skala" else stawka_liniowa

    minimalna_roczna_podstawa = podstawa_minimalna_miesieczna * miesiecy_w_roku_dochodu
    skladka_od_dochodu = (roczna_podstawa * stawka_dochodu).quantize(
        _GROSZE, rounding=ROUND_HALF_UP
    )
    skladka_od_minimum = (minimalna_roczna_podstawa * stawka_ogolna).quantize(
        _GROSZE, rounding=ROUND_HALF_UP
    )
    skladka_roczna = max(skladka_od_dochodu, skladka_od_minimum)

    # Miesiące objęte zawieszeniem w całości nie podlegają ubezpieczeniu (art. 36a ust. 2), więc
    # nie wchodzą do minimum ani w wariancie ZUS roku składkowego.
    # Styczeń na ryczałcie wypada z sumy, ale nadal jest miesiącem podlegania roku składkowego (wariant z art. 79a).
    objete_roku = _miesiace_objete(
        rok_skladkowy, data_rozpoczecia, zamkniecie_roku.koniec_dzialalnosci(conn, data_zakonczenia)
    )
    styczen_ryczaltowy = _styczen_na_ryczalcie(conn, rok_skladkowy, data_rozpoczecia, objete_roku)
    liczba_miesiecy_podlegania = sum(
        1 for m in objete_roku if not skladki_spoleczne.miesiac_zawieszony_caly(conn, m)
    )
    # Wariant sporny — minimum z miesięcy roku SKŁADKOWEGO (art. 79a ust. 1 pkt 2). Ten przepis
    # odnosi się do podatku liniowego, więc dla skali wariantu nie liczy się wcale.
    skladka_wariant_zus: Decimal | None = None
    if forma_roku == "liniowy":
        skladka_wariant_zus = max(
            skladka_od_dochodu,
            (podstawa_minimalna_miesieczna * liczba_miesiecy_podlegania * stawka_ogolna).quantize(
                _GROSZE, rounding=ROUND_HALF_UP
            ),
        )

    suma_naleznych = sum((m.skladka for m in miesiace), Decimal("0"))

    return RozliczenieRoczneSkladki(
        rok_skladkowy=rok_skladkowy,
        okres_od=okres_od,
        okres_do=okres_do,
        miesiace=miesiace,
        suma_skladek_naleznych=suma_naleznych,
        suma_skladek_zaplaconych=_suma_zaplaconych(conn, miesiace),
        rok_dochodu=rok_dochodu,
        roczna_podstawa=roczna_podstawa,
        skladki_spoleczne_odliczone=skladki_spoleczne_odliczone,
        skladki_niezaplacone=skladki_niezaplacone,
        przychod_zbycia_majatku=przychod_zbycia,
        koszt_zbycia_majatku=koszt_zbycia,
        zbycie_wliczone=wlicz_zbycie_majatku,
        miesiecy_podlegania_w_roku_dochodu=miesiecy_w_roku_dochodu,
        minimalna_roczna_podstawa=minimalna_roczna_podstawa,
        skladka_od_dochodu=skladka_od_dochodu,
        skladka_od_minimum=skladka_od_minimum,
        skladka_roczna=skladka_roczna,
        roznica=suma_naleznych - skladka_roczna,
        miesiecy_podlegania_w_roku_skladkowym=liczba_miesiecy_podlegania,
        skladka_roczna_wariant_zus=skladka_wariant_zus,
        wersja_regul=rejestr_regul.wersja_regul(okres_od),
        forma_roku=forma_roku,
        styczen_na_ryczalcie=styczen_ryczaltowy,
    )


def formatuj_wydruk(r: RozliczenieRoczneSkladki) -> str:
    """Wydruk czytelny dla człowieka — do przepisania do ZUS DRA.

    Program nie wysyła niczego do ZUS, więc to jest artefakt do ręcznego
    użycia, dokładnie jak wydruk miesięczny."""
    termin_wniosku = r.termin_wniosku
    podstawa_stawki = "art. 79a ust. 1" if r.forma_roku == "liniowy" else "art. 79 ust. 1"
    if r.styczen_na_ryczalcie:
        akapit_styczen = (
            f"Styczeń {r.okres_do.year} jest na ryczałcie, więc do sumy nie wchodzi: jego składkę "
            f"liczy rozliczenie ryczałtu za {r.okres_do.year} (art. 81 ust. 2e), a wpłata za ten miesiąc tam "
            "się zalicza. Minimum roczne liczy miesiące roku kalendarzowego "
            f"{r.rok_dochodu} (art. 81 ust. 2b), więc przy niskim dochodzie wynik może wyjść o jedną "
            "składkę minimalną inaczej niż przy sumie z tym miesiącem. Przed złożeniem sprawdź to w poradniku ZUS."
        )
    else:
        akapit_styczen = (
            f"Styczeń {r.okres_do.year} należy jeszcze do TEGO roku składkowego i wchodzi\ndo sumy."
        )
    if termin_wniosku is not None:
        akapit_zwrotu = (
            "Przy nadpłacie: zwrot **nie jest automatyczny**. ZUS wystawia wniosek RZS-R\n"
            "na eZUS, trzeba go sprawdzić, podać rachunek, podpisać i odesłać do\n"
            f"**{termin_wniosku.isoformat()}** (miesiąc od upływu terminu złożenia zeznania,\n"
            "art. 81 ust. 2m–2o). Po terminie wniosek zostaje bez rozpoznania, a nadpłata zostaje na koncie\n"
            "płatnika. Zaległości składkowe pochłaniają zwrot w pierwszej kolejności\n"
            "(ust. 2q)."
        )
    else:
        # Od 17.09.2027 zwrot idzie z urzędu (Dz.U. 2026 poz. 1713, art. 11 pkt 2). Próg to dziesięciokrotność
        # kosztów upomnienia, której program nie zna, więc wydruk jej nie podaje.
        zeznanie = przesun_na_dzien_roboczy(date(r.rok_dochodu + 1, 4, 30))
        akapit_zwrotu = (
            "Przy nadpłacie: zwrot **z urzędu**, bez wniosku. ZUS zwraca kwotę nadpłaty tylko wtedy, gdy\n"
            "przekracza dziesięciokrotność kosztów upomnienia w postępowaniu egzekucyjnym w administracji, pod\n"
            "warunkiem złożenia rozliczenia rocznego w terminie i braku zaległości (art. 81 ust. 2m i 2q).\n"
            f"Zwrot następuje najpóźniej w terminie 3 miesięcy od upływu terminu złożenia zeznania za {r.rok_dochodu} r.\n"
            f"(art. 81 ust. 2s); zeznanie za {r.rok_dochodu} r. wypada {zeznanie.isoformat()}.\n"
            "Kwota nieprzekraczająca progu nie jest zwracana z urzędu. Zaległości składkowe pochłaniają zwrot\n"
            "w pierwszej kolejności (ust. 2q)."
        )
    wiersze_miesiecy = "\n".join(
        f"| {m.miesiac} | {m.miesiac_podstawy} | {m.dochod_podstawy} zł | {m.skladka} zł |"
        for m in r.miesiace
    )
    zaleglosc = r.suma_skladek_naleznych - r.suma_skladek_zaplaconych
    sekcja_zaleglosci = (
        ""
        if zaleglosc <= 0
        else (
            f"\nWedług ewidencji wpłat za ten okres brakuje **{zaleglosc} zł** "
            "składek miesięcznych. Zaległość nie znika przez rozliczenie roczne "
            "i pochłania ewentualny zwrot nadpłaty (art. 81 ust. 2q).\n"
        )
    )
    sekcja_niezaplaconych = (
        ""
        if not r.skladki_niezaplacone
        else (
            f"\nSkładka społeczna nie jest zapłacona w całości za: {', '.join(r.skladki_niezaplacone)}. "
            "Odliczono tylko wpłacone kwoty. Zeznanie PIT za ten rok odmawia, dopóki składka nie jest zapłacona "
            "w całości (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT).\n"
        )
    )
    if r.przychod_zbycia_majatku == 0 and r.koszt_zbycia_majatku == 0:
        sekcja_zbycia = ""
    elif r.zbycie_wliczone:
        sekcja_zbycia = f"""
## Zbycie składników majątku WLICZONE do podstawy rocznej — na Twoje żądanie

Przychód {r.przychod_zbycia_majatku} zł i koszt {r.koszt_zbycia_majatku} zł ze
zbycia składników majątku zostały doliczone do rocznej podstawy wymiaru.
Ustawa wyłącza je z niej z urzędu (art. 81 ust. 2zd pkt 3); doliczenie jest
prawem, nie obowiązkiem — art. 81 ust. 2ze — i **wymaga oświadczenia w
dokumencie rozliczeniowym**: blok XII ZUS DRA (JDG bez pracowników) albo blok III.F
ZUS RCA w DRA płatnika za kwiecień (JDG z pracownikami), pole 15 (podatek liniowy).
Bez tego oświadczenia kwota z tego wydruku nie zgadza się z tym, co ZUS
policzy sam.

Doliczenie dotyczy WYŁĄCZNIE podstawy rocznej. Składki miesięczne w tabeli
wyżej są policzone bez zbycia i tak zostaje.
"""
    else:
        sekcja_zbycia = f"""
## Zbycie składników majątku wyłączone z podstawy (art. 81 ust. 2zd pkt 3)

| Pozycja | Kwota |
|---|---:|
| Przychód ze zbycia (art. 14 ust. 2 pkt 1 i 19 ustawy o PIT) | {r.przychod_zbycia_majatku} zł |
| Koszt — wartość niezamortyzowana (art. 23 ust. 1 pkt 1 ustawy o PIT) | {r.koszt_zbycia_majatku} zł |

Obie kwoty zostają w dochodzie do PODATKU i nie wchodzą do podstawy
SKŁADKI. Wyłączenie jest obowiązkowe. Jeżeli mimo to chcesz je doliczyć do
podstawy rocznej — wolno, ale świadomie i z oświadczeniem w bloku XII ZUS
DRA albo w III.F ZUS RCA (art. 81 ust. 2ze): policz to poleceniem z opcją
`--wlicz-zbycie-majatku`.
"""

    wariant = r.skladka_roczna_wariant_zus
    sekcja_sporu = (
        ""
        if wariant is None or not r.rozbieznosc_interpretacyjna
        else f"""
## Rozstrzygnięcie należące do właściciela

Liczba miesięcy w minimum rocznym jest sporna dla pierwszego, niepełnego
roku składkowego:

| Podstawa | Miesięcy | Składka roczna |
|---|---:|---:|
| ustawa, art. 81 ust. 2b („w roku kalendarzowym”) | {r.miesiecy_podlegania_w_roku_dochodu} | {r.skladka_roczna} zł |
| ustawa, art. 79a ust. 1 pkt 2 („w roku składkowym”) | {r.miesiecy_podlegania_w_roku_skladkowym} | {wariant} zł |

Program liczy wg art. 81 ust. 2b. Różnica w wyniku: \
{abs(r.skladka_roczna - wariant)} zł. Przed złożeniem
dokumentu sprawdź kwotę kalkulatorem rocznej składki na zus.pl albo wystąp
o interpretację indywidualną.
"""
    )

    return f"""# Roczne rozliczenie składki zdrowotnej — rok składkowy {r.okres_od.isoformat()} – {r.okres_do.isoformat()}

Dokument roboczy wygenerowany programem. Program NIE wysyła niczego do ZUS
— poniższe kwoty służą do ręcznego wypełnienia bloku rozliczenia rocznego
w ZUS DRA (blok XII) albo w ZUS RCA (blok III.F, JDG z pracownikami, za kwiecień).

## Składki miesięczne (art. 81 ust. 2c, 2i)

| Za miesiąc | Podstawa z miesiąca | Dochód podstawy | Składka |
|---|---|---:|---:|
{wiersze_miesiecy}
| | | **razem** | **{r.suma_skladek_naleznych} zł** |

{akapit_styczen} Zapłacono według ewidencji wpłat: {r.suma_skladek_zaplaconych} zł.
{sekcja_zaleglosci}{sekcja_niezaplaconych}
## Składka roczna ({podstawa_stawki})

| Pozycja | Kwota |
|---|---:|
| Składki społeczne zapłacone w roku {r.rok_dochodu} (odliczone od dochodu) | {r.skladki_spoleczne_odliczone} zł |
| Dochód za rok kalendarzowy {r.rok_dochodu} po odliczeniach (roczna podstawa wymiaru) | {r.roczna_podstawa} zł |
| Miesięcy podlegania w {r.rok_dochodu} r. | {r.miesiecy_podlegania_w_roku_dochodu} |
| Minimalna roczna podstawa | {r.minimalna_roczna_podstawa} zł |
| Składka od dochodu | {r.skladka_od_dochodu} zł |
| Składka od minimum | {r.skladka_od_minimum} zł |
| **Składka roczna (większa z dwóch)** | **{r.skladka_roczna} zł** |

Roczna podstawa bierze dochód za rok KALENDARZOWY, nie za rok składkowy —
dochód stycznia {r.okres_do.year} tu nie wchodzi, zasili składkę za luty.
{sekcja_zbycia}
## Wynik

**{r.kierunek.upper()}: {r.kwota} zł** ({r.suma_skladek_naleznych} zł składek
miesięcznych minus {r.skladka_roczna} zł składki rocznej).

Rozliczenie wykazuje się w ZUS DRA za **kwiecień {r.termin_rozliczenia.year}**,
składanym do **{r.termin_rozliczenia.isoformat()}** (art. 81 ust. 2k u.ś.o.z.
w związku z art. 47 ust. 1 pkt 4 u.s.u.s.) — nie w dokumencie za grudzień.

Przy dopłacie: wpłacić razem ze składką za kwiecień, w tym samym terminie.

{akapit_zwrotu}
{sekcja_sporu}
## Zastrzeżenie

Kwoty policzone z zapisów KPIR i z ewidencji wpłat.
Program nie pobiera stanu konta z PUE ZUS — wpłata niewpisana do ewidencji
zawyża wykazaną zaległość. Wersja reguł użytych do wyliczenia: {r.wersja_regul}.
"""


def formatuj_podglad(
    miesiace: tuple[SkladkaMiesieczna, ...], *, rok_skladkowy: int, powod: str
) -> str:
    """Sama tabela składek miesięcznych, gdy pełnego rozliczenia policzyć
    się nie da. Miesiące jeszcze nieprzeżyte są oznaczone wprost."""
    okres_od, okres_do = granice_roku_skladkowego(rok_skladkowy)
    wiersze = "\n".join(
        f"| {m.miesiac} | {m.miesiac_podstawy} | {m.dochod_podstawy} zł | {m.skladka} zł |"
        + (" projekcja przy zerowym dochodzie |" if m.projekcja else " z księgi |")
        for m in miesiace
    )
    pewne = sum((m.skladka for m in miesiace if not m.projekcja), Decimal("0"))
    # Objaśnienie tylko wtedy, gdy jest co objaśniać. Zdanie o projekcji
    # pod tabelą, w której żadnej projekcji nie ma, uczy przewijać tekst
    # wzrokiem — a wtedy przestaje działać w tabeli, w której jest.
    nota = (
        ""
        if not any(m.projekcja for m in miesiace)
        else (
            "\nWierszy oznaczonych „projekcja\" nie sumuj z tą kwotą — to "
            "założenie zerowego dochodu, a nie odczyt z księgi.\n"
        )
    )
    return f"""# Składki miesięczne roku składkowego {okres_od.isoformat()} – {okres_do.isoformat()}

Pełnego rozliczenia rocznego policzyć się nie da: {powod}

| Za miesiąc | Podstawa z miesiąca | Dochód podstawy | Składka | Skąd |
|---|---|---:|---:|---|
{wiersze}

Suma składek za miesiące, które już minęły: **{pewne} zł**.
{nota}"""


def _suma_zaplaconych(
    conn: sqlite3.Connection, miesiace: tuple[SkladkaMiesieczna, ...]
) -> Decimal:
    """Wpłaty ZA okresy roku składkowego, po OKRESIE a nie po dniu przelewu.

    Rok składkowy przechodzi przez granicę roku kalendarzowego, a wszystkie
    funkcje `podatki.wplaty` filtrują w obrębie jednego roku — stąd odczyt
    po roku kalendarzowym i złożenie wyników, zamiast jednego wywołania."""
    okresy = {m.miesiac for m in miesiace}
    suma = Decimal("0")
    for rok in sorted({int(o[:4]) for o in okresy}):
        for okres, kwota in wplaty.sumy_po_okresach(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok
        ).items():
            if okres in okresy:
                suma += kwota
    return suma
