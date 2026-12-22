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
- tor ksiąg: złożenie ZUS DRA i RCA za każdy miesiąc, w którym kartoteka
  płacowa ma kogoś do zgłoszenia (`place.kartoteka.czy_platnik_skladek`) —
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
zaległość: niewpłacone za m = podatek narastająco do m minus wszystkie wpłaty
za okresy do m z datą do dziś.
Na rok przypada JEDNA pozycja. Jej kwota to niewpłacony podatek narastająco z
OSTATNIEGO miesiąca, którego termin już minął (sumowanie miesięcy liczyłoby dług dwa
razy, a miesiąc ze stratą obniża podatek narastająco razem z zaległością).
Pozycja istnieje, gdy OSTATNI miesiąc przekracza próg. Jej okres i termin to
pierwszy miesiąc roku, w którym próg przekroczono: stabilny identyfikator w
Skrzynce, a od tego terminu liczą się odsetki.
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

Spółka: JPK_V7M i VAT, złożenie DRA i RCA za miesiące z osobami zgłoszonymi
(wyżej). Zaliczka CIT liczy się narastająco od początku roku podatkowego, tak jak
zaliczka PIT: na rok przypada jedna pozycja z kwotą z ostatniego miesiąca, którego
termin minął, a miesiące i próg bierze się z kartoteki podatkowej i z rejestru reguł.
Odnotowanie CIT-8 nie zdejmuje zaległych zaliczek: odsetki liczą się do dnia złożenia CIT-8, a bez złożenia do końca jego terminu (art. 53a OP).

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
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul, wplaty
from eliczydlo.podatki import zaliczki_sposob, zeznanie_plik
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje
from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import okres_dzialalnosci as uslugi_okres_dzialalnosci
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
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
    zlozono_warunkiem,
)

__all__ = [
    "OBOWIAZEK_SKLADKA_ZDROWOTNA",
    "Zaleglosc",
    "Zaleglosci",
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
#: być wpłacona, powyżej wpłacie podlega cała różnica.
_PROG_ZALICZKI_PIT = Decimal("1000")

#: Nazwa obowiązku składki zdrowotnej w `Zaleglosc.obowiazek`. Prognoza
#: rozpoznaje po niej zaległą składkę: stoi poza sumą, z własną linią.
OBOWIAZEK_SKLADKA_ZDROWOTNA = "Składka zdrowotna"
#: Obowiązki, od których odsetki mają próg z 1% minimalnego wynagrodzenia (art. 23
#: ust. 1a ustawy o SUS), a nie próg z art. 54 § 1 pkt 5 Ordynacji.
_OBOWIAZKI_SKLADKOWE = frozenset(
    {"ZUS DRA", OBOWIAZEK_SKLADKA_ZDROWOTNA, uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA}
)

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


def _zaliczka_zawieszona_w_calosci(
    conn: sqlite3.Connection, okres: str, terminy_zaliczki: dict[str, terminarz_model.Termin], start: date
) -> bool:
    """Czy zawieszenie pokrywa każdy dzień miesięcy, za które płatna jest zaliczka `okres`. Zaliczka obejmuje
    miesiące od poprzedniej płatnej zaliczki (przy kwartalnych cały kwartał), więc zawieszenie jednego miesiąca
    kwartału nie zdejmuje zaliczki za kwartał (art. 44 ust. 10 ustawy o PIT)."""
    poprzednie = [m for m in terminy_zaliczki if m < okres]
    if poprzednie:
        ostatnia = max(poprzednie)
        rok, mies = int(ostatnia[:4]), int(ostatnia[5:7])
        od = date(rok + mies // 12, mies % 12 + 1, 1)
    else:
        od = start
    return podatki_profil.zawieszony_caly_okres(conn, od, place_kartoteka.granice_miesiaca(okres)[1])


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


def _okna_za_dni(termin: date, dzisiaj: date) -> list[tuple[rejestr_regul.Regula, int]]:
    """Okna stawki przecięte przez dni od dnia po `termin` do `dzisiaj` włącznie, z liczbą dni w każdym.

    Stawka jest stała w oknie reguły, więc liczy się okna, nie dni: rejestr czyta się
    kilka razy na pozycję, a nie raz na dzień. Dzień bez reguły to odmowa z
    `obowiazujaca` (brak okna w rejestrze), nie zero."""
    okna: list[tuple[rejestr_regul.Regula, int]] = []
    dzien = termin + timedelta(days=1)
    while dzien <= dzisiaj:
        regula = rejestr_regul.obowiazujaca(rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA, dzien)
        koniec = dzisiaj if regula.obowiazuje_do is None else min(regula.obowiazuje_do, dzisiaj)
        okna.append((regula, (koniec - dzien).days + 1))
        dzien = koniec + timedelta(days=1)
    return okna


def _suma_stawek_za_dni(termin: date, dzisiaj: date) -> Decimal:
    """Suma stawka razy dni po każdym oknie od dnia po `termin` do `dzisiaj` włącznie. Naliczanie
    przechodzące przez zmianę stopy dostaje dni z obu okien, każde po swojej stawce."""
    return sum((regula.wartosc * dni for regula, dni in _okna_za_dni(termin, dzisiaj)), Decimal("0"))


def _okna_naliczania(zaleglosc: Zaleglosc, dzisiaj: date) -> list[rejestr_regul.Regula]:
    """Okna stawki, które naliczanie przecina we wszystkich transzach, od najstarszego wejścia."""
    terminy = [termin for termin, _kwota in zaleglosc.transze] if zaleglosc.transze else [zaleglosc.termin]
    okna: dict[date, rejestr_regul.Regula] = {}
    for termin in terminy:
        for regula, _dni in _okna_za_dni(termin, dzisiaj):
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


def _odsetki(zaleglosc: Zaleglosc, dzisiaj: date) -> Decimal:
    """Odsetki za zwłokę od niewpłaconej kwoty do `dzisiaj`.

    Narastają od dnia następującego po terminie (art. 53 § 4 OP), więc
    liczy się każdy dzień z osobna (`termin`, `dzisiaj`]: stawka z dnia
    (art. 56 § 1 OP) razy kwota, suma po dniach / 365. Wynik zaokrąglony do
    pełnych złotych (art. 63 § 1 OP). Odsetki nie są naliczane, gdy nie
    przekraczają progu: dla składek 1% minimalnego wynagrodzenia, dla podatków
    trójkrotności opłaty za polecenie (art. 54 § 1 pkt 5 OP). Brak stawki albo
    progu to `PodatkiError`, czyli odmowa, nie zero.
    """
    if zaleglosc.brakuje is None or zaleglosc.brakuje <= 0:
        return Decimal("0")
    transze = zaleglosc.transze or ((zaleglosc.termin, zaleglosc.brakuje),)
    suma = sum(
        (kwota * _suma_stawek_za_dni(termin, dzisiaj) for termin, kwota in transze),
        Decimal("0"),
    )
    odsetki = (suma / Decimal(365)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    if zaleglosc.obowiazek in _OBOWIAZKI_SKLADKOWE:
        prog = rejestr_regul.prog_odsetek_zus(dzisiaj)
    else:
        prog = Decimal("3") * rejestr_regul.wartosc(rejestr_regul.OPLATA_ZA_POLECENIE, dzisiaj)
    return Decimal("0") if odsetki <= prog else odsetki


def _z_odsetkami(zaleglosc: Zaleglosc, dzisiaj: date) -> Zaleglosc:
    """Dopisuje odsetki do pozycji. Brak stawki albo progu nie zeruje kwoty
    zaległości i nie wstawia pozycji do `nie_sprawdzono`: zaległość istnieje, brakuje
    tylko odsetek, więc odmowa idzie w zdaniu i w `odsetki_odmowa`."""
    if zaleglosc.brakuje is None:
        return zaleglosc
    do_dnia = dzisiaj if zaleglosc.odsetki_do is None else min(zaleglosc.odsetki_do, dzisiaj)
    try:
        odsetki = _odsetki(zaleglosc, do_dnia)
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
        # Zaliczka PIT-4 to podatek pobrany pracownikom, osobne zobowiązanie płatnika.
        return zaleglosc.obowiazek.startswith("Zaliczka PIT") and zaleglosc.obowiazek != "Zaliczka PIT-4"
    if zobowiazanie == "zus-dra":
        # Składki właściciela poza DRA to też należność na rachunek składkowy ZUS.
        return zaleglosc.obowiazek in ("ZUS DRA", uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA)
    return zaleglosc.obowiazek == uslugi_decyzje.NAZWY_ZOBOWIAZAN[zobowiazanie]


def _pozycje_rat(decyzja: uslugi_decyzje.DecyzjaOrganu, dzisiaj: date) -> list[Zaleglosc]:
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
    for rata in niezaplacone:
        if rata.termin >= dzisiaj:
            continue
        termin_zaleglosci = _termin_art_47_par_3(decyzja.zobowiazanie, decyzja.okres)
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
        )
        pozycje.append(_z_odsetkami(pozycja, dzisiaj))
    return pozycje


def _termin_art_47_par_3(zobowiazanie: str, okres: str) -> date:
    """Termin z art. 47 § 3 OP: ostatni dzień, w którym wpłata powinna nastąpić wg przepisów
    podatkowych, po przesunięciu na dzień roboczy (art. 12 § 5 OP). Tak wraca termin niezapłaconej
    raty zobowiązania samoobliczanego (art. 49 § 2 OP). Nie zależy od daty doręczenia decyzji.

    VAT i zaliczka PIT płacone są w miesiącu następującym po okresie `RRRR-MM` (dzień z rejestru
    na pierwszy dzień okresu). Dopłata z zeznania za rok `RRRR` do 30 kwietnia roku następnego
    (art. 45 ust. 1 ustawy o PIT)."""
    if zobowiazanie == "doplata-zeznania":
        return terminarz_model.przesun_na_dzien_roboczy(date(int(okres) + 1, 4, 30))
    regula = (
        terminarz_model.REGULA_JPK_VAT
        if zobowiazanie == "vat"
        else terminarz_model.REGULA_ZALICZKA_PIT
    )
    pierwszy = date(int(okres[:4]), int(okres[5:7]), 1)
    nastepny = date(pierwszy.year + pierwszy.month // 12, pierwszy.month % 12 + 1, 1)
    ustawowa = date(nastepny.year, nastepny.month, terminarz_model.dzien_terminu(regula, pierwszy))
    return terminarz_model.przesun_na_dzien_roboczy(ustawowa)


def _okres_pasuje_do_decyzji(decyzja: uslugi_decyzje.DecyzjaOrganu, zaleglosc: Zaleglosc) -> bool:
    """Zaliczka PIT jest jedną pozycją na rok, narastająco (art. 44 ust. 15 ustawy o PIT), więc
    decyzja za jeden miesiąc obejmuje część kwoty tej pozycji. Dopasowuje się więc po roku, a kwota
    decyzji schodzi z kwoty pozycji. Pozostałe zobowiązania dopasowują się po okresie."""
    if decyzja.zobowiazanie == "zaliczka-pit":
        return decyzja.okres[:4] == zaleglosc.okres[:4]
    return decyzja.okres == zaleglosc.okres


def _reszta_po_decyzjach(
    zaleglosc: Zaleglosc,
    reszta: Decimal,
    objete: list[uslugi_decyzje.DecyzjaOrganu],
    dzisiaj: date,
) -> Zaleglosc:
    """Część zobowiązania nieobjęta decyzją. Zostaje z terminem ustawowym pozycji, bo decyzja
    przesunęła tylko kwotę, którą obejmuje. Odsetki liczone są od reszty, nie od całej kwoty."""
    objeta = sum((d.kwota for d in objete), Decimal("0"))
    dni = (dzisiaj - zaleglosc.termin).days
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
            transze=_zdejmij_najstarsze(zaleglosc.transze, objeta),
            dni_po_terminie=dni,
            odsetki=None,
            odsetki_odmowa=None,
            zdanie=zdanie,
        ),
        dzisiaj,
    )


def _przez_decyzje_organu(
    conn: sqlite3.Connection, pozycje: list[Zaleglosc], dzisiaj: date
) -> list[Zaleglosc]:
    """Decyzja obowiązująca na `dzisiaj` obejmuje kwotę (sumę rat) z brakującej kwoty pozycji
    tego zobowiązania i okresu. Reszta zostaje pozycją, a rata staje się pozycją rat. Złożenie
    (np. DRA) to osobny obowiązek i zostaje."""
    aktywne = [d for d in uslugi_decyzje.lista(conn) if d.data_decyzji <= dzisiaj]
    zostaw: list[Zaleglosc] = []
    for z in pozycje:
        objete = [
            d
            for d in aktywne
            if _okres_pasuje_do_decyzji(d, z) and _pasuje_do_decyzji(d.zobowiazanie, z)
        ]
        if not objete:
            zostaw.append(z)
            continue
        reszta = (z.brakuje or Decimal("0")) - sum((d.kwota for d in objete), Decimal("0"))
        if reszta > 0:
            zostaw.append(_reszta_po_decyzjach(z, reszta, objete, dzisiaj))
    for decyzja in aktywne:
        zostaw.extend(_pozycje_rat(decyzja, dzisiaj))
    return zostaw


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


def _ryczalt_kwartalny(conn: sqlite3.Connection, okres: str, start: date) -> bool:
    """Czy miesiąc `okres` jest płatny zaliczką ryczałtu z wpłatami kwartalnymi. Taką zaliczkę liczy `uslugi.ryczalt`,
    nie PIT. Sposób rozstrzyga ten sam dzień co w `zaliczki_sposob.zaliczka_platna_za_okres`."""
    if _forma_opodatkowania(conn, okres, start) != "ryczalt":
        return False
    od = podatki_profil.poczatek_dzialalnosci(conn, start)
    dzien = podatki_profil.dzien_profilu_w_okresie(okres, od)
    return zaliczki_sposob.sposob_na_dzien(conn, dzien) == zaliczki_sposob.SPOSOB_KWARTALNE


def _odsetki_do_cit8(conn: sqlite3.Connection, koniec_okresu: date, dzisiaj: date) -> date | None:
    """Dzień, do którego liczą się odsetki od zaliczek CIT (art. 53a OP): złożenie CIT-8, a bez niego ostatni dzień
    jego terminu, czyli koniec trzeciego miesiąca roku następnego (art. 27 ust. 1 ustawy o CIT). Gdy termin jeszcze nie
    minął i zeznania nie ma, odsetki liczą się do dziś, więc `None`."""
    zlozono = data_zlozenia_warunkiem(conn, WARUNEK_CIT8, str(koniec_okresu.year))
    if zlozono is not None:
        return zlozono
    termin = terminarz_model.przesun_na_dzien_roboczy(date(koniec_okresu.year + 1, 3, 31))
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
    for okres in ksiegi_model.okresy(conn):
        terminy = dict(terminarz_model.wystapienia(okres.data_od, wczoraj, terminarz_model.REGULA_ZALICZKA_CIT))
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
        if zalegly is not None:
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
                    odsetki_do=_odsetki_do_cit8(conn, okres.data_do, dzisiaj),
                )
            )
    return pozycje, nie_sprawdzono


def _zalegle_dra_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, start: date, wczoraj: date, dzisiaj: date
) -> list[Zaleglosc]:
    """Złożenie DRA płatnika za miesiące, w których kartoteka płacowa ma kogoś do zgłoszenia.
    Płatnik bez osób nie składa DRA (art. 4 pkt 2 u.s.u.s.), więc miesiąc bez nich nie ma pozycji."""
    pozycje: list[Zaleglosc] = []
    for okres, termin in terminarz_model.wystapienia(start, wczoraj, uslugi_zus.regula_dra_terminu(cfg)):
        if not place_kartoteka.czy_platnik_skladek(conn, okres):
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
        if umowa.kod_tytulu is None or umowa.obowiazuje_od < cfg.data_rozpoczecia:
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
    koniec = cfg.data_zakonczenia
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
    """Wszystkie obowiązki po terminie od `cfg.data_rozpoczecia` do
    `dzisiaj` (domyślnie dzień z zegara). Czysty odczyt — nic nie mutuje.

    `z_kopii=True` to liczenie na kopii laptopa, bez XML faktur zakupu. Wpłata VAT okresu z brakującym XML
    zakupu idzie wtedy do `nie_sprawdzono`, a nie do kwoty, bo K_46 nie da się policzyć bez tego pliku.

    Termin przypadający DZIŚ nie jest zaległy: zaległe jest to, czego
    termin efektywny jest wcześniejszy niż `dzisiaj`."""
    dzisiaj = dzisiaj or date.today()
    start = cfg.data_rozpoczecia
    wczoraj = dzisiaj - timedelta(days=1)
    pozycje: list[Zaleglosc] = []
    nie_sprawdzono: list[Nieustalone] = []
    # Zaliczka PIT: rok -> (okres i termin pierwszego miesiąca z przekroczonym progiem,
    # czy próg przekroczony w ostatnim miesiącu z minionym terminem, niewpłacona kwota
    # na dzień z tego miesiąca); None, gdy jakiś miesiąc roku nie da się policzyć.
    # Opis w docstringu modułu.
    dlugi_zaliczki: dict[
        int, tuple[str | None, terminarz_model.Termin | None, bool, Decimal] | None
    ] = {}
    # Lata bez modułu stawek: powód jest jeden na rok, więc raz, nie co miesiąc.
    lata_bez_stawek: set[int] = set()
    # Zaliczka PIT: transze roku (termin, przyrost należności na ten termin). Wpłaty zdejmują je od najstarszej.
    transze_zaliczek: dict[int, list[tuple[date, Decimal]]] = {}

    sp_cywilna = uslugi_spolka.jest_spolka_cywilna(cfg)
    if sp_cywilna:
        # Spółka cywilna: PIT i składkę zdrowotną płacą wspólnicy (art. 8 ust. 1 ustawy o PIT), więc
        # tor JDG jej nie dotyczy. Zostaje złożenie DRA płatnika za miesiące z osobami zgłoszonymi.
        pozycje.extend(_zalegle_dra_platnika(cfg, conn, start, wczoraj, dzisiaj))
    elif not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        # Termin zaliczki PIT ma własną regułę (nie DRA), choć dziś oba to 20.
        terminy_zaliczki = {
            okres: termin
            for okres, termin in terminarz_model.wystapienia(
                start, wczoraj, terminarz_model.REGULA_ZALICZKA_PIT
            )
            if zaliczki_sposob.zaliczka_platna_za_okres(conn, okres, od_dzialalnosci=start)
        }
        for okres, termin in terminarz_model.wystapienia(
            start, wczoraj, terminarz_model.REGULA_DRA
        ):
            zawieszony_miesiac = podatki_profil.zawieszony_caly_okres(
                conn, *place_kartoteka.granice_miesiaca(okres)
            )
            try:
                koniec_dzialalnosci = uslugi_okres_dzialalnosci.zakonczenie_przed_okresem(cfg, conn, okres)
            except KpirError:
                # Rozjazd daty końca: DRA zostaje jak dla trwającej działalności, a powód trafia niżej do `nie_sprawdzono`.
                koniec_dzialalnosci = None
            # Art. 36a ust. 3 u.s.u.s.: za miesiąc zawieszenia w całości albo za miesiąc po końcu działalności (nie ma
            # wtedy składek) właściciel za siebie DRA nie składa. Płatnik z osobami zgłoszonymi składa DRA za te osoby,
            # więc ani zawieszenie, ani koniec działalności go nie zwalnia. Po końcu działalności zostaje też DRA z tytułu
            # wspólnika, który od działalności jednoosobowej nie zależy (art. 8 ust. 6 pkt 4 u.s.u.s.).
            wlasciciel_bez_dra = zawieszony_miesiac or (
                koniec_dzialalnosci is not None
                and not uslugi_rozliczenie.okres_wspolnika_w_miesiacu(conn, okres)
            )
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
            # Miesiąc zawieszony w całości nie daje składki zdrowotnej, a zaliczka odpada tylko wtedy, gdy cały okres,
            # za który jest płatna, leży w zawieszeniu. Przy kwartalnych zawieszenie jednego miesiąca kwartału nie zdejmuje zaliczki za kwartał.
            if zawieszony_miesiac and (
                okres not in terminy_zaliczki
                or _zaliczka_zawieszona_w_calosci(conn, okres, terminy_zaliczki, start)
            ):
                continue
            try:
                # Rozjazd daty końca (`KpirError`) trafia do `nie_sprawdzono` jak każda inna odmowa wyliczenia.
                koniec_dzialalnosci = uslugi_okres_dzialalnosci.zakonczenie_przed_okresem(cfg, conn, okres)
                if koniec_dzialalnosci is not None and (
                    uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, okres) is None
                ):
                    # Po końcu działalności nie ma zaliczki ani składki do policzenia, oprócz miesiąca 3 kwartału przy
                    # wpłatach kwartalnych (art. 44 ust. 3g-3h). Odmowa z wyliczenia za miesiąc po końcu zerowałaby
                    # stan roku, czyli zaległość z miesięcy przed końcem. Pomijamy sam miesiąc.
                    continue
                # Zaliczka za miesiąc 3 kwartału po końcu to podatek narastająco do miesiąca zakończenia.
                wynik = uslugi_podatki.dane_zaliczki(
                    cfg,
                    conn,
                    okres if koniec_dzialalnosci is None else koniec_dzialalnosci.strftime("%Y-%m"),
                ).wynik
            except Exception as blad:  # noqa: BLE001 — szeroko celowo, patrz niżej
                # Bez wyliczenia nie wiadomo, jaki jest stan roku: zaległość z
                # wcześniejszego miesiąca nie może zostać uznana za aktualną.
                dlugi_zaliczki[int(okres[:4])] = None
                # Wyliczenie przechodzi przez wiele modułów z własnymi
                # błędami domenowymi (brak stawek, brak ubezpieczenia,
                # okres poza działalnością...), więc wąski `except` łatwo
                # rozjechałby się z nimi. Lista nie ma paść przez jeden
                # okres, a typ wyjątku w powodzie odróżnia odmowę od błędu
                # programu.
                if isinstance(blad, PodatkiError) and blad.kod == "podatki.brak_stawek_dla_roku":
                    if int(okres[:4]) in lata_bez_stawek:
                        continue
                    lata_bez_stawek.add(int(okres[:4]))
                obowiazek = "składka zdrowotna i zaliczka PIT"
                nie_sprawdzono.append(
                    Nieustalone(
                        okres,
                        obowiazek,
                        f"{obowiazek}: {nazwa_bledu(blad)}: {blad}",
                    )
                )
                continue
            if koniec_dzialalnosci is None and not zawieszony_miesiac:
                # Składka zdrowotna: próg z art. 44 ust. 15 jej nie dotyczy. Za miesiąc po końcu składki nie ma.
                brakuje_skladki = wynik.skladka_zdrowotna - _wplacono(
                    conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA, okres
                )
                if wynik.skladka_zdrowotna > 0 and brakuje_skladki > 0:
                    pozycje.append(
                        _pozycja(
                            OBOWIAZEK_SKLADKA_ZDROWOTNA,
                            "wpłata",
                            okres,
                            termin,
                            dzisiaj,
                            _naprawa_wplaty(wplaty.RODZAJ_SKLADKA_ZDROWOTNA, okres),
                            brakuje=brakuje_skladki,
                        )
                    )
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
            if _ryczalt_kwartalny(conn, okres, start):
                # Zaliczkę ryczałtu za kwartał liczy `uslugi.ryczalt` (art. 21 ust. 1a), nie PIT.
                continue
            termin_zaliczki = terminy_zaliczki.get(okres)
            if termin_zaliczki is None:
                # Zaliczka za ten miesiąc nie jest płatna (kwartalne, miesiąc w środku kwartału, art. 44 ust. 3g-3h):
                # nie ma czego wpłacać ani liczyć. Wcześniej `terminy_zaliczki[okres]` rzucało KeyError.
                continue
            podatek_narastajaco = wynik.zaliczka_narastajaco
            nalezne_w_terminie = podatek_narastajaco - _wplacono_zaliczek_do_dnia(
                conn, okres, termin_zaliczki.data
            )
            niewplacone = podatek_narastajaco - _wplacono_zaliczek_do_dnia(conn, okres, dzisiaj)
            przekroczono = nalezne_w_terminie > _PROG_ZALICZKI_PIT
            # Należność na ten termin (cała, gdy przekracza próg). Wpłaty do terminu zdejmują najstarsze transze,
            # więc przyrost to to, czego zostałe transze nie pokrywają. Odsetki każdej transzy liczą się od jej terminu:
            # spóźniona wpłata zmniejsza starszą transzę, a nowy miesiąc dostaje własny termin.
            do_terminu = nalezne_w_terminie if przekroczono else Decimal("0")
            wplacono_do_terminu = podatek_narastajaco - nalezne_w_terminie
            zostalo = _zostalo_w_transzach(transze_zaliczek.get(rok, []), wplacono_do_terminu)
            przyrost = do_terminu - zostalo
            if przyrost > 0:
                transze_zaliczek.setdefault(rok, []).append((termin_zaliczki.data, przyrost))
            poprzedni = dlugi_zaliczki.get(rok)
            okres_start = poprzedni[0] if poprzedni else None
            termin_start = poprzedni[1] if poprzedni else None
            if okres_start is None and przekroczono:
                okres_start, termin_start = okres, termin_zaliczki
            # Kwota z ostatniego miesiąca: jego podatek narastająco już zawiera
            # wcześniejsze miesiące, więc kolejne miesiące zastępują kwotę, a nie dodają się.
            dlugi_zaliczki[rok] = (okres_start, termin_start, przekroczono, niewplacone)

        for rok_zaliczek, stan in dlugi_zaliczki.items():
            if stan is None:
                continue
            forma_roku = _forma_opodatkowania(conn, f"{rok_zaliczek}-01", start)
            # Art. 53a OP: odsetki od zaliczek liczy się na dzień złożenia zeznania, a bez zeznania na ostatni
            # dzień jego terminu. Złożenie czyta się z rejestru po wzorze roku, tak jak zeznanie niżej.
            termin_zeznania_roku = terminarz_model.przesun_na_dzien_roboczy(date(rok_zaliczek + 1, 4, 30))
            zlozono_zeznanie = (
                data_zlozenia_warunkiem(conn, _WARUNEK_ZEZNANIA[forma_roku], str(rok_zaliczek))
                if forma_roku is not None
                else None
            )
            odsetki_do = zlozono_zeznanie if zlozono_zeznanie is not None else (
                termin_zeznania_roku if termin_zeznania_roku < dzisiaj else None
            )
            okres_pozycji, termin_pozycji, przekroczono_prog, niewplacone = stan
            # Dopłata z zeznania to różnica między podatkiem z zeznania a zaliczkami (art. 45 ust. 4 pkt 1
            # ustawy o PIT). Pokrywa zaległe zaliczki, więc od tej kwoty zaliczka przestaje być zaległa.
            doplata = _wplacono(conn, wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA, f"{rok_zaliczek}-12")
            # Złożone zeznanie ustala podatek za rok. Gdy jest niższy niż zaliczki (np. ulga IKZE odliczana dopiero
            # w zeznaniu), zaległe zostaje najwyżej to, czego z podatku z zeznania nie pokryły zaliczki.
            podatek_z_zeznania = (
                zeznanie_plik.zobowiazanie_zlozonego(
                    conn, rodzaj=_ZEZNANIE_Z_PODATKIEM[forma_roku], rok=rok_zaliczek
                )
                if zlozono_zeznanie is not None and forma_roku in _ZEZNANIE_Z_PODATKIEM
                else None
            )
            obnizka = Decimal("0")
            if podatek_z_zeznania is not None:
                do_pokrycia = podatek_z_zeznania - _wplacono_zaliczek_do_dnia(
                    conn, f"{rok_zaliczek}-12", dzisiaj
                )
                obnizka = max(niewplacone - do_pokrycia, Decimal("0"))
            principal = niewplacone - obnizka - doplata
            if (
                okres_pozycji is None
                or termin_pozycji is None
                or not przekroczono_prog
                or principal <= 0
            ):
                continue
            # Wpłaty już zrobione (Σ transz minus należność dziś) i dopłata zdejmują najstarsze transze.
            przyrosty = transze_zaliczek.get(rok_zaliczek, [])
            do_zdjecia = sum((kwota for _, kwota in przyrosty), Decimal("0")) - niewplacone + doplata
            transze = _zdejmij_najstarsze(tuple(przyrosty), do_zdjecia)
            if obnizka > 0:
                # Niższy podatek z zeznania nie jest wpłatą, więc zmniejsza najnowsze transze, nie najstarsze.
                transze = tuple(reversed(_zdejmij_najstarsze(tuple(reversed(transze)), obnizka)))
            obowiazek = _nazwa_zaliczki(conn, okres_pozycji, start)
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
            )
            if obnizka > 0 and podatek_z_zeznania is not None:
                dopisek_doplaty += (
                    f" Podatek ze złożonego zeznania to {formatuj_kwote(podatek_z_zeznania)} zł, "
                    "mniej niż suma zaliczek, więc brakuje tylko części tego podatku."
                )
            elif doplata > 0 and podatek_z_zeznania is None:
                dopisek_doplaty += (
                    " Program nie zna podatku z tego zeznania (nie ma w rejestrze pliku, który złożono). Jeśli "
                    "dopłata pokryła cały podatek z zeznania, tej kwoty nie wpłacaj: zostały tylko odsetki."
                )
            pozycje.append(
                replace(
                    pozycja,
                    transze=transze,
                    odsetki_do=odsetki_do,
                    zdanie=(
                        f"{obowiazek} za {okres_pozycji}: na dzień terminu "
                        f"{termin_pozycji.data.strftime('%d.%m.%Y')} podatek należny od dochodu od "
                        "początku roku przewyższył wpłacone zaliczki o więcej niż "
                        "1 000 zł, więc wpłacie podlegała cała różnica (art. 44 ust. "
                        f"15 ustawy o PIT); do dziś brakuje {formatuj_kwote(principal)} "
                        f"zł, termin minął {pozycja.dni_po_terminie} dni temu.{dopisek_doplaty}"
                    ),
                )
            )

        # Zeznanie roczne za rok R: do 30.04 roku R+1 (art. 45 ust. 1 ustawy o PIT,
        # art. 21 ust. 2 pkt 2 ustawy o ryczałcie), tylko dla lat od 2026. Wzór zeznania
        # (PIT-36L, PIT-36, PIT-28) bierze się z formy z profilu na początek roku R. Złożenie
        # czyta się z rejestru po rodzaju i roku, w dowolnym kanale: zeznanie składa się też
        # poza programem. Wysyłka na bramkę testową nie zostawia wiersza w rejestrze, więc
        # zaległości nie zdejmuje.
        for rok in range(max(_PIERWSZY_ROK_ZEZNANIA_PIT36L, start.year), wczoraj.year + 1):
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

        # Ryczałt z wpłatami kwartalnymi: zaliczka za kwartał z ewidencji (art. 21 ust. 1a), liczona w `uslugi.ryczalt`.
        # Zalicza się też kwartał, w którym działalność się kończy; kwartał zaczynający się po zakończeniu działalności nie ma zaliczki.
        for okres in terminy_zaliczki:
            if not _ryczalt_kwartalny(conn, okres, start) or okres < f"{start:%Y-%m}":
                continue
            rok, kwartal = int(okres[:4]), int(okres[5:7]) // 3
            try:
                pierwszy = f"{rok}-{kwartal * 3 - 2:02d}"
                if uslugi_okres_dzialalnosci.zakonczenie_przed_okresem(cfg, conn, pierwszy) is not None:
                    continue
                kwartalna = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=rok, kwartal=kwartal, kurs_euro=None)
            except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
                nie_sprawdzono.append(
                    Nieustalone(okres, "zaliczka ryczałtu", f"zaliczka ryczałtu za kwartał: {nazwa_bledu(blad)}: {blad}")
                )
                continue
            wplacono = sum(
                (
                    _wplacono(conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, f"{rok}-{m:02d}")
                    for m in range(kwartal * 3 - 2, kwartal * 3 + 1)
                ),
                Decimal("0"),
            )
            brakuje = kwartalna.zaliczka - wplacono
            if brakuje <= 0:
                continue
            pozycje.append(
                _pozycja(
                    f"{terminarz_model.opis_formy('ryczalt').zaliczka} (kwartał)",
                    "wpłata",
                    okres,
                    terminarz_model.Termin(
                        data=kwartalna.termin, opis="Zaliczka ryczałtu za kwartał", data_ustawowa=kwartalna.termin
                    ),
                    dzisiaj,
                    _naprawa_wplaty(wplaty.RODZAJ_ZALICZKA_RYCZALTU, okres),
                    brakuje=brakuje,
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
        # Zawieszenie w całości zdejmuje składki właściciela, nie płatnika: miesiąc z osobami zgłoszonymi ma DRA do zapłaty.
        if podatki_profil.zawieszony_caly_okres(
            conn, *place_kartoteka.granice_miesiaca(okres)
        ) and not place_kartoteka.czy_platnik_skladek(conn, okres):
            continue
        try:
            if uslugi_zus.dra_za_okres(cfg, conn, okres):
                naleznosc = uslugi_zus.naleznosc_dra(cfg, conn, okres, dzisiaj)
            elif not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(
                cfg
            ) and uslugi_rozliczenie.okres_wspolnika_w_miesiacu(conn, okres):
                naleznosc = uslugi_zus.naleznosc_skladek_wlasciciela(cfg, conn, okres, dzisiaj)
            else:
                # Bez DRA za ten miesiąc (spółka bez listy z wypłatą, JDG bez osób) nie ma składek do zapłaty: zero, nie „nie sprawdzono”.
                continue
        except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
            nie_sprawdzono.append(Nieustalone(okres, "ZUS DRA wpłata", f"ZUS DRA wpłata: {blad}"))
            continue
        nalezne = naleznosc.kwota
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
                dopisek=naleznosc.uwaga,
            )
        )

    # Składki społeczne właściciela JDG poza DRA: stoją na rachunku składkowym, bez listy płac. Ta sama reguła
    # i kwota co w płatnościach miesiąca (`uslugi.rozliczenie._zobowiazanie_skladek_spolecznych_jdg`).
    for okres, termin in terminarz_model.wystapienia(start, wczoraj, uslugi_zus.regula_dra_terminu(cfg)):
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

    for okres, termin in terminarz_model.wystapienia(
        start, wczoraj, terminarz_model.REGULA_JPK_VAT
    ):
        dotyczy, powod = podatki_profil.jpk_dotyczy_okresu_z_powodem(cfg, conn, okres, start)
        if dotyczy is None:
            nie_sprawdzono.append(
                Nieustalone(
                    okres,
                    "JPK_V7M",
                    powod
                    or "JPK_V7M: program nie umiał rozstrzygnąć stanu VAT tego "
                    "okresu — część dni nie ma profilu podatkowego, a przy "
                    "dniach z profilem program nie czyta statusu z configu "
                    "(ekran „Profile podatkowe”: profil obejmujący cały "
                    "okres).",
                )
            )
            continue
        if not dotyczy:
            continue
        # Metoda podatnika z profilu: tri-stan (`podatki.profil
        # .jpk_kwartalny`). `None` = metody nie wolno wybrać (brak profilu
        # obejmującego okres) — złożenie i wpłata trafiają do
        # `nie_sprawdzono`, nigdy cicho na tor miesięczny.
        metoda = podatki_profil.jpk_kwartalny(conn, okres, start)
        if metoda is None:
            nie_sprawdzono.append(
                Nieustalone(
                    okres,
                    "JPK_V7M",
                    "JPK_V7M: żaden profil podatkowy obejmujący cały okres nie "
                    "mówi „czynny” — program nie może wybrać metody JPK (miesięczna "
                    "albo kwartalna, art. 99 ust. 2 i 3 ustawy o VAT). Uzupełnij "
                    "profil w kartoteki (ekran „Profile podatkowe”) i sprawdź "
                    "ponownie. " + podatki_profil.ZDANIE_O_ZMIANIE_METODY,
                )
            )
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
    pozycje = _przez_decyzje_organu(conn, pozycje, dzisiaj)
    pozycje = [_z_przedawnieniem(z, dzisiaj) for z in pozycje]
    # Zgłoszenia ZUS nie podlegają przedawnieniu z art. 70 OP, więc dokładane są po nim.
    pozycje.extend(
        _zalegle_zgloszenia_zus(cfg, conn, dzisiaj, wlasciciel=not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg))
    )
    pozycje.sort(key=lambda z: (z.termin, z.obowiazek, z.okres))
    return Zaleglosci(
        na_dzien=dzisiaj, pozycje=tuple(pozycje), nie_sprawdzono=tuple(nie_sprawdzono)
    )
