"""Zaległości: obowiązki okresowe, których termin minął, a w bazie nie ma
śladu ich wykonania — JEDNO źródło dla Skrzynki, Pulpitu i polecenia
`rozliczenie zaleglosci` (reguła twarda 4).

## Co jest sprawdzane

Dla każdego miesiąca od `cfg.data_rozpoczecia` do dziś, którego termin
(po przesunięciu na dzień roboczy, `terminarz.model.wystapienia`) już
minął:

- tor KPiR: złożenie ZUS DRA (rejestr złożeń, kanał `zus_dra`), wpłata
  składki zdrowotnej, wpłata zaliczki PIT-36L, od roku 2026 także złożenie
  rocznego zeznania PIT-36L (niżej);
- tor ksiąg: złożenie ZUS DRA i RCA za każdy miesiąc, w którym płatnik ma
  kogoś do zgłoszenia (`place.kartoteka.czy_platnik_skladek`: umowa z kodem tytułu
  albo zatwierdzona lista z wypłatą w tym miesiącu) —
  dzień terminu według formy prawnej płatnika (`uslugi.zus
  .regula_dra_terminu`: 15. osoba prawna, 20. pozostałe), nie według
  rodzaju księgi; podmiot bez osób zgłoszonych nie jest płatnikiem
  składek (art. 4 pkt 2 u.s.u.s.) i pozycji nie dostaje. Zapłata DRA
  (`ZUS DRA` / wpłata) to IX.02 z tych samych list co plik KEDU, minus
  wpłaty za okres (`podatki.wplaty`, rodzaj `skladki_zus_platnika`); nie
  da się zestawić list, pozycja idzie do „nie sprawdzono”, a nie na zero;
- oba tory: złożenie JPK_V7M i wpłata VAT — wyłącznie za okresy, w których
  profil podatkowy (`podatki.profil`) mówi „czynny”.

Złożenie czyta się z widoku `v_zlozenie`, nie z tabeli `zlozenie`: tylko
widok widzi JPK wysłane przez program (`jpk_v7m_wysylka`), a
`zlozenia.model.czy_zlozono` czyta samą tabelę. Status `odrzucone` nie
jest złożeniem — dokument wrócił i obowiązek trwa.

Miesiąc po końcu działalności (`[dzialalnosc] data_zakonczenia`) nie ma składki zdrowotnej, składek społecznych
właściciela ani zaliczki, poza kwartalną zaliczką PIT za 3. miesiąc kwartału zakończenia. DRA zostaje tylko za
osobę z trwającą umową albo z tytułu wspólnika. Zaległa zaliczka z wcześniejszych miesięcy zostaje w liście.

Wpłata liczy się kwotą: zaległość jest wtedy, gdy suma wpłat ZA okres
(`podatki.wplaty.sumy_po_okresach`) jest mniejsza od kwoty należnej.
Kwota należna zero (zaliczka przy stracie, VAT przy nadwyżce naliczonego)
nie daje zaległości.

Zaliczka PIT (tor KPiR) jest wyjątkiem: liczy się narastająco, z progiem
(art. 44 ust. 15 ustawy o PIT, t.j. Dz.U. 2026 poz. 592, także dla
liniowca przez odesłanie do ust. 3f). Przy progu wpłacie podlega różnica
między PODATKIEM NALEŻNYM OD DOCHODU OD POCZĄTKU ROKU a sumą zaliczek
wpłaconych od początku roku, a nie sumą zaliczek należnych za poszczególne
miesiące. Obowiązek ustala się NA DZIEŃ TERMINU miesiąca m: różnica = podatek
narastająco do m (`zaliczka_narastajaco`) minus zaliczki wpłacone ZA okresy od
stycznia do m z datą wpłaty nie późniejszą niż termin m. Różnica do 1000 zł
włącznie: brak obowiązku. Powyżej wpłacie podlegała CAŁA różnica, nie
nadwyżka ponad próg. Wpłata po terminie nie cofa obowiązku, tylko zmniejsza
zaległość: niewpłacone za m = wymagalna kwota roku na termin m minus wszystkie wpłaty
za okresy do m z datą do dziś.
Na rok przypada JEDNA pozycja. Jej kwota to wymagalna kwota roku minus wpłaty zaliczek roku do dziś
i dopłata z zeznania. Wymagalna kwota to najwyższy podatek narastająco, który na termin minionego
miesiąca przekroczył próg (wtedy cały podatek narastająco na ten termin). Nie maleje: strata w późniejszym
miesiącu obniża podatek narastająco, ale nie cofa zaliczki, która minęła niezapłacona (art. 51 § 2 OP).
Każdy przyrost wymagalnej kwoty ma termin swojego miesiąca i od tego terminu liczą się odsetki; wpłaty
zdejmują najstarsze transze.
Pozycja istnieje, gdy jakiś miesiąc przekroczył próg i została kwota do zapłaty. Jej okres i termin to
pierwszy miesiąc roku, w którym próg przekroczono: stabilny identyfikator w Skrzynce.
Zeznanie złożone przed 15 lutego uznaje się za złożone 15 lutego (art. 45 ust. 1 ustawy o PIT), więc do tego dnia
zaliczki liczą się tak, jakby zeznania nie było.
Po złożeniu zeznania (art. 53a OP) są dwie osobne pozycje: odsetki od zaliczek niezapłaconych w terminie, liczone do dnia
złożenia (kwota 0, transze z terminami), oraz należność z zeznania (podatek roczny z pliku złożonego zeznania albo z
wyliczenia rocznego, minus wpłaty zaliczek, zaliczki płatników i małżonka (art. 45 ust. 4 pkt 1 ustawy o PIT) i dopłatę) z terminem
30.04 roku następnego i odsetkami od następnego dnia. Wyliczenie programu bez pliku nie obejmuje ulg, IKZE ani małżonka: gdy takie
dane są w programie, pozycja idzie do `nie_sprawdzono`, a nie do kwoty. Gdy podatku nie da się ustalić, zostają same niezapłacone
zaliczki z zastrzeżeniem w zdaniu. Wpłatę odsetek po złożeniu zeznania (rodzaj `odsetki_zaliczek_pit`) program liczy w pozycji
odsetek; wpłaty zaliczek po zeznaniu dzielą się proporcjonalnie (art. 55 § 2 OP).
Należność to obowiązek „Dopłata z zeznania” za okres RRRR-12. Liczy się za każdy rok ze złożonym zeznaniem, także gdy żaden
miesiąc nie przekroczył progu (wtedy zaliczki były zapłacone w terminie, a dopłata to różnica).
Za miesiąc zawieszony w całości zaliczka miesięczna nie ma; kwartalna pomijana jest tylko przy zawieszeniu całego kwartału
(art. 44 ust. 10 ustawy o PIT). Po `cfg.data_zakonczenia` nie wchodzą obowiązki właściciela (zaliczka PIT, składki właściciela,
JPK), poza zaliczką za kwartał w jego trzecim miesiącu przy wpłatach kwartalnych (bez składki zdrowotnej za miesiące po końcu).
DRA płatnika, PIT-4 i PIT-8AR liczą się od wypłaty (art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT).
Spółka kończy się wykreśleniem z KRS (`koniec_podmiotu`), nie datą zakończenia działalności: do wykreślenia ma swoje
obowiązki. Tę samą regułę stosuje Skrzynka.
Zaliczka za okres w roku późniejszym niż rok rozpoczęcia działalności
liczy się jak w pierwszym roku: `dane_zaliczki` przycina start do
stycznia roku okresu (art. 44 ust. 3f ustawy o PIT), więc narastająco
oznacza „podatek od początku roku”. Nazwa obowiązku zależy od formy
opodatkowania z profilu (liniowy — PIT-36L, skala — PIT-36); bez profilu
albo przy innej formie — neutralne „Zaliczka PIT”.

Zeznanie roczne za rok R (art. 45 ust. 1 ustawy o PIT, art. 21 ust. 2 pkt 2 ustawy
o ryczałcie; termin 30 kwietnia roku R+1, przesuwany na dzień roboczy jak inne
terminy): sprawdzane od roku 2026. Wzór (PIT-36L, PIT-36, PIT-28) to forma z profilu
na początek roku R. Zaległe po terminie, gdy w rejestrze złożeń nie ma wiersza
o rodzaju tego wzoru i okresie `RRRR` (dowolny kanał, status inny niż `odrzucone`).
Wysyłka na bramkę TESTOWĄ e-Deklaracji nie tworzy wiersza, więc zaległości nie
zdejmuje. Brak profilu daje wpis w `nie_sprawdzono`. Kwoty ani stawek rok nie wymaga,
więc brak modułu stawek nie zmienia tej pozycji (zaliczki tego roku idą osobno
do `nie_sprawdzono`).

## Czego ten moduł nie zgaduje (reguła twarda 5)

Gdy nie da się ustalić, czy obowiązek w ogóle istnieje (brak profilu
podatkowego na okres, wyliczenie kwoty należnej odmówiło), okres trafia
do `Zaleglosci.nie_sprawdzono` z powodem — nie do listy zaległości i nie
do milczenia.

Rozliczenie kwartalne (profil „czynny” z częstotliwością JPK „kwartalna”,
JPK_V7K): plik JPK_V7K jest obowiązkowy za KAŻDY miesiąc kwartału
(ewidencja; deklaracja kwartalna siedzi w pliku za ostatni miesiąc),
więc złożenie sprawdza się miesiąc po miesiącu jak przy V7M, tylko po
rodzaju `JPK_V7K` (art. 109 ust. 3c ustawy o VAT; termin ewidencji: 25. dnia
miesiąca NASTĘPUJĄCEGO po każdym miesiącu kwartału). Wpłata VAT jest JEDNA za
cały kwartał, do 25. dnia miesiąca po kwartale (art. 103 ust. 2 ustawy o VAT, Dz.U. 2026 poz. 1263): kwota z
P_51 deklaracji kwartalnej (`jpk.dane.zbierz_kwartal`) sprawdzana jest
za ostatni miesiąc kwartału; miesiące 1 i 2 wpłaty nie mają.

Ryczałt (forma „ryczalt” z profilu): składkę zdrowotną za każdy miesiąc i zaliczkę ryczałtu liczy
`uslugi.ryczalt` (`skladka_zdrowotna_miesiaca`, `zaliczka_miesiaca`, `zaliczka_kwartalna`), a sposób wpłat
rozstrzyga `wplaty_ryczaltu` z profilu. Przy wpłatach miesięcznych zaliczka jest za każdy miesiąc. Przy
kwartalnych jest JEDNA pozycja za kwartał, z terminem po kwartale z terminarza (okres to ostatni miesiąc
kwartału), a wpłata może wpaść na dowolny miesiąc kwartału. Zaliczka kwartalna w roku późniejszym niż rok
rozpoczęcia działalności wymaga kursu euro potwierdzonego na rok (art. 21 ust. 1b), czytanego z
`maly-podatnik kurs zapisz`: bez niego okres trafia do `nie_sprawdzono` z poleceniem zapisu kursu, a nie na zero.

Spółka: JPK_V7M i VAT, złożenie DRA i RCA za miesiące z osobami zgłoszonymi
(wyżej). Zaliczka CIT liczy się narastająco od początku roku podatkowego, tak jak
zaliczka PIT: na rok przypada jedna pozycja z kwotą z ostatniego miesiąca, którego
termin minął, a miesiące i próg bierze się z kartoteki podatkowej i z rejestru reguł.
Odnotowanie CIT-8 zmienia układ. Pozycja „Zaliczka CIT” niesie wtedy tylko odsetki od zaliczek niezapłaconych w terminie, liczone do dnia złożenia CIT-8 albo ostatniego dnia jego terminu, co wcześniej (art. 53a OP); bez złożenia do końca terminu, gdy już minął. Podatek z zeznania idzie do osobnej pozycji „Dopłata CIT-8” za miesiąc końca okresu obrotowego: podatek minus zaliczki i dopłaty już wpłacone, z terminem CIT-8 (art. 27 ust. 1 ustawy o CIT, od dnia bilansowego okresu). Od tego terminu biegną odsetki od dopłaty, więc te same dni nie liczą się dwa razy. Wpłaty zaliczek z datą po dniu odsetek dzielą się na odsetki i zaległość (art. 55 § 2 OP); wpłata „odsetki od zaliczek CIT” zdejmuje tylko pozycję odsetek.

Ryczałt z wpłatami kwartalnymi: zaliczkę za kwartał liczy `uslugi.ryczalt.zaliczka_kwartalna`, także za kwartał
zakończenia działalności. Właściciel nie ma DRA za miesiąc po końcu działalności, bo po końcu nie ma składek za ten miesiąc.

Odsetki za zwłokę (`Zaleglosc.odsetki`) liczy ten sam moduł od każdej pozycji z
kwotą: od dnia po terminie do dziś, według stawki z dnia. Składki mają próg z 1%
minimalnego wynagrodzenia, podatki trójkrotność opłaty za polecenie."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import KonfiguracjaError, KpirError, KsiegiError, NieprawidloweDaneError, PodatkiError, nazwa_bledu
from eliczydlo.core import odczyt, pamiec_odczytu
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import odsetki as podatki_odsetki
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import pit36_dane, pit36_roczny, pit36_ulgi, pit36l_roczny, pit37, zeznanie_plik
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul, wplaty
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje
from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import maly_podatnik as uslugi_maly_podatnik
from eliczydlo.uslugi import okres_dzialalnosci as uslugi_okres_dzialalnosci
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.zus import kedu
from eliczydlo.zlozenia.model import (
    WARUNEK_CIT8,
    WARUNEK_DRA,
    WARUNEK_JPK,
    WARUNEK_JPK_V7K,
    WARUNEK_PIT28,
    WARUNEK_PIT36,
    WARUNEK_PIT36L,
    data_zlozenia_warunkiem,
    daty_zlozen_warunkiem,
    zlozono_warunkiem,
)

__all__ = [
    "OBOWIAZEK_SKLADKA_ZDROWOTNA",
    "Zaleglosc",
    "Zaleglosci",
    "kolejne_okresy_bez_jpk",
    "koniec_podmiotu",
    "odsetki_z_mnoznikiem",
    "okres_po_koncu",
    "zaleglosci",
]


@dataclass(frozen=True)
class Zaleglosc:
    """Jeden obowiązek po terminie."""

    #: 'ZUS DRA', 'Składka zdrowotna', 'Zaliczka PIT-36L' (albo 'Zaliczka PIT (PIT-36)', 'Zaliczka PIT'), 'Zeznanie PIT-36L' (albo 'Zeznanie PIT-36', 'Zeznanie PIT-28'), 'JPK_V7M', 'VAT'.
    obowiazek: str
    #: 'złożenie' albo 'wpłata' — czego w bazie brakuje.
    czego_brak: str
    #: Okres 'RRRR-MM' (dla zeznania rocznego 'RRRR'), ZA który obowiązek przypada.
    okres: str
    #: Termin efektywny (po przesunięciu na dzień roboczy).
    termin: date
    termin_ustawowy: date
    dni_po_terminie: int
    #: Brakująca kwota wpłaty; `None` przy braku złożenia.
    brakuje: Decimal | None
    #: Jedno zdanie po polsku, gotowe do pokazania.
    zdanie: str
    #: Polecenie, które zdejmuje pozycję, gdy obowiązek wykonano poza
    #: programem.
    naprawa: str
    #: Odsetki za zwłokę od `brakuje` do dnia obliczenia. `None`, gdy pozycja nie
    #: ma kwoty, albo gdy nie da się ich policzyć (wtedy `odsetki_odmowa`).
    odsetki: Decimal | None = None
    #: Powód odmowy odsetek (brak stawki albo progu), `None`, gdy odsetek nie ma
    #: do czego liczyć. Zaległość zostaje: brakuje jest tylko odsetek.
    odsetki_odmowa: str | None = None
    #: Dzień, po którym zobowiązanie przedawnia się (art. 70 § 1 OP; składki art. 24 ust. 4 SUS).
    przedawnienie: date | None = None
    #: Transze zaliczki PIT: (termin, kwota), od najstarszej. Odsetki każdej liczą się od jej własnego
    #: terminu (art. 53 § 4 OP). Pusta: cała `brakuje` od `termin`.
    transze: tuple[tuple[date, Decimal], ...] = ()
    #: Dzień, do którego liczą się odsetki (art. 53a OP: złożenie zeznania albo ostatni dzień jego terminu).
    #: `None`: do dnia obliczenia.
    odsetki_do: date | None = None
    #: Część `brakuje` dopłaty z zeznania, która jest niezapłaconą zaliczką PIT (art. 53a OP). Układ zaliczkowy
    #: zdejmuje z dopłaty najwyżej tę część. 0: pozycja bez zaliczki w należności.
    zaliczkowa: Decimal = Decimal("0")
    #: Odsetki od zaliczek już pokryte wpłatą zaliczki po złożeniu zeznania (art. 53a OP). Zdejmowane z `odsetki`.
    odsetki_zaplacone: Decimal = Decimal("0")


@dataclass(frozen=True)
class Nieustalone:
    """Okres, dla którego program nie umiał rozstrzygnąć, czy obowiązek
    istnieje."""

    okres: str
    #: Stała nazwa źródła ('JPK_V7M', 'wpłata VAT', ...) — klucz
    #: identyfikatora pozycji; w odróżnieniu od `powod` nie zmienia się
    #: między biegami.
    obowiazek: str
    #: Pełne zdanie dla użytkownika (zaczyna się od `obowiazek`).
    powod: str


@dataclass(frozen=True)
class Zaleglosci:
    na_dzien: date
    #: Posortowane: termin rosnąco, potem obowiązek.
    pozycje: tuple[Zaleglosc, ...]
    #: Okresy, dla których program nie umiał rozstrzygnąć, czy obowiązek
    #: istnieje. Ekran MUSI to pokazać.
    nie_sprawdzono: tuple[Nieustalone, ...]




#: Próg wpłaty zaliczki: art. 44 ust. 15 ustawy o PIT (t.j. Dz.U. 2026 poz.
#: 592) — różnica do 1000 zł włącznie nie musi
#: być wpłacona, powyżej wpłacie podlega cała różnica. Próg dotyczy zaliczek
#: z ust. 3 i 3f–3h; uproszczone (ust. 6b–6j) go nie mają.
_PROG_ZALICZKI_PIT = Decimal("1000")

#: Nazwa obowiązku składki zdrowotnej w `Zaleglosc.obowiazek`. Prognoza
#: rozpoznaje po niej zaległą składkę: stoi poza sumą, z własną linią.
OBOWIAZEK_SKLADKA_ZDROWOTNA = "Składka zdrowotna"
#: Obowiązki, od których odsetki mają próg z 1% minimalnego wynagrodzenia (art. 23
#: ust. 1a ustawy o SUS), a nie próg z art. 54 § 1 pkt 5 Ordynacji.
_OBOWIAZKI_SKLADKOWE = frozenset(
    {"ZUS DRA", OBOWIAZEK_SKLADKA_ZDROWOTNA, uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA}
)


def czy_skladkowy(obowiazek: str) -> bool:
    """Czy obowiązek to składka ZUS albo zdrowotna: od niej odsetki mają próg z 1 % minimalnego wynagrodzenia."""
    return obowiazek in _OBOWIAZKI_SKLADKOWE

#: Pierwszy rok zeznania, za który moduł sprawdza złożenie PIT-36L.
#: Wcześniej program nie przygotowywał zeznania.
_PIERWSZY_ROK_ZEZNANIA_PIT36L = 2026

#: Złożenie zeznania rocznego czyta się z rejestru po rodzaju wzoru danej formy.
_WARUNEK_ZEZNANIA: dict[str, str] = {
    "liniowy": WARUNEK_PIT36L,
    "skala": WARUNEK_PIT36,
    "ryczalt": WARUNEK_PIT28,
}


#: Zeznania, przy których program zapisuje podatek z pliku (`podatki.zeznanie_plik`). PIT-28 takiego zapisu nie ma.
_ZEZNANIE_Z_PODATKIEM: dict[str, str] = {"liniowy": "PIT-36L", "skala": "PIT-36"}


def _wplacono(conn: sqlite3.Connection, rodzaj: str, okres: str) -> Decimal:
    return wplaty.sumy_po_okresach(conn, rodzaj=rodzaj, rok=int(okres[:4])).get(
        okres, Decimal("0")
    )


def koniec_podmiotu(cfg: Konfiguracja, conn: sqlite3.Connection) -> date | None:
    """Ostatni dzień, w którym podmiot jeszcze istnieje, albo `None`, gdy nie ma takiej daty. Jedna reguła dla
    zaległości i Skrzynki.

    Spółka: wykreślenie z KRS wpisane jako zdarzenie `wykreslenie`, nie data zakończenia działalności, bo spółka
    istnieje do wykreślenia. JDG: `koniec_jdg` (config i wpis przekształcenia). Rozjazd tych dat nic nie tnie: wtedy
    `None`, a powód zgłasza `rozjazd_konca_podmiotu`. Okresy i pozycje po tym dniu nie powstają; to, co przypada do
    tego dnia włącznie, zostaje."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return max((z.data for z in uslugi_zdarzenia.odczytaj(conn, "wykreslenie")), default=None)
    try:
        return uslugi_okres_dzialalnosci.koniec_jdg(cfg, conn)
    except KpirError:
        return None


def rozjazd_konca_podmiotu(cfg: Konfiguracja, conn: sqlite3.Connection) -> Nieustalone | None:
    """Pozycja „nie sprawdzono” za rozjazd daty końca JDG (config a wpis przekształcenia), albo `None`, gdy daty się
    zgadzają albo to spółka."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return None
    try:
        uslugi_okres_dzialalnosci.koniec_jdg(cfg, conn)
    except KpirError as blad:
        okres = cfg.data_zakonczenia.strftime("%Y-%m") if cfg.data_zakonczenia is not None else ""
        return Nieustalone(
            okres,
            "Koniec działalności",
            f"Koniec działalności: {nazwa_bledu(blad)}: {blad}. Zaległości po tej dacie nie są cięte, dopóki daty się nie zgadzają. "
            "ZWUA właściciela (wyrejestrowanie) też nie jest sprawdzane, dopóki daty się nie zgadzają.",
        )
    return None


def okres_po_koncu(okres: str, koniec: date | None) -> bool:
    """Czy miesiąc `RRRR-MM` zaczyna się po dniu `koniec`. Miesiąc, w którym podmiot jeszcze
    istniał (także ostatni, niepełny), po koniec nie wypada."""
    return koniec is not None and okres > f"{koniec:%Y-%m}"


def _wystapienia_do_zakonczenia(
    od: date, do: date, regula: tuple[str, str], koniec: date | None
) -> list[tuple[str, terminarz_model.Termin]]:
    """`terminarz_model.wystapienia` bez okresów po końcu podmiotu: ich termin nie wchodzi do pętli."""
    return [
        (okres, termin)
        for okres, termin in terminarz_model.wystapienia(od, do, regula)
        if not okres_po_koncu(okres, koniec)
    ]


@dataclass(frozen=True)
class _PodatekZeznania:
    """Podatek należny z zeznania rocznego i suma zaliczek, których podatnik nie wpłacał (art. 45 ust. 4 pkt 1 ustawy o PIT)."""

    podatek: Decimal
    #: Zaliczki pobrane przez płatników (PIT-11) i zaliczka małżonka. Należność je odejmuje obok wpłat podatnika.
    zaliczki_nie_przez_podatnika: Decimal
    #: `True`: podatek z pliku zeznania zapisanego przez program. `False`: wyliczenie programu, nie kwota z zeznania.
    z_pliku: bool


def _podzial_wplat_po_zeznaniu(
    wplaty_po: list[tuple[date, Decimal]], zaleglosc: Decimal, odsetki: Decimal
) -> tuple[Decimal, Decimal]:
    """Art. 55 § 2 OP: wpłata, która nie pokrywa zaległości z odsetkami, dzieli się proporcjonalnie, w stosunku zaległości do
    odsetek z dnia wpłaty. Wpłaty idą po kolei dat, a każda zmniejsza zaległość i odsetki o swoją część. Zwraca odsetki
    pokryte tymi wpłatami i zaległość, która zostaje. Wpłata ponad zaległość i odsetki wchodzi do należności, więc tu się
    nie liczy."""
    pokryte = Decimal("0")
    for _dzien, kwota in sorted(wplaty_po):
        razem = zaleglosc + odsetki
        if kwota <= 0 or razem <= 0:
            continue
        na_odsetki = min((kwota * odsetki / razem).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), odsetki)
        na_zaleglosc = min(kwota - na_odsetki, zaleglosc)
        odsetki -= na_odsetki
        pokryte += na_odsetki
        zaleglosc -= na_zaleglosc
    return pokryte, zaleglosc


def _podatek_z_zeznania(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, forma: str | None) -> _PodatekZeznania:
    """Podatek należny za `rok` i zaliczki nie wpłacane przez podatnika, z których liczy się należność po złożeniu
    zeznania. Najpierw plik złożonego zeznania zapisany przez program (podatek z migracji 0305, zaliczki płatników
    i małżonka z migracji 0483). Bez takiego pliku wyliczenie roczne PIT-36L albo PIT-36 właściwe dla formy. To
    wyliczenie nie obejmuje ulg, IKZE ani małżonka, więc gdy takie dane są w programie, odmawia z powodem, a nie podaje
    kwoty. Ryczałt (PIT-28) nie ma tu wyliczenia podatku należnego: odmowa, nie zero."""
    rodzaj = _ZEZNANIE_Z_PODATKIEM.get(forma or "")
    if rodzaj is None:
        raise PodatkiError(
            f"za {rok} nie ma wyliczenia podatku należnego dla formy {forma!r}",
            kod="podatki.brak_wyliczenia_zeznania",
        )
    zlozony = zeznanie_plik.zobowiazanie_zlozonego(conn, rodzaj=rodzaj, rok=rok)
    if zlozony is not None:
        if zlozony.zaliczki_nie_przez_podatnika is None:
            # Plik sprzed migracji 0483 nie zapisał sumy zaliczek płatników i małżonka. Program nie wie, czy ich nie ma, więc
            # nie podaje należności: zero by ją zaniżyło, a zeznanie mogło mieć PIT-11.
            raise PodatkiError(
                f"plik zeznania za {rok} zapisano przed sumą zaliczek płatników i małżonka: program nie wie, czy "
                "trzeba je odjąć, więc nie poda należności. Wygeneruj ten sam plik zeznania jeszcze raz, bez składania go w urzędzie: program dopisze tę sumę",
                kod="podatki.zeznanie_bez_sumy_zaliczek",
            )
        return _PodatekZeznania(
            podatek=zlozony.podatek, zaliczki_nie_przez_podatnika=zlozony.zaliczki_nie_przez_podatnika, z_pliku=True
        )
    ulgi = pit36_ulgi.wczytaj(conn, rok)
    powody = []
    if pit36_dane.jest_malzonek(conn, rok):
        powody.append("małżonek")
    if ulgi.dzieci or ulgi.ikze or ulgi.darowizny or ulgi.internet is not None:
        powody.append("ulgi")
    # PIT-36L czyta same wpisane informacje, bez `pit37.skladnik_skali`: odmowa za brak PIT-11 przy zbiegu tytułów
    # dotyczy skali, bo dochód z etatu nie wchodzi do podstawy liniowej.
    if rodzaj == "PIT-36L" and any(
        informacja.dochod != informacja.skladki_spoleczne or informacja.zaliczka != Decimal("0")
        for informacja in pit37.informacje_roku(conn, rok)
    ):
        powody.append("PIT-11 (wyliczenie liniowe go nie obejmuje)")
    if powody:
        raise PodatkiError(
            f"za {rok} w programie są: {', '.join(powody)}. Wyliczenie roczne programu tego nie obejmuje, więc nie "
            "zastępuje zeznania. Podatek z zeznania trzeba znać z pliku zapisanego przez program.",
            kod="podatki.zeznanie_wyliczenie_nieobejmuje",
        )
    if rodzaj == "PIT-36L":
        liniowy = pit36l_roczny.wylicz(
            conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
        )
        return _PodatekZeznania(
            podatek=liniowy.podatek_nalezny_roczny, zaliczki_nie_przez_podatnika=Decimal("0"), z_pliku=False
        )
    skala = pit36_roczny.wylicz(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )
    # PIT-11 wchodzi do wyliczenia skali (`pit36_roczny`), więc jego zaliczki odejmują się od podatku tutaj.
    return _PodatekZeznania(
        podatek=skala.podatek_nalezny_roczny, zaliczki_nie_przez_podatnika=skala.zaliczki_z_pracy, z_pliku=False
    )


#: Polecenie pod pozycją „ZUS DRA / złożenie” za DRA właściciela bez płatnika.
_POLECENIE_ZLOZENIA_WLASCICIELA = (
    "python -m eliczydlo zlozenia dodaj --kanal zus_dra --rodzaj 'ZUS DRA' --okres {okres} "
    "--zlozono <data z potwierdzenia>"
)
#: Polecenie za miesiąc, w którym kartoteka ma kogo zgłosić: tylko ono sprawdza SHA-256 i ujmuje V.02.
_POLECENIE_ZLOZENIA_PLATNIKA = (
    "python -m eliczydlo zus dra-rca-kedu-zlozenie --okres {okres} --zlozono <data z potwierdzenia> "
    "--sha256 <SHA-256 z wydruku zus dra-rca-kedu>"
)


def _polecenie_zlozenia_dra(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str:
    """DRA płatnika za `okres` składa się przez `zus dra-rca-kedu-zlozenie`, bo tylko ono sprawdza SHA-256 i ujmuje V.02.
    Tak jest, gdy płatnik ma osoby zgłoszone (`zlozenia dodaj` odmawia, `uslugi.zus.sprawdz_dra_wlasciciela`) oraz w miesiącu
    wakacji składkowych: tam plik DRA niesie dwa raporty RCA i jest plikiem płatnika. Reszta to DRA właściciela."""
    if place_kartoteka.czy_platnik_skladek(conn, okres):
        return _POLECENIE_ZLOZENIA_PLATNIKA.format(okres=okres)
    try:
        wakacje = uslugi_zus.wakacje_wlasciciela(cfg, conn, okres)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        # Bez ustalonego trybu składek nie wiadomo, którą drogą DRA idzie: pozycja niesie powód, zamiast zgadywać drogę.
        return str(blad)
    if wakacje:
        return _POLECENIE_ZLOZENIA_PLATNIKA.format(okres=okres)
    return _POLECENIE_ZLOZENIA_WLASCICIELA.format(okres=okres)


def _pozycja(
    obowiazek: str,
    czego_brak: str,
    okres: str,
    termin: terminarz_model.Termin,
    dzisiaj: date,
    naprawa: str,
    brakuje: Decimal | None = None,
    dopisek: str = "",
) -> Zaleglosc:
    dni = (dzisiaj - termin.data).days
    if brakuje is None:
        zdanie = (
            f"{obowiazek} za {okres}: brak złożenia w rejestrze, termin "
            f"{termin.data.strftime('%d.%m.%Y')} minął {dni} dni temu."
        )
    else:
        zdanie = (
            f"{obowiazek} za {okres}: w ewidencji wpłat brakuje "
            f"{formatuj_kwote(brakuje)} zł, termin "
            f"{termin.data.strftime('%d.%m.%Y')} minął {dni} dni temu."
        )
    if dopisek:
        zdanie = f"{zdanie} {dopisek}"
    return Zaleglosc(
        obowiazek=obowiazek,
        czego_brak=czego_brak,
        okres=okres,
        termin=termin.data,
        termin_ustawowy=termin.data_ustawowa,
        dni_po_terminie=dni,
        brakuje=brakuje,
        zdanie=zdanie,
        naprawa=naprawa,
    )


def _wplacono_zaliczek_do_dnia(conn: sqlite3.Connection, okres: str, do_dnia: date) -> Decimal:
    """Zaliczki PIT wpłacone ZA okresy od stycznia roku `okres` do `okres`,
    z datą wpłaty nie późniejszą niż `do_dnia`."""
    return wplaty.suma_zaplacona_za_okresy_do(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        rok=int(okres[:4]),
        do_miesiaca=okres,
        do_dnia=do_dnia,
    )


def _forma_opodatkowania(
    conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> str | None:
    """Forma opodatkowania z profilu na pierwszy dzień okresu; `None`, gdy
    profilu brak."""
    try:
        return podatki_profil.obowiazujacy(
            conn, podatki_profil.dni_okresu(okres, od_dzialalnosci)[0]
        ).forma_opodatkowania
    except PodatkiError:
        return None


def _nazwa_zaliczki(conn: sqlite3.Connection, okres: str, od_dzialalnosci: date) -> str:
    """Nazwa obowiązku zaliczki wg formy opodatkowania z profilu na pierwszy
    dzień okresu (`terminarz.model.opis_formy`). Bez profilu program nie zgaduje:
    neutralne „Zaliczka PIT”."""
    forma = _forma_opodatkowania(conn, okres, od_dzialalnosci)
    if forma is None:
        return "Zaliczka PIT"
    return terminarz_model.opis_formy(forma).zaliczka


def _naprawa_wplaty(rodzaj: str, okres: str) -> str:
    return (
        f"python -m eliczydlo podatki wplata dodaj --rodzaj {rodzaj} "
        f"--okres {okres} --data <dzień obciążenia rachunku> --kwota <kwota>"
    )


def _okna_naliczania(zaleglosc: Zaleglosc, dzisiaj: date) -> list[rejestr_regul.Regula]:
    """Okna stawki, które naliczanie przecina we wszystkich transzach, od najstarszego wejścia."""
    terminy = [termin for termin, _kwota in zaleglosc.transze] if zaleglosc.transze else [zaleglosc.termin]
    okna: dict[date, rejestr_regul.Regula] = {}
    for termin in terminy:
        for regula, _dni in podatki_odsetki.okna_za_dni(termin, dzisiaj):
            okna.setdefault(regula.obowiazuje_od, regula)
    return [okna[dzien] for dzien in sorted(okna)]


def _stawka_tekst(regula: rejestr_regul.Regula) -> str:
    return f"{regula.wartosc * 100:.2f}".replace(".", ",")


def _opis_stawek(okna: list[rejestr_regul.Regula]) -> str:
    """Stawki, przez które przechodzi naliczanie, z dniem wejścia każdej. Jedno okno to zdanie z obwieszczenia;
    przejście przez zmianę wymienia wszystkie, bo kwota liczy się z każdego okna osobno."""
    if len(okna) == 1:
        return f"Stawka {_stawka_tekst(okna[0])} % od {okna[0].obowiazuje_od:%d.%m.%Y} (obwieszczenie MF)."
    czesci = "; ".join(f"{_stawka_tekst(r)} % od {r.obowiazuje_od:%d.%m.%Y}" for r in okna)
    return f"Stawki za kolejne okresy (obwieszczenia MF): {czesci}."


def _zdejmij_najstarsze(
    transze: tuple[tuple[date, Decimal], ...], wplacono: Decimal
) -> tuple[tuple[date, Decimal], ...]:
    """Wpłata zdejmuje najstarsze transze pierwsze. Zostają te, których nie pokryła; ich suma to
    należność po wpłacie, a każda ma swój termin, od którego liczą się odsetki."""
    zostaw: list[tuple[date, Decimal]] = []
    do_zdjecia = wplacono
    for termin, kwota in transze:
        zdjete = min(kwota, do_zdjecia) if do_zdjecia > 0 else Decimal("0")
        do_zdjecia -= zdjete
        if kwota - zdjete > 0:
            zostaw.append((termin, kwota - zdjete))
    return tuple(zostaw)


def _zostalo_w_transzach(transze: list[tuple[date, Decimal]], wplacono: Decimal) -> Decimal:
    """Suma transz, których nie pokryły wpłaty: wpłata zdejmuje najstarsze transze pierwsze."""
    return sum((kwota for _termin, kwota in _zdejmij_najstarsze(tuple(transze), wplacono)), Decimal("0"))


def _odsetki(zaleglosc: Zaleglosc, dzisiaj: date, mnoznik: Decimal = Decimal("1")) -> Decimal:
    """Odsetki za zwłokę od niewpłaconej kwoty do `dzisiaj`.

    Narastają od dnia następującego po terminie (art. 53 § 4 OP), więc
    liczy się każdy dzień z osobna (`termin`, `dzisiaj`]: stawka z dnia
    (art. 56 § 1 OP) razy kwota, suma po dniach / 365. Wynik zaokrąglony do
    pełnych złotych (art. 63 § 1 OP). Odsetki nie są naliczane, gdy nie
    przekraczają progu: dla składek 1% minimalnego wynagrodzenia, dla podatków
    trójkrotności opłaty za polecenie (art. 54 § 1 pkt 5 OP). Brak stawki albo
    progu to `PodatkiError`, czyli odmowa, nie zero.
    """
    # Pozycja odsetkowa (zaliczki do dnia złożenia zeznania) ma `brakuje` 0 i własne transze; zwykła ma kwotę z terminem.
    if zaleglosc.transze:
        transze = zaleglosc.transze
    elif zaleglosc.brakuje is not None and zaleglosc.brakuje > 0:
        transze = ((zaleglosc.termin, zaleglosc.brakuje),)
    else:
        return Decimal("0")
    return podatki_odsetki.odsetki_od_transz(
        transze, dzisiaj, mnoznik=mnoznik, skladki=zaleglosc.obowiazek in _OBOWIAZKI_SKLADKOWE
    )


def odsetki_z_mnoznikiem(zaleglosc: Zaleglosc, dzisiaj: date, mnoznik: Decimal) -> Decimal:
    """Odsetki pozycji do dnia obliczenia z mnożnikiem stawki, bez odsetek już zapłaconych. Nie liczy dalej
    niż `odsetki_do`, a wynik nie jest ujemny."""
    do_dnia = dzisiaj if zaleglosc.odsetki_do is None else min(zaleglosc.odsetki_do, dzisiaj)
    return max(_odsetki(zaleglosc, do_dnia, mnoznik) - zaleglosc.odsetki_zaplacone, Decimal("0"))


def kolejne_okresy_bez_jpk(zaleglosci: Zaleglosci, obowiazek: str, okres: str) -> tuple[int, bool]:
    """Długość nieprzerwanego ciągu okresów bez złożonego JPK obowiązku `obowiazek`, który zawiera `okres`, oraz
    czy wynik to dopiero „co najmniej” (przylega okres, którego program nie zna).

    JPK_V7M liczy miesiące. JPK_V7K liczy kwartały z deklaracją: bierze tylko złożenia za ostatni miesiąc kwartału, bo
    ewidencja miesięczna nie tworzy okresu kwartałowego. Gdy `okres` nie ma braku, wynik to `(0, False)`."""
    kwartalny = obowiazek == "JPK_V7K"

    def liczy_sie(miesiac: str) -> bool:
        return not kwartalny or int(miesiac[5:7]) % 3 == 0

    bez_jpk = {
        _indeks_okresu(z.okres, kwartalny)
        for z in zaleglosci.pozycje
        if z.obowiazek == obowiazek and z.czego_brak == "złożenie" and liczy_sie(z.okres)
    }
    nieznane = {
        _indeks_okresu(n.okres, kwartalny)
        for n in zaleglosci.nie_sprawdzono
        if n.obowiazek in ("JPK_V7M", "JPK_V7K") and liczy_sie(n.okres)
    }
    srodek = _indeks_okresu(okres, kwartalny)
    if srodek not in bez_jpk:
        return 0, False
    poczatek, koniec = srodek, srodek
    niepewna = False
    while True:
        if poczatek - 1 in bez_jpk:
            poczatek -= 1
            continue
        niepewna = niepewna or poczatek - 1 in nieznane
        break
    while True:
        if koniec + 1 in bez_jpk:
            koniec += 1
            continue
        niepewna = niepewna or koniec + 1 in nieznane
        break
    return koniec - poczatek + 1, niepewna


def _indeks_miesiaca(okres: str) -> int:
    """Miesiące od roku zero, żeby sąsiednie miesiące różniły się o 1, także przy zmianie roku."""
    return int(okres[:4]) * 12 + int(okres[5:7])


def _indeks_okresu(okres: str, kwartalny: bool) -> int:
    """Indeks miesiąca (V7M) albo kwartału (V7K) od roku zero: sąsiednie okresy różnią się o 1."""
    if not kwartalny:
        return _indeks_miesiaca(okres)
    return int(okres[:4]) * 4 + (int(okres[5:7]) - 1) // 3


def _z_odsetkami(zaleglosc: Zaleglosc, dzisiaj: date) -> Zaleglosc:
    """Dopisuje odsetki do pozycji. Brak stawki albo progu nie zeruje kwoty
    zaległości i nie wstawia pozycji do `nie_sprawdzono`: zaległość istnieje, brakuje
    tylko odsetek, więc odmowa idzie w zdaniu i w `odsetki_odmowa`."""
    if zaleglosc.brakuje is None:
        return zaleglosc
    do_dnia = dzisiaj if zaleglosc.odsetki_do is None else min(zaleglosc.odsetki_do, dzisiaj)
    try:
        odsetki = odsetki_z_mnoznikiem(zaleglosc, dzisiaj, Decimal("1"))
    except PodatkiError as blad:
        return replace(
            zaleglosc,
            odsetki_odmowa=f"{nazwa_bledu(blad)}: {blad}",
            zdanie=(
                f"{zaleglosc.zdanie} Odsetek za zwłokę program nie liczy: {blad}"
            ),
        )
    if odsetki == 0:
        return replace(zaleglosc, odsetki=odsetki)
    # Każde okno stawki, przez które przechodzi naliczanie, z dniem wejścia: zmiana stopy lombardowej NBP działa
    # od dnia zmiany (art. 56c OP), a kwota jest sumą dni z każdego okna, więc komunikat wymienia wszystkie okna.
    okna = _okna_naliczania(zaleglosc, do_dnia)
    return replace(
        zaleglosc,
        odsetki=odsetki,
        zdanie=(
            f"{zaleglosc.zdanie} {_opis_stawek(okna)} "
            "Stopa lombardowa NBP zmienia stawkę od dnia swojej zmiany; "
            "program jej nie zna, dopóki nie ma nowego obwieszczenia. "
            f"Odsetki za zwłokę do {do_dnia:%d.%m.%Y}: {formatuj_kwote(odsetki)} zł."
        ),
    )


def _pasuje_do_decyzji(zobowiazanie: str, zaleglosc: Zaleglosc) -> bool:
    """Czy pozycja wpłaty jest tym zobowiązaniem, które dokument rozkłada na raty."""
    if zaleglosc.czego_brak != "wpłata":
        return False
    if zobowiazanie == "vat":
        return zaleglosc.obowiazek in ("VAT", "VAT (kwartał)")
    if zobowiazanie == "zaliczka-pit":
        if zaleglosc.obowiazek == uslugi_decyzje.NAZWY_ZOBOWIAZAN["doplata-zeznania"]:
            # Po złożeniu zeznania niezapłacona zaliczka siedzi w należności z zeznania (jej część `zaliczkowa`).
            return zaleglosc.zaliczkowa > 0
        # Zaliczka PIT-4 to podatek pobrany pracownikom, osobne zobowiązanie płatnika.
        # Zaliczka ryczałtu ma własną nazwę z terminarza, więc pasuje do decyzji zaliczki PIT osobno.
        if zaleglosc.obowiazek == terminarz_model.opis_formy("ryczalt").zaliczka:
            return True
        return zaleglosc.obowiazek.startswith("Zaliczka PIT") and zaleglosc.obowiazek != "Zaliczka PIT-4"
    if zobowiazanie == "zus-dra":
        # Składki właściciela poza DRA to też należność na rachunek składkowy ZUS.
        return zaleglosc.obowiazek in ("ZUS DRA", uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA)
    return zaleglosc.obowiazek == uslugi_decyzje.NAZWY_ZOBOWIAZAN[zobowiazanie]


def _miesiac_terminu_decyzji(conn: sqlite3.Connection, decyzja: uslugi_decyzje.DecyzjaOrganu) -> str:
    """Miesiąc, od którego liczy się termin zaległej raty. Zaliczka CIT kwartalna płacona jest za kwartał, więc
    termin to 20. dnia po ostatnim miesiącu kwartału (art. 25 ust. 1c CIT). Miesięczna i pozostałe zobowiązania
    mają termin od miesiąca decyzji. Brak okresu obrotowego dla miesiąca decyzji to odmowa z kartą, nie zgadywanie."""
    if decyzja.zobowiazanie != "zaliczka-cit":
        return decyzja.okres
    okres = ksiegi_model.okres_dla_daty(conn, _pierwszy_dzien(decyzja.okres))
    if okres is None or uslugi_cit.czestotliwosc_zaliczek(conn, okres_id=okres.id) != "kwartalna":
        return decyzja.okres
    return zaliczki_sposob.miesiac_3_kwartalu(_pierwszy_dzien(decyzja.okres))


def _pierwszy_dzien(okres: str) -> date:
    return date(int(okres[:4]), int(okres[5:7]), 1)


def _koniec_okresu_decyzji(conn: sqlite3.Connection, decyzja: uslugi_decyzje.DecyzjaOrganu) -> date:
    """Koniec okresu obrotowego, do którego należy miesiąc decyzji zaliczki CIT. Od niego liczy się CIT-8 (art. 53a OP)."""
    okres = ksiegi_model.okres_dla_daty(conn, _pierwszy_dzien(decyzja.okres))
    if okres is None:
        raise KsiegiError(
            f"Miesiąc {decyzja.okres} nie należy do żadnego okresu obrotowego, więc nie wiadomo, do kiedy liczyć odsetki.",
            kod="decyzja.okres_bez_okresu",
        )
    return okres.data_do


def _pozycje_rat(
    conn: sqlite3.Connection, decyzja: uslugi_decyzje.DecyzjaOrganu, dzisiaj: date
) -> list[Zaleglosc]:
    """Zaległe raty decyzji, już po przesunięciu zobowiązania na raty. Pozycja to rata,
    a nie cała kwota dokumentu.

    Podatek i zaległość (art. 49 § 2 OP): niezapłacona rata po swoim terminie wygasa
    w tej części, a jej termin staje się terminem z art. 47 § 1–3 OP. Podatki samoobliczane
    (VAT, zaliczka PIT, dopłata z zeznania) mają termin z § 3, czyli ustawowy termin za okres
    decyzji, niezależnie od doręczenia. Składki (art. 29 ust. 3 SUS): pierwsza zaległa rata czyni wymagalną
    resztę umowy, więc pozycja obejmuje wszystkie niezapłacone raty od tej."""
    nazwa = uslugi_decyzje.NAZWY_ZOBOWIAZAN[decyzja.zobowiazanie]
    niezaplacone = [r for r in decyzja.raty if r.pozostalo > 0]
    dodatek_naprawy = (
        f"python -m eliczydlo podatki decyzja zaplac --id {decyzja.id} --rata "
        "{nr} --data <dzień wpłaty> --kwota <kwota>"
    )
    if decyzja.rodzaj == "skladka":
        pierwsza = next((r for r in niezaplacone if r.termin < dzisiaj), None)
        if pierwsza is None:
            return []
        reszta = [r for r in niezaplacone if r.nr >= pierwsza.nr]
        brakuje = sum((r.pozostalo for r in reszta), Decimal("0"))
        pozycja = Zaleglosc(
            obowiazek=nazwa,
            czego_brak=f"wpłata rat od {pierwsza.nr} decyzji {decyzja.id}",
            okres=decyzja.okres,
            termin=pierwsza.termin,
            termin_ustawowy=pierwsza.termin_podany,
            dni_po_terminie=(dzisiaj - pierwsza.termin).days,
            brakuje=brakuje,
            zdanie=(
                f"{nazwa} za {decyzja.okres}: rata {pierwsza.nr} z umowy z "
                f"{decyzja.data_decyzji:%d.%m.%Y} nie zapłacona do {pierwsza.termin:%d.%m.%Y}, "
                f"więc reszta ({len(reszta)} rat) jest wymagalna od razu (art. 29 ust. 3 SUS)."
            ),
            naprawa=dodatek_naprawy.replace("{nr}", str(pierwsza.nr)),
        )
        return [_z_odsetkami(pozycja, dzisiaj)]
    pozycje: list[Zaleglosc] = []
    okres_terminu = _miesiac_terminu_decyzji(conn, decyzja)
    for rata in niezaplacone:
        if rata.termin >= dzisiaj:
            continue
        termin_zaleglosci = _termin_art_47_par_3(decyzja.zobowiazanie, okres_terminu)
        if termin_zaleglosci >= dzisiaj:
            continue
        pozycja = Zaleglosc(
            obowiazek=nazwa,
            czego_brak=f"wpłata raty {rata.nr} decyzji {decyzja.id}",
            okres=decyzja.okres,
            termin=termin_zaleglosci,
            termin_ustawowy=rata.termin_podany,
            dni_po_terminie=(dzisiaj - termin_zaleglosci).days,
            brakuje=rata.pozostalo,
            zdanie=(
                f"{nazwa} za {decyzja.okres}: rata {rata.nr} z decyzji z "
                f"{decyzja.data_decyzji:%d.%m.%Y} ({decyzja.podstawa}) nie zapłacona, termin "
                f"{rata.termin:%d.%m.%Y} minął. Decyzja w tej części wygasła (art. 49 § 2 OP): "
                f"termin to {termin_zaleglosci:%d.%m.%Y} (art. 47 § 3 OP)."
            ),
            naprawa=dodatek_naprawy.replace("{nr}", str(rata.nr)),
            odsetki_do=_odsetki_do_cit8(conn, _koniec_okresu_decyzji(conn, decyzja), dzisiaj) if decyzja.zobowiazanie == "zaliczka-cit" else None,
        )
        pozycje.append(_z_odsetkami(pozycja, dzisiaj))
    return pozycje


def _termin_art_47_par_3(zobowiazanie: str, okres: str) -> date:
    """Termin z art. 47 § 3 OP: ostatni dzień, w którym wpłata powinna nastąpić wg przepisów
    podatkowych, po przesunięciu na dzień roboczy (art. 12 § 5 OP). Tak wraca termin niezapłaconej
    raty zobowiązania samoobliczanego (art. 49 § 2 OP). Nie zależy od daty doręczenia decyzji.

    VAT, zaliczka PIT i zaliczka CIT płacone są w miesiącu następującym po okresie `RRRR-MM` (dzień z rejestru
    na pierwszy dzień okresu). Dopłata z zeznania za rok `RRRR` do 30 kwietnia roku następnego
    (art. 45 ust. 1 ustawy o PIT)."""
    if zobowiazanie == "doplata-zeznania":
        return terminarz_model.przesun_na_dzien_roboczy(date(int(okres) + 1, 4, 30))
    if zobowiazanie == "vat":
        regula = terminarz_model.REGULA_JPK_VAT
    elif zobowiazanie == "zaliczka-cit":
        regula = terminarz_model.REGULA_ZALICZKA_CIT
    else:
        regula = terminarz_model.REGULA_ZALICZKA_PIT
    pierwszy = date(int(okres[:4]), int(okres[5:7]), 1)
    nastepny = date(pierwszy.year + pierwszy.month // 12, pierwszy.month % 12 + 1, 1)
    ustawowa = date(nastepny.year, nastepny.month, terminarz_model.dzien_terminu(regula, pierwszy))
    return terminarz_model.przesun_na_dzien_roboczy(ustawowa)


def _okresy_obrotowe_miesiaca(okresy: list[ksiegi_model.OkresObrotowy], miesiac: str) -> set[int]:
    """Identyfikatory okresów obrotowych, które mają choć jeden dzień w miesiącu `RRRR-MM`."""
    pierwszy = date(int(miesiac[:4]), int(miesiac[5:7]), 1)
    nastepny = date(pierwszy.year + pierwszy.month // 12, pierwszy.month % 12 + 1, 1)
    ostatni = nastepny - timedelta(days=1)
    return {o.id for o in okresy if o.data_od <= ostatni and o.data_do >= pierwszy}


def _okres_pasuje_do_decyzji(
    decyzja: uslugi_decyzje.DecyzjaOrganu,
    zaleglosc: Zaleglosc,
    okresy: list[ksiegi_model.OkresObrotowy],
) -> bool:
    """Zaliczka PIT jest jedną pozycją na rok, narastająco (art. 44 ust. 15 ustawy o PIT), więc
    decyzja za jeden miesiąc obejmuje część kwoty tej pozycji. Dopasowuje się więc po roku, a kwota
    decyzji schodzi z kwoty pozycji. Pozostałe zobowiązania dopasowują się po okresie.

    Zaliczka CIT liczy się w okresie obrotowym, nie w roku kalendarzowym: decyzja i pozycja muszą leżeć w tym
    samym okresie. Przy roku kalendarzowym wynik jest taki jak przy porównaniu roku."""
    if decyzja.zobowiazanie == "zaliczka-cit":
        return bool(
            _okresy_obrotowe_miesiaca(okresy, decyzja.okres) & _okresy_obrotowe_miesiaca(okresy, zaleglosc.okres)
        )
    ryczalt = zaleglosc.obowiazek == terminarz_model.opis_formy("ryczalt").zaliczka
    if decyzja.zobowiazanie in ("zaliczka-pit", "doplata-zeznania") and not ryczalt:
        # Dopłata z zeznania idzie za rok (RRRR), a jej pozycja ma okres RRRR-12, więc dopasowanie też po roku.
        # Zaliczka ryczałtu nie jest narastająca, więc dopasowuje się po pełnym okresie miesiąca.
        return decyzja.okres[:4] == zaleglosc.okres[:4]
    return decyzja.okres == zaleglosc.okres


def _zdejmij_transze_miesiaca(
    transze: tuple[tuple[date, Decimal], ...], termin_miesiaca: date, objeta: Decimal
) -> tuple[tuple[date, Decimal], ...]:
    """Decyzja za miesiąc zdejmuje transzę tego miesiąca (termin `termin_miesiaca`). Nadwyżka ponad tę transzę
    schodzi z kolejnych, od najstarszej. Dwa okresy dzielące miesiąc nie mogą zdjąć tej samej kwoty dwa razy,
    więc kwota decyzji jest odejmowana raz (`_przez_decyzje_organu`)."""
    wlasna = [(t, k) for t, k in transze if t == termin_miesiaca]
    kolejne = [(t, k) for t, k in transze if t != termin_miesiaca]
    zdjecie_wlasne = min(sum((k for _t, k in wlasna), Decimal("0")), objeta)
    nadwyzka = objeta - zdjecie_wlasne
    wlasne_po = _zdejmij_najstarsze(tuple(wlasna), zdjecie_wlasne)
    kolejne_po = _zdejmij_najstarsze(tuple(kolejne), nadwyzka)
    return tuple(sorted(wlasne_po + kolejne_po, key=lambda para: para[0]))


def _reszta_po_decyzjach(
    zaleglosc: Zaleglosc,
    reszta: Decimal,
    objeta: Decimal,
    dzisiaj: date,
    transze: tuple[tuple[date, Decimal], ...] | None = None,
) -> Zaleglosc:
    """Część zobowiązania nieobjęta decyzją. Zostaje z terminem ustawowym pozycji, bo decyzja
    przesunęła tylko kwotę, którą obejmuje. Odsetki liczone są od reszty, nie od całej kwoty.

    `transze` podaje wołający, gdy kwota ma zdjąć transzę konkretnego miesiąca (zaliczka CIT). Brak `transze`
    to dotychczasowe zdjęcie najstarszych transz."""
    dni = (dzisiaj - zaleglosc.termin).days
    nowe_transze = (
        transze if transze is not None else _zdejmij_najstarsze(zaleglosc.transze, objeta)
    )
    zdanie = (
        f"{zaleglosc.obowiazek} za {zaleglosc.okres}: w ewidencji wpłat brakuje "
        f"{formatuj_kwote(reszta)} zł, termin {zaleglosc.termin:%d.%m.%Y} minął "
        f"{dni} dni temu. Decyzja organu obejmuje {formatuj_kwote(objeta)} zł "
        "w ratach; reszta nie jest objęta decyzją, więc jej termin się nie przesuwa."
    )
    return _z_odsetkami(
        replace(
            zaleglosc,
            brakuje=reszta,
            transze=nowe_transze,
            dni_po_terminie=dni,
            odsetki=None,
            odsetki_odmowa=None,
            zdanie=zdanie,
        ),
        dzisiaj,
    )


def _kwota_zdjeta(zaleglosc: Zaleglosc, objete: list[uslugi_decyzje.DecyzjaOrganu]) -> Decimal:
    """Kwota, którą decyzje zdejmują z brakującej kwoty pozycji. Dopłata z zeznania zawiera niezapłaconą zaliczkę
    (`zaliczkowa`), więc układ zaliczkowy zdejmuje z niej najwyżej tę część, a dopłata z zeznania resztę.
    Ta sama kwota nie schodzi z należności dwa razy."""
    if zaleglosc.obowiazek != uslugi_decyzje.NAZWY_ZOBOWIAZAN["doplata-zeznania"]:
        return sum((d.kwota for d in objete), Decimal("0"))
    zaliczkowe = sum((d.kwota for d in objete if d.zobowiazanie == "zaliczka-pit"), Decimal("0"))
    doplaty = sum((d.kwota for d in objete if d.zobowiazanie == "doplata-zeznania"), Decimal("0"))
    return min(zaliczkowe, zaleglosc.zaliczkowa) + doplaty


def _wplacone_przez_rate(
    conn: sqlite3.Connection, zaleglosc: Zaleglosc, objete: list[uslugi_decyzje.DecyzjaOrganu]
) -> Decimal:
    """Raty decyzji już zapisane w rejestrze wpłat (`wplata_id`), które zdejmują tę pozycję.

    Rata z wiązaniem jest już w rejestrze, więc pozycja rejestru ją odejmuje. Liczy się tylko wpłata o tym samym rodzaju
    co pozycja: rata podatku nie zdejmuje innego zobowiązania. Bez wiązania rata liczy się jak dziś, z samej decyzji."""
    if not objete:
        return Decimal("0")
    wplacone = Decimal("0")
    for decyzja in objete:
        for rata in decyzja.raty:
            wiazanie = conn.execute(
                "SELECT w.kwota, w.rodzaj FROM decyzja_organu_wplata dw "
                "JOIN decyzja_organu_rata r ON r.id = dw.rata_id "
                "JOIN wplata w ON w.id = dw.wplata_id "
                "WHERE r.decyzja_id = ? AND r.nr = ?",
                (decyzja.id, rata.nr),
            ).fetchall()
            for kwota, rodzaj in wiazanie:
                if _rodzaj_pasuje_do_pozycji(rodzaj, zaleglosc):
                    wplacone += Decimal(kwota)
    return wplacone


def _rodzaj_pasuje_do_pozycji(rodzaj: str, zaleglosc: Zaleglosc) -> bool:
    """Czy rodzaj wpłaty rejestru odpowiada pozycji zaległości, według obowiązku."""
    if zaleglosc.obowiazek.startswith("VAT"):
        return rodzaj == wplaty.RODZAJ_VAT
    if zaleglosc.obowiazek == terminarz_model.opis_formy("ryczalt").zaliczka:
        return rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU
    if zaleglosc.obowiazek.startswith("Zaliczka PIT") and zaleglosc.obowiazek != "Zaliczka PIT-4":
        return rodzaj == wplaty.RODZAJ_ZALICZKA_PIT
    if zaleglosc.obowiazek.startswith("Składka zdrowotna") or zaleglosc.obowiazek == "Składka zdrowotna":
        return rodzaj == wplaty.RODZAJ_SKLADKA_ZDROWOTNA
    if zaleglosc.obowiazek.startswith("ZUS DRA"):
        return rodzaj == wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA
    if zaleglosc.obowiazek.startswith("Składki społeczne"):
        return rodzaj == wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
    if zaleglosc.obowiazek.startswith("Dopłata z zeznania"):
        return rodzaj == wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA
    return False

def _powod_braku_cit(conn: sqlite3.Connection, decyzja: uslugi_decyzje.DecyzjaOrganu) -> str | None:
    """Dlaczego zaliczka CIT z decyzji nie da się rozstrzygnąć, albo `None`.

    Częstotliwość zaliczek z kartoteki CIT na koniec okresu obrotowego wyznacza termin raty kwartalnej (art. 25 ust. 1c
    CIT), a okres obrotowy wyznacza, do kiedy liczą się odsetki (art. 53a OP). Bez któregokolwiek z nich program nie
    zgaduje: decyzja nie jest stosowana, pozycja zostaje w pełnej kwocie, a powód idzie na listę."""
    if decyzja.zobowiazanie != "zaliczka-cit":
        return None
    okres = ksiegi_model.okres_dla_daty(conn, _pierwszy_dzien(decyzja.okres))
    if okres is None:
        return (
            f"Decyzja zaliczki CIT za {decyzja.okres} nie należy do żadnego okresu obrotowego, więc nie wiadomo, "
            "do kiedy liczyć odsetki od jej rat. Decyzja nie jest stosowana, dopóki okresu nie będzie."
        )
    if podatki_cit.profil_lub_brak(conn, okres.data_do) is None:
        return (
            f"Decyzja zaliczki CIT za {decyzja.okres}: na koniec okresu obrotowego {okres.data_do.isoformat()} nie ma "
            "kartoteki CIT spółki, a od niej zależy, czy zaliczki są miesięczne czy kwartalne. Decyzja nie jest "
            "stosowana, dopóki kartoteki nie będzie. Zapisz ją poleceniem `cit profil ustal`."
        )
    return None


def _przez_decyzje_organu(
    conn: sqlite3.Connection,
    pozycje: list[Zaleglosc],
    dzisiaj: date,
    nie_sprawdzono: list[Nieustalone] | None = None,
) -> list[Zaleglosc]:
    """Decyzja obowiązująca na `dzisiaj` obejmuje kwotę (sumę rat) z brakującej kwoty pozycji
    tego zobowiązania i okresu. Reszta zostaje pozycją, a rata staje się pozycją rat. Złożenie
    (np. DRA) to osobny obowiązek i zostaje.

    Decyzja zaliczki CIT, której nie da się rozstrzygnąć (`_powod_braku_cit`), nie jest stosowana i trafia do
    `nie_sprawdzono`, bo lista zaległości nie może przez nią się wywrócić."""
    aktywne = [d for d in uslugi_decyzje.lista(conn) if d.data_decyzji <= dzisiaj]
    zgloszenia = nie_sprawdzono if nie_sprawdzono is not None else []
    # Powód sprawdza się raz, w tym samym przebiegu, w którym trafia na listę. Drugi przebieg czyta tylko zbiór
    # identyfikatorów, bez ponownego odczytu słownika powodów, więc nie ma miejsca, w którym powód mógłby być pusty.
    nie_stosowane: set[int] = set()
    for decyzja in aktywne:
        powod = _powod_braku_cit(conn, decyzja)
        if powod is not None:
            zgloszenia.append(Nieustalone(decyzja.okres, "zaliczka CIT", powod))
            nie_stosowane.add(decyzja.id)
    aktywne = [d for d in aktywne if d.id not in nie_stosowane]
    okresy = ksiegi_model.okresy(conn)
    zostaw: list[Zaleglosc] = []
    # Decyzja odejmuje swoją kwotę tylko raz. Miesiąc dzielący dwa okresy obrotowe pasuje do pozycji obu okresów,
    # więc decyzję przypisuje się do pierwszej pasującej pozycji, a nie do każdej.
    przypisane: set[int] = set()
    for z in pozycje:
        objete = [
            d
            for d in aktywne
            if d.id not in przypisane and _pasuje_do_decyzji(d.zobowiazanie, z) and _okres_pasuje_do_decyzji(d, z, okresy)
        ]
        if not objete:
            zostaw.append(z)
            continue
        przypisane.update(d.id for d in objete)
        objeta = _kwota_zdjeta(z, objete) + _wplacone_przez_rate(conn, z, objete)
        reszta = (z.brakuje or Decimal("0")) - objeta
        if reszta > 0:
            zostaw.append(
                _reszta_po_decyzjach(
                    z,
                    reszta,
                    objeta,
                    dzisiaj,
                    transze=_zdejmij_transze_decyzji(conn, z, objete, objeta),
                )
            )
    for decyzja in aktywne:
        zostaw.extend(_pozycje_rat(conn, decyzja, dzisiaj))
    return zostaw


def _zdejmij_transze_decyzji(
    conn: sqlite3.Connection,
    zaleglosc: Zaleglosc,
    objete: list[uslugi_decyzje.DecyzjaOrganu],
    objeta: Decimal,
) -> tuple[tuple[date, Decimal], ...] | None:
    """Transze po zdjęciu decyzji. Dla zaliczki CIT decyzja za miesiąc zdejmuje transzę tego miesiąca, a nadwyżkę z
    kolejnych (uwaga 2). Dla pozostałych zobowiązań zostaje dotychczasowe zdejmowanie najstarszych (`None`)."""
    if zaleglosc.obowiazek != "Zaliczka CIT" or not zaleglosc.transze:
        return None
    termin_miesiaca = max(
        (
            _termin_art_47_par_3("zaliczka-cit", _miesiac_terminu_decyzji(conn, d))
            for d in objete
        ),
        default=None,
    )
    if termin_miesiaca is None:
        return None
    return _zdejmij_transze_miesiaca(zaleglosc.transze, termin_miesiaca, objeta)


def _z_przedawnieniem(zaleglosc: Zaleglosc, dzisiaj: date) -> Zaleglosc:
    """Informacja o przedawnieniu przy każdej pozycji z terminem. Składki przedawniają się
    po 5 latach od wymagalności (art. 24 ust. 4 SUS), podatki po 5 latach od końca roku
    terminu (art. 70 § 1 OP). Zawieszenia i przerwania (art. 70 § 2–6 OP, art. 24 ust. 5a
    SUS) nie są znane programowi, więc data to najwcześniejsza możliwa."""
    if zaleglosc.obowiazek in _OBOWIAZKI_SKLADKOWE:
        lata = int(rejestr_regul.wartosc(rejestr_regul.PRZEDAWNIENIE_SKLADEK_LAT, dzisiaj))
        termin = zaleglosc.termin
        try:
            koniec = date(termin.year + lata, termin.month, termin.day)
        except ValueError:
            # 29 lutego w roku bez takiego dnia: najbliższy wcześniejszy dzień.
            koniec = date(termin.year + lata, termin.month, termin.day - 1)
        podstawa = "art. 24 ust. 4 SUS"
    else:
        lata = int(rejestr_regul.wartosc(rejestr_regul.PRZEDAWNIENIE_ZOBOWIAZANIA_LAT, dzisiaj))
        koniec = date(zaleglosc.termin.year + lata, 12, 31)
        podstawa = "art. 70 § 1 OP"
    return replace(
        zaleglosc,
        przedawnienie=koniec,
        zdanie=f"{zaleglosc.zdanie} Przedawnienie: {koniec:%d.%m.%Y} ({podstawa}).",
    )


def daty_zlozen_okresow(conn: sqlite3.Connection, warunek: str) -> dict[int, date]:
    """Id okresu obrotowego -> data złożenia spełniającego `warunek` (np. CIT-8).

    Rejestr złożeń trzyma tylko rok okresu (`RRRR`, rok początku). Gdy w tym roku jest jeden okres, najwcześniejsza
    data złożenia za ten rok dotyczy jego. Gdy są dwa albo więcej okresów o tym samym roku, np. przed i po otwarciu
    likwidacji, złożenia paruje się z okresami po kolei, od najwcześniejszego końca: złożenie zalicza się do okresu,
    jeśli jego data jest późniejsza niż koniec tego okresu. Złożenie przed końcem okresu go nie zamyka, bo CIT-8
    i sprawozdanie składa się po dniu bilansowym."""
    okresy = ksiegi_model.okresy(conn)
    zlozone: dict[int, date] = {}
    for rok in {o.data_od.year for o in okresy}:
        grupa = sorted((o for o in okresy if o.data_od.year == rok), key=lambda o: o.data_do)
        daty = sorted(daty_zlozen_warunkiem(conn, warunek, str(rok)))
        if len(grupa) == 1:
            if daty:
                zlozone[grupa[0].id] = daty[0]
            continue
        for okres in grupa:
            dopasowana = next((d for d in daty if d > okres.data_do), None)
            if dopasowana is not None:
                daty.remove(dopasowana)
                zlozone[okres.id] = dopasowana
    return zlozone


def _odsetki_do_cit8(okres: ksiegi_model.OkresObrotowy, zlozone: dict[int, date], dzisiaj: date) -> date | None:
    """Dzień, do którego liczą się odsetki od zaliczek CIT (art. 53a OP): wcześniejsza z dwóch dat, czyli złożenie
    CIT-8 albo ostatni dzień jego terminu (art. 27 ust. 1 ustawy o CIT, od dnia bilansowego okresu). Bez złożenia
    termin jest końcem odsetek, gdy już minął; gdy nie minął, odsetki liczą się do dziś, więc `None`."""
    termin = terminarz_model.przesun_na_dzien_roboczy(terminarz_model.termin_cit8(okres.data_do))
    zlozono = zlozone.get(okres.id)
    if zlozono is not None:
        return min(zlozono, termin)
    return termin if termin < dzisiaj else None


def _zalegle_zaliczki_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[list[Zaleglosc], list[Nieustalone]]:
    """Zaliczki CIT po terminie: jedna pozycja na rok podatkowy (opis w docstringu modułu).

    Okres i termin pozycji to pierwszy miesiąc, za który na dzień terminu brakowało więcej niż próg i za który
    do dziś brakuje. Odsetki liczą się od terminów transz, do dnia z `odsetki_do` (CIT-8)."""
    pozycje: list[Zaleglosc] = []
    nie_sprawdzono: list[Nieustalone] = []
    wczoraj = dzisiaj - timedelta(days=1)
    koniec = koniec_podmiotu(cfg, conn)
    zlozone_cit8 = daty_zlozen_okresow(conn, WARUNEK_CIT8)
    for okres in ksiegi_model.okresy(conn):
        terminy = dict(
            _wystapienia_do_zakonczenia(okres.data_od, wczoraj, terminarz_model.REGULA_ZALICZKA_CIT, koniec)
        )
        if not terminy:
            continue
        pierwszy = f"{okres.data_od:%Y-%m}"
        zalegly: tuple[str, terminarz_model.Termin] | None = None
        niewplacone = Decimal("0")
        # Transze jak przy PIT: każda ma termin miesiąca, od którego liczy się odsetki (art. 53 § 4 OP).
        transze: list[tuple[date, Decimal]] = []
        try:
            for miesiac in uslugi_cit.miesiace_zaliczek(cfg, conn, okres_id=okres.id):
                if miesiac not in terminy:
                    break
                zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres.id, miesiac=miesiac)
                if zaliczka.zwolniona_z_zaliczek:
                    break
                w_terminie = wplaty.suma_zaplacona_za_okresy_do(
                    conn,
                    rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
                    rok=okres.data_od.year,
                    od_miesiaca=pierwszy,
                    do_miesiaca=miesiac,
                    do_dnia=terminy[miesiac].data,
                    okres_obrotowy_id=okres.id,
                )
                prog = zaliczka.prog_nie_wplacania or Decimal("0")
                nalezne_w_terminie = zaliczka.podatek_narastajaco - w_terminie
                brakowalo = nalezne_w_terminie > prog
                do_terminu = nalezne_w_terminie if brakowalo else Decimal("0")
                przyrost = do_terminu - _zostalo_w_transzach(transze, w_terminie)
                if przyrost > 0:
                    transze.append((terminy[miesiac].data, przyrost))
                # Podatek narastająco zawiera wcześniejsze miesiące, więc kwota ostatniego zastępuje poprzednie.
                niewplacone = zaliczka.podatek_narastajaco - zaliczka.zaplacono if brakowalo else Decimal("0")
                if niewplacone <= 0:
                    zalegly = None
                elif zalegly is None:
                    zalegly = (miesiac, terminy[miesiac])
        except (PodatkiError, NieprawidloweDaneError, KsiegiError) as blad:
            nie_sprawdzono.append(Nieustalone(pierwszy, "zaliczka CIT", f"zaliczka CIT: {blad}"))
            continue
        zlozony = okres.id in zlozone_cit8
        odsetki_do = _odsetki_do_cit8(okres, zlozone_cit8, dzisiaj)
        odsetki_z_zaliczek = Decimal("0")
        if zlozony and odsetki_do is not None:
            # Po odnotowanym CIT-8 zaliczki nie są już zaległością wpłaty: zostają z nich odsetki (art. 53a OP),
            # a podatek z zeznania pokazuje osobna pozycja „Dopłata CIT-8”.
            pozycja_odsetek, odsetki_z_zaliczek = _odsetki_zaliczek_po_cit8(
                conn, okres, transze, terminy, odsetki_do, dzisiaj
            )
            if pozycja_odsetek is not None:
                pozycje.append(pozycja_odsetek)
        elif not zlozony and zalegly is not None:
            miesiac, termin = zalegly
            # Wpłacono to suma transz minus niewpłacone: wpłaty zdejmują najstarsze transze.
            wplacono = sum((kwota for _termin, kwota in transze), Decimal("0")) - niewplacone
            pozycja = _pozycja(
                "Zaliczka CIT",
                "wpłata",
                miesiac,
                termin,
                dzisiaj,
                _naprawa_wplaty(wplaty.RODZAJ_ZALICZKA_CIT, miesiac),
                brakuje=niewplacone,
            )
            pozycje.append(
                replace(
                    pozycja,
                    transze=_zdejmij_najstarsze(tuple(transze), wplacono),
                    odsetki_do=odsetki_do,
                )
            )
        if zlozony:
            try:
                doplata = _doplata_cit8(cfg, conn, okres, dzisiaj, odsetki_z_zaliczek=odsetki_z_zaliczek)
            except (PodatkiError, NieprawidloweDaneError, KsiegiError) as blad:
                nie_sprawdzono.append(Nieustalone(f"{okres.data_do:%Y-%m}", "dopłata CIT-8", f"dopłata CIT-8: {blad}"))
            else:
                if doplata is not None:
                    pozycje.append(doplata)
    return pozycje, nie_sprawdzono


def _wplacone_zaliczki_cit_do(conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy, odsetki_do: date) -> Decimal:
    """Zaliczki CIT okresu wpłacone z datą nie późniejszą niż `odsetki_do`. Wpłaty bez wskazania okresu liczy się,
    gdy ich miesiąc leży w jednym okresie (jak przy sumie zaliczek)."""
    return wplaty.suma_zaplacona_za_okresy_do(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        rok=okres.data_od.year,
        od_miesiaca=f"{okres.data_od:%Y-%m}",
        do_miesiaca=f"{okres.data_do:%Y-%m}",
        do_dnia=odsetki_do,
        okres_obrotowy_id=okres.id,
    )


def _wplaty_zaliczek_cit_po(
    conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy, odsetki_do: date
) -> list[tuple[date, Decimal]]:
    """Wpłaty zaliczek CIT okresu z datą późniejszą niż `odsetki_do`, w kolejności dat. Okres wskazuje się jak przy sumie."""
    return [
        (date.fromisoformat(data), Decimal(kwota))
        for data, kwota in conn.execute(
            "SELECT data_wplaty, kwota FROM wplata WHERE rodzaj = ? AND okres BETWEEN ? AND ? "
            "AND (okres_obrotowy_id IS NULL OR okres_obrotowy_id = ?) AND data_wplaty > ? ORDER BY data_wplaty, id",
            (
                wplaty.RODZAJ_ZALICZKA_CIT,
                f"{okres.data_od:%Y-%m}",
                f"{okres.data_do:%Y-%m}",
                okres.id,
                odsetki_do.isoformat(),
            ),
        ).fetchall()
    ]


def _odsetki_zaliczek_cit_okresu(conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy) -> Decimal:
    """Wpłaty `odsetki_zaliczek_cit` za miesiąc końca okresu, czyli ten, który podaje naprawa pozycji odsetek."""
    miesiac = f"{okres.data_do:%Y-%m}"
    return sum(
        (kwota for _data, kwota in _wplaty_okresu(conn, wplaty.RODZAJ_ODSETKI_ZALICZEK_CIT, miesiac, miesiac)),
        Decimal("0"),
    )


def _odsetki_zaliczek_po_cit8(
    conn: sqlite3.Connection,
    okres: ksiegi_model.OkresObrotowy,
    transze: list[tuple[date, Decimal]],
    terminy: dict[str, terminarz_model.Termin],
    odsetki_do: date,
    dzisiaj: date,
) -> tuple[Zaleglosc | None, Decimal]:
    """Pozycja odsetek od zaliczek CIT po odnotowanym CIT-8 (art. 53a OP) i odsetki, które pokryły wpłaty zaliczek po
    `odsetki_do`.

    Transze to zaliczki niepokryte wpłatami z datą do `odsetki_do` włącznie. Pozycja powstaje, gdy takie zostały, także
    gdy późniejsze wpłaty pokryły już zaliczki. Wpłaty zaliczek po tym dniu dzielą się na odsetki i zaległość (art. 55 § 2 OP);
    wpłaty `odsetki_zaliczek_cit` zdejmują tylko odsetki. Zwraca pozycję (albo `None`, gdy nic nie zostało) i część
    wpłat zaliczek, która poszła na odsetki. Ta część nie wchodzi do dopłaty, bo dopłata liczy tylko zaliczkową część podatku."""
    if not transze:
        return None, Decimal("0")
    transze_do = _zdejmij_najstarsze(tuple(transze), _wplacone_zaliczki_cit_do(conn, okres, odsetki_do))
    if not transze_do:
        return None, Decimal("0")
    miesiac = next(m for m, termin in terminy.items() if termin.data == transze[0][0])
    pozycja = _pozycja(
        "Zaliczka CIT",
        "odsetki",
        miesiac,
        terminy[miesiac],
        dzisiaj,
        _naprawa_wplaty(wplaty.RODZAJ_ODSETKI_ZALICZEK_CIT, f"{okres.data_do:%Y-%m}"),
        brakuje=Decimal("0"),
    )
    pozycja = replace(pozycja, transze=transze_do, odsetki_do=odsetki_do)
    naliczone = _z_odsetkami(pozycja, dzisiaj).odsetki or Decimal("0")
    zaleglosc_do = sum((kwota for _termin, kwota in transze_do), Decimal("0"))
    # Pierwsza wartość podziału to odsetki pokryte wpłatami zaliczek po `odsetki_do`; reszta idzie na zaległość.
    na_odsetki, _zostalo = _podzial_wplat_po_zeznaniu(
        _wplaty_zaliczek_cit_po(conn, okres, odsetki_do), zaleglosc_do, naliczone
    )
    wyznaczone = min(_odsetki_zaliczek_cit_okresu(conn, okres), max(naliczone - na_odsetki, Decimal("0")))
    zaplacone = na_odsetki + wyznaczone
    dopisek = (
        f" Pokryte wpłatami: {formatuj_kwote(na_odsetki)} zł z wpłat zaliczek po tym dniu (art. 55 § 2 OP) i "
        f"{formatuj_kwote(wyznaczone)} zł z wpłat na odsetki."
        if zaplacone > 0
        else ""
    )
    pozycja = replace(
        pozycja,
        odsetki_zaplacone=zaplacone,
        zdanie=(
            f"Zaliczka CIT za {miesiac}: odsetki od zaliczek niezapłaconych w terminie, liczone do {odsetki_do:%d.%m.%Y}: "
            "dnia złożenia CIT-8 albo ostatniego dnia jego terminu, co wcześniej (art. 53a § 1 OP)."
            f"{dopisek}"
        ),
    )
    return pozycja, na_odsetki


def _wplaty_okresu(conn: sqlite3.Connection, rodzaj: str, od: str, do: str) -> list[tuple[date, Decimal]]:
    """Wpłaty rodzaju za miesiące `od`..`do` (`RRRR-MM`, włącznie), w kolejności dat."""
    return [
        (date.fromisoformat(data), Decimal(kwota))
        for data, kwota in conn.execute(
            "SELECT data_wplaty, kwota FROM wplata WHERE rodzaj = ? AND okres BETWEEN ? AND ? ORDER BY data_wplaty, id",
            (rodzaj, od, do),
        ).fetchall()
    ]


def _doplata_cit8(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: ksiegi_model.OkresObrotowy,
    dzisiaj: date,
    *,
    odsetki_z_zaliczek: Decimal = Decimal("0"),
) -> Zaleglosc | None:
    """Dopłata CIT-8 po jej terminie (art. 27 ust. 1 ustawy o CIT): podatek z zeznania minus zaliczki i minus dopłaty już
    wpłacone. Pozycja powstaje dopiero po terminie, a okres to miesiąc końca okresu obrotowego, bo zobowiązanie jest
    roczne. Wynik zero albo mniej nie jest zaległością."""
    termin_ustawowy = terminarz_model.termin_cit8(okres.data_do)
    termin = terminarz_model.przesun_na_dzien_roboczy(termin_ustawowy)
    if termin >= dzisiaj:
        return None
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres.id)
    miesiac = f"{okres.data_do:%Y-%m}"
    doplacono = sum((kwota for _data, kwota in _wplaty_okresu(conn, wplaty.RODZAJ_DOPLATA_CIT8, miesiac, miesiac)), Decimal("0"))
    kwota = max(
        ewidencja.podatek_nalezny - (ewidencja.zaliczki_zaplacone - odsetki_z_zaliczek) - doplacono, Decimal("0")
    )
    if kwota == 0:
        return None
    return _pozycja(
        "Dopłata CIT-8",
        "wpłata",
        miesiac,
        terminarz_model.Termin(data=termin, opis="CIT-8", data_ustawowa=termin_ustawowy),
        dzisiaj,
        _naprawa_wplaty(wplaty.RODZAJ_DOPLATA_CIT8, miesiac),
        brakuje=kwota,
    )


def _zalegle_dra_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, start: date, wczoraj: date, dzisiaj: date
) -> list[Zaleglosc]:
    """Złożenie DRA płatnika za miesiące, w których płatnik ma kogoś do zgłoszenia (`place.kartoteka.czy_platnik_skladek`).
    Płatnik bez osób nie składa DRA (art. 4 pkt 2 u.s.u.s.), więc miesiąc bez nich nie ma pozycji."""
    pozycje: list[Zaleglosc] = []
    # Spółka wykreślona z KRS: po wykreśleniu zostają tylko miesiące z zatwierdzoną wypłatą, bez umowy (składki
    # z listy płaci się za miesiąc wypłaty). JDG i s.c. nie mają tu końca, więc idzie wyłącznie o spółkę.
    koniec = koniec_podmiotu(cfg, conn) if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg) else None
    for okres, termin in terminarz_model.wystapienia(start, wczoraj, uslugi_zus.regula_dra_terminu(cfg)):
        if not place_kartoteka.czy_platnik_skladek(conn, okres, tylko_wyplaty=okres_po_koncu(okres, koniec)):
            continue
        if zlozono_warunkiem(conn, WARUNEK_DRA, okres):
            continue
        pozycje.append(
            _pozycja(
                "ZUS DRA",
                "złożenie",
                okres,
                termin,
                dzisiaj,
                _polecenie_zlozenia_dra(cfg, conn, okres),
            )
        )
    return pozycje


def _dopisz_skladke_zdrowotnej(
    conn: sqlite3.Connection,
    okres: str,
    skladka: Decimal,
    termin: terminarz_model.Termin,
    dzisiaj: date,
    pozycje: list[Zaleglosc],
) -> None:
    """Pozycja składki zdrowotnej za `okres`, gdy zapłacono mniej niż należna."""
    brakuje = skladka - _wplacono(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, okres)
    if skladka > 0 and brakuje > 0:
        pozycje.append(
            _pozycja(
                OBOWIAZEK_SKLADKA_ZDROWOTNA,
                "wpłata",
                okres,
                termin,
                dzisiaj,
                _naprawa_wplaty(wplaty.RODZAJ_SKLADKA_ZDROWOTNA, okres),
                brakuje=brakuje,
            )
        )


def _skladka_pit_bez_zaliczki(
    conn: sqlite3.Connection,
    okres: str,
    od_dzialalnosci: date,
    termin: terminarz_model.Termin,
    dzisiaj: date,
    pozycje: list[Zaleglosc],
    nie_sprawdzono: list[Nieustalone],
    lata_bez_stawek: set[int],
) -> None:
    """Składka zdrowotna PIT za `okres`, gdy wyliczenie zaliczki odmówiło. Składka liczy się od własnej podstawy
    (`skladka_za_miesiac_wg_profilu`, forma z profilu), więc odmowa zaliczki jej nie zdejmuje. Odmowa składki
    idzie do `nie_sprawdzono` z własnym powodem. Brak stawek za rok zgłasza się raz, jak zaliczka."""
    try:
        skladka = podatki_deklaracja.skladka_za_miesiac_wg_profilu(
            conn, okres, od_dzialalnosci=od_dzialalnosci
        ).skladka
    except Exception as blad:  # noqa: BLE001 — szeroko celowo: odmowa składki nie może zdjąć listy
        brak_stawek = isinstance(blad, PodatkiError) and blad.kod == "podatki.brak_stawek_dla_roku"
        if not (brak_stawek and int(okres[:4]) in lata_bez_stawek):
            nie_sprawdzono.append(
                Nieustalone(
                    okres,
                    OBOWIAZEK_SKLADKA_ZDROWOTNA,
                    f"{OBOWIAZEK_SKLADKA_ZDROWOTNA}: {nazwa_bledu(blad)}: {blad}",
                )
            )
        if brak_stawek:
            lata_bez_stawek.add(int(okres[:4]))
        return
    _dopisz_skladke_zdrowotnej(conn, okres, skladka, termin, dzisiaj, pozycje)


def _zawieszony_przychod_ryczaltu(
    conn: sqlite3.Connection,
    okres: str,
    miesiace: list[str],
    obowiazek: str,
    nie_sprawdzono: list[Nieustalone],
) -> None:
    """Zaliczka ryczałtu za `okres` nie idzie w zawieszonych `miesiace` (art. 21 ust. 1d ustawy o ryczałcie), ale przychód
    tych miesięcy ma wpłatę po wznowieniu (art. 21 ust. 1g). Program tej kwoty nie liczy i nie zgaduje terminu wznowienia,
    więc przychód z zawieszenia idzie do `nie_sprawdzono` z powodem. Bez przychodu nie ma czego zgłaszać."""
    przychod = sum((uslugi_ryczalt.przychod_miesiaca(conn, miesiac=m) for m in miesiace), Decimal("0"))
    if przychod <= 0:
        return
    nie_sprawdzono.append(
        Nieustalone(
            okres,
            obowiazek,
            f"{obowiazek}: za {', '.join(miesiace)} zawieszenie działalności z przychodem {formatuj_kwote(przychod)} zł. "
            "Program nie liczy zaliczki od przychodu z okresu zawieszenia: art. 21 ust. 1g ustawy o ryczałcie każe ją wpłacić "
            "po wznowieniu, a termin wznowienia nie jest w programie, więc nie zgaduje go.",
        )
    )


def _zaleglosci_ryczaltu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    termin_skladki: terminarz_model.Termin,
    dzisiaj: date,
    wczoraj: date,
    pozycje: list[Zaleglosc],
    nie_sprawdzono: list[Nieustalone],
    *,
    zawieszony: bool,
    po_koncu: bool,
) -> None:
    """Składka zdrowotna za `okres` i zaliczka ryczałtu za `okres` (miesięczna) albo za kwartał, którego `okres`
    jest ostatnim miesiącem (kwartalna). Należne liczy `uslugi.ryczalt`, wpłaty to suma za `okres` albo za trzy
    miesiące kwartału. Odmowa silnika trafia do `nie_sprawdzono` z jego powodem, bez wartości zastępczej.
    Zawieszenie w całości zdejmuje składkę za ten miesiąc, nie zaliczkę kwartału: koniec kwartału może przypadać
    na zawieszony miesiąc, a art. 21 ust. 1d ustawy o ryczałcie zwalnia tylko za okres zawieszenia. `po_koncu`:
    miesiąc 3 kwartału po zakończeniu działalności niesie tylko zaliczkę za kwartał, składki za niego nie ma."""
    obowiazek_skladki = OBOWIAZEK_SKLADKA_ZDROWOTNA
    if not (zawieszony or po_koncu):
        try:
            skladka = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac=okres).skladka
        except (PodatkiError, NieprawidloweDaneError, KonfiguracjaError) as blad:
            nie_sprawdzono.append(
                Nieustalone(okres, obowiazek_skladki, f"{obowiazek_skladki}: {nazwa_bledu(blad)}: {blad}")
            )
        else:
            _dopisz_skladke_zdrowotnej(conn, okres, skladka, termin_skladki, dzisiaj, pozycje)

    obowiazek = terminarz_model.opis_formy("ryczalt").zaliczka
    try:
        kwartalna = uslugi_ryczalt.sposob_wplat(conn, miesiac=okres) == "kwartalna"
        if kwartalna and not zaliczki_sposob.koniec_kwartalu(okres):
            # Wpłata kwartalna przypada na koniec kwartału; miesiące 1 i 2 nie mają wpłaty.
            return
        termin = terminarz_model.termin_zaliczki_za_okres(okres)
        if termin.data > wczoraj:
            return
        if kwartalna and podatki_deklaracja.kwartal_zawieszony(conn, okres):
            # Art. 21 ust. 1d ustawy o ryczałcie: zaliczki kwartalnej nie ma przy zawieszeniu całego kwartału.
            rok_kwartalu, miesiac_koncowy = int(okres[:4]), int(okres[5:7])
            _zawieszony_przychod_ryczaltu(
                conn,
                okres,
                [f"{rok_kwartalu}-{nr:02d}" for nr in range(miesiac_koncowy - 2, miesiac_koncowy + 1)],
                obowiazek,
                nie_sprawdzono,
            )
            return
        if kwartalna:
            # Rozjazd daty końca nie dochodzi aż tutaj: pętla miesięczna pomija taki miesiąc, a powód stoi raz w `nie_sprawdzono`.
            uslugi_okres_dzialalnosci.zakonczenie_przed_okresem(cfg, conn, okres)
            rok = int(okres[:4])
            # Limit 200 000 euro (art. 21 ust. 1b) liczy się kursem potwierdzonym na rok, a nie z pytania przy wyliczeniu.
            kurs = uslugi_maly_podatnik.kurs_potwierdzony(conn, rok=rok)
            if kurs is None and cfg.data_rozpoczecia.year != rok:
                nie_sprawdzono.append(
                    Nieustalone(
                        okres,
                        obowiazek,
                        f"{obowiazek}: brak potwierdzonego kursu euro za {rok} r. (art. 21 ust. 1b), a limit "
                        "wpłat kwartalnych go wymaga. Zapisz go poleceniem "
                        f"`python -m eliczydlo maly-podatnik kurs zapisz --rok {rok}`.",
                    )
                )
                return
            kwartal = uslugi_ryczalt.zaliczka_kwartalna(
                cfg,
                conn,
                rok=rok,
                kwartal=int(okres[5:7]) // 3,
                kurs_euro=kurs.kurs if kurs is not None else None,
            )
            naleznosc = kwartal.zaliczka
            wplacono = sum(
                (_wplacono(conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, m.miesiac) for m in kwartal.miesiace),
                Decimal("0"),
            )
        else:
            if zawieszony:
                # Art. 21 ust. 1d ustawy o ryczałcie: za miesiąc zawieszenia w całości zaliczki miesięcznej nie ma.
                _zawieszony_przychod_ryczaltu(conn, okres, [okres], obowiazek, nie_sprawdzono)
                return
            naleznosc = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac=okres).zaliczka
            wplacono = _wplacono(conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, okres)
    except (PodatkiError, NieprawidloweDaneError, KonfiguracjaError, KpirError) as blad:
        nie_sprawdzono.append(Nieustalone(okres, obowiazek, f"{obowiazek}: {nazwa_bledu(blad)}: {blad}"))
        return
    brakuje = naleznosc - wplacono
    if naleznosc > 0 and brakuje > 0:
        pozycje.append(
            _pozycja(
                obowiazek,
                "wpłata",
                okres,
                termin,
                dzisiaj,
                _naprawa_wplaty(wplaty.RODZAJ_ZALICZKA_RYCZALTU, okres),
                brakuje=brakuje,
            )
        )


def _zalegle_zwua_umowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dzisiaj: date,
    umowa: place_kartoteka.UmowaPlacowa,
    koniec: date,
    kod: str,
) -> list[Zaleglosc]:
    """ZWUA umowy zakończonej, której termin minął bez odnotowanego złożenia. `koniec` to ostatni dzień tytułu,
    `kod` jego kod; wywołujący sprawdza, że oba są ustalone (`umowa_zakonczona_zwua`). Okres pozycji to miesiąc końca
    tytułu, tak jak przy ZWUA właściciela. Tytuł grupy 01 (pracownik) nie ma pliku z programu: generator go odmawia."""
    ustawowy, _opis = kedu.termin_wyrejestrowania(koniec, "ZWUA")
    termin = terminarz_model.przesun_na_dzien_roboczy(ustawowy)
    identyfikator = uslugi_zus.identyfikator_zgloszenia(
        conn, osoba_id=umowa.ubezpieczony_id, klucz=f"umowa-{umowa.id}",
        data=koniec + timedelta(days=1), kod_umowy=kod, status_na=koniec,
    )
    if termin >= dzisiaj or uslugi_zus.zgloszenie_zlozone(cfg, conn, rodzaj="ZWUA", identyfikator=identyfikator):
        return []
    # Kod tytułu z grupy 01 to pracownik (załącznik nr 24 do KEDU): wyrejestrowanie wymaga bloku V, którego program nie wypełnia.
    if kod.startswith("01"):
        naprawa = (
            "Pracownik (grupa 01): zgłoś poza programem, a złożone odnotuj: `zlozenia dodaj --kanal inny --rodzaj ZWUA "
            f"--identyfikator {identyfikator} --zlozono <data>`."
        )
    else:
        naprawa = (
            "Zgłoś: python -m eliczydlo zus wyrejestrowanie --umowa "
            f"{umowa.id} --przyczyna <kod>; złożone poza programem odnotuj: `zlozenia dodaj --kanal inny --rodzaj ZWUA "
            f"--identyfikator {identyfikator} --zlozono <data>`."
        )
    return [
        _pozycja(
            f"ZUS ZWUA umowy nr {umowa.id}",
            "złożenie",
            koniec.strftime("%Y-%m"),
            terminarz_model.Termin(data=termin, opis="ZWUA", data_ustawowa=ustawowy),
            dzisiaj,
            naprawa,
        )
    ]


def _zalegle_zgloszenia_zus(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, *, wlasciciel: bool
) -> list[Zaleglosc]:
    """ZUA albo ZZA z umów płacowych (rodzaj z zakresu umowy, `uslugi.zus.rodzaj_zgloszenia_umowy`) i ZWUA
    właściciela, których termin minął bez odnotowanego złożenia.

    Termin liczy się jak w Skrzynce: ustawowy (7 dni), przesunięty na dzień roboczy. Złożenie to wpis w rejestrze
    złożeń z identyfikatorem zgłoszenia albo plik wytworzony przez program (`uslugi.zus.zgloszenie_zlozone`).
    Umowy sprzed `cfg.data_rozpoczecia` (data rozpoczęcia działalności) odpadają: ich zgłoszenia były poza programem, zanim działalność się zaczęła.
    Zgłoszenie złożone poza programem zostaje na liście, dopóki nie zostanie odnotowane, więc pozycja nie znika
    przez sam upływ czasu. Okres pozycji to `RRRR-MM` miesiąca, w którym przypada obowiązek."""
    wynik: list[Zaleglosc] = []
    for umowa in place_kartoteka.lista_umow(conn):
        if umowa.kod_tytulu is None:
            continue
        # Umowa zakończona przed początkiem działalności nie ma zgłoszenia do odnotowania: była poza programem.
        if umowa.obowiazuje_do is not None and umowa.obowiazuje_do < cfg.data_rozpoczecia:
            continue
        if umowa.obowiazuje_do is not None and uslugi_zus.umowa_zakonczona_zwua(conn, umowa):
            wynik.extend(_zalegle_zwua_umowy(cfg, conn, dzisiaj, umowa, umowa.obowiazuje_do, umowa.kod_tytulu))
            continue
        if umowa.obowiazuje_od < cfg.data_rozpoczecia:
            continue
        rodzaj = uslugi_zus.rodzaj_zgloszenia_umowy(umowa)
        ustawowy, _opis = kedu.termin_zgloszenia(umowa.obowiazuje_od, rodzaj)
        termin = terminarz_model.przesun_na_dzien_roboczy(ustawowy)
        identyfikator = uslugi_zus.identyfikator_zgloszenia(
            conn, osoba_id=umowa.ubezpieczony_id, klucz=f"umowa-{umowa.id}", data=umowa.obowiazuje_od,
            kod_umowy=umowa.kod_tytulu, status_na=umowa.obowiazuje_od,
        )
        if termin >= dzisiaj or uslugi_zus.zgloszenie_zlozone(cfg, conn, rodzaj=rodzaj, identyfikator=identyfikator):
            continue
        wynik.append(
            _pozycja(
                f"ZUS {rodzaj}, umowa nr {umowa.id}",
                "złożenie",
                umowa.obowiazuje_od.strftime("%Y-%m"),
                terminarz_model.Termin(data=termin, opis=rodzaj, data_ustawowa=ustawowy),
                dzisiaj,
                f"Zgłoś: python -m eliczydlo zus zgloszenie --rodzaj {rodzaj} --umowa {umowa.id}; złożone poza programem "
                f"odnotuj: `zlozenia dodaj --kanal inny --rodzaj {rodzaj} --identyfikator {identyfikator} --zlozono <data>`.",
            )
        )
    # Jeden koniec podmiotu z `koniec_podmiotu` (wpis przekształcenia albo KPiR), nie z configu: tak jak okresy zaległości.
    koniec = koniec_podmiotu(cfg, conn)
    if wlasciciel and koniec is not None:
        ustawowy, opis = kedu.termin_wyrejestrowania(koniec, "ZWUA")
        termin = terminarz_model.przesun_na_dzien_roboczy(ustawowy)
        identyfikator_zwua = uslugi_zus.identyfikator_zwua_wlasciciela(conn, koniec=koniec)
        zlozone = identyfikator_zwua is not None and uslugi_zus.zgloszenie_zlozone(
            cfg, conn, rodzaj="ZWUA", identyfikator=identyfikator_zwua
        )
        if termin < dzisiaj and not zlozone:
            wynik.append(
                _pozycja(
                    "ZUS ZWUA właściciela",
                    "złożenie",
                    koniec.strftime("%Y-%m"),
                    terminarz_model.Termin(data=termin, opis=opis, data_ustawowa=ustawowy),
                    dzisiaj,
                    "Zgłoś: python -m eliczydlo zus wyrejestrowanie --przyczyna <kod z załącznika nr 24>; złożone poza "
                    + (
                        f"programem odnotuj: `zlozenia dodaj --kanal inny --rodzaj ZWUA --identyfikator {identyfikator_zwua} "
                        "--zlozono <data>`."
                        if identyfikator_zwua is not None
                        else "programem odnotuj po dodaniu właściciela z okresem ubezpieczenia: bez niego program nie zna "
                        "kodu tytułu."
                    ),
                )
            )
    return wynik


def _brak_xml_zakupu_w_okresie(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy okres ma zakup, którego XML nie ma na tym komputerze: `korekty_vat` zapisuje go jako `brak_xml`.
    Taki zakup nie daje K_46, więc kwota wpłaty VAT z kopii byłaby zaniżona."""
    return any(
        w.rodzaj == "brak_xml" and w.strona == "zakup"
        for w in uslugi_korekty_vat.wyjasnienia_okresu(conn, okres)
    )


_ZDANIE_BRAK_XML_NA_KOPII = (
    "XML faktury zakupu w tym okresie nie leży na tym komputerze, więc K_46 nie jest policzony. "
    "Wpłata VAT z kopii byłaby zaniżona; sprawdź ją na serwerze."
)


def zaleglosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, dzisiaj: date | None = None, z_kopii: bool = False
) -> Zaleglosci:
    """Zaległości na `dzisiaj`. Cały rachunek idzie w jednym bloku pamięci odczytu: profile, kartoteki VAT,
    ubezpieczeni i zawieszenia są czytane raz, a nie na każdy miesiąc. Szczegóły w `_zaleglosci`."""
    with odczyt.jeden_odczyt(conn), pamiec_odczytu.na_wywolanie():
        return odczyt.raz(
            ("zaleglosci", id(conn), id(cfg), dzisiaj, z_kopii),
            lambda: _zaleglosci(cfg, conn, dzisiaj=dzisiaj, z_kopii=z_kopii),
        )


def _zaleglosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, dzisiaj: date | None = None, z_kopii: bool = False
) -> Zaleglosci:
    """Wszystkie obowiązki po terminie od `cfg.data_rozpoczecia` do
    `dzisiaj` (domyślnie dzień z zegara). Czysty odczyt — nic nie mutuje.

    `z_kopii=True` to liczenie na kopii laptopa, bez XML faktur zakupu. Wpłata VAT okresu z brakującym XML
    zakupu idzie wtedy do `nie_sprawdzono`, a nie do kwoty, bo K_46 nie da się policzyć bez tego pliku.

    Termin przypadający DZIŚ nie jest zaległy: zaległe jest to, czego
    termin efektywny jest wcześniejszy niż `dzisiaj`."""
    dzisiaj = dzisiaj or date.today()
    start = cfg.data_rozpoczecia
    # Okresy po końcu podmiotu nie wchodzą do żadnej pętli: ich odmowa wyliczenia nie zdejmuje roku.
    koniec = koniec_podmiotu(cfg, conn)
    wczoraj = dzisiaj - timedelta(days=1)
    pozycje: list[Zaleglosc] = []
    nie_sprawdzono: list[Nieustalone] = []
    rozjazd = rozjazd_konca_podmiotu(cfg, conn)
    if rozjazd is not None:
        nie_sprawdzono.append(rozjazd)
    # Zaliczka PIT: rok -> okres i termin pierwszego miesiąca z przekroczonym progiem. Od niego
    # pozycja roku, a jej kwota to wymagalna kwota minus wpłaty. Opis w docstringu modułu.
    pierwszy_przekroczony: dict[int, tuple[str, terminarz_model.Termin]] = {}
    # Lata, w których jakiś miesiąc nie dał się policzyć: bez pozycji, bo stan roku nie jest znany.
    lata_bez_wyliczenia: set[int] = set()
    # Lata, za które zaliczka PIT policzyła się we wszystkich miesiącach: należność z zeznania liczy się też bez progu.
    lata_pit: set[int] = set()
    # Lata bez modułu stawek: powód jest jeden na rok, więc raz, nie co miesiąc.
    lata_bez_stawek: set[int] = set()
    # Osobno od zaliczki: odmowa składki za rok ma własny powód, nie zdejmuje odmowy zaliczki.
    lata_bez_stawek_skladki: set[int] = set()
    # Zaliczka PIT: transze roku (termin, przyrost wymagalnej kwoty na ten termin) i najwyższa
    # wymagalna kwota roku dotąd. Malejący podatek nie zmniejsza wymagalności minionych terminów.
    transze_zaliczek: dict[int, list[tuple[date, Decimal]]] = {}
    wymagane_zaliczek: dict[int, Decimal] = {}

    sp_cywilna = uslugi_spolka.jest_spolka_cywilna(cfg)
    if sp_cywilna:
        # Spółka cywilna: PIT i składkę zdrowotną płacą wspólnicy (art. 8 ust. 1 ustawy o PIT), więc
        # tor JDG jej nie dotyczy. Zostaje złożenie DRA płatnika za miesiące z osobami zgłoszonymi.
        pozycje.extend(_zalegle_dra_platnika(cfg, conn, start, wczoraj, dzisiaj))
    elif not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        # Termin zaliczki PIT ma własną regułę (nie DRA), choć dziś oba to 20.
        terminy_zaliczki: dict[str, terminarz_model.Termin] = {}
        okresy_uproszczone: set[str] = set()
        # Zaliczka kwartalna płatna na koniec kwartału: pomijana przy zawieszeniu całego kwartału, nie pojedynczego miesiąca.
        okresy_kwartalne: set[str] = set()
        # Bez filtra końca działalności: miesiąc 3 kwartału po końcu ma jeszcze termin zaliczki kwartalnej, a resztę
        # miesięcy po końcu odsiewa pętla niżej.
        for okres, termin in terminarz_model.wystapienia(start, wczoraj, terminarz_model.REGULA_ZALICZKA_PIT):
            try:
                sposob = podatki_deklaracja.sposob_zaliczek_za_okres(conn, okres, start)
            except PodatkiError:
                # Odmowa sposobu (np. kwartalne bez odpowiedzi o wcześniejszej działalności) nie daje terminu.
                # Powód wychodzi z wyliczenia tego okresu w pętli poniżej, do `nie_sprawdzono`.
                continue
            if zaliczki_sposob.zaliczka_platna_za_okres(sposob, okres):
                terminy_zaliczki[okres] = termin
                if sposob == zaliczki_sposob.SPOSOB_UPROSZCZONE:
                    okresy_uproszczone.add(okres)
                if sposob == zaliczki_sposob.SPOSOB_KWARTALNE:
                    okresy_kwartalne.add(okres)
        for okres, termin in terminarz_model.wystapienia(start, wczoraj, terminarz_model.REGULA_DRA):
            zawieszony = podatki_profil.zawieszony_caly_okres(conn, *place_kartoteka.granice_miesiaca(okres))
            rozjazd_miesiaca = False
            try:
                koniec_dzialalnosci = uslugi_okres_dzialalnosci.zakonczenie_przed_okresem(cfg, conn, okres)
            except KpirError:
                # Rozjazd daty końca: DRA zostaje jak dla trwającej działalności. Powód stoi raz w `nie_sprawdzono`
                # (`rozjazd_konca_podmiotu`), więc zaliczka i składka za ten miesiąc nie liczą się ani wg jednej, ani wg drugiej daty.
                koniec_dzialalnosci = None
                rozjazd_miesiaca = True
            # Art. 36a ust. 3 u.s.u.s.: za miesiąc zawieszenia w całości albo za miesiąc po końcu działalności (nie ma
            # wtedy składek) właściciel za siebie DRA nie składa. Płatnik z osobami zgłoszonymi albo z wypłatą z listy
            # składa DRA za te osoby, więc ani zawieszenie, ani koniec działalności go nie zwalnia. Po końcu działalności
            # zostaje też DRA z tytułu wspólnika, który od działalności jednoosobowej nie zależy (art. 8 ust. 6 pkt 4
            # u.s.u.s.).
            # Zawieszenie i koniec zdejmują DRA właściciela tylko w miesiącu bez okresu wspólnika: tytuł wspólnika (art. 8 ust. 6
            # pkt 4 u.s.u.s.) nie zależy od działalności jednoosobowej, więc jego DRA zostaje.
            wspolnik = uslugi_rozliczenie.okres_wspolnika_w_miesiacu(conn, okres)
            wlasciciel_bez_dra = (zawieszony or koniec_dzialalnosci is not None) and not wspolnik
            if (
                not wlasciciel_bez_dra or place_kartoteka.czy_platnik_skladek(conn, okres)
            ) and not zlozono_warunkiem(conn, WARUNEK_DRA, okres):
                pozycje.append(
                    _pozycja(
                        "ZUS DRA",
                        "złożenie",
                        okres,
                        termin,
                        dzisiaj,
                        _polecenie_zlozenia_dra(cfg, conn, okres),
                    )
                )
            if rozjazd_miesiaca:
                continue
            # Po końcu działalności właściciel nie ma zaliczki ani składki, oprócz miesiąca 3 kwartału przy wpłatach
            # kwartalnych (art. 44 ust. 3g-3h ustawy o PIT, art. 21 ust. 1a ustawy o ryczałcie).
            if (
                koniec_dzialalnosci is not None
                and uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, okres) is None
                and uslugi_rozliczenie.kwartal_ryczaltu_po_zakonczeniu(cfg, conn, okres) is None
            ):
                continue
            if _forma_opodatkowania(conn, okres, start) == "ryczalt":
                _zaleglosci_ryczaltu(
                    cfg,
                    conn,
                    okres,
                    termin,
                    dzisiaj,
                    wczoraj,
                    pozycje,
                    nie_sprawdzono,
                    zawieszony=zawieszony,
                    po_koncu=koniec_dzialalnosci is not None,
                )
                continue
            # Art. 44 ust. 10 ustawy o PIT: zawieszenie w całości wyklucza zaliczkę za miesiąc, a przy kwartalnej za cały
            # kwartał. Przychód zawieszonego miesiąca wchodzi do narastającej podstawy, więc zaliczka nadrabia go po
            # wznowieniu (art. 44 ust. 13). Bez zaliczki miesiąc zawieszony nie ma czego liczyć: składki też nie ma.
            if podatki_deklaracja.kwartal_zawieszony(conn, okres) if okres in okresy_kwartalne else zawieszony:
                continue
            try:
                # Rozjazd daty końca (`KpirError`) trafia do `nie_sprawdzono` jak każda inna odmowa wyliczenia.
                koniec_dzialalnosci = uslugi_okres_dzialalnosci.zakonczenie_przed_okresem(cfg, conn, okres)
                # Zaliczka za miesiąc 3 kwartału po końcu to podatek narastająco do miesiąca zakończenia.
                wynik = uslugi_podatki.dane_zaliczki(
                    cfg,
                    conn,
                    okres if koniec_dzialalnosci is None else koniec_dzialalnosci.strftime("%Y-%m"),
                ).wynik
            except Exception as blad:  # noqa: BLE001 — szeroko celowo, patrz niżej
                # Bez wyliczenia nie wiadomo, jaki jest stan roku: zaległość z
                # wcześniejszego miesiąca nie może zostać uznana za aktualną.
                lata_bez_wyliczenia.add(int(okres[:4]))
                # Wyliczenie przechodzi przez wiele modułów z własnymi
                # błędami domenowymi (brak stawek, brak ubezpieczenia,
                # okres poza działalnością...), więc wąski `except` łatwo
                # rozjechałby się z nimi. Lista nie ma paść przez jeden
                # okres, a typ wyjątku w powodzie odróżnia odmowę od błędu
                # programu.
                # Brak stawek jest jednakowy dla całego roku, więc zgłaszamy go raz za rok.
                brak_stawek = isinstance(blad, PodatkiError) and blad.kod == "podatki.brak_stawek_dla_roku"
                if not (brak_stawek and int(okres[:4]) in lata_bez_stawek):
                    obowiazek = _nazwa_zaliczki(conn, okres, start)
                    nie_sprawdzono.append(
                        Nieustalone(
                            okres,
                            obowiazek,
                            f"{obowiazek}: {nazwa_bledu(blad)}: {blad}",
                        )
                    )
                if brak_stawek:
                    lata_bez_stawek.add(int(okres[:4]))
                # Odmowa zaliczki nie zdejmuje składki zdrowotnej (np. kwartalne bez odpowiedzi o wcześniejszej
                # działalności): składka liczy się osobno, od własnej podstawy. Tak jak przy wyliczeniu zaliczki, po końcu
                # działalności i w zawieszonym miesiącu właściciel składki nie płaci (miesiąc 3 kwartału po końcu
                # trafia tu z odmową, a jego składka za miesiąc po końcu nie istnieje).
                if koniec_dzialalnosci is None and not zawieszony:
                    _skladka_pit_bez_zaliczki(
                        conn,
                        okres,
                        start,
                        termin,
                        dzisiaj,
                        pozycje,
                        nie_sprawdzono,
                        lata_bez_stawek_skladki,
                    )
                continue
            # Składka zdrowotna: próg z art. 44 ust. 15 jej nie dotyczy. Za miesiąc zawieszony w całości i po końcu
            # działalności właściciel jej nie płaci.
            if koniec_dzialalnosci is None and not zawieszony:
                _dopisz_skladke_zdrowotnej(conn, okres, wynik.skladka_zdrowotna, termin, dzisiaj, pozycje)
            lata_pit.add(int(okres[:4]))
            # Zaliczka PIT, w tym za grudzień: art. 44 ust. 6 zd. 3 ustawy o
            # PIT (t.j. Dz.U. 2026 poz. 592) — wpłata do 20 stycznia
            # następnego roku, także dla liniowca (ust. 1 pkt 1 + ust. 3f).
            # Formuła „za grudzień — przed upływem terminu na złożenie
            # zeznania” (ust. 1b, 1f, 3a, 7) dotyczy dochodów BEZ działalności
            # z art. 14, więc złożenie PIT-36L nie zwalnia z wpłaty. Ten sam
            # próg co dla innych miesięcy: art. 44 ust. 15 (zaliczki z ust. 3
            # i 3f–3h; różnica do 1000 zł włącznie nie podlega wpłacie,
            # powyżej — cała różnica).
            rok = int(okres[:4])
            termin_zaliczki = terminy_zaliczki.get(okres)
            if termin_zaliczki is None:
                # Zaliczka za ten miesiąc nie jest płatna (kwartalne, miesiąc w środku kwartału, art. 44 ust. 3g-3h):
                # nie ma czego wpłacać ani liczyć. Wcześniej `terminy_zaliczki[okres]` rzucało KeyError.
                continue
            podatek_narastajaco = wynik.zaliczka_narastajaco
            wplacono_w_terminie = _wplacono_zaliczek_do_dnia(conn, okres, termin_zaliczki.data)
            # Zaliczka uproszczona progu nie ma, więc wpłacie podlega każda dodatnia różnica.
            prog = Decimal("0") if okres in okresy_uproszczone else _PROG_ZALICZKI_PIT
            przekroczono = podatek_narastajaco - wplacono_w_terminie > prog
            # Wymagane narastająco na ten termin: cały podatek narastająco, gdy próg przekroczony, inaczej to,
            # co już wpłacono. Wymagalna kwota nie maleje: strata w kolejnym miesiącu obniża podatek, ale nie
            # cofa zaliczki, która minęła niezapłacona (art. 51 § 2 OP). Dlatego przyrost to nadwyżka nad
            # najwyższym wymaganiem roku, a jego transza ma termin tego miesiąca.
            wymagane = podatek_narastajaco if przekroczono else wplacono_w_terminie
            wymagane_dotad = wymagane_zaliczek.get(rok, Decimal("0"))
            if wymagane > wymagane_dotad:
                transze_zaliczek.setdefault(rok, []).append((termin_zaliczki.data, wymagane - wymagane_dotad))
                wymagane_zaliczek[rok] = wymagane
            if przekroczono and rok not in pierwszy_przekroczony:
                pierwszy_przekroczony[rok] = (okres, termin_zaliczki)

        for rok_zaliczek in sorted(lata_pit - lata_bez_wyliczenia):
            pierwszy = pierwszy_przekroczony.get(rok_zaliczek)
            forma_roku = _forma_opodatkowania(conn, f"{rok_zaliczek}-01", start)
            # Art. 53a OP: odsetki od zaliczek liczy się na dzień złożenia zeznania, a bez zeznania na ostatni
            # dzień jego terminu. Złożenie czyta się z rejestru po wzorze roku, tak jak zeznanie niżej.
            termin_zeznania_roku = terminarz_model.przesun_na_dzien_roboczy(date(rok_zaliczek + 1, 4, 30))
            zlozono_zeznanie = (
                data_zlozenia_warunkiem(conn, _WARUNEK_ZEZNANIA[forma_roku], str(rok_zaliczek))
                if forma_roku is not None
                else None
            )
            # Dopłata z zeznania to różnica między podatkiem z zeznania a wpłatami (art. 45 ust. 4 pkt 1
            # ustawy o PIT). Wpłaty zaliczek roku do dziś i dopłata zdejmują najstarsze transze; reszta to zaległość.
            doplata = _wplacono(conn, wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA, f"{rok_zaliczek}-12")
            # Bez pliku zeznania program nie zna podatku z niego: dopłata mogła pokryć cały podatek, więc mówi to wprost.
            plik_zeznania = (
                zeznanie_plik.zobowiazanie_zlozonego(conn, rodzaj=_ZEZNANIE_Z_PODATKIEM[forma_roku], rok=rok_zaliczek)
                if forma_roku in _ZEZNANIE_Z_PODATKIEM
                else None
            )
            brak_pliku_zeznania = (
                " Program nie zna podatku z tego zeznania (nie ma w rejestrze pliku, który złożono). Jeśli "
                "dopłata pokryła cały podatek z zeznania, tej kwoty nie wpłacaj: zostały tylko odsetki."
                if doplata > 0 and zlozono_zeznanie is not None and plik_zeznania is None
                else ""
            )
            przyrosty = transze_zaliczek.get(rok_zaliczek, [])
            # Nazwa wg miesiąca z przekroczonym progiem; bez niego wg grudnia roku (tylko do nazwy odsetek).
            obowiazek = _nazwa_zaliczki(conn, pierwszy[0] if pierwszy is not None else f"{rok_zaliczek}-12", start)
            # Art. 45 ust. 1 ustawy o PIT: zeznanie złożone przed 15 lutego uznaje się za złożone 15 lutego. Do tego dnia
            # niezapłacona zaliczka (także za grudzień, art. 44 ust. 6) jest zaległością w pełnej kwocie, jak bez zeznania.
            poczatek_terminu_zeznania = date(rok_zaliczek + 1, 2, 15)
            if zlozono_zeznanie is None or dzisiaj < poczatek_terminu_zeznania:
                if pierwszy is None:
                    # Bez przekroczonego progu nie ma zaliczki do wpłaty: należność liczy się dopiero po złożeniu zeznania.
                    continue
                okres_pozycji, termin_pozycji = pierwszy
                # Bez zeznania odsetki od zaliczek stoją na ostatnim dniu jego terminu (art. 53a § 1 OP), jeżeli ten minął.
                odsetki_do = termin_zeznania_roku if termin_zeznania_roku < dzisiaj else None
                do_zdjecia = _wplacono_zaliczek_do_dnia(conn, f"{rok_zaliczek}-12", dzisiaj) + doplata
                principal = sum((kwota for _, kwota in przyrosty), Decimal("0")) - do_zdjecia
                if principal <= 0:
                    continue
                transze = _zdejmij_najstarsze(tuple(przyrosty), do_zdjecia)
                pozycja = _pozycja(
                    obowiazek,
                    "wpłata",
                    okres_pozycji,
                    termin_pozycji,
                    dzisiaj,
                    _naprawa_wplaty(wplaty.RODZAJ_ZALICZKA_PIT, okres_pozycji),
                    brakuje=principal,
                )
                dopisek_doplaty = (
                    f" Dopłata z zeznania pokryła {formatuj_kwote(doplata)} zł." if doplata > 0 else ""
                ) + brak_pliku_zeznania
                termin_tekst = termin_pozycji.data.strftime("%d.%m.%Y")
                # Bez złożonego zeznania program nie zna podatku rocznego, więc odsetek od niego nie liczy: tylko od zaliczki.
                zdanie_o_zeznaniu = (
                    f" Zeznanie złożone {zlozono_zeznanie:%d.%m.%Y} uznaje się za złożone "
                    f"{poczatek_terminu_zeznania:%d.%m.%Y} (art. 45 ust. 1 ustawy o PIT), więc do tego dnia nie zwalnia "
                    "z wpłaty zaliczki."
                    if zlozono_zeznanie is not None
                    else f" Bez złożonego zeznania odsetki od tej zaliczki liczą się najwyżej do {termin_zeznania_roku:%d.%m.%Y}, "
                    "czyli ostatniego dnia terminu zeznania (art. 53a § 1 OP). Odsetek od podatku rocznego od 1.05 "
                    "program nie liczy: bez złożonego zeznania nie zna jego kwoty."
                )
                if okres_pozycji in okresy_uproszczone:
                    # Zaliczka uproszczona (art. 44 ust. 6b) to 1/12 podatku obliczonego od dochodu z wcześniejszego
                    # zeznania, bez progu kwotowego i bez podatku narastająco od początku roku: inne zdanie niż dla progowej.
                    opis = (
                        f"{obowiazek} za {okres_pozycji}: na dzień terminu {termin_tekst} wpłacona zaliczka "
                        "była niższa niż należna zaliczka uproszczona (art. 44 ust. 6b ustawy o PIT, 1/12 podatku "
                        "obliczonego od dochodu z wcześniejszego zeznania), a bez progu wpłacie podlega cała różnica"
                    )
                else:
                    opis = (
                        f"{obowiazek} za {okres_pozycji}: na dzień terminu {termin_tekst} podatek należny od dochodu "
                        "od początku roku przewyższył wpłacone zaliczki o więcej niż 1 000 zł, więc "
                        "wpłacie podlegała cała różnica (art. 44 ust. 15 ustawy o PIT)"
                    )
                pozycje.append(
                    replace(
                        pozycja,
                        transze=transze,
                        odsetki_do=odsetki_do,
                        zdanie=(
                            f"{opis}; do dziś brakuje {formatuj_kwote(principal)} zł, termin minął "
                            f"{pozycja.dni_po_terminie} dni temu.{dopisek_doplaty}{zdanie_o_zeznaniu}"
                        ),
                    )
                )
                continue
            # Po złożeniu zeznania (art. 53a § 1 OP) odsetki od niezapłaconych w terminie zaliczek liczą się do
            # wcześniejszego z dni: złożenia zeznania albo ostatniego dnia jego terminu. Tym dniem tnie się też wpłaty
            # zaliczek, które zdejmują transze przed odsetkami.
            zeznanie = zlozono_zeznanie
            # Art. 45 ust. 1 ustawy o PIT: zeznanie złożone przed 15 lutego uznaje się za złożone 15 lutego, więc odsetki liczą się
            # od tej daty, nie od wcześniejszego dnia. Termin zeznania tnie je z góry (art. 53a § 1 OP).
            odsetki_do_zeznania = min(max(zeznanie, poczatek_terminu_zeznania), termin_zeznania_roku)
            niezaplacone_w_zeznaniu = _zdejmij_najstarsze(
                tuple(przyrosty), _wplacono_zaliczek_do_dnia(conn, f"{rok_zaliczek}-12", odsetki_do_zeznania)
            )
            wplacono_zaliczek = _wplacono_zaliczek_do_dnia(conn, f"{rok_zaliczek}-12", dzisiaj)
            # Wpłaty zaliczek po złożeniu zeznania dzielą się proporcjonalnie na zaległość i odsetki (art. 55 § 2 OP), a wpłata
            # wyznaczona na odsetki (`odsetki_zaliczek_pit`) idzie tylko na odsetki. Odsetki pokryte wpłatami zmniejszają pozycję
            # odsetek, a tylko część z zaliczek zmniejsza należność z zeznania.
            z_zeznaniem = sum((kwota for _, kwota in niezaplacone_w_zeznaniu), Decimal("0"))
            odsetki_z_zaliczek = Decimal("0")
            zaliczka_po_zeznaniu = z_zeznaniem
            odsetki_zaplacone = Decimal("0")
            if niezaplacone_w_zeznaniu and pierwszy is not None:
                okres_pozycji, termin_pozycji = pierwszy
                pozycja_odsetek = Zaleglosc(
                    obowiazek=obowiazek,
                    czego_brak="odsetki",
                    okres=okres_pozycji,
                    termin=termin_pozycji.data,
                    termin_ustawowy=termin_pozycji.data_ustawowa,
                    dni_po_terminie=(dzisiaj - termin_pozycji.data).days,
                    brakuje=Decimal("0"),
                    zdanie="",
                    naprawa=_naprawa_wplaty(wplaty.RODZAJ_ODSETKI_ZALICZEK_PIT, f"{rok_zaliczek}-12"),
                    transze=niezaplacone_w_zeznaniu,
                    odsetki_do=odsetki_do_zeznania,
                )
                naliczone = _z_odsetkami(pozycja_odsetek, dzisiaj).odsetki or Decimal("0")
                wplaty_po_zeznaniu = [
                    (w.data_wplaty, w.kwota)
                    for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)
                    if w.okres[:4] == str(rok_zaliczek) and odsetki_do_zeznania < w.data_wplaty <= dzisiaj
                ]
                odsetki_z_zaliczek, zaliczka_po_zeznaniu = _podzial_wplat_po_zeznaniu(
                    wplaty_po_zeznaniu, z_zeznaniem, naliczone
                )
                # Wpłata wyznaczona na odsetki nie wchodzi do zeznania ani do sumy zaliczek, więc zmniejsza tylko odsetki.
                odsetki_wyznaczone = min(
                    wplaty.suma_zaplacona_za_okresy_do(
                        conn,
                        rodzaj=wplaty.RODZAJ_ODSETKI_ZALICZEK_PIT,
                        rok=rok_zaliczek,
                        do_miesiaca=f"{rok_zaliczek}-12",
                    ),
                    max(naliczone - odsetki_z_zaliczek, Decimal("0")),
                )
                odsetki_zaplacone = odsetki_z_zaliczek + odsetki_wyznaczone
                dopisek = (
                    f" Pokryte wpłatami: {formatuj_kwote(odsetki_z_zaliczek)} zł z wpłat zaliczek po tym dniu "
                    f"(art. 55 § 2 OP) i {formatuj_kwote(odsetki_wyznaczone)} zł z wpłat na odsetki."
                    if odsetki_zaplacone > 0
                    else ""
                )
                pozycje.append(
                    replace(
                        pozycja_odsetek,
                        odsetki_zaplacone=odsetki_zaplacone,
                        zdanie=(
                            f"{obowiazek} za {okres_pozycji}: odsetki od zaliczek niezapłaconych w terminie, liczone "
                            f"do {odsetki_do_zeznania:%d.%m.%Y}: dnia złożenia zeznania (przed 15 lutego liczy się od "
                            f"15 lutego, art. 45 ust. 1 ustawy o PIT) albo ostatniego dnia jego terminu, co wcześniej "
                            f"(art. 53a § 1 OP).{dopisek}{brak_pliku_zeznania}"
                        ),
                    )
                )
            elif niezaplacone_w_zeznaniu:
                # Transze bez przekroczonego progu nie mają miesiąca, który program mógłby wskazać przy odsetkach: zgłasza to, nie zgaduje.
                nie_sprawdzono.append(
                    Nieustalone(
                        f"{rok_zaliczek}-12",
                        obowiazek,
                        f"{obowiazek}: odsetki od zaliczek niezapłaconych w terminie, a żaden miesiąc roku nie "
                        "przekroczył progu, więc program nie wskazuje miesiąca",
                    )
                )
            obowiazek_doplaty = uslugi_decyzje.NAZWY_ZOBOWIAZAN["doplata-zeznania"]
            try:
                zeznanie_podatku = _podatek_z_zeznania(cfg, conn, rok_zaliczek, forma_roku)
            except Exception as blad:  # noqa: BLE001 — odmowa wyliczenia nie zdejmuje odsetek ani zaliczek z zeznania
                nie_sprawdzono.append(
                    Nieustalone(
                        f"{rok_zaliczek}-12",
                        obowiazek_doplaty,
                        f"{obowiazek_doplaty}: podatek roczny za {rok_zaliczek} nieustalony: {nazwa_bledu(blad)}: {blad}",
                    )
                )
                # Bez podatku z zeznania nie ma pełnej należności, ale zaliczki niezapłacone w terminie zostają na liście: wpłaty po
                # złożeniu zeznania i dopłata je zdejmują. Podatku nie znamy, więc kwota może być inna: gdy podatek jest niższy
                # niż zaliczki, należność wychodzi mniejsza albo zero. Zdanie pozycji mówi o tym wprost.
                zostaje = max(zaliczka_po_zeznaniu - doplata, Decimal("0"))
                if zostaje > 0 and termin_zeznania_roku <= wczoraj:
                    termin_zostalo = terminarz_model.Termin(
                        data=termin_zeznania_roku,
                        opis=f"Zeznanie roczne za {rok_zaliczek}",
                        data_ustawowa=date(rok_zaliczek + 1, 4, 30),
                    )
                    pozycja_zostalo = _pozycja(
                        obowiazek_doplaty,
                        "wpłata",
                        f"{rok_zaliczek}-12",
                        termin_zostalo,
                        dzisiaj,
                        _naprawa_wplaty(wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA, f"{rok_zaliczek}-12"),
                        brakuje=zostaje,
                    )
                    pozycje.append(
                        replace(
                            pozycja_zostalo,
                            transze=((termin_zeznania_roku, zostaje),),
                            zaliczkowa=zostaje,
                            zdanie=(
                                f"{obowiazek_doplaty} za {rok_zaliczek}: podatek z zeznania złożonego "
                                f"{zeznanie:%d.%m.%Y} nieznany, więc program nie zna należności z zeznania. Zostają zaliczki "
                                f"niezapłacone w terminie {formatuj_kwote(zostaje)} zł, bez wpłat po zeznaniu i dopłaty. "
                                "Ta kwota nie jest należnością: gdy podatek jest niższy niż zaliczki, należność będzie mniejsza albo zerowa. "
                                f"Termin {termin_zeznania_roku:%d.%m.%Y} minął {pozycja_zostalo.dni_po_terminie} dni temu."
                            ),
                        )
                    )
                continue
            # Wpłaty zaliczek po złożeniu zeznania odejmują się bez części, którą pokryły odsetki (art. 55 § 2 OP).
            wplacono_netto = wplacono_zaliczek - odsetki_z_zaliczek
            zaliczki_platnikow = zeznanie_podatku.zaliczki_nie_przez_podatnika
            naleznosc = max(
                zeznanie_podatku.podatek - wplacono_netto - zaliczki_platnikow - doplata,
                Decimal("0"),
            )
            if naleznosc <= 0 or termin_zeznania_roku > wczoraj:
                continue
            termin_naleznosci = terminarz_model.Termin(
                data=termin_zeznania_roku,
                opis=f"Zeznanie roczne za {rok_zaliczek}",
                data_ustawowa=date(rok_zaliczek + 1, 4, 30),
            )
            # Odsetki od zaliczek kończą się w `odsetki_do_zeznania`, więc cała należność z zeznania liczy odsetki od
            # terminu (art. 53a § 1 OP). Część zaliczkowa nie ma drugiego naliczenia: jest w pozycji odsetek tylko do tego dnia.
            zaliczkowa = min(naleznosc, zaliczka_po_zeznaniu)
            if zeznanie_podatku.z_pliku:
                zrodlo = f"należność z zeznania złożonego {zeznanie:%d.%m.%Y} (plik zapisany przez program):"
            else:
                zrodlo = (
                    f"wyliczenie programu bez ulg i małżonka, a nie kwota z zeznania złożonego {zeznanie:%d.%m.%Y}:"
                )
            transze_naleznosci = ((termin_zeznania_roku, naleznosc),)
            # Należność z zeznania to dopłata: obowiązek i okres (RRRR-12) jak w wpłacie `RODZAJ_DOPLATA_Z_ZEZNANIA`,
            # a decyzja organu rozkłada ją po tej samej nazwie i roku, więc kwota nie pojawia się w dwóch pozycjach.
            okres_doplaty = f"{rok_zaliczek}-12"
            pozycja = _pozycja(
                obowiazek_doplaty,
                "wpłata",
                okres_doplaty,
                termin_naleznosci,
                dzisiaj,
                _naprawa_wplaty(wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA, okres_doplaty),
                brakuje=naleznosc,
            )
            pozycje.append(
                replace(
                    pozycja,
                    transze=transze_naleznosci,
                    zaliczkowa=zaliczkowa,
                    zdanie=(
                        f"{obowiazek_doplaty} za {rok_zaliczek}: {zrodlo} podatek roczny "
                        f"{formatuj_kwote(zeznanie_podatku.podatek)} zł minus wpłacone zaliczki "
                        f"{formatuj_kwote(wplacono_netto)} zł (bez części, którą pokryły odsetki), minus zaliczki płatników "
                        f"i małżonka {formatuj_kwote(zaliczki_platnikow)} zł i dopłata {formatuj_kwote(doplata)} zł, do zapłaty "
                        f"{formatuj_kwote(naleznosc)} zł, termin {termin_zeznania_roku:%d.%m.%Y} minął "
                        f"{pozycja.dni_po_terminie} dni temu."
                    ),
                )
            )
            continue

        # Zeznanie roczne za rok R: do 30.04 roku R+1 (art. 45 ust. 1 ustawy o PIT,
        # art. 21 ust. 2 pkt 2 ustawy o ryczałcie), tylko dla lat od 2026. Wzór zeznania
        # (PIT-36L, PIT-36, PIT-28) bierze się z formy z profilu na początek roku R. Złożenie
        # czyta się z rejestru po rodzaju i roku, w dowolnym kanale: zeznanie składa się też
        # poza programem. Wysyłka na bramkę testową nie zostawia wiersza w rejestrze, więc
        # zaległości nie zdejmuje.
        # Zeznanie za rok po zakończeniu działalności nie powstaje, więc pętla kończy się na roku końca włącznie.
        ostatni_rok = wczoraj.year if koniec is None else min(wczoraj.year, koniec.year)
        for rok in range(max(_PIERWSZY_ROK_ZEZNANIA_PIT36L, start.year), ostatni_rok + 1):
            ustawowy = date(rok + 1, 4, 30)
            termin_zeznania = terminarz_model.Termin(
                data=terminarz_model.przesun_na_dzien_roboczy(ustawowy),
                opis=f"Zeznanie roczne za {rok}",
                data_ustawowa=ustawowy,
            )
            if termin_zeznania.data > wczoraj:
                continue
            data_profilu = podatki_profil.dni_okresu(f"{rok}-01", start)[0]
            forma = _forma_opodatkowania(conn, f"{rok}-01", start)
            if forma is None:
                nie_sprawdzono.append(
                    Nieustalone(
                        str(rok),
                        "zeznanie roczne",
                        "zeznanie roczne: żaden profil podatkowy nie obejmuje "
                        f"{data_profilu:%d.%m.%Y} (pierwszego dnia roku albo "
                        "działalności) — program nie wie, czy podatnik "
                        "rozlicza się liniowo, skalą czy ryczałtem",
                    )
                )
                continue
            deklaracja = terminarz_model.opis_formy(forma).zeznanie
            if zlozono_warunkiem(conn, _WARUNEK_ZEZNANIA[forma], str(rok)):
                continue
            pozycje.append(
                _pozycja(
                    f"Zeznanie {deklaracja}",
                    "złożenie",
                    str(rok),
                    termin_zeznania,
                    dzisiaj,
                    "złożone poza programem: python -m eliczydlo zlozenia dodaj "
                    f"--kanal inny --rodzaj {deklaracja} --okres {rok} "
                    "--zlozono <data z UPO>",
                )
            )

    else:
        # Tor ksiąg: deklaracja rozliczeniowa PŁATNIKA składek. Dzień
        # terminu bierze z formy prawnej podmiotu (art. 47 ust. 1 u.s.u.s.:
        # 15. osoba prawna, 20. pozostałe), nie z rodzaju księgi — patrz
        # `uslugi.zus.regula_dra_terminu`. Pozycja tylko za miesiące, w
        # których kartoteka płacowa ma kogoś do zgłoszenia: bez nich podmiot
        # nie jest płatnikiem (art. 4 pkt 2 u.s.u.s.) i żadnej deklaracji nie
        # składa, więc milczenie jest tu prawdą, a nie zgadywaniem. Wpłata
        # składek płatnika (IX.02) w tym samym torze: zapłata za okres
        # (`ZUS DRA` / `zapłata`) pod złożeniem, z tą samą regułą terminu.
        pozycje.extend(_zalegle_dra_platnika(cfg, conn, start, wczoraj, dzisiaj))

        zalegle_cit, nieustalone_cit = _zalegle_zaliczki_cit(cfg, conn, dzisiaj)
        pozycje.extend(zalegle_cit)
        nie_sprawdzono.extend(nieustalone_cit)

    # Wpłata DRA jest w obu torach: składki z zatwierdzonych list płac, a bez nich składki właściciela JDG
    # za miesiąc, w którym jest też wspólnikiem jednoosobowej spółki. Kwoty jak w płatnościach miesiąca.
    for okres, termin in terminarz_model.wystapienia(start, wczoraj, uslugi_zus.regula_dra_terminu(cfg)):
        # Po zakończeniu działalności zostaje DRA płatnika (za miesiąc z wypłatą) i z tytułu wspólnika (art. 8 ust. 6
        # pkt 4 u.s.u.s.), składki z działalności jednoosobowej już nie.
        if (
            okres_po_koncu(okres, koniec)
            and not place_kartoteka.czy_platnik_skladek(conn, okres)
            and not uslugi_rozliczenie.okres_wspolnika_w_miesiacu(conn, okres)
        ):
            continue
        # Zawieszenie w całości zdejmuje składki właściciela, nie płatnika: miesiąc z osobami zgłoszonymi ma DRA do zapłaty.
        if (
            podatki_profil.zawieszony_caly_okres(conn, *place_kartoteka.granice_miesiaca(okres))
            and not place_kartoteka.czy_platnik_skladek(conn, okres)
            and not uslugi_rozliczenie.okres_wspolnika_w_miesiacu(conn, okres)
        ):
            continue
        try:
            if uslugi_zus.dra_za_okres(cfg, conn, okres):
                naleznosc_zus = uslugi_zus.naleznosc_dra(cfg, conn, okres, dzisiaj)
            elif not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(
                cfg
            ) and uslugi_rozliczenie.okres_wspolnika_w_miesiacu(conn, okres):
                naleznosc_zus = uslugi_zus.naleznosc_skladek_wlasciciela(cfg, conn, okres, dzisiaj)
            else:
                # Bez DRA za ten miesiąc (spółka bez listy z wypłatą, JDG bez osób) nie ma składek do zapłaty: zero, nie „nie sprawdzono”.
                continue
        except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
            nie_sprawdzono.append(Nieustalone(okres, "ZUS DRA wpłata", f"ZUS DRA wpłata: {blad}"))
            continue
        nalezne = naleznosc_zus.kwota
        brakuje = nalezne - _wplacono(conn, wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, okres)
        if brakuje <= 0:
            continue
        pozycje.append(
            _pozycja(
                "ZUS DRA",
                "wpłata",
                okres,
                termin,
                dzisiaj,
                f"python -m eliczydlo place wplata --okres {okres} --data <data wpłaty> --kwota <kwota z przelewu>",
                brakuje=brakuje,
                dopisek=naleznosc_zus.uwaga,
            )
        )

    # Składki społeczne właściciela JDG poza DRA: stoją na rachunku składkowym, bez listy płac. Ta sama reguła
    # i kwota co w płatnościach miesiąca (`uslugi.rozliczenie._zobowiazanie_skladek_spolecznych_jdg`).
    for okres, termin in _wystapienia_do_zakonczenia(
        start, wczoraj, uslugi_zus.regula_dra_terminu(cfg), koniec
    ):
        if podatki_profil.zawieszony_caly_okres(conn, *place_kartoteka.granice_miesiaca(okres)):
            # Zawieszenie w całości: właściciel nie płaci składek społecznych za ten miesiąc.
            continue
        try:
            if not uslugi_rozliczenie.skladki_spoleczne_jdg_poza_dra(cfg, conn, okres):
                continue
            if uslugi_okres_dzialalnosci.zakonczenie_przed_okresem(cfg, conn, okres) is not None:
                # Po końcu działalności nie ma składek właściciela, także przy otwartym okresie ubezpieczenia.
                continue
            nalezne = uslugi_zus.skladki_spoleczne_jdg_do_zaplaty(cfg, conn, okres)
        except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError, KpirError) as blad:
            if isinstance(blad, KpirError) and rozjazd is not None:
                # Rozjazd daty końca ma jeden powód w `nie_sprawdzono` (`rozjazd_konca_podmiotu`), bez powtórki za każdy miesiąc.
                continue
            nazwa = uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA
            nie_sprawdzono.append(Nieustalone(okres, nazwa, f"{nazwa}: {blad}"))
            continue
        brakuje = nalezne - _wplacono(conn, wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, okres)
        if brakuje <= 0:
            continue
        pozycje.append(
            _pozycja(
                uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA,
                "wpłata",
                okres,
                termin,
                dzisiaj,
                _naprawa_wplaty(wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, okres),
                brakuje=brakuje,
            )
        )

    # Zaliczki PIT płatnika (PIT-4) są w obu torach: wypłata z zatwierdzonej listy
    # to zaliczka pobrana przez płatnika, niezależnie od rodzaju księgi (art. 42 ust. 1).
    # Miesiąc z pozycją bez rodzaju umowy nie ma kwoty PIT-4 ani PIT-8AR: jeden wpis z poleceniem zamiast kwoty.
    for okres, pozycje_bez_rodzaju in sorted(place_lista.okresy_bez_rodzaju(conn).items()):
        termin = terminarz_model.termin_pit4(okres)
        if termin.data > wczoraj:
            continue
        nie_sprawdzono.append(
            Nieustalone(okres, "PIT-4 i PIT-8AR", place_lista.komunikat_bez_rodzaju(okres, pozycje_bez_rodzaju))
        )
    for okres, sume in sorted(place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn).items()):
        termin = terminarz_model.termin_pit4(okres)
        if termin.data > wczoraj:
            continue
        brakuje = sume - _wplacono(conn, wplaty.RODZAJ_ZALICZKA_PIT4, okres)
        if brakuje <= 0:
            continue
        pozycje.append(
            _pozycja(
                "Zaliczka PIT-4",
                "wpłata",
                okres,
                termin,
                dzisiaj,
                _naprawa_wplaty(wplaty.RODZAJ_ZALICZKA_PIT4, okres),
                brakuje=brakuje,
            )
        )

    # Zryczałtowany podatek z zleceń 12 % (PIT-8AR) płaci płatnik tym samym terminem co zaliczkę PIT-4
    # (art. 42 ust. 1 ustawy o PIT). Bez tej pętli nieopłacony ryczałt nie zostawiałby śladu w zaległościach.
    for okres, podatek in sorted(uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(conn).items()):
        termin = terminarz_model.termin_pit8ar_zlecen(okres)
        if termin.data > wczoraj:
            continue
        brakuje = podatek - _wplacono(conn, wplaty.RODZAJ_ZALICZKA_PIT8AR, okres)
        if brakuje <= 0:
            continue
        pozycje.append(
            _pozycja(
                "PIT-8AR (zlecenia 12 %)",
                "wpłata",
                okres,
                termin,
                dzisiaj,
                _naprawa_wplaty(wplaty.RODZAJ_ZALICZKA_PIT8AR, okres),
                brakuje=brakuje,
                dopisek=uslugi_podatki.uwaga_nadplaty_pit4_przy_pit8ar(conn, okres),
            )
        )

    for okres, termin in terminarz_model.wystapienia(start, wczoraj, terminarz_model.REGULA_JPK_VAT):
        # Po końcu zostaje tylko miesiąc 3 kwartału zakończenia u rozliczającego VAT kwartalnie: jego deklaracja i
        # wpłata obejmują miesiące sprzed końca (art. 99 ust. 2 i art. 103 ust. 2 ustawy o VAT).
        po_koncu = koniec is not None and okres_po_koncu(okres, koniec)
        if koniec is not None and po_koncu and okres != zaliczki_sposob.miesiac_3_kwartalu(koniec):
            continue
        # Miesiąc 3 kwartału po końcu składa JPK tylko podatnik, który składał go w miesiącu końca. O tym rozstrzyga
        # profil za miesiąc końca, bo za miesiąc po końcu profil już nie obejmuje dnia. Brak odpowiedzi idzie do `nie_sprawdzono`.
        if koniec is not None and po_koncu:
            dotyczy = podatki_profil.jpk_dotyczy_okresu(cfg, conn, koniec.strftime("%Y-%m"), start)
            if dotyczy is None:
                nie_sprawdzono.append(
                    Nieustalone(
                        okres,
                        "JPK_V7M",
                        f"JPK_V7M za {okres} (miesiąc 3 kwartału po końcu działalności): program nie umiał ustalić, "
                        f"czy podatnik składał JPK w miesiącu końca {koniec:%m.%Y}, bo "
                        + (
                            "kartoteka statusu VAT spółki"
                            if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
                            else "profil"
                        )
                        + " nie rozstrzyga tego dnia.",
                    )
                )
                continue
        else:
            dotyczy, powod = podatki_profil.jpk_dotyczy_okresu_z_powodem(cfg, conn, okres, start)
        if dotyczy is None:
            nie_sprawdzono.append(
                Nieustalone(
                    okres,
                    "JPK_V7M",
                    powod
                    or (
                        "JPK_V7M: program nie umiał rozstrzygnąć stanu VAT tego okresu — część dni nie ma wpisu "
                        "kartoteki statusu VAT spółki, a przy dniach z wpisem program nie czyta statusu z configu "
                        "(ekran „VAT i JPK”: kartoteka obejmująca cały okres)."
                        if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
                        else "JPK_V7M: program nie umiał rozstrzygnąć stanu VAT tego "
                        "okresu — część dni nie ma profilu podatkowego, a przy "
                        "dniach z profilem program nie czyta statusu z configu "
                        "(ekran „Profile podatkowe”: profil obejmujący cały "
                        "okres)."
                    ),
                )
            )
            continue
        if not dotyczy:
            continue
        # Metoda podatnika z profilu: tri-stan (`podatki.profil
        # .jpk_kwartalny`). `None` = metody nie wolno wybrać (brak profilu
        # obejmującego okres) — złożenie i wpłata trafiają do
        # `nie_sprawdzono`, nigdy cicho na tor miesięczny.
        metoda = (
            podatki_profil.jpk_kwartalny_na_dzien(conn, koniec)
            if koniec is not None and po_koncu
            else podatki_profil.jpk_kwartalny(conn, okres, start)
        )
        if metoda is None:
            if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
                # Metodę rozstrzyga dzień, który program zna: dzień końca przy zaległości po końcu, a poza tym cały okres.
                if koniec is not None and po_koncu:
                    pierwszy_d, ostatni_d = koniec, koniec
                else:
                    pierwszy_d, ostatni_d = uslugi_vat_spolki.zakres_jpk(okres, kwartalna=True, od_dzialalnosci=start)
                powod_metody = (
                    "JPK_V7M: żaden wpis kartoteki statusu VAT spółki obejmujący cały okres nie mówi „czynny” "
                    "z częstotliwością — program nie może wybrać metody JPK (miesięczna albo kwartalna, "
                    "art. 99 ust. 2 i 3 ustawy o VAT). "
                    + uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy_d, ostatni=ostatni_d)
                    + " "
                    + podatki_profil.ZDANIE_O_ZMIANIE_METODY
                )
            else:
                powod_metody = (
                    "JPK_V7M: żaden profil podatkowy obejmujący cały okres nie "
                    "mówi „czynny” — program nie może wybrać metody JPK (miesięczna "
                    "albo kwartalna, art. 99 ust. 2 i 3 ustawy o VAT). Uzupełnij "
                    "profil w kartotece (ekran „Profile podatkowe”) i sprawdź "
                    "ponownie. " + podatki_profil.ZDANIE_O_ZMIANIE_METODY
                )
            nie_sprawdzono.append(Nieustalone(okres, "JPK_V7M", powod_metody))
            continue
        if po_koncu and not metoda:
            # Miesięczny podatnik po końcu nie składa JPK za miesiąc 3: ostatnim jest miesiąc końca.
            continue
        if metoda:
            # Plik JPK_V7K jest obowiązkowy za KAŻDY miesiąc kwartału (ewidencja;
            # deklaracja kwartalna tylko w pliku za ostatni miesiąc — patrz
            # `jpk.v7k`), więc złożenie sprawdza się po miesiącach jak przy V7M.
            if not zlozono_warunkiem(conn, WARUNEK_JPK_V7K, okres):
                pozycje.append(
                    _pozycja(
                        "JPK_V7K",
                        "złożenie",
                        okres,
                        termin,
                        dzisiaj,
                        f"python -m eliczydlo jpk v7k --okres {okres}, potem jpk wyslij-v7k; "
                        "złożony poza programem: zlozenia dodaj --kanal jpk_v7k "
                        "--rodzaj "
                        f"JPK_V7K --okres {okres} --zlozono <data z UPO>",
                    )
                )
            # Wpłata VAT przy kwartale jest JEDNA za cały kwartał, do 25. dnia
            # miesiąca po kwartale (art. 103 ust. 2 ustawy o VAT, t.j.
            # Dz.U. 2026 poz. 1263; zaliczki miesięczne z ust. 2a-2g zostały
            # uchylone). Kwota to P_51 deklaracji kwartalnej z
            # `jpk.dane.zbierz_kwartal`; miesiące 1 i 2 kwartału wpłaty nie mają
            # w ogóle, więc nie trafiają ani do pozycji, ani do
            # `nie_sprawdzono`.
            if int(okres[5:7]) % 3 == 0:
                # P_51 kwartału czyta się w tym samym `try`: brak P_39 to pozycja „nie sprawdzono” z powodem,
                # a nie wyjątek, który wywraca cały ekran zaległości.
                try:
                    if z_kopii and _brak_xml_zakupu_w_okresie(conn, okres):
                        raise NieprawidloweDaneError(_ZDANIE_BRAK_XML_NA_KOPII, kod="zaleglosci.brak_xml_na_kopii")
                    dane_kwartalu = jpk_dane.zbierz_kwartal(
                        conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
                    )
                    # Odmowa obniżenia (P_51 nie zgadza się z zapisanym wpisem) dotyczy tylko tego okresu:
                    # wyjątek ma trafić do `nie_sprawdzono`, a nie zrywać całej listy zaległości.
                    nalezny_vat = jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, dane_kwartalu.kwartal_dane.p_51_do_zaplaty)
                except Exception as blad:  # noqa: BLE001 — szeroko celowo, jak wyżej
                    nie_sprawdzono.append(
                        Nieustalone(
                            okres,
                            "wpłata VAT",
                            f"wpłata VAT (kwartal, JPK_V7K): "
                            f"{nazwa_bledu(blad)}: {blad}",
                        )
                    )
                    continue
                brakuje_vat = nalezny_vat - _wplacono(conn, wplaty.RODZAJ_VAT, okres)
                if nalezny_vat > 0 and brakuje_vat > 0:
                    pozycje.append(
                        _pozycja(
                            "VAT (kwartał)",
                            "wpłata",
                            okres,
                            termin,
                            dzisiaj,
                            _naprawa_wplaty(wplaty.RODZAJ_VAT, okres),
                            brakuje=brakuje_vat,
                        )
                    )
            continue
        if not zlozono_warunkiem(conn, WARUNEK_JPK, okres):
            pozycje.append(
                _pozycja(
                    "JPK_V7M",
                    "złożenie",
                    okres,
                    termin,
                    dzisiaj,
                    f"python -m eliczydlo jpk v7m --okres {okres}, potem jpk wyslij; "
                    "złożony poza programem: zlozenia dodaj --kanal inny --rodzaj "
                    f"JPK_V7M --okres {okres} --zlozono <data z UPO>",
                )
            )
        try:
            if z_kopii and _brak_xml_zakupu_w_okresie(conn, okres):
                raise NieprawidloweDaneError(_ZDANIE_BRAK_XML_NA_KOPII, kod="zaleglosci.brak_xml_na_kopii")
            nalezny_vat = jpk_dane.nalezny_vat_po_obnizeniu(
                conn,
                okres,
                jpk_dane.zbierz(
                    conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
                ).p_51_do_zaplaty,
            )
        except Exception as blad:  # noqa: BLE001 — szeroko celowo, jak wyżej
            nie_sprawdzono.append(
                Nieustalone(
                    okres, "wpłata VAT", f"wpłata VAT: {nazwa_bledu(blad)}: {blad}"
                )
            )
            continue
        brakuje_vat = nalezny_vat - _wplacono(conn, wplaty.RODZAJ_VAT, okres)
        if nalezny_vat > 0 and brakuje_vat > 0:
            pozycje.append(
                _pozycja(
                    "VAT",
                    "wpłata",
                    okres,
                    termin,
                    dzisiaj,
                    _naprawa_wplaty(wplaty.RODZAJ_VAT, okres),
                    brakuje=brakuje_vat,
                )
            )

    pozycje = [_z_odsetkami(z, dzisiaj) for z in pozycje]
    # Pozycja samych odsetek bez kwoty (zaliczki do dnia złożenia) zostaje tylko z odsetkami albo z odmową.
    pozycje = [z for z in pozycje if z.czego_brak != "odsetki" or z.odsetki or z.odsetki_odmowa]
    pozycje = _przez_decyzje_organu(conn, pozycje, dzisiaj, nie_sprawdzono)
    pozycje = [_z_przedawnieniem(z, dzisiaj) for z in pozycje]
    # Zgłoszenia ZUS nie podlegają przedawnieniu z art. 70 OP, więc dokładane są po nim.
    pozycje.extend(
        _zalegle_zgloszenia_zus(cfg, conn, dzisiaj, wlasciciel=not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg))
    )
    pozycje.sort(key=lambda z: (z.termin, z.obowiazek, z.okres))
    return Zaleglosci(
        na_dzien=dzisiaj, pozycje=tuple(pozycje), nie_sprawdzono=tuple(nie_sprawdzono)
    )
