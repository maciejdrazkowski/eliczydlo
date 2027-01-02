"""Dane terminów ryczałtu od dochodów spółek: rodzaj zdarzenia i dzień, od którego liczy się termin."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.cit.dane_stawka import DaneMalyPodatnik


class RodzajTerminu(Enum):
    ZAWIADOMIENIE = auto()
    CIT8E = auto()
    PODZIAL = auto()
    ROZDYSPONOWANIE = auto()
    NIEUJAWNIONE = auto()
    JEDNORAZOWY = auto()
    MIESIECZNY = auto()
    ZMIANA_WARTOSCI = auto()
    OSWIADCZENIE = auto()
    ZMIANA_OSWIADCZENIA = auto()
    INFORMACJA_O_WSPOLNIKU = auto()


@dataclass(frozen=True, slots=True)
class DaneTerminu:
    """Zdarzenie, od którego liczy się termin.

    `zdarzenie_przyspieszajace` to zdarzenie z art. 28t ust. 3 (likwidacja, upadłość, przejęcie albo ograniczenie
    działalności). `None` znaczy, że takie zdarzenie nie zaszło.
    """

    rodzaj: RodzajTerminu
    zdarzenie: date
    zdarzenie_przyspieszajace: date | None


@dataclass(frozen=True, slots=True)
class DanePierwszegoRoku:
    """Wybór ryczałtu: pierwszy dzień roku, granice roku obrotowego i to, czy księgi oraz sprawozdanie są gotowe.

    `sprawozdanie_przekazane_kas` to dzień przekazania sprawozdania Szefowi KAS. `None` znaczy, że go nie przekazano.
    """

    pierwszy_dzien: date
    poczatek_roku_obrotowego: date
    koniec_roku_obrotowego: date
    ksiegi_zamkniete_dzien_wczesniej: bool
    sprawozdanie_sporzadzone: bool
    sprawozdanie_przekazane_kas: date | None


@dataclass(frozen=True, slots=True)
class RokKapitalu:
    """Stan kapitału za jeden rok zysku. Strata ma wynik ujemny.

    `na_ryczalcie` rozdziela lata sprzed ryczałtu i lata ryczałtu, także po wyjściu z ryczałtu.
    """

    koniec: date
    na_ryczalcie: bool
    wynik_netto: Decimal
    wyplacono_wspolnikom: Decimal
    pokrycie_strat_sprzed: Decimal
    pokrycie_innych_strat: Decimal
    na_kapitaly: Decimal
    strata_pokryta: Decimal


@dataclass(frozen=True, slots=True)
class DaneKapitalu:
    """Lata zysku i strat spółki oraz suma rozdysponowanego dochodu po ryczałcie, którą odejmuje się od zysków ryczałtu.

    `rozdysponowane_po_ryczalcie` to zero, gdy nie ma takich pozycji do dnia.
    """

    lata: tuple[RokKapitalu, ...]
    rozdysponowane_po_ryczalcie: Decimal


@dataclass(frozen=True, slots=True)
class DanePowiazania:
    """Powiązanie spółki z podmiotem według art. 28c pkt 1.

    `udzial` to ułamek udziału w kapitale, głosach albo zysku, np. 0.05 to 5 %. `inne_powiazanie_art_11a` to rodzina,
    wpływ albo wspólny podmiot z art. 11a, o którym mówi użytkownik.
    """

    udzial: Decimal
    inne_powiazanie_art_11a: bool


@dataclass(frozen=True, slots=True)
class DanePrzychodowPasywnych:
    """Przychody z poprzedniego roku podatkowego, z których liczy się udział przychodów pasywnych.

    `ogolem_z_vat` to przychody z działalności z kwotą VAT. Pozostałe pola to kategorie z art. 28j ust. 1 pkt 2 lit. a do g.
    `rozpoczynajacy_w_pierwszym_roku` zwalnia z liczenia, bo przepis uznaje wtedy warunek za spełniony.
    """

    rozpoczynajacy_w_pierwszym_roku: bool
    ogolem_z_vat: Decimal
    wierzytelnosci: Decimal
    odsetki_i_pozyczki: Decimal
    czesc_odsetkowa_leasingu: Decimal
    poreczenia_i_gwarancje: Decimal
    prawa_autorskie_i_wlasnosc: Decimal
    instrumenty_finansowe: Decimal
    powiazani_bez_wartosci_dodanej: Decimal


@dataclass(frozen=True, slots=True)
class MiesiacWynagrodzen:
    """Wypłaty i liczba osób w jednym miesiącu roku podatkowego.

    `osoby_razem` liczy każdą osobę raz, nawet gdy ma i umowę o pracę, i inną umowę.
    """

    pierwszy_dzien: date
    wynagrodzenia_praca: Decimal
    wynagrodzenia_inne: Decimal
    osoby_praca: int
    osoby_inne: int
    osoby_razem: int


@dataclass(frozen=True, slots=True)
class DaneZatrudnienia:
    """Zatrudnienie i wydatki spółki w roku podatkowym, z których liczy się warunek art. 28j ust. 1 pkt 3.

    `rok_od_rozpoczecia` to numer roku działalności: 1 to rok rozpoczęcia, a `None` to działalność trwająca dłużej
    niż trzy lata. `miesiace` ma po jednej pozycji na każdy miesiąc roku podatkowego.
    """

    rok_od: date
    rok_do: date
    pierwszy_rok_ryczaltu: bool
    maly: bool
    rok_od_rozpoczecia: int | None
    dni_z_3_etatami: int
    dni_z_1_etatem: int
    etaty_na_koniec: Decimal
    etaty_na_koniec_poprzedniego: Decimal
    miesiace: tuple[MiesiacWynagrodzen, ...]


@dataclass(frozen=True, slots=True)
class DaneWarunkowFormalnych:
    """Odpowiedzi użytkownika na cztery warunki formalne z art. 28j ust. 1 pkt 4 do 6."""

    wspolnicy_tylko_osoby_fizyczne: bool
    wspolnicy_bez_praw_z_fundacji_i_trustow: bool
    brak_udzialow_i_praw_w_innych_podmiotach: bool
    brak_sprawozdan_msr: bool


@dataclass(frozen=True, slots=True)
class DanePodzialu:
    """Zysk przeznaczony na wypłatę albo na pokrycie strat sprzed ryczałtu, art. 28m ust. 1 pkt 1 i ust. 2.

    `juz_podzielone` to kwoty z wcześniejszych podziałów tego roku razem z zyskiem przeznaczonym na kapitały, bo ten zysk
    też wchodzi do sumy podziału. `w_tym_z_rolnictwa_i_lasow` nie zmniejsza dochodu,
    bo działy specjalne podlegają CIT, a ryczałt obejmuje cały zysk z działalności rolniczej i leśnej.
    """

    zysk_netto: Decimal
    w_tym_z_rolnictwa_i_lasow: Decimal
    juz_podzielone: Decimal
    do_wyplaty: Decimal
    na_straty_sprzed_ryczaltu: Decimal
    zaliczka: bool


class Swiadczenie(Enum):
    POZYCZKA_UDZIELONA = auto()
    ODSETKI_I_OPLATY_OD_POZYCZKI = auto()
    ZWROT_KAPITALU_POZYCZKI = auto()
    FUNDACJA_LUB_TRUST = auto()
    NADWYZKA_CENY = auto()
    ZWROT_DOPLATY = auto()
    UMORZENIE_LUB_WYSTAPIENIE = auto()
    PODWYZSZENIE_KAPITALU = auto()
    DAROWIZNA = auto()
    REPREZENTACJA = auto()
    DOPLATA_PRZY_POLACZENIU = auto()
    ODSETKI_OD_UDZIALU = auto()
    UZUPELNIENIE_UDZIALU = auto()
    ZMNIEJSZENIE_UDZIALU = auto()
    INNE = auto()


@dataclass(frozen=True, slots=True)
class DaneSwiadczenia:
    """Świadczenie na rzecz wspólnika albo podmiotu powiązanego, art. 28m ust. 1 pkt 2 i ust. 3.

    `wartosc_rynkowa` jest potrzebna tylko przy NADWYZKA_CENY (art. 11c), a `kwota_wniesiona` tylko przy ZWROT_DOPLATY,
    w złotych po kursie NBP z dnia wniesienia.
    """

    rok_od: date
    rodzaj: Swiadczenie
    beneficjent_wspolnik_lub_powiazany: bool
    zwiazane_z_prawem_do_zysku: bool
    wyplata_z_podzialu_zysku: bool
    kwota: Decimal
    wartosc_rynkowa: Decimal | None
    kwota_wniesiona: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneWynagrodzeniaWspolnika:
    """Wynagrodzenie wspólnika w miesiącu i średnie wynagrodzenie w firmie za miesiąc poprzedni.

    `srednie_u_podatnika` równe zero znaczy brak danych, bo przy zerowej średniej limit też wyszedłby zero.
    """

    rok_od: date
    wyplacono: Decimal
    srednie_u_podatnika: Decimal


class Uzycie(Enum):
    WYLACZNIE_FIRMOWE = auto()
    MIESZANE = auto()


@dataclass(frozen=True, slots=True)
class DaneSkladnika:
    """Wydatki i odpisy od samochodu albo innego składnika majątku oraz sposób jego używania, art. 28m ust. 4 pkt 2."""

    wydatki_i_odpisy: Decimal
    uzycie: Uzycie


class CelWydatku(Enum):
    PRZYCHOD_LUB_ZRODLO = auto()
    INNY = auto()
    SANKCJA_PUBLICZNA = auto()


@dataclass(frozen=True, slots=True)
class DaneWydatku:
    """Wydatek niezwiązany z działalnością gospodarczą i jego cel, art. 28m ust. 1 pkt 3."""

    rok_od: date
    kwota: Decimal
    cel: CelWydatku


@dataclass(frozen=True, slots=True)
class WartoscSkladnika:
    rynkowa: Decimal
    podatkowa: Decimal


@dataclass(frozen=True, slots=True)
class DaneZmianyWartosci:
    """Składniki przejęte albo wniesione, których wartość rynkowa może różnić się od podatkowej, art. 28m ust. 1 pkt 4."""

    skladniki: tuple[WartoscSkladnika, ...]


@dataclass(frozen=True, slots=True)
class DaneNieujawnionych:
    """Przychody i koszty zarachowane w roku, a nieujęte w zysku netto, art. 28m ust. 1 pkt 6.

    `kwoty_z_rozdzialu_3a` to kwoty z art. 28h ust. 2.
    """

    przychody: Decimal
    koszty: Decimal
    kwoty_z_rozdzialu_3a: Decimal


@dataclass(frozen=True, slots=True)
class DaneOkresu:
    """Numer roku nieprzerwanego ryczałtu i to, czy podatnik składa rezygnację w CIT-8E, art. 28f.

    `numer_roku` liczy się od 1. `rezygnacja_w_cit8e` ma sens tylko za ostatni rok okresu.
    """

    numer_roku: int
    rezygnacja_w_cit8e: bool


class ZdarzenieMajatkowe(Enum):
    UTWORZENIE_Z_POLACZENIA_LUB_PODZIALU = auto()
    UTWORZENIE_Z_MAJATKU_ZLIKWIDOWANEGO = auto()
    UTWORZENIE_Z_PRZEDSIEBIORSTWA = auto()
    WYDZIELENIE_LUB_WYODREBNIENIE = auto()
    WNIESIENIE_PRZEDSIEBIORSTWA = auto()
    WNIESIENIE_MAJATKU_ZLIKWIDOWANEGO = auto()
    PRZEJECIE_LUB_OTRZYMANIE_WKLADU = auto()


@dataclass(frozen=True, slots=True)
class DaneWylaczen:
    """Powody wyłączenia z ryczałtu w roku, art. 28k ust. 1 i 2.

    `dochody_z_zezwolenia_sse` to art. 17 ust. 1 pkt 34, a `dochody_z_decyzji_o_wsparciu` to pkt 34a. `dzien_zdarzenia`
    i `koniec_roku_po_zdarzeniu` zależą od rodzaju zdarzenia: przy utworzeniu to dzień utworzenia spółki i koniec roku
    po roku rozpoczęcia działalności, przy pozostałych dzień podziału, wkładu albo przejęcia i koniec roku po roku
    zdarzenia. `dzien_wkladu` wyznacza tylko miesiąc kursu; `None` znaczy ten sam dzień co `dzien_zdarzenia`.
    `wartosc` i `kurs_euro` są potrzebne, gdy `tylko_skladniki_majatku` jest prawdą. Kurs NBP bierze się z pierwszego
    dnia roboczego miesiąca poprzedzającego miesiąc wniesienia.
    """

    rok_od: date
    przedsiebiorstwo_finansowe: bool
    instytucja_pozyczkowa: bool
    dochody_z_zezwolenia_sse: bool
    dochody_z_decyzji_o_wsparciu: bool
    upadlosc_lub_likwidacja: bool
    zdarzenie: ZdarzenieMajatkowe | None
    dzien_zdarzenia: date | None
    koniec_roku_po_zdarzeniu: date | None
    dzien_wkladu: date | None
    tylko_skladniki_majatku: bool | None
    wartosc: Decimal | None
    kurs_euro: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneUtraty:
    """Stan warunków i zdarzeń w roku, z których wynika utrata prawa do ryczałtu, art. 28l ust. 1.

    `koniec_roku` to koniec roku, w którym zachodzi przyczyna z pkt 1 i 3. `koniec_roku_poprzedniego` to koniec roku
    przed nim, bo pkt 4 działa od tego dnia.
    """

    koniec_roku: date
    koniec_roku_poprzedniego: date
    rezygnacja_skuteczna: bool
    przychody_pasywne_ok: bool
    zatrudnienie_ok: bool
    warunki_formalne_ok: bool
    ksiegi_pozwalaja_ustalic_wynik: bool
    przejecie_innego: bool
    przejmowany_na_ryczalcie: bool
    przejmowany_zamknal_ksiegi_i_rozliczyl_7aa: bool
    przejecie_przez_innego: bool
    przejmujacy_na_ryczalcie: bool


@dataclass(frozen=True, slots=True)
class DanePonownegoWyboru:
    """Dzień utraty prawa i koniec trzeciego roku podatkowego od tej utraty, art. 28l ust. 2."""

    dzien_utraty: date
    koniec_trzeciego_roku: date


@dataclass(frozen=True, slots=True)
class DaneOswiadczeniaWspolnika:
    """Udział wspólnika w spółce i to, czy spółka ma z danym podmiotem transakcje, art. 28s ust. 1 i 2.

    `udzial` to ułamek, np. 0.05 to 5 %.
    """

    udzial: Decimal
    spolka_ma_transakcje: bool


class Przeksztalcenie(Enum):
    """Rodzaj przekształcenia przy wyborze ryczałtu. `BRAK` znaczy, że składników majątku nie podaje się wcale."""

    BRAK = auto()
    SPOLKI = auto()
    JDG_LUB_SPOLKI_OSOBOWEJ = auto()


@dataclass(frozen=True, slots=True)
class SkladnikPrzeksztalcenia:
    """Składnik majątku na dzień przekształcenia: wartość w księgach i wartość podatkowa."""

    wartosc_bilansowa: Decimal
    wartosc_podatkowa: Decimal


@dataclass(frozen=True, slots=True)
class KwotyPrzejscia:
    """Kwoty jednego źródła przychodów z ostatniego roku przed ryczałtem, w kolejności z przepisu.

    Pierwsze dwie pozycje tworzą przychody, kolejne dwie koszty. Przychody i koszty spoza wyniku finansowego wchodzą
    tylko w części, którą przepis zalicza do różnic czasowych.
    """

    przychody_bilansowe_nieopodatkowane: Decimal
    koszty_podatkowe_poza_wynikiem: Decimal
    przychody_podatkowe_poza_wynikiem: Decimal
    koszty_bilansowe_nierozliczone: Decimal


@dataclass(frozen=True, slots=True)
class DanePrzejscia:
    """Kwoty przejścia na ryczałt osobno dla zysków kapitałowych i innych źródeł oraz składniki przekształcenia.

    Dla JDG i spółki osobowej kwoty rozlicza się w PIT, a reguła liczy je tym samym sposobem co dla spółki.
    """

    kapitalowe: KwotyPrzejscia
    inne: KwotyPrzejscia
    przeksztalcenie: Przeksztalcenie
    skladniki: tuple[SkladnikPrzeksztalcenia, ...]


@dataclass(frozen=True, slots=True)
class DaneZaplatyPrzejscia:
    """Lata ryczałtu i daty, od których liczy się termin zapłaty przy przejściu.

    `ostatni_rok_do` to `None`, gdy ryczałt trwa. `w_czesciach` dotyczy tylko przekształcenia.
    """

    pierwszy_rok_od: date
    pierwszy_rok_do: date
    lata_ryczaltu: int
    ostatni_rok_do: date | None
    przeksztalcenie: Przeksztalcenie
    w_czesciach: bool


@dataclass(frozen=True, slots=True)
class DaneStratyPrzedRyczaltem:
    """Strata z lat przed ryczałtem i to, czy i kiedy można ją odliczyć.

    `rok_od` to rok odliczenia, a `rok_straty_od` rok, w którym strata powstała. `numer_przed_ryczaltem` to 1 dla roku
    bezpośrednio przed ryczałtem, a `None` dla roku ryczałtu albo późniejszego. `lata_ryczaltu_po_zakonczeniu` to
    `None`, gdy ryczałt trwa albo dopiero się zacznie.
    """

    rok_od: date
    rok_straty_od: date
    pierwszy_rok_ryczaltu_od: date | None
    numer_przed_ryczaltem: int | None
    lata_ryczaltu_po_zakonczeniu: int | None


@dataclass(frozen=True, slots=True)
class DanePoWyjsciu:
    """Kwoty z okresu ryczałtu, które wracają do klasycznego CIT po wyjściu z ryczałtu."""

    przychody_z_ryczaltu_poza_wynikiem: Decimal
    koszty_z_ryczaltu_w_wyniku: Decimal
    fundusz_inwestycyjny_w_kosztach: Decimal
    warunki_28j_2_do_6_spelnione: bool


class StatusStawki(Enum):
    MALY = auto()
    ROZPOCZYNAJACY = auto()
    POZOSTALY = auto()


@dataclass(frozen=True, slots=True)
class DaneStawki:
    """Status podatnika do stawki ryczałtu, art. 28o ust. 1, i dane małego podatnika z przychodu poprzedniego roku.

    `maly` to `None`, gdy podatnik jest rozpoczynający albo status przeniesiono bez kwot. Wtedy status jest jedyną
    podstawą stawki.
    """

    status: StatusStawki
    maly: DaneMalyPodatnik | None


class PodstawaRyczaltu(Enum):
    PODZIAL = auto()
    ZALICZKA = auto()
    MIESIECZNA = auto()
    ZMIANA_WARTOSCI = auto()
    NIEUJAWNIONE = auto()
    ZYSK_NETTO = auto()


@dataclass(frozen=True, slots=True)
class KwotyZagraniczne:
    """Przychody zagraniczne roku zysku i podatek zapłacony za granicą, w złotych, art. 28n ust. 4 do 6 i art. 28p.

    `zagraniczne_zwolnione` to przychody wyłączone albo wolne na podstawie umowy, `zagraniczne_pozostale` to
    pozostałe. Podatek od zwolnionych i od pozostałych to podatek zapłacony w obcym państwie.
    """

    zagraniczne_zwolnione: Decimal
    koszty_zagranicznych_zwolnionych: Decimal
    podatek_od_zwolnionych: Decimal
    zagraniczne_pozostale: Decimal
    podatek_od_pozostalych: Decimal


@dataclass(frozen=True, slots=True)
class DaneRyczaltu:
    """Jedna pozycja ryczałtu: podstawa, dochód całej grupy i jego część z podzielonego zysku.

    `dochod_podzielony` to część `dochod` z pozycji podzielonego zysku, poza podziałem zero. `zysk_netto_roku`
    jest wymagany przy podziale, bo od niego liczy się udział. `ryczalt_od_zaliczki` to ryczałt od zaliczki na
    poczet dywidendy, tylko dla podziału i zysku netto.
    """

    podstawa: PodstawaRyczaltu
    dochod: Decimal
    dochod_podzielony: Decimal
    zysk_netto_roku: Decimal | None
    zagraniczne: KwotyZagraniczne
    ryczalt_od_zaliczki: Decimal
    stawka: DaneStawki


@dataclass(frozen=True, slots=True)
class DaneRozdysponowania:
    """Dochód rozdysponowany po wyjściu z ryczałtu, art. 28h ust. 3 i 4.

    `wskazane_w_uchwale_sprzed` to kwota z uchwały o podziale z lat sprzed ryczałtu, czytana od 1.01.2027.
    `wykazane_z_ryczaltu` to dowód z okresu ryczałtu przed 1.01.2027, a `None` znaczy brak dowodu.
    `inne_zyski_dostepne` to zyski, które wypłata wyczerpuje przed zyskiem z ryczałtu.
    """

    rok_od: date
    wyplata: Decimal
    wskazane_w_uchwale_sprzed: Decimal
    inne_zyski_dostepne: Decimal
    wykazane_z_ryczaltu: Decimal | None
    dochod_pozostaly: Decimal
    ryczalt_od_calego_zysku: Decimal
    ryczalty_dotad: Decimal
    stawka: DaneStawki
