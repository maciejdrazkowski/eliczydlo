"""Składki społeczne przedsiębiorcy z działalności — jeden rozsądek dla
zaliczki (`podatki.deklaracja`), DRA (`uslugi.zus`) i wydruków (okno,
strona, CLI). Tryb rozstrzyga KOD TYTUŁU OKRESU z kartoteki
(`okres_ubezpieczenia.kod_tytulu`) wraz z zapisami ulg
(`ulga_skladkowa`) i zadeklarowaną podstawą (`podstawa_deklarowana`,
migracja 0056); kwoty pochodzą z `podatki.rejestr_regul`.

## Tryby (cztery pierwsze cyfry kodu, wykaz kodów tytułu ZUS)

Wakacje składkowe (zapis ulgi `wakacje_skladkowe` na cały miesiąc, art. 17a
u.s.u.s.) zmieniają kwoty trybów 05 10/05 12, 05 70/05 72 i 05 90/05 92 (art. 18d).
Podstawą jest wtedy najniższa obowiązująca podstawa tego trybu (60% prognozy dla
pełnego ZUS, 30% minimalnego dla składek preferencyjnych, podstawa Małego ZUS Plus),
a składki za miesiąc idą do kolumny budżetu (art. 16 ust. 4a), nie do ubezpieczonego.

* `05 10` / `05 12` — działalność ze składkami standardowymi
  (podstawa zadeklarowana, nie niższa niż 60% prognozowanego przeciętnego
  wynagrodzenia, art. 18 ust. 8 u.s.u.s.). Kod sam nie rozstrzyga ZBIEGU: przy etacie
  przedsiębiorca zgłasza ten sam kod 05 10, opłacając z działalności
  wyłącznie zdrowotną. Program rozstrzyga po kartotece: okres z
  zapisaną podstawą albo z zakresem zawierającym emerytalne liczy się
  jako pełny ZUS, okres z zakresem tylko zdrowotnym jako zbieg.
  05 12 = ten sam tryb, z ustalonym prawem do renty. Zbieg wymaga jeszcze
  podstawy emerytalnej i rentowej z etatu za dany miesiąc (art. 9 ust. 1a,
  `wymagaj_zbiegu_art_9_ust_1a`; kartoteka podstaw z etatu, nie okres).
* `05 40` — ulga na start (art. 18 ust. 1 Prawa przedsiębiorców):
  tylko zdrowotna, społeczne zerowe; wymaga zapisu ulgi.
* `05 70` / `05 72` — preferencyjna podstawa (art. 18a u.s.u.s.,
  ≥ 30% minimalnego); wymaga zapisu ulgi i podstawy.
* `05 90` / `05 92` — Mały ZUS Plus (art. 18c u.s.u.s., podstawa od
  dochodu); wymaga zapisu ulgi i podstawy wyliczonej wzorem ust. 3–4
  (`wylicz_podstawe_mzp`) albo wyższej od niej (ust. 8).

* `05 11` to współpracujący, nie tytuł właściciela działalności: odmowa.
* `05 43 00`: wspólnik jednoosobowej spółki z o.o. (art. 8 ust. 6 pkt 4 u.s.u.s.). Gdy okres wspólnika nachodzi
  na miesiąc z wybranym tytułem `wspolnik`, składki liczy się od najniższej podstawy pełnego ZUS (60 % prognozy),
  bez preferencji i bez Małego ZUS Plus; dobrowolną chorobową liczy się według odpowiedzi w okresie, a jej brak to odmowa. Zbieg z okresem JDG bez wyboru tytułu to odmowa
  (`podatki.wspolnik_tytul_nieustalony`). Po zakończeniu JDG tytuł nie rozstrzyga i składki liczą się jak przy
  `wspolnik`. Przy podstawie z etatu co najmniej minimalnej składki społeczne wspólnika są dobrowolne (art. 9 ust. 1
  u.s.u.s.): program ich nie liczy, miesiąc ma zero składek społecznych przy kodzie 05 43 00, a odpowiedź o chorobową
  nie jest potrzebna (chorobowa wymaga obowiązkowych emerytalnego i rentowych, art. 11 ust. 2). Wyjaśnienie podaje
  obie kwoty. Zdrowotna wspólnika zostaje.

Okres, który zaczyna się w trakcie miesiąca, przy pełnym ZUS i składkach
preferencyjnych liczy się od najniższej podstawy zmniejszonej proporcjonalnie
do dni podlegania (art. 18 ust. 9 u.s.u.s.). Zadeklarowana podstawa za taki
miesiąc musi być równa najniższej, inaczej odmowa. Przy Małym ZUS Plus za część
miesiąca program odmawia, bo jego podstawę wyznacza dochód za rok poprzedni
i program nie ma reguły jej proporcji. Okresy jednego miesiąca muszą mieć ten
sam tytuł, zakres składek i zadeklarowaną podstawę; inaczej odmowa.

## Fundusz Pracy i Fundusz Solidarnościowy

Od 1.06.2025 FP i FS regulują art. 259–261 ustawy o rynku pracy i
służbach zatrudnienia: składka przysługuje od podstawy
emerytalno-rentowych (bez limitu 30×) wynoszącej w przeliczeniu na
miesiąc co najmniej minimalne wynagrodzenie (art. 259 ust. 1–2), za
osoby poniżej progu wiekowego — kobiety 55+, mężczyźni 60+ nie
opłacają (art. 261). Stawki FP i FS pochodzą z ustawy budżetowej
(`rejestr_regul.FP_STAWKA` — art. 25, `rejestr_regul.FS_STAWKA` — art. 26
ustawy budżetowej na dany rok; na rok bez ustawy budżetowej program
odmawia, nie zgaduje — na 2027 r. czeka na ogłoszenie, bo projekt budżetu
to druk sejmowy, nie akt), a liczy się je jedną kwotą sumą stóp
(art. 5 ust. 2 ustawy o Funduszu Solidarnościowym). FP liczy się przy
pełnym ZUS, przy składkach preferencyjnych i przy Małym ZUS Plus — od
podstawy ≥ minimalnego wynagrodzenia (art. 259 ust. 1 nie wyłącza art.
18a ani 18c; t.j. Dz.U. 2026 poz. 1575, wyjątki ust. 1 pkt 1 lit. a–o
nie wymieniają preferencyjnej podstawy). Przy podstawie preferencyjnej
30% minimalnego próg nie jest osiągnięty, więc kwota wychodzi zero;
przy podstawie zadeklarowanej powyżej minimalnego — nie. Przy zbiegu i
uldze na start (podstawy brak albo od podstawy idzie tylko zdrowotna)
wynosi zero. Zero obejmuje też miesiąc wakacji składkowych (art. 17a u.s.u.s.;
art. 259 ust. 1 pkt 4 lit. o ustawy o rynku pracy wyłącza takie osoby
z FP): kod tytułu zostaje, a kwoty za ten miesiąc idą do budżetu.
FGŚP dotyczy pracowników (art. 9–10 ustawy o ochronie roszczeń
pracowniczych) — dla przedsiębiorcy bez pracowników zawsze 0,00.

Płeć i wiek na próg wiekowy pochodzą z PESEL-u właściciela (cyfra
dziesiąta — płeć, miesiąc z epoką — data urodzenia); brak PESEL-u to
odmowa, nie domysł. Kwoty składki pochodzą wyłącznie z tego modułu i
`rejestr_regul`; podstawa przychodzi już zaokrąglona od właściciela."""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import NamedTuple

from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul, wplaty
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.place import kartoteka as place_kartoteka

#: Czterocyfrowe początki kodu tytułu — rozstrzygają o trybie (wykaz
#: kodów tytułu ZUS; opisy w `podatki.kody_tytulu`).
KOD_STANDARADOWE = ("0510", "0512")
KOD_WSPOLPRACUJACY = "0511"
KOD_ULGA_NA_START = "0540"
KOD_PREFERENCYJNE = podatki_ubezpieczenie.KODY_PREFERENCYJNE
KOD_MALY_ZUS_PLUS = ("0590", "0592")

_GROSZ = Decimal("0.01")


def _grosz(kwota: Decimal) -> Decimal:
    """Zaokrąglenie do grosza połówkowe — tak samo zaokrągla art. 18c
    (ust. 4, ust. 3 i ust. 13: końcówka od 0,5 grosza w górę)."""
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _kwota_skladki(podstawa: Decimal, stawka: Decimal) -> Decimal:
    return (podstawa * stawka).quantize(_GROSZ, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class SkladkiSpoleczne:
    """Składki z działalności za JEDEN miesiąc, z kodem tytułu, z którego
    wyszły. `podstawa` to wspólna podstawa wymiaru (art. 20 ust. 1 u.s.u.s.;
    0,00 przy tytułach bez składek) od której liczą się wypadkowa i FP/FS.
    `podstawa_er` to podstawa emerytalna i rentowa po limicie rocznej podstawy
    (art. 19 ust. 1 i 3 u.s.u.s.): równa `podstawa`, dopóki limit nie jest
    przekroczony, a potem tylko część mieszcząca się w limicie. Składki
    emerytalne i rentowe liczą się od `podstawa_er`, a wypadkowa od `podstawa`.
    `podstawa_chorobowej` — po ucięciu do 250% prognozowanego
    przeciętnego wynagrodzenia, gdy chorobowa jest opłacana
    (art. 20 ust. 3 u.s.u.s.). `fp_fs` to składka na Fundusz Pracy i
    Fundusz Solidarnościowy (blok VII DRA, art. 259–261 ustawy o rynku
    pracy), `fgsp` — na FGŚP (dla przedsiębiorcy bez pracowników zawsze
    0,00, art. 9–10 ustawy o ochronie roszczeń pracowniczych). `fp_fs` jest
    `None`, gdy FP albo FS się należy, a rejestr nie ma stawki na ten rok: kwota
    jest wtedy nieznana, nie zero. Odmowę niesie `odmowa_fp_fs`, a zgłasza ją
    dopiero `fp_fs_kwota`, czyli miejsce, które tej kwoty potrzebuje."""

    #: Postać kanoniczna okresu (sześć cyfr), np. '057000'.
    kod_tytulu: str
    podstawa: Decimal
    podstawa_chorobowej: Decimal
    emerytalne: Decimal
    rentowe: Decimal
    chorobowe: Decimal
    wypadkowe: Decimal
    fp_fs: Decimal | None = Decimal("0.00")
    #: Odmowa rejestru za FP albo FS na rok; ustawiona dokładnie wtedy, gdy `fp_fs` jest `None`.
    odmowa_fp_fs: PodatkiError | None = None
    fgsp: Decimal = Decimal("0.00")
    #: Część kwot należnych finansowana z budżetu za wakacje składkowe (art. 16 ust. 4a).
    budzet_emerytalne: Decimal = Decimal("0.00")
    budzet_rentowe: Decimal = Decimal("0.00")
    budzet_chorobowe: Decimal = Decimal("0.00")
    budzet_wypadkowe: Decimal = Decimal("0.00")
    #: Podstawa E i R po rocznym limicie 30-krotności (art. 19 ust. 3 u.s.u.s.); `None`, gdy limit nie obciął miesiąca.
    er_po_limicie: Decimal | None = None

    @property
    def podstawa_er(self) -> Decimal:
        """Podstawa E i R wpisywana do III.B p4: po limicie, a bez limitu równa `podstawa`."""
        return self.podstawa if self.er_po_limicie is None else self.er_po_limicie

    @property
    def przekroczenie_limitu(self) -> bool:
        """Czy roczny limit 30-krotności obciął E i R w tym miesiącu (III.B p2 raportu, w którym jest ta składka)."""
        return self.er_po_limicie is not None

    @property
    def budzet_suma(self) -> Decimal:
        return (
            self.budzet_emerytalne + self.budzet_rentowe
            + self.budzet_chorobowe + self.budzet_wypadkowe
        )

    @property
    def odliczenie_pit(self) -> Decimal:
        """Odliczenie od dochodu dla zaliczki (art. 26 ust. 1 pkt 2 lit. a
        ustawy o PIT, t.j. Dz.U. 2026 poz. 592: składki „zapłacone
        w roku podatkowym bezpośrednio na własne ubezpieczenia emerytalne,
        rentowe, chorobowe oraz wypadkowe”): składki należne bez części
        finansowanej z budżetu, bo ta nie jest zapłacona przez podatnika.
        Składki na FP i FS nie podlegają odliczeniu. Przepisy podatkowe ich nie
        wymieniają (u przedsiębiorcy idą w koszty, jeśli księgowane)."""
        return self.suma

    @property
    def suma(self) -> Decimal:
        """IV.37 DRA: składki społeczne do przekazania przez ubezpieczonego:
        należne bez części z budżetu (art. 16 ust. 4a)."""
        nalezne = self.emerytalne + self.rentowe + self.chorobowe + self.wypadkowe
        return nalezne - self.budzet_suma

    @property
    def fp_fs_kwota(self) -> Decimal:
        """FP i FS za miesiąc jako kwota. Gdy stawki na rok nie ma w rejestrze, zgłasza tę samą odmowę,
        którą rejestr zgłaszał przy liczeniu; kwota jest nieznana, nie zero."""
        if self.fp_fs is None:
            assert self.odmowa_fp_fs is not None
            raise self.odmowa_fp_fs
        return self.fp_fs

    @property
    def suma_do_zaplaty(self) -> Decimal:
        """Składki społeczne i FP/FS w IX.02 DRA: IV.37 + VII.03 (FGŚP = 0,00);
        zdrowotna dochodzi w `uslugi.zus`. Przy nieznanym FP odmawia (`fp_fs_kwota`)."""
        return self.suma + self.fp_fs_kwota + self.fgsp


#: Pamięć jednego przebiegu: składki za miesiąc liczone raz na parę (miesiąc, data zakończenia). Żyje tylko
#: w czasie jednego wywołania, bo między wywołaniami kartoteka może się zmienić.
PamiecMiesiecy = dict[tuple[str, date | None], SkladkiSpoleczne]


def _zlote_bez_skladki(kod_tytulu: str) -> SkladkiSpoleczne:
    """Tytuł bez składek społecznych z działalności (zbieg, ulga na start) i dobrowolne składki wspólnika."""
    return SkladkiSpoleczne(
        kod_tytulu=kod_tytulu,
        podstawa=Decimal("0.00"),
        podstawa_chorobowej=Decimal("0.00"),
        emerytalne=Decimal("0.00"),
        rentowe=Decimal("0.00"),
        chorobowe=Decimal("0.00"),
        wypadkowe=Decimal("0.00"),
    )


def _id_wlasciciela(conn: sqlite3.Connection) -> int:
    """Identyfikator JEDYNEGO aktywnego właściciela — te same odmowy co
    `podatki.ubezpieczenie`, żeby zaliczka, DRA i wydruk mówiły jednym
    głosem."""
    wlasciciele = [
        u
        for u in podatki_ubezpieczenie.lista_ubezpieczonych(
            conn, tylko_aktywni=True
        )
        if u.rola == "wlasciciel"
    ]
    if not wlasciciele:
        raise PodatkiError(
            "Kartoteka ubezpieczonych nie ma aktywnej osoby w roli "
            "właściciela, więc program nie zna tytułu ubezpieczenia i nie "
            f"policzy składek społecznych. {podatki_ubezpieczenie.ZAKRES_SKLADEK} "
            f"{podatki_ubezpieczenie.CO_UZUPELNIC}", kod="podatki.brak_okresu_ubezpieczenia"
        )
    if len(wlasciciele) > 1:
        raise NieprawidloweDaneError(
            "Kartoteka ubezpieczonych ma więcej niż jedną aktywną osobę w roli "
            "właściciela, więc program nie wie, czyj okres ubezpieczenia "
            "rozstrzyga o składkach. Zostaw aktywną jedną osobę w tej roli.", kod="podatki.ubezpieczony"
        )
    return wlasciciele[0].id


def _wlasciciel(conn: sqlite3.Connection):
    """Wiersz (osoba) JEDYNEGO aktywnego właściciela — do PESEL-u na próg
    wiekowy FP."""
    wlasciciele = [
        u
        for u in podatki_ubezpieczenie.lista_ubezpieczonych(
            conn, tylko_aktywni=True
        )
        if u.rola == "wlasciciel"
    ]
    return wlasciciele[0] if len(wlasciciele) == 1 else None


def _zawieszenia_nachodzace(
    conn: sqlite3.Connection, poczatek: date, koniec: date
) -> list[tuple[date, date]]:
    """Zawieszenia działalności nachodzące na `poczatek`–`koniec` (tabela `okres_zawieszenia`;
    puste `do` to 9999-12-31)."""
    wiersze = conn.execute(
        "SELECT od, COALESCE(do, '9999-12-31') FROM okres_zawieszenia "
        "WHERE od <= ? AND COALESCE(do, '9999-12-31') >= ? ORDER BY od",
        (koniec.isoformat(), poczatek.isoformat()),
    ).fetchall()
    return [(date.fromisoformat(od), date.fromisoformat(do)) for od, do in wiersze]


def _dni_podlegania_w_miesiacu(
    conn: sqlite3.Connection,
    okresy: tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...],
    poczatek: date,
    koniec: date,
) -> int:
    """Dni miesiąca, w których właściciel podlega składkom: od początku miesiąca albo od startu
    pierwszego okresu (co późniejsze) do końca miesiąca, bez dni zawieszenia (art. 36a ust. 2
    i art. 18 ust. 9 u.s.u.s.). Przerwa między okresami pokryta zawieszeniem nie jest brakiem tytułu."""
    start = max(poczatek, okresy[0].obowiazuje_od)
    zawieszone = sum(
        (min(do, koniec) - max(od, start)).days + 1
        for od, do in _zawieszenia_nachodzace(conn, start, koniec)
    )
    return (koniec - start).days + 1 - zawieszone


def _okresy_w_miesiacu(
    conn: sqlite3.Connection, ubezpieczony_id: int, poczatek: date, koniec: date
) -> tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...]:
    """Okresy właściciela nachodzące na miesiąc, posortowane od najstarszych,
    ze sprawdzaniem CIĄGŁEGO pokrycia: przerwa między okresami albo okres
    kończący się w środku miesiąca bez następnego znaczy, że od kolejnego
    dnia tytuł jest nieznany."""
    okresy = [
        o
        for o in podatki_ubezpieczenie.okresy_osoby(conn, ubezpieczony_id)
        if o.obowiazuje_od <= koniec
        and (o.obowiazuje_do is None or o.obowiazuje_do >= poczatek)
    ]
    okresy.sort(key=lambda o: o.obowiazuje_od)
    # Zawieszenie zamyka dni jak okres: okres kończy się dniem przed zawieszeniem (art. 36a ust. 2),
    # więc przerwa pokryta zawieszeniem nie jest brakiem tytułu.
    pokrycie = [(o.obowiazuje_od, o.obowiazuje_do or date.max) for o in okresy]
    pokrycie += _zawieszenia_nachodzace(conn, poczatek, koniec)
    pokrycie.sort()
    pokryte_do: date | None = None
    for od, do in pokrycie:
        if pokryte_do is not None and od > pokryte_do + timedelta(days=1):
            break
        granica = min(do, koniec)
        pokryte_do = granica if pokryte_do is None else max(pokryte_do, granica)
    if not okresy or pokryte_do is None or pokryte_do < koniec:
        raise PodatkiError(
            f"Okresy ubezpieczenia właściciela nie obejmują całego miesiąca "
            f"{poczatek.isoformat()} – {koniec.isoformat()}, więc program nie "
            "wie, jaki tytuł obowiązywał każdy dzień, i nie policzy składek "
            f"społecznych. {podatki_ubezpieczenie.ZAKRES_SKLADEK} "
            f"{podatki_ubezpieczenie.CO_UZUPELNIC}", kod="podatki.brak_okresu_ubezpieczenia"
        )
    return tuple(okresy)


class OdmowaMiesiacaRecznego(PodatkiError):
    """Odmowa za miesiąc, którego składek program nie wylicza: pierwszy niepełny miesiąc okresu, którego
    program nie wylicza (Mały ZUS Plus, a także pełny ZUS i składki preferencyjne z podstawą wyższą niż
    najniższa, art. 18 ust. 9 u.s.u.s.), albo miesiąc, którego wynik limitu rocznej podstawy zależy od miesięcy
    z nieznaną podstawą (art. 19 ust. 3 u.s.u.s.).

    Jedyna odmowa, którą może zastąpić kwota składek wpisana ręcznie za ten miesiąc
    (`odliczenie_miesiaca`, `zapisz_skladke_reczna`). Z tej sumy program podstawy nie wyznacza: suma czterech
    składników po zaokrągleniu nie wskazuje jednej podstawy. Niesie miesiąc i kod tytułu, żeby wołający nie wyciągał
    ich z komunikatu."""

    def __init__(self, *args: object, kod: str, miesiac: str, kod_tytulu: str) -> None:
        super().__init__(*args, kod=kod)
        self.miesiac = miesiac
        self.kod_tytulu = kod_tytulu


def _odmowa_niepelnego_miesiaca(
    okres: podatki_ubezpieczenie.OkresUbezpieczenia,
    poczatek: date,
    miesiac: str,
    dni_podlegania: int,
    dni_miesiaca: int,
) -> None:
    """Mały ZUS Plus, którego okres zaczyna się w trakcie miesiąca. Pełny ZUS i składki
    preferencyjne mają najniższą podstawę, którą `_podstawa_za_miesiac_startu` dzieli
    przez dni miesiąca i mnoży przez dni podlegania. Podstawę MZP wyznacza dochód za
    rok poprzedni (art. 18c ust. 3–4), a program nie ustala jej części za miesiąc,
    więc odmowa. Pełna podstawa za cały miesiąc byłaby zgadywaniem."""
    if dni_podlegania < dni_miesiaca:
        raise OdmowaMiesiacaRecznego(
            f"Składki Małego ZUS Plus za {miesiac} liczą się za {dni_podlegania} z {dni_miesiaca} dni: "
            "okres zaczyna się w trakcie miesiąca, kończy razem z działalnością albo w nim jest zawieszenie. "
            "Podstawę MZP program wyznacza "
            "z dochodu za rok poprzedni (art. 18c ust. 3–4 u.s.u.s.) i nie ma "
            "reguły, jak ją zmniejszyć za część miesiąca. Składkę za ten "
            "miesiąc rozlicz w e-Płatniku albo w PUE ZUS. Ta odmowa blokuje "
            "też zaliczkę PIT liczoną narastająco za ten i kolejne miesiące "
            "tego roku kalendarzowego oraz podgląd i rozliczenie roczne "
            "składki zdrowotnej za rok składkowy obejmujący ten miesiąc, więc "
            "program ich nie wyliczy; policz je poza programem. Kwotę składek za "
            "ten miesiąc można wpisać ręcznie (CLI `podatki skladka-reczna`, okno, "
            "strona): odblokuje ona zaliczkę PIT i kartę składki zdrowotnej, a DRA za "
            "ten miesiąc złóż w e-Płatniku albo PUE ZUS.",
            kod="podatki.zakres_skladek_nieobslugiwany",
            miesiac=miesiac,
            kod_tytulu=okres.kod_tytulu,
        )


def _podstawa_za_miesiac_startu(
    *,
    dni_podlegania: int,
    dni_miesiaca: int,
    zadeklarowana: Decimal,
    najnizsza: Decimal,
    miesiac: str,
    kod_tytulu: str,
) -> Decimal:
    """Podstawa za miesiąc, w którym okres zaczyna się w trakcie albo kończy razem z działalnością
    (art. 18 ust. 9 i 10 u.s.u.s.): najniższa podstawa dzielona przez dni miesiąca i mnożona przez dni podlegania,
    zaokrąglona do grosza. Okres od pierwszego dnia miesiąca, także kontynuacja z
    poprzedniego okresu, ma podstawę zadeklarowaną bez zmian.

    Zadeklarowana podstawa wyższa niż najniższa za część miesiąca to odmowa: ustęp 8a
    i ustęp 9 nie dają tu jednego wyniku, a program nie zgaduje, którego użyć."""
    if dni_podlegania == dni_miesiaca:
        return zadeklarowana
    if zadeklarowana != najnizsza:
        raise OdmowaMiesiacaRecznego(
            f"W miesiącu {miesiac} składki liczą się za {dni_podlegania} z {dni_miesiaca} dni "
            f"(start okresu, zawieszenie albo koniec działalności w trakcie miesiąca) z podstawą {zadeklarowana} zł, "
            f"wyższą niż najniższa "
            f"{najnizsza} zł. Program nie ma reguły dla niepełnego miesiąca z taką podstawą "
            "(art. 18 ust. 8a i 9 u.s.u.s.), więc składkę za ten miesiąc rozlicz w e-Płatniku "
            "albo w PUE ZUS. Kwotę składek za ten miesiąc można wpisać ręcznie (CLI `podatki skladka-reczna`, "
            "okno, strona): odblokuje ona zaliczkę PIT i kartę składki zdrowotnej.",
            kod="podatki.zakres_skladek_nieobslugiwany",
            miesiac=miesiac,
            kod_tytulu=kod_tytulu,
        )
    return _grosz(najnizsza * Decimal(dni_podlegania) / Decimal(dni_miesiaca))


def _zakres_jeden_w_miesiacu(
    okresy: tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...], miesiac: str
) -> None:
    """Zakres składek musi być jeden dla wszystkich okresów miesiąca.

    Kwoty czytają zakres z pierwszego okresu, więc drugi okres z innym
    zakresem (np. dopisana chorobowa od 15. dnia) zmieniałby składkę po
    cichu. Zmiana zakresu w połowie miesiąca to odmowa, tak jak zmiana
    podstawy."""
    if len({o.zakres_skladek for o in okresy}) > 1:
        raise PodatkiError(
            f"W miesiącu {miesiac} okresy ubezpieczenia mają różne zakresy "
            "składek (np. chorobowa w jednym okresie, a w drugim nie). Kwoty "
            "liczy się z jednego zakresu na miesiąc, więc program nie wybierze "
            "pierwszego po cichu. Miesiąc ze zmianą zakresu złóż w e-Płatniku "
            "albo w PUE ZUS.", kod="podatki.zakres_skladek_nieobslugiwany"
        )


def wymagaj_zbiegu_art_9_ust_1a(podstawa_etatu: Decimal | None, miesiac: str) -> None:
    """Odmowa, gdy zbieg tytułów (składki z działalności tylko zdrowotne)
    nie jest potwierdzony za miesiąc `miesiac` ('RRRR-MM').

    Art. 9 ust. 1a u.s.u.s.: gdy podstawa wymiaru emerytalnego i rentowego
    z etatu za miesiąc jest niższa od minimalnego wynagrodzenia (art. 18 ust.
    4 pkt 5a), osoba podlega też z działalności emerytalnemu i rentowym.
    Wtedy zbieg z samą zdrowotną nie zachodzi, a program tych składek z
    działalności nie liczy, więc odmawia. Minimum bierze się z rejestru na
    pierwszy dzień miesiąca. Brak podstawy też odmawia: zbiegu nie wolno
    przyjąć za twierdzenie bez pokrycia. Podstawa równa minimum albo wyższa
    potwierdza zbieg i funkcja nic nie zwraca.

    Podstawa jest kwotą za miesiąc; `None` znaczy, że podstawy z etatu nie
    zapisano. Wołają ją składki z działalności (`tryb_skladek_w_miesiacu`)
    oraz zlecenie w zbiegu z etatem (`uslugi.place`)."""
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    minimum = rejestr_regul.wartosc(
        rejestr_regul.MINIMALNE_WYNAGRODZENIE, date(rok, mies, 1)
    )
    if podstawa_etatu is None:
        raise PodatkiError(
            f"Miesiąc {miesiac} ma zbieg tytułów (składki z działalności tylko "
            "zdrowotne), a program nie zna podstawy emerytalnej i rentowej z "
            "etatu. Bez niej nie wie, czy działalność podlega też tym "
            "ubezpieczeniom (art. 9 ust. 1a u.s.u.s.). Zapisz ją w kartotece podstaw "
            "z etatu (CLI: `podatki podstawa-etatu --ubezpieczony ID --od RRRR-MM "
            "--kwota KWOTA`).",
            kod="podatki.zakres_skladek_nieobslugiwany",
        )
    if podstawa_etatu < minimum:
        raise PodatkiError(
            f"Podstawa emerytalna i rentowa z etatu {podstawa_etatu} zł za "
            f"miesiąc {miesiac} jest niższa niż minimalne wynagrodzenie {minimum} zł "
            "(art. 18 ust. 4 pkt 5a). Wtedy art. 9 ust. 1a u.s.u.s. obejmuje "
            "osobę także z działalności emerytalnym i rentowym, a program tych "
            "składek nie liczy. Składki za ten miesiąc rozlicz w e-Płatniku albo "
            "w PUE ZUS.",
            kod="podatki.zakres_skladek_nieobslugiwany",
        )


class DobrowolneSkladkiWspolnika(NamedTuple):
    """Podstawa z etatu, która za miesiąc czyni składki społeczne wspólnika dobrowolnymi, i minimalne
    wynagrodzenie, z którym ją porównano (art. 18 ust. 4 pkt 5a u.s.u.s.)."""

    etat: Decimal
    minimum: Decimal


def dobrowolne_skladki_wspolnika(conn: sqlite3.Connection, poczatek: date) -> DobrowolneSkladkiWspolnika | None:
    """Składki społeczne z tytułu wspólnika za miesiąc `poczatek` są dobrowolne, gdy podstawa z etatu za ten miesiąc
    nie jest niższa niż minimalne wynagrodzenie (art. 9 ust. 1 u.s.u.s.: z innych tytułów objęcie jest dobrowolne, na
    wniosek). Wtedy program składek nie liczy ani nie zgłasza, a zdrowotna wspólnika zostaje. Podstawa niższa od
    minimalnego wynagrodzenia przywraca obowiązek (art. 9 ust. 1a), więc wynik to `None`. Brak podstawy z etatu za
    miesiąc oznacza brak etatu: wspólnik podlega obowiązkowo (art. 6 ust. 1 pkt 5), też `None`. Program nie zgaduje
    etatu."""
    etat = podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=_id_wlasciciela(conn), miesiac=poczatek.strftime("%Y-%m")
    )
    if etat is None:
        return None
    minimum = rejestr_regul.wartosc(
        rejestr_regul.MINIMALNE_WYNAGRODZENIE, date(poczatek.year, poczatek.month, 1)
    )
    if etat < minimum:
        return None
    return DobrowolneSkladkiWspolnika(etat=etat, minimum=minimum)


def zdanie_o_dobrowolnych_skladkach_wspolnika(conn: sqlite3.Connection, miesiac: str, kod_tytulu: str) -> str:
    """Wyjaśnienie dla ekranu, strony i wydruku: za `miesiac` ('RRRR-MM') tytuł wspólnika daje zero składek
    społecznych, bo są dobrowolne. Pusty napis, gdy `kod_tytulu` to nie 05 43 00 albo składki są obowiązkowe.
    Podaje obie kwoty, z których wynika dobrowolność, i mówi, kto rozlicza składki poza programem."""
    if kod_tytulu != podatki_wspolnik.KOD_TYTULU:
        return ""
    dobrowolne = dobrowolne_skladki_wspolnika(conn, date(int(miesiac[:4]), int(miesiac[5:7]), 1))
    if dobrowolne is None:
        return ""
    return (
        f" Składki społeczne z tytułu wspólnika za {miesiac} są dobrowolne: podstawa z etatu {dobrowolne.etat} zł "
        f"nie jest niższa niż minimalne wynagrodzenie {dobrowolne.minimum} zł (art. 9 ust. 1 ustawy o systemie "
        "ubezpieczeń społecznych). Kto złożył wniosek o dobrowolne ubezpieczenie, rozlicza je w e-Płatniku albo "
        "PUE ZUS, bo program ich nie liczy."
    )


def _wymagaj_zbiegu_w_miesiacu(
    conn: sqlite3.Connection, ubezpieczony_id: int, miesiac: str
) -> None:
    """Warunek art. 9 ust. 1a dla zbiegu w miesiącu otwartym. Podstawę bierze
    z kartoteki podstaw z etatu za ten miesiąc: jedna wartość na miesiąc, z
    okna, które go obejmuje. Brak okna to odmowa z poleceniem, a nie zero."""
    wymagaj_zbiegu_art_9_ust_1a(
        podatki_ubezpieczenie.podstawa_etatu_miesiaca(
            conn, ubezpieczony_id=ubezpieczony_id, miesiac=miesiac
        ),
        miesiac,
    )


def _odmow_chorobowej_przy_etacie(
    conn: sqlite3.Connection, ubezpieczony_id: int, miesiac: str
) -> None:
    """Chorobowe z działalności jest dobrowolne i wymaga obowiązkowych emerytalnego i rentowego z tej
    działalności (art. 11 ust. 2 u.s.u.s.). Podstawa z etatu co najmniej równa minimalnemu wynagrodzeniu
    (art. 18 ust. 4 pkt 5a) wyłącza te składki z działalności (art. 9 ust. 1 i 1a u.s.u.s.), więc chorobowego
    nie da się przyjąć. Brak etatu za miesiąc oznacza brak zbiegu, więc chorobowe zostaje."""
    etat = podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=ubezpieczony_id, miesiac=miesiac
    )
    if etat is None:
        return
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    minimum = rejestr_regul.wartosc(
        rejestr_regul.MINIMALNE_WYNAGRODZENIE, date(rok, mies, 1)
    )
    if etat >= minimum:
        raise PodatkiError(
            f"W miesiącu {miesiac} podstawa z etatu ({etat} zł) nie jest niższa od minimalnego "
            f"wynagrodzenia ({minimum} zł), więc emerytalna i rentowa z działalności nie są obowiązkowe "
            "(art. 9 ust. 1 i 1a u.s.u.s.). Dobrowolne chorobowe z działalności wymaga obowiązkowych "
            "emerytalnej i rentowej (art. 11 ust. 2). Zawęź zakres składek okresu za ten miesiąc do "
            "zdrowotnej (zbieg).",
            kod="podatki.zakres_skladek_nieobslugiwany",
        )


def _zbieg_bez_skladek_spolecznych(
    conn: sqlite3.Connection, wlasciciel: int, miesiac: str, *, kod_tytulu: str, wakacje: bool
) -> SkladkiSpoleczne:
    """Zbieg z etatem przy zakresie bez emerytalnej i rentowej, tak jak w gałęzi standardowej. Etat od minimum
    wyłącza E i R z działalności (art. 9 ust. 1 i 1a u.s.u.s.), więc składki preferencyjne i Małego ZUS Plus
    nie liczą się od podstawy ulgowej: zostaje zdrowotna, a składki społeczne są zerem. Etat ma potwierdzać zbieg
    (`_wymagaj_zbiegu_w_miesiacu`). Wakacje składkowe wymagają pełnych składek (art. 18d), więc przy zbiegu odmowa."""
    if wakacje:
        raise PodatkiError(
            f"W miesiącu {miesiac} zakres okresu ma tylko zdrowotną, czyli zbieg z etatem (art. 9 ust. 1 i 1a "
            "u.s.u.s.), a zwolnienie z art. 17a (wakacje składkowe) wymaga pełnych składek z działalności "
            "(art. 18d). Program nie liczy wakacji przy zbiegu. Błędny wpis usuwa się w Profilach ubezpieczeniowych "
            "(ulga-usun).",
            kod="podatki.zakres_skladek_nieobslugiwany",
        )
    _wymagaj_zbiegu_w_miesiacu(conn, wlasciciel, miesiac)
    return _zlote_bez_skladki(kod_tytulu)


def _ulga_nadajaca(
    conn: sqlite3.Connection, okres_id: int, rodzaj: str, poczatek: date, koniec: date
) -> podatki_ubezpieczenie.UlgaSkladkowa | None:
    """Ulga tego rodzaju nachodząca na miesiąc — pokrycie kodu tytułu
    zapisem ulgi. Bez niej kod 0540/0570/0590 to twierdzenie bez pokrycia."""
    for ulga in podatki_ubezpieczenie.ulgi_okresu(conn, okres_id):
        if ulga.rodzaj != rodzaj:
            continue
        if ulga.obowiazuje_od <= koniec and (
            ulga.obowiazuje_do is None or ulga.obowiazuje_do >= poczatek
        ):
            return ulga
    return None


#: Składki preferencyjne (art. 18a ust. 1 u.s.u.s.) przysługują przez 24 miesiące kalendarzowe od
#: rozpoczęcia działalności. Licznik idzie od pierwszego pełnego miesiąca ulgi „preferencyjne_skladki”
#: z kartoteki (`_miesiac_preferencji`).
PREFERENCJA_MIESIECY = podatki_ubezpieczenie.PREFERENCJA_MIESIECY


def _miesiac_preferencji(poczatek: date, miesiac: date) -> int:
    """Numer miesiąca składek preferencyjnych: 1 w pierwszym pełnym miesiącu kalendarzowym ulgi, 25 w
    dwudziestym piątym. Ulga zaczęta w trakcie miesiąca nie liczy tego miesiąca do 24 (art. 18a ust. 1
    u.s.u.s.: „24 miesiące kalendarzowe”), więc licznik rusza od następnego miesiąca. Miesiąc startu
    daje numer 0 albo mniej; jego składki są proporcjonalne i nie wyczerpują limitu."""
    pierwszy_pelny = poczatek if poczatek.day == 1 else date(
        poczatek.year + (poczatek.month == 12), poczatek.month % 12 + 1, 1
    )
    return (miesiac.year - pierwszy_pelny.year) * 12 + miesiac.month - pierwszy_pelny.month + 1


class PodstawyMZP(NamedTuple):
    """Wyliczenie podstawy Małego ZUS Plus (art. 18c u.s.u.s.)."""

    #: Wzór z ust. 3–4: przeciętny dochód × 0,5, zaokrąglony do grosza.
    wyliczona: Decimal
    #: Podstawa po widełkach ust. 2: `wyliczona` obcięta do granic `dolna`–`gorna`.
    podstawa: Decimal
    #: Dolna granica widełek (ust. 2): 30% minimalnego wynagrodzenia.
    dolna: Decimal
    #: Górna granica widełek (ust. 2): 60% prognozowanego przeciętnego.
    gorna: Decimal
    #: Składki zaliczone w KUP, o które powiększono roczny dochód (ust. 4a); 0 przy ryczałcie i karcie.
    skladki_w_kup: Decimal


def granice_mzp(na_dzien: date) -> tuple[Decimal, Decimal]:
    """Widełki podstawy Małego ZUS Plus (art. 18c ust. 2 u.s.u.s.): podstawa nie
    może być niższa niż 30% kwoty minimalnego wynagrodzenia obowiązującego w
    styczniu danego roku, ani wyższa niż 60% prognozowanego przeciętnego
    wynagrodzenia na dany rok. Rok bierze się z `na_dzien`, a dolna granica jest
    liczona z kwoty z 1 stycznia, nawet gdy okres zaczyna się w lipcu, bo w roku
    z dwiema kwotami minimalnego wynagrodzenia (od 1 stycznia i od 1 lipca)
    przepis wiąże się tylko z tą pierwszą."""
    minimum = rejestr_regul.wartosc(
        rejestr_regul.MINIMALNE_WYNAGRODZENIE, date(na_dzien.year, 1, 1)
    )
    prognoza = rejestr_regul.wartosc(rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE, na_dzien)
    dolna = (minimum * Decimal("0.3")).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    gorna = (prognoza * Decimal("0.6")).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return dolna, gorna


def wylicz_podstawe_mzp(
    *,
    rok: int,
    forma_opodatkowania: str,
    dochod_roczny: Decimal | None,
    przychod_roczny: Decimal | None,
    dni: int,
    skladki_w_kup: Decimal,
    na_dzien: date,
) -> PodstawyMZP:
    """Podstawa Małego ZUS Plus z wzoru art. 18c ust. 3–4 u.s.u.s.

    Łańcuch ustawowy, w tej kolejności: limit 120 000 zł pilnuje ROCZNEGO
    PRZYCHODU (ust. 1), skrócony proporcjonalnie do dni prowadzenia
    działalności i zaokrąglony groszowo (ust. 7); przy formach
    zryczałtowanych „roczny dochód" znaczy przychód × 0,5 (ust. 12);
    przeciętny miesięczny dochód = roczny dochód × 30 / dni, zaokrąglony
    groszowo (ust. 4); podstawa = przeciętny miesięczny dochód × 0,5,
    zaokrąglona groszowo (ust. 3). Ust. 4a: jeśli składki społeczne
    ubezpieczonego i osób z nim współpracujących były zaliczone do kosztów
    uzyskania przychodu, roczny dochód powiększa się o te kwoty. Przy skali
    i liniowym `dochod_roczny` to dochód PRZED ust. 4a, a `skladki_w_kup`
    jest dodawane do niego. Przy ryczałcie i karcie dochód to ust. 12
    (przychód × 0,5), więc `skladki_w_kup` musi tam wynosić 0. Wynik powyżej
    wzoru wolno zadeklarować (ust. 8), a funkcja zwraca właśnie wyliczenie
    wzoru; karty podatkowej zwolnionej z VAT według art. 113 ust. 1 i 9
    uVAT wzór nie obejmuje (ust. 11 pkt 1) — deklaruje to właściciel.

    `na_dzien` rozstrzyga rok reguł (minimalne i prognozowane wynagrodzenie
    — widełki ust. 2 z pierwszego dnia roku, za który powstaje składka)."""
    if forma_opodatkowania not in ("skala", "liniowy", "ryczalt", "karta"):
        raise PodatkiError(
            f"Forma opodatkowania {forma_opodatkowania!r} jest nieznana — "
            "dopuszczalne: 'skala', 'liniowy', 'ryczalt', 'karta'.", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    if dni <= 0:
        raise PodatkiError(
            f"Liczba dni prowadzenia działalności w poprzednim roku ({dni}) "
            "musi być dodatnia — bez niej wzór art. 18c ust. 3 nie ma "
            "mianownika.", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    if przychod_roczny is None:
        raise PodatkiError(
            "Podaj roczny PRZYCHÓD z działalności za rok poprzedni — ust. 1 "
            f"warunkuje Mały ZUS Plus nim (limit {rejestr_regul.liczba_tekst(rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY, na_dzien)} zł), a program nie "
            "zgadnie przychodu.", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    limit = rejestr_regul.wartosc(
        rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY, na_dzien
    )
    dni_w_roku = 366 if calendar.isleap(rok) else 365
    limit_dni = (limit * Decimal(dni) / Decimal(dni_w_roku)).quantize(
        _GROSZ, rounding=ROUND_HALF_UP
    )
    if przychod_roczny > limit_dni:
        raise PodatkiError(
            f"Roczny przychód {przychod_roczny} zł przekracza limit "
            f"{limit_dni} zł ({rejestr_regul.liczba_tekst(rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY, na_dzien)} zł proporcjonalnie do {dni} dni, "
            "art. 18c ust. 1 i 7 u.s.u.s.) — podstawa z tego artykułu nie "
            "przysługuje; rozlicz miesiące z kodem 05 10/05 12 od "
            "zadeklarowanej podstawy (art. 18 ust. 8).", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    if skladki_w_kup < 0:
        raise PodatkiError(
            f"Składki zaliczone w KUP ({skladki_w_kup} zł) nie mogą być ujemne (art. 18c ust. 4a u.s.u.s.).",
            kod="podatki.zakres_skladek_nieobslugiwany",
        )
    if forma_opodatkowania in ("ryczalt", "karta"):
        # ust. 12: przy formach zryczałtowanych „roczny dochód" to przychód
        # × 0,5 (karta — wartość sprzedaży bez VAT z ust. 12 pkt 1 lit. a).
        # Ust. 4a powiększa dochód z ust. 4, którego tu nie ma, więc składek w KUP nie dodaje się.
        if skladki_w_kup != 0:
            raise PodatkiError(
                f"Przy formie {forma_opodatkowania!r} dochód z art. 18c ust. 12 to przychód × 0,5, "
                "a ust. 4a powiększa tylko dochód z ust. 4. Podaj składki w KUP równe 0.",
                kod="podatki.zakres_skladek_nieobslugiwany",
            )
        baza = _grosz(przychod_roczny * Decimal("0.5"))
    else:
        if dochod_roczny is None:
            raise PodatkiError(
                f"Dla formy {forma_opodatkowania!r} podaj roczny dochód za "
                "rok poprzedni (przed powiększeniem o składki w KUP, ust. 4a) — "
                "bez niego wzór art. 18c ust. 3–4 niczego nie wyliczy, a program "
                "nie zgadnie dochodu.", kod="podatki.zakres_skladek_nieobslugiwany"
            )
        # ust. 4a: składki społeczne zaliczone do KUP wracają do dochodu, zanim wejdą do wzoru.
        baza = dochod_roczny + skladki_w_kup
    przecietny_miesieczny = _grosz(baza * Decimal(30) / Decimal(dni))
    wyliczona = _grosz(przecietny_miesieczny * Decimal("0.5"))
    dolna, gorna = granice_mzp(na_dzien)
    return PodstawyMZP(
        wyliczona=wyliczona,
        podstawa=min(max(wyliczona, dolna), gorna),
        dolna=dolna,
        gorna=gorna,
        skladki_w_kup=skladki_w_kup,
    )


def prog_stopy_z_zawiadomienia(dzien: date) -> int:
    """Od tej liczby ubezpieczonych stopę wypadkową płatnika ustala ZUS (art. 28 ust. 2 ustawy wypadkowej).
    Do dziewięciu obowiązuje stawka zryczałtowana (art. 28 ust. 1)."""
    return int(rejestr_regul.wartosc(rejestr_regul.WYPADKOWA_PROG_IWA_UBEZPIECZONYCH, dzien))


def stopa_wypadkowa_do_dziewieciu(dzien: date) -> Decimal:
    """Stopa płatnika z do dziewięciu ubezpieczonymi: 50 % najwyższej stopy grup działalności
    (art. 28 ust. 1 ustawy wypadkowej), zaokrąglona do setnych procenta zasadą matematyczną
    (§ 6 ust. 2 rozporządzenia o różnicowaniu stopy). Z 3,33 % wychodzi 1,665 %, czyli 1,67 %."""
    najwyzsza_procent = rejestr_regul.wartosc(rejestr_regul.ZUS_NAJWYZSZA_STOPA_WYPADKOWA, dzien) * 100
    udzial = rejestr_regul.wartosc(rejestr_regul.ZUS_UDZIAL_WYPADKOWEJ_DO_DZIEWIECIU, dzien)
    procent = (najwyzsza_procent * udzial).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return procent / 100


def _liczba_tekst(liczba: Fraction) -> str:
    """Średnia do pokazania: cała liczba bez przecinka, ułamek z dwoma miejscami."""
    if liczba.denominator == 1:
        return str(liczba.numerator)
    dziesietnie = Decimal(liczba.numerator) / Decimal(liczba.denominator)
    return str(dziesietnie.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)).replace(".", ",")


def stopa_wypadkowa_platnika(
    conn: sqlite3.Connection, poczatek: date, *, dolicz_wlasciciela: bool
) -> Decimal:
    """Stopa składki wypadkowej płatnika za miesiąc `poczatek` (ułamek, np. 0.0167).

    O stopie decyduje średnia liczba ubezpieczonych z poprzedniego roku kalendarzowego
    (`place.kartoteka.liczba_ubezpieczonych_do_stopy`), nie stan z miesiąca. Do dziewięciu ubezpieczonych obowiązuje stopa z rozporządzenia
    (`stopa_wypadkowa_do_dziewieciu`). Od dziesięciu bierze się stopę zapisaną w kartotece na
    ostatni dzień miesiąca; brak takiej stopy to odmowa, program nie zgaduje."""
    _, koniec = place_kartoteka.granice_miesiaca(poczatek.strftime("%Y-%m"))
    liczba = place_kartoteka.liczba_ubezpieczonych_do_stopy(
        conn, poczatek, dolicz_wlasciciela=dolicz_wlasciciela
    )
    if liczba < prog_stopy_z_zawiadomienia(poczatek):
        return stopa_wypadkowa_do_dziewieciu(poczatek)
    stopa = place_kartoteka.stopa_na_dzien(conn, koniec)
    if stopa is None:
        raise PodatkiError(
            f"Płatnik ma średnio {_liczba_tekst(liczba)} ubezpieczonych w roku, od którego zależy stopa, więc stopa wypadkowa to stopa ustalona przez "
            f"ZUS (art. 28 ust. 2 ustawy wypadkowej), a na {koniec.isoformat()} jej nie ma w "
            "kartotece. Program nie zgaduje stopy: zapisz ją w Płacach (`place stopa-wypadkowa "
            "dodaj`).", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    return Decimal(stopa.stopa) / Decimal("100")


def _kwoty_od_zadeklarowanej(
    conn: sqlite3.Connection,
    kod_tytulu: str,
    podstawa: Decimal,
    poczatek: date,
    *,
    chorobowe_oplacana: bool,
) -> SkladkiSpoleczne:
    """Składki E/R/W (+ chorobowa dobrowolna) od zadeklarowanej podstawy;
    podstawa chorobowej ucięta do 250% prognozy (art. 20 ust. 3)."""
    stawka_emerytalna = rejestr_regul.wartosc(rejestr_regul.ZUS_STAWKA_EMERYTALNA, poczatek)
    stawka_rentowa = rejestr_regul.wartosc(rejestr_regul.ZUS_STAWKA_RENTOWA, poczatek)
    stawka_wypadkowa = stopa_wypadkowa_platnika(conn, poczatek, dolicz_wlasciciela=True)
    podstawa_chorobowej = (
        _podstawa_chorobowej(podstawa, poczatek) if chorobowe_oplacana else Decimal("0.00")
    )
    kwota_chorobowej = (
        _kwota_skladki(
            podstawa_chorobowej,
            rejestr_regul.wartosc(rejestr_regul.ZUS_STAWKA_CHOROBOWA, poczatek),
        )
        if chorobowe_oplacana
        else Decimal("0.00")
    )
    return SkladkiSpoleczne(
        kod_tytulu=kod_tytulu,
        podstawa=podstawa,
        podstawa_chorobowej=podstawa_chorobowej,
        emerytalne=_kwota_skladki(podstawa, stawka_emerytalna),
        rentowe=_kwota_skladki(podstawa, stawka_rentowa),
        chorobowe=kwota_chorobowej,
        wypadkowe=_kwota_skladki(podstawa, stawka_wypadkowa),
    )


def dolna_granica_pelnego_zus(na_dzien: date) -> Decimal:
    """Dolna granica podstawy pełnego ZUS: 60% prognozowanego przeciętnego
    wynagrodzenia z rejestru, zaokrąglona do grosza (art. 18 ust. 8 u.s.u.s.).
    Odmawia (`podatki.brak_reguly`), gdy prognozy na ten rok program nie zna."""
    prognoza = rejestr_regul.wartosc(rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE, na_dzien)
    return (prognoza * Decimal("0.6")).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _podstawa_chorobowej(podstawa: Decimal, poczatek: date) -> Decimal:
    """Podstawa chorobowej dobrowolnej ucięta do 250% prognozowanego
    przeciętnego wynagrodzenia (art. 20 ust. 3 i 4 u.s.u.s.). Cap wynika z
    tej samej prognozy co dolna granica pełnego ZUS: 23 550,00 zł w 2026 r.
    i 25 082,50 zł w 2027 r. — kwoty z komunikatu ZUS (M.P. 2025 poz. 1216;
    M.P. 2026 poz. 1120), zgodne z 250% reguły `ZUS_PROGNOZOWANE_WYNAGRODZENIE`;
    dlatego do ponownego odczytu po ustawie budżetowej 2027 — jak prognoza."""
    prognoza = rejestr_regul.wartosc(rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE, poczatek)
    gora = (prognoza * Decimal("2.5")).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return min(podstawa, gora)


def _plec_i_urodzenie(pesel: str) -> tuple[str, date]:
    """('kobieta'|'meczyczna', data urodzenia) z PESEL-u: cyfra dziesiąta
    (indeks 9) to płeć (parzysta — kobieta), dziesiątki miesiąca (mm // 20)
    kodują stulecie urodzenia — ta sama reguła, którą sprawdza
    `zus.kedu.sprawdz_pesel`."""
    if len(pesel) != 11 or not pesel.isdigit():
        raise NieprawidloweDaneError(
            "PESEL właściciela nie ma jedenastu cyfr, więc program nie "
            "ustali płci ani wieku na próg składki Funduszu Pracy "
            "(art. 261 ustawy o rynku pracy). Uzupełnij PESEL.", kod="podatki.ubezpieczony"
        )
    rok = int(pesel[0:2])
    mies_pelny = int(pesel[2:4])
    dzien = int(pesel[4:6])
    stulecie = {0: 1900, 1: 2000, 2: 2100, 3: 2200, 4: 1800}[mies_pelny // 20]
    mies = mies_pelny % 20
    try:
        urodzenie = date(stulecie + rok, mies, dzien)
    except ValueError:
        raise NieprawidloweDaneError(
            "PESEL właściciela nie przechodzi kontroli daty urodzenia "
            "(miesiąc poza zakresem albo dzień poza miesiącem) — bez "
            "poprawnego PESEL-u próg wiekowy składki Funduszu Pracy jest "
            "nieweryfikowalny."
        , kod="podatki.ubezpieczony") from None
    plec = "kobieta" if int(pesel[9]) % 2 == 0 else "mezczyzna"
    return plec, urodzenie


class _BrakStawkiFpFs(Exception):
    """Sygnał wewnątrz `_skladka_fp_fs`: stawki FP albo FS nie ma w rejestrze na rok, bo ustawa budżetowa jeszcze
    nie weszła w życie. Niesie odmowę rejestru, którą `_z_fp_fs` wkłada do `odmowa_fp_fs`. Nie dziedziczy po
    `PodatkiError`: do ekranu idzie tylko ta odmowa, a nie sygnał. Nie przerywa liczenia składek: `fp_fs_kwota`
    zgłasza odmowę dopiero miejscu, które kwoty FP potrzebuje."""

    def __init__(self, odmowa: PodatkiError) -> None:
        super().__init__(str(odmowa))
        self.odmowa = odmowa


def _skladka_fp_fs(
    conn: sqlite3.Connection,
    podstawa: Decimal,
    poczatek: date,
    *,
    podstawa_miesieczna: Decimal | None = None,
) -> Decimal:
    """Składka na FP i FS za miesiąc od `podstawa` (art. 259 ust. 1–2
    ustawy o rynku pracy), z progiem wiekowym art. 261 (kobiety 55+,
    mężczyźni 60+ — wiek na pierwszy dzień miesiąca) i stawkami z ustawy
    budżetowej (`FP_STAWKA` + `FS_STAWKA`, liczone jedną kwotą sumy stóp —
    art. 5 ust. 2 ustawy o Funduszu Solidarnościowym; rok bez ustawy
    budżetowej → `_BrakStawkiFpFs`, który `_z_fp_fs` zamienia w kwotę nieznaną).
    Próg minimalnego wynagrodzenia (art. 259 ust. 1 „w przeliczeniu na miesiąc”)
    sprawdza `podstawa_miesieczna`, gdy podano: za część miesiąca to podstawa
    zadeklarowana, a kwota schodzi od `podstawa` proporcjonalnie. Podstawa niższa od
    minimalnego wynagrodzenia znaczy zero."""
    minimum = rejestr_regul.wartosc(rejestr_regul.MINIMALNE_WYNAGRODZENIE, poczatek)
    if (podstawa_miesieczna if podstawa_miesieczna is not None else podstawa) < minimum:
        return Decimal("0.00")
    wlasciciel = _wlasciciel(conn)
    if wlasciciel is None or not getattr(wlasciciel, "pesel", ""):
        raise PodatkiError(
            "Program nie ustalił właściciela z PESEL-em, więc nie sprawdzi "
            "progu wiekowego składki na Fundusz Pracy (art. 261 ustawy o "
            "rynku pracy). Dodaj właściciela z PESEL-em w kartotece "
            "ubezpieczonych.", kod="podatki.brak_okresu_ubezpieczenia"
        )
    plec, urodzenie = _plec_i_urodzenie(wlasciciel.pesel)
    if poczatek.year - urodzenie.year - (
        (poczatek.month, poczatek.day) < (urodzenie.month, urodzenie.day)
    ) >= (55 if plec == "kobieta" else 60):
        return Decimal("0.00")
    try:
        stawka_fp = rejestr_regul.wartosc(rejestr_regul.FP_STAWKA, poczatek)
        stawka_fs = rejestr_regul.wartosc(rejestr_regul.FS_STAWKA, poczatek)
    except PodatkiError as brak:
        raise _BrakStawkiFpFs(brak) from brak
    return _kwota_skladki(podstawa, stawka_fp + stawka_fs)


def _z_fp_fs(
    wynik: SkladkiSpoleczne,
    conn: sqlite3.Connection,
    podstawa: Decimal,
    poczatek: date,
    *,
    podstawa_miesieczna: Decimal | None = None,
) -> SkladkiSpoleczne:
    """Dokłada FP i FS do wyniku miesiąca. Brak stawki na rok zostawia kwotę nieznaną (`fp_fs` None),
    a odmowę zgłasza miejsce, które kwoty potrzebuje. Próg minimalnego wynagrodzenia, PESEL i próg wieku
    nadal odmawiają od razu, bo od nich zależy, czy FP w ogóle się należy."""
    try:
        fp_fs = _skladka_fp_fs(conn, podstawa, poczatek, podstawa_miesieczna=podstawa_miesieczna)
    except _BrakStawkiFpFs as brak:
        return replace(wynik, fp_fs=None, odmowa_fp_fs=brak.odmowa)
    return replace(wynik, fp_fs=fp_fs, odmowa_fp_fs=None)


def _miesiace_w_zakresie(
    od: date, do: date | None, granica: tuple[int, int]
) -> list[tuple[int, int]]:
    """Miesiące kalendarzowe od `od` do `do` (albo do `granica`, gdy zapis trwa
    nadal), nie później niż `granica` (rok, miesiąc)."""
    rok, mies = od.year, od.month
    koniec = granica if do is None else min((do.year, do.month), granica)
    wynik: list[tuple[int, int]] = []
    while (rok, mies) <= koniec:
        wynik.append((rok, mies))
        mies += 1
        if mies > 12:
            mies = 1
            rok += 1
    return wynik


def _limit_mzp_36_z_60(
    conn: sqlite3.Connection, wlasciciel: int, poczatek: date
) -> None:
    """Limit Małego ZUS Plus z art. 18c ust. 11a–11c u.s.u.s.: w każdym okresie
    60 miesięcy prowadzenia działalności najwyżej 36 miesięcy z podstawą z art. 18c.

    Pierwszy okres zaczyna się od pierwszego miesiąca z podstawą (ust. 11b), a każdy
    następny od pierwszego miesiąca prowadzenia działalności po poprzednim okresie.
    Miesiąc wlicza się jako pełny, gdy w nim co najmniej jeden dzień prowadzenia działalności albo podstawa z art. 18c
    (ust. 11c); podstawę w programie wyznacza zapis ulgi „maly_zus_plus”. Sprawdza
    okresy do `poczatek` włącznie: miesiąc, który wychodzi poza 36 w swoim okresie,
    jest odmawiany."""
    granica = (poczatek.year, poczatek.month)
    dzialalnosc: set[tuple[int, int]] = set()
    z_podstawa: set[tuple[int, int]] = set()
    for o in podatki_ubezpieczenie.okresy_osoby(conn, wlasciciel):
        dzialalnosc.update(_miesiace_w_zakresie(o.obowiazuje_od, o.obowiazuje_do, granica))
        for ulga in podatki_ubezpieczenie.ulgi_okresu(conn, o.id):
            if ulga.rodzaj == "maly_zus_plus":
                z_podstawa.update(
                    _miesiace_w_zakresie(ulga.obowiazuje_od, ulga.obowiazuje_do, granica)
                )
    dzialalnosc.add(granica)
    z_podstawa.add(granica)
    # Miesiąc zawieszony w całości nie podlega ubezpieczeniu (art. 36a ust. 2) i nie ma w nim dnia prowadzenia
    # działalności, więc nie jest miesiącem wliczanym z art. 18c ust. 11c: nie zjada limitu 36 ani nie wchodzi do okresu 60.
    dzialalnosc = {m for m in dzialalnosc if not miesiac_zawieszony_caly(conn, f"{m[0]:04d}-{m[1]:02d}")}
    z_podstawa &= dzialalnosc
    if not z_podstawa:
        return

    # Okresy 60 miesięcy liczy się po miesiącach działalności, od pierwszego miesiąca
    # z podstawą. Po sześćdziesiątym miesiącu następny miesiąc działalności otwiera nowy okres.
    od_pierwszego = min(z_podstawa)
    liczba_w_okresie = 0
    z_podstawa_w_okresie = 0
    okres_otwarty = False
    for miesiac in sorted(m for m in dzialalnosc if m >= od_pierwszego):
        if not okres_otwarty:
            okres_otwarty = True
            liczba_w_okresie = 0
            z_podstawa_w_okresie = 0
        liczba_w_okresie += 1
        if miesiac in z_podstawa:
            z_podstawa_w_okresie += 1
        if liczba_w_okresie == 60:
            okres_otwarty = False
    if z_podstawa_w_okresie > 36:
        raise PodatkiError(
            f"Dołączenie miesiąca {poczatek.year}-{poczatek.month:02d} "
            "przepełnia limit Małego ZUS Plus: w okresie 60 miesięcy działalności "
            f"z podstawą z art. 18c jest {z_podstawa_w_okresie} miesięcy, "
            "a limit to 36 z 60 (art. 18c ust. 11a–11c u.s.u.s.). "
            "Dalsze miesiące rozlicz standardowo (kod 05 10/05 12).", kod="podatki.zakres_skladek_nieobslugiwany"
        )


def dni_dzialalnosci_wlasciciela(
    conn: sqlite3.Connection, wlasciciel: int, rok: int
) -> int:
    """Dni działalności właściciela w roku kalendarzowym z kartoteki
    okresów ubezpieczenia (część roku przy okresach brzegowych; okresy
    rozłączne) — ta sama miara służy warunkowi 60 dni (ust. 11 pkt 3)
    i mianownikowi wzoru art. 18c ust. 4. Dni zawieszenia działalności
    nie są dniami jej prowadzenia, więc odejmuje się je od każdego okresu,
    który zawieszenie nachodzi (zawieszenie poza okresem nic nie odejmuje)."""
    dni = 0
    for o in podatki_ubezpieczenie.okresy_osoby(conn, wlasciciel):
        start = max(o.obowiazuje_od, date(rok, 1, 1))
        stop = min(o.obowiazuje_do or date(rok, 12, 31), date(rok, 12, 31))
        if stop < start:
            continue
        zawieszone = sum(
            (min(do, stop) - max(od, start)).days + 1
            for od, do in _zawieszenia_nachodzace(conn, start, stop)
        )
        dni += (stop - start).days + 1 - zawieszone
    return dni


def dni_dzialalnosci_w_roku(conn: sqlite3.Connection, rok: int) -> int:
    """Dni działalności JEDYNEGO aktywnego właściciela w `rok` — do
    wyliczenia podstawy MZP (CLI/usługi), gdy użytkownik ich nie podał."""
    return dni_dzialalnosci_wlasciciela(conn, _id_wlasciciela(conn), rok)


def miesiac_zawieszony_caly(conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy zawieszenie obejmuje cały `miesiac` ('RRRR-MM'). Taki miesiąc nie podlega ubezpieczeniu
    (art. 36a ust. 2 u.s.u.s.), więc nie liczy się do miesięcy podlegania (art. 81 ust. 2b ustawy
    o świadczeniach) ani do minimalnej składki roku."""
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    ostatni = date(rok, mies, calendar.monthrange(rok, mies)[1])
    return podatki_profil.zawieszony_caly_okres(conn, date(rok, mies, 1), ostatni)


def po_zakonczeniu(miesiac: str, data_zakonczenia: date | None) -> bool:
    """Czy `miesiac` ('RRRR-MM') przypada PO miesiącu zakończenia działalności z configu. Za taki miesiąc
    tytuł do ubezpieczenia ustał, więc nie ma składek ani kartoteki do czytania. Sam miesiąc zakończenia
    jest jeszcze w działalności i wymaga kartoteki. Brak daty oznacza działalność trwającą."""
    return data_zakonczenia is not None and miesiac > data_zakonczenia.strftime("%Y-%m")


def miesiace_podlegania_w_roku(conn: sqlite3.Connection, rok: int, data_zakonczenia: date | None = None) -> int:
    """Miesiące kalendarzowe `rok`, w których JEDYNY aktywny właściciel podlega
    ubezpieczeniu wg kartoteki okresów. Miesiąc liczy się, gdy okres nachodzi
    na niego choćby jednym dniem; zbiór par (rok, miesiąc) sprawia, że okresy
    stykające się w tym samym miesiącu liczą go raz.

    Miesiące po `data_zakonczenia` działalności (z configu) nie podlegają: tytuł ustął, tak jak
    w składkach miesięcznych. Okres w kartotece bez daty końca tego nie zmienia.

    Liczba miesięcy roku kalendarzowego dochodu jest podstawą minimalnej
    rocznej składki (art. 81 ust. 2b), a nie liczba miesięcy roku składkowego."""
    miesiace: set[tuple[int, int]] = set()
    for o in podatki_ubezpieczenie.okresy_osoby(conn, _id_wlasciciela(conn)):
        poczatek = max(o.obowiazuje_od, date(rok, 1, 1))
        koniec = min(o.obowiazuje_do or date(rok, 12, 31), date(rok, 12, 31))
        if data_zakonczenia is not None:
            koniec = min(koniec, data_zakonczenia)
        if koniec < poczatek:
            continue
        miesiace.update((rok, m) for m in range(poczatek.month, koniec.month + 1))
    return sum(
        1 for r, m in miesiace if not miesiac_zawieszony_caly(conn, f"{r:04d}-{m:02d}")
    )


def _numer_preferencji(conn: sqlite3.Connection, okres_id: int, miesiac: date) -> int:
    """Numer miesiąca składek preferencyjnych za `miesiac` liczony od najwcześniejszej ulgi preferencyjnej ciągłej
    działalności okresu `okres_id`, tak jak w `tryb_skladek_w_miesiacu`. Okres z ulgą preferencyjną należy do
    swojej ciągłej działalności, więc minimum z tych ulg istnieje."""
    _, _, ciagla = podatki_ubezpieczenie.ciagla_dzialalnosc(conn, okres_id)
    poczatek = min(
        wpis.poczatek_liczenia
        for okres_ciagly in ciagla
        for wpis in podatki_ubezpieczenie.ulgi_okresu(conn, okres_ciagly)
        if wpis.rodzaj == "preferencyjne_skladki"
    )
    return _miesiac_preferencji(poczatek, miesiac)


def _warunki_mzp_ust11(
    conn: sqlite3.Connection, wlasciciel: int, rok_poprzedni: int, poczatek: date
) -> None:
    """Warunki art. 18c ust. 11 u.s.u.s., które program umie sprawdzić w
    kartotece: co najmniej 60 dni działalności w poprzednim roku kalendarzowym,
    brak działalności wspólnika spółki w poprzednim roku (pkt 4) oraz brak nakładających się
    zapisów ulgi na start albo składków preferencyjnych. Warunki o pracy dla byłego pracodawcy i karcie
    podatkowej zwolnionej z VAT nie mają w programie danych — deklaruje
    je właściciel przy zapisie ulgi."""
    dni = dni_dzialalnosci_wlasciciela(conn, wlasciciel, rok_poprzedni)
    if dni < 60:
        raise PodatkiError(
            f"Kartoteka ubezpieczeń obejmuje {dni} dni działalności w roku "
            f"{rok_poprzedni}, a Mały ZUS Plus wymaga co najmniej 60 dni w "
            "poprzednim roku (art. 18c ust. 11 pkt 3 u.s.u.s.). Uzupełnij "
            "okresy w kartotece albo nie korzystaj z ulgi.", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    # Wspólnik spółki w poprzednim roku też wyłącza Mały ZUS Plus (art. 8 ust. 6 pkt 4 u.s.u.s.).
    rok_start, rok_koniec = date(rok_poprzedni, 1, 1), date(rok_poprzedni, 12, 31)
    for wspolnik in podatki_wspolnik.okresy_osoby(conn, wlasciciel):
        if wspolnik.obowiazuje_od <= rok_koniec and (
            wspolnik.obowiazuje_do is None or wspolnik.obowiazuje_do >= rok_start
        ):
            raise PodatkiError(
                f"Mały ZUS Plus nie przysługuje, gdy w roku {rok_poprzedni} prowadzono też działalność wspólnika "
                "spółki (art. 8 ust. 6 pkt 4 u.s.u.s.). Kartoteka ma okres wspólnika od "
                f"{wspolnik.obowiazuje_od.isoformat()} (art. 18c ust. 11 pkt 4 u.s.u.s.).",
                kod="podatki.zakres_skladek_nieobslugiwany",
            )
    for o in podatki_ubezpieczenie.okresy_osoby(conn, wlasciciel):
        for ulga in podatki_ubezpieczenie.ulgi_okresu(conn, o.id):
            if ulga.rodzaj not in ("ulga_na_start", "preferencyjne_skladki"):
                continue
            # Ulga trwa do wcześniejszej z dat: końca ulgi, końca okresu z tą ulgą i, dla składek preferencyjnych, 24. miesiąca
            # (art. 18a ust. 1 u.s.u.s.). Ulga bez daty końca nie obejmuje późniejszych miesięcy, bo licznik się kończy.
            okres_trwa = o.obowiazuje_do is None or o.obowiazuje_do >= poczatek
            ulga_trwa = ulga.obowiazuje_do is None or ulga.obowiazuje_do >= poczatek
            w_oknie = ulga.rodzaj == "ulga_na_start" or (
                _numer_preferencji(conn, o.id, poczatek) <= podatki_ubezpieczenie.PREFERENCJA_MIESIECY
            )
            if ulga.obowiazuje_od <= poczatek and okres_trwa and ulga_trwa and w_oknie:
                raise PodatkiError(
                    "Mały ZUS Plus nie przysługuje równolegle z ulgą na start "
                    "ani składkami preferencyjnymi (art. 18c ust. 11 pkt 2 "
                    f"u.s.u.s.), a kartoteka ma zapis ulgi „{ulga.rodzaj}” "
                    f"obejmujący {poczatek.isoformat()}.", kod="podatki.zakres_skladek_nieobslugiwany"
                )


@dataclass(frozen=True)
class OdliczenieMiesiaca:
    """Składki społeczne z działalności odliczone w dochodzie miesiąca:
    z kartoteki (`tryb_skladek_w_miesiacu`) albo, za pierwszy niepełny
    miesiąc, z kwoty wpisanej ręcznie. `reczna=True` znaczy, że program nie
    zna podziału na składniki, więc DRA za taki miesiąc nie powstaje."""

    miesiac: str
    kod_tytulu: str
    odliczenie_pit: Decimal
    reczna: bool
    #: Wakacje składkowe (art. 17a) za miesiąc: składki finansuje budżet, więc odliczenie z działalności to zero.
    wakacje: bool = False


def odliczenie_miesiaca(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    data_zakonczenia: date | None = None,
    pamiec: PamiecMiesiecy | None = None,
) -> OdliczenieMiesiaca:
    """Odliczenie składek społecznych za `miesiac` dla zaliczki PIT i karty
    składki zdrowotnej. Jedyne miejsce, które zamienia odmowę za miesiąc, którego składek program nie
    wylicza, na kwotę wpisaną ręcznie. DRA czyta
    `tryb_skladek_w_miesiacu` wprost i za taki miesiąc odmawia jak dotąd."""
    try:
        tryb = tryb_skladek_w_miesiacu(conn, miesiac, data_zakonczenia=data_zakonczenia, pamiec=pamiec)
    except OdmowaMiesiacaRecznego as odmowa:
        kwota = podatki_ubezpieczenie.skladka_reczna(
            conn, ubezpieczony_id=_id_wlasciciela(conn), miesiac=miesiac
        )
        if kwota is None:
            raise
        return OdliczenieMiesiaca(miesiac, odmowa.kod_tytulu, kwota, reczna=True)
    return OdliczenieMiesiaca(
        miesiac,
        tryb.kod_tytulu,
        tryb.odliczenie_pit,
        reczna=False,
        wakacje=tryb.budzet_suma != 0,
    )


#: Kod odmowy, gdy składka należna za miesiąc nie jest zapłacona w całości.
KOD_SKLADKA_NIEOPLACONA = "podatki.skladka_nieoplacona"


def sprawdz_zaplacone_za_miesiace(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiace: Iterable[str],
    data_zakonczenia: date | None = None,
) -> None:
    """Odmowa, gdy składka społeczna należna za któryś z `miesiace` roku `rok` nie jest
    zapłacona w całości. Wspólna kontrola zeznań z odliczeniem kasowym: PIT-36L
    (`odliczenie_zaplacone_w_roku`) i PIT-28 (miesiące na ryczałcie).

    Liczy się suma wpłat za okres z dowolnym dniem wpłaty, bo pytanie brzmi, czy składka
    za miesiąc jest zapłacona. Rok, w którym wpłata wchodzi do odliczenia, rozstrzyga osobno
    `sumy_za_okresy_wplaconych_w_roku`. Miesiąc, za który kartoteka nie każe płacić składek,
    nie odmawia.

    Program nie odlicza składki, której nie ma w rejestrze. Brakującą wpłatę dopisuje się
    poleceniem `podatki wplata dodaj`.
    """
    niezaplacone = niezaplacone_miesiace(conn, rok=rok, miesiace=miesiace, data_zakonczenia=data_zakonczenia)
    if niezaplacone:
        rodzaj = wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
        miesiac, naleznosc, zaplacone = niezaplacone[0]
        raise PodatkiError(
            f"Składka społeczna właściciela za {miesiac} jest należna w kwocie "
            f"{naleznosc} zł, a zapisane wpłaty za ten okres to {zaplacone} zł. "
            "Składki nie odlicza się bez pełnej wpłaty, więc zeznanie roku "
            "nie zostanie policzone. CO ZROBIĆ: dopisz brakującą wpłatę poleceniem "
            f"`podatki wplata dodaj --rodzaj {rodzaj} --okres {miesiac} --data RRRR-MM-DD "
            "--kwota KWOTA`.",
            kod=KOD_SKLADKA_NIEOPLACONA,
        )


def niezaplacone_miesiace(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiace: Iterable[str],
    data_zakonczenia: date | None = None,
) -> tuple[tuple[str, Decimal, Decimal], ...]:
    """Miesiące z `miesiace` roku `rok`, za które składka należna nie jest zapłacona w całości: (miesiąc, należna,
    zapłacona). Nie odmawia. Zeznanie (`sprawdz_zaplacone_za_miesiace`) odmawia na pierwszym z nich, a roczne rozliczenie
    składki tylko je pokazuje."""
    rodzaj = wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
    zaplacone_za_okres = wplaty.sumy_po_okresach(conn, rodzaj=rodzaj, rok=rok)
    wynik: list[tuple[str, Decimal, Decimal]] = []
    for miesiac in miesiace:
        naleznosc = odliczenie_miesiaca(conn, miesiac, data_zakonczenia=data_zakonczenia).odliczenie_pit
        zaplacone = zaplacone_za_okres.get(miesiac, Decimal("0"))
        if naleznosc > 0 and zaplacone < naleznosc:
            wynik.append((miesiac, naleznosc, zaplacone))
    return tuple(wynik)


def _odliczenie_za_okresy(
    conn: sqlite3.Connection,
    *,
    rok: int,
    zaplacone_za_okres: dict[str, Decimal],
    data_zakonczenia: date | None = None,
    pamiec: PamiecMiesiecy | None = None,
) -> Decimal:
    """Odliczenie kasowe za okresy: za każdy okres najwyżej należna składka pomniejszona o to, co za ten okres
    odliczono w latach wcześniejszych (wpłaty z dniem przed 1 stycznia `rok`). Ponowna wpłata za ten sam okres,
    np. pomyłkowa po nowym roku, nie zwiększa odliczenia (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT)."""
    rodzaj = wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
    przed_rokiem = wplaty.sumy_za_okresy_wplaconych_przed_rokiem(conn, rodzaj=rodzaj, rok=rok)
    odliczenie = Decimal("0")
    for okres, zaplacone in zaplacone_za_okres.items():
        naleznosc = odliczenie_miesiaca(conn, okres, data_zakonczenia=data_zakonczenia, pamiec=pamiec).odliczenie_pit
        pozostalo = max(Decimal("0"), naleznosc - przed_rokiem.get(okres, Decimal("0")))
        odliczenie += min(zaplacone, pozostalo)
    return odliczenie


def odliczenie_zaplacone_w_roku(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac_startowy: str,
    miesiac_koncowy: str | None = None,
    data_zakonczenia: date | None = None,
    pamiec: PamiecMiesiecy | None = None,
) -> Decimal:
    """Składki społeczne właściciela odliczane od dochodu roku `rok` (art. 26 ust. 1
    pkt 2 lit. a i art. 30c ust. 2 pkt 1 ustawy o PIT).

    Odliczenie działa kasowo: składka wchodzi do roku, w którym pieniądze wyszły z
    rachunku, a nie do roku, za który się należy. Za każdy okres z wpłatą w roku
    `rok` liczy się kwota wpłacona w tym roku, najwyżej składka należna za ten okres.
    Nadpłata za okres nie zwiększa odliczenia, ani wpłata za okres, który odliczyły lata wcześniejsze.

    Odmawia, gdy składka należna za miesiąc roku `rok` (od `miesiac_startowy` do
    `miesiac_koncowy` włącznie) nie jest zapłacona w całości (`sprawdz_zaplacone_za_miesiace`).
    `miesiac_koncowy` to miesiąc zakończenia działalności w roku zamkniętym przed grudniem
    (remanent końcowy); bez niego zakres sięga grudnia, jak w roku pełnym. Miesiące po zakończeniu
    (`miesiac_koncowy` albo `data_zakonczenia`) nie mają składki należnej ani kartoteki, więc nie odmawiają.
    Wpłata za miesiąc do zakończenia, dokonana już po zakończeniu w tym samym roku, nadal wchodzi do
    odliczenia (liczy się dzień wpłaty).
    """
    sprawdz_zaplacone_za_miesiace(
        conn,
        rok=rok,
        miesiace=miesiace_zakresu_roku(rok=rok, miesiac_startowy=miesiac_startowy, miesiac_koncowy=miesiac_koncowy),
        data_zakonczenia=data_zakonczenia,
    )
    return odliczenie_z_wplat_w_roku(conn, rok=rok, data_zakonczenia=data_zakonczenia, pamiec=pamiec)


def miesiace_zakresu_roku(*, rok: int, miesiac_startowy: str, miesiac_koncowy: str | None = None) -> tuple[str, ...]:
    """Miesiące roku `rok` od `miesiac_startowy` do `miesiac_koncowy` włącznie; bez końca sięgają grudnia."""
    koniec = miesiac_koncowy or f"{rok:04d}-12"
    return tuple(m for m in (f"{rok:04d}-{n:02d}" for n in range(1, 13)) if miesiac_startowy <= m <= koniec)


def odliczenie_z_wplat_w_roku(
    conn: sqlite3.Connection,
    *,
    rok: int,
    data_zakonczenia: date | None = None,
    pamiec: PamiecMiesiecy | None = None,
) -> Decimal:
    """Odliczenie kasowe z wpłat składek roku `rok` bez bramki zapłaty: za każdy okres najwyżej należna składka,
    pomniejszona o to, co odliczyły lata wcześniejsze. Nie odmawia za zaległość. Bramkę PIT stawia
    `odliczenie_zaplacone_w_roku`, a roczne rozliczenie składki zaległość tylko pokazuje (`niezaplacone_miesiace`)."""
    rodzaj = wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
    wplacone_w_roku = wplaty.sumy_za_okresy_wplaconych_w_roku(conn, rodzaj=rodzaj, rok=rok)
    return _odliczenie_za_okresy(
        conn, rok=rok, zaplacone_za_okres=wplacone_w_roku, data_zakonczenia=data_zakonczenia, pamiec=pamiec
    )


def odliczenie_zaplacone_do_miesiaca(
    conn: sqlite3.Connection,
    *,
    rok: int,
    do_miesiaca: str,
    data_zakonczenia: date | None = None,
    pamiec: PamiecMiesiecy | None = None,
) -> Decimal:
    """Składki społeczne odliczone kasowo do końca `do_miesiaca`: ta sama reguła co
    `odliczenie_zaplacone_w_roku` (najwyżej należna składka za każdy okres), ale tylko wpłaty z dniem
    wpłaty nie późniejszym niż ostatni dzień `do_miesiaca`. Zaliczka miesiąca odlicza przyrost tej kwoty,
    więc suma zaliczek roku daje to, co odlicza zeznanie roczne.

    Nie odmawia za niepełną wpłatę: odlicza tylko to, co zapłacone. Odmowę za zaległą składkę daje
    zeznanie roczne (`sprawdz_zaplacone_za_miesiace`)."""
    rodzaj = wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
    zaplacone_za_okres = wplaty.sumy_za_okresy_zaplaconych_do_miesiaca(
        conn, rodzaj=rodzaj, rok=rok, do_miesiaca=do_miesiaca
    )
    return _odliczenie_za_okresy(
        conn, rok=rok, zaplacone_za_okres=zaplacone_za_okres, data_zakonczenia=data_zakonczenia, pamiec=pamiec
    )


def zapisz_skladke_reczna(
    conn: sqlite3.Connection,
    *,
    miesiac: str,
    kwota: Decimal,
    data_zakonczenia: date | None = None,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, Decimal | None, tuple[str, ...]]:
    """Zapisuje kwotę składek społecznych za `miesiac` wpisaną przez
    właściciela. Zwraca id wpisu i kwotę poprzednią (None przy pierwszym
    zapisie).

    Zmiana kwoty już wpisanej za miesiąc rozliczony (wpłata albo złożona DRA) przelicza ten miesiąc, więc idzie
    tylko z `potwierdzam_korekte_dra`. Pierwszy zapis i zapis tej samej kwoty nie wymagają potwierdzenia.
    Trzeci element wyniku to miesiące do korekty DRA (pusty, gdy zmiany nie ma albo miesiąc nierozliczony).

    Przyjmuje tylko miesiąc, którego program nie liczy sam, czyli odmowę za
    pierwszy niepełny miesiąc. Za miesiąc liczony z kartoteki kwota byłaby
    drugim rozsądkiem obok `tryb_skladek_w_miesiacu`. Każda inna odmowa
    (zakres, ulga, mieszane tryby, podstawa) zostaje i wraca jako treść
    błędu: najpierw trzeba usunąć przyczynę w kartotece."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", miesiac):
        raise NieprawidloweDaneError(
            "Miesiąc składek musi mieć postać RRRR-MM.", kod="podatki.skladka_reczna"
        )
    if kwota <= 0 or kwota != kwota.quantize(_GROSZ):
        raise NieprawidloweDaneError(
            "Kwota składek za miesiąc musi być dodatnia i podana z groszami.",
            kod="podatki.skladka_reczna",
        )
    wlasciciel = _id_wlasciciela(conn)
    try:
        tryb_skladek_w_miesiacu(conn, miesiac, data_zakonczenia=data_zakonczenia)
    except OdmowaMiesiacaRecznego:
        pass
    else:
        raise NieprawidloweDaneError(
            f"Składki za {miesiac} program liczy sam z kartoteki ubezpieczeń, "
            "więc kwota ręczna nie jest potrzebna. Wpisuje się ją tylko za "
            "miesiąc, za który program odmawia (pierwszy niepełny miesiąc).",
            kod="podatki.skladka_reczna",
        )
    poprzednia = podatki_ubezpieczenie.skladka_reczna(
        conn, ubezpieczony_id=wlasciciel, miesiac=miesiac
    )
    do_korekty: tuple[str, ...] = ()
    if poprzednia is not None and poprzednia != kwota:
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_skladki_recznej(
            conn, ubezpieczony_id=wlasciciel, miesiac=miesiac
        )
        if do_korekty and not potwierdzam_korekte_dra:
            raise podatki_ubezpieczenie._odmowa_bez_potwierdzenia_korekty(
                do_korekty, f"Zmiana kwoty składek za {miesiac} na {kwota:.2f} zł zmienia"
            )
    id_wpisu = podatki_ubezpieczenie.zapisz_skladke_reczna(
        conn, ubezpieczony_id=wlasciciel, miesiac=miesiac, kwota=kwota
    )
    return id_wpisu, poprzednia, do_korekty


def _baza_er_za_miesiac(
    conn: sqlite3.Connection, wlasciciel: int, miesiac: str, pamiec: PamiecMiesiecy
) -> tuple[Decimal, bool]:
    """Podstawa emerytalna i rentowa za `miesiac`, która wlicza się do rocznej podstawy (art. 19 ust. 1
    u.s.u.s.): podstawa działalności przed przycięciem i podstawa z etatu z kartoteki podstaw z etatu.
    Druga wartość to `pewna`: False, gdy działalności nie da się policzyć, bo to pierwszy niepełny
    miesiąc odmawiany do ręcznej kwoty. Wtedy podawana jest górna granica, a nie podstawa. Miesiąc bez okresu
    właściciela i bez okresu wspólnika nie ma działalności, więc wlicza się tylko etat."""
    etat = podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=wlasciciel, miesiac=miesiac
    ) or Decimal("0.00")
    poczatek = date(int(miesiac[:4]), int(miesiac[5:7]), 1)
    koniec = poczatek.replace(day=calendar.monthrange(poczatek.year, poczatek.month)[1])
    okresy = tuple(
        o for o in podatki_ubezpieczenie.okresy_osoby(conn, wlasciciel)
        if o.obowiazuje_od <= koniec and (o.obowiazuje_do is None or o.obowiazuje_do >= poczatek)
    )
    if not okresy and podatki_wspolnik.okres_nachodzacy_na_miesiac(conn, poczatek) is None:
        return etat, True
    try:
        return etat + _skladki_miesiaca_bez_limitu(conn, miesiac, pamiec=pamiec).podstawa, True
    except PodatkiError:
        # Miesiąc, którego program nie liczy (np. pierwszy niepełny), nie blokuje miesięcy późniejszych,
        # dopóki limit ich nie dotyczy: przy górnej granicy nadal widać, czy limit zostaje.
        return etat + _gorna_podstawa_miesiaca(poczatek, okresy), False


def _gorna_podstawa_miesiaca(
    poczatek: date, okresy: tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...]
) -> Decimal:
    """Najwyższa podstawa, jaką może mieć pierwszy niepełny miesiąc: zadeklarowana podstawa okresu, a przy
    Małym ZUS Plus (bez zadeklarowanej) górna granica widełek z art. 18c ust. 2 u.s.u.s."""
    zadeklarowane = [
        Decimal(str(o.podstawa_deklarowana)) for o in okresy if o.podstawa_deklarowana is not None
    ]
    return max(zadeklarowane, default=granice_mzp(poczatek)[1])


def _przytnij_er_do_limitu(
    wynik: SkladkiSpoleczne, podstawa_er: Decimal, poczatek: date
) -> SkladkiSpoleczne:
    """Emerytalne i rentowe od podstawy przyciętej do kwoty, która zostaje w roku (art. 19 ust. 3 u.s.u.s.).
    `podstawa_er` to przycięta podstawa E/R i trafia do wyniku jako `er_po_limicie`. `podstawa` i chorobowa zostają pełne, bo
    wypadkowa i chorobowa nie podlegają limitowi. Część z budżetu nie może być większa niż należna."""
    emerytalne = _kwota_skladki(
        podstawa_er, rejestr_regul.wartosc(rejestr_regul.ZUS_STAWKA_EMERYTALNA, poczatek)
    )
    rentowe = _kwota_skladki(
        podstawa_er, rejestr_regul.wartosc(rejestr_regul.ZUS_STAWKA_RENTOWA, poczatek)
    )
    return replace(
        wynik,
        emerytalne=emerytalne,
        rentowe=rentowe,
        budzet_emerytalne=min(wynik.budzet_emerytalne, emerytalne),
        budzet_rentowe=min(wynik.budzet_rentowe, rentowe),
        er_po_limicie=podstawa_er,
    )


def tryb_skladek_w_miesiacu(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    data_zakonczenia: date | None = None,
    pamiec: PamiecMiesiecy | None = None,
) -> SkladkiSpoleczne:
    """Składki społeczne z działalności za `miesiac` z limitem rocznej podstawy emerytalnej i rentowej
    (art. 19 ust. 1, 3 i 5 u.s.u.s.). Limit to kwota ograniczenia z rejestru reguł na rok. Podstawy za
    wcześniejsze miesiące roku (działalność i etat) są wliczane, a emerytalne i rentowe tego miesiąca
    liczą się tylko od tego, co zostało do limitu; po jego wyczerpaniu wynoszą zero. Reszta jak w
    `_skladki_miesiaca_bez_limitu`."""
    if pamiec is None:
        pamiec = {}
    wynik = _skladki_miesiaca_bez_limitu(conn, miesiac, data_zakonczenia=data_zakonczenia, pamiec=pamiec)
    if wynik.podstawa == Decimal("0.00"):
        return wynik
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    wlasciciel = _id_wlasciciela(conn)
    etat = podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=wlasciciel, miesiac=miesiac
    ) or Decimal("0.00")
    # Miesiąc, którego program nie policzył, wchodzi do sumy górną granicą (`gorna`), a jego podstawa jest
    # nieznana. Pewne miesiące dają sumę dolną (`pewne`): gdy same wyczerpują limit, zero jest pewne bez względu
    # na nieznane. Odmowa dotyczy tylko wyniku, który zależy od nieznanego miesiąca.
    pewne = etat
    gorna = etat
    nieznane: list[str] = []
    for numer in range(1, mies):
        miesiac_wczesniej = f"{rok:04d}-{numer:02d}"
        baza, pewna = _baza_er_za_miesiac(conn, wlasciciel, miesiac_wczesniej, pamiec)
        gorna += baza
        if pewna:
            pewne += baza
        else:
            nieznane.append(miesiac_wczesniej)
    limit = rejestr_regul.wartosc(rejestr_regul.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ, date(rok, 1, 1))
    if pewne >= limit:
        return _przytnij_er_do_limitu(wynik, Decimal("0.00"), date(rok, mies, 1))
    if wynik.podstawa <= max(Decimal("0.00"), limit - gorna):
        return wynik
    if nieznane:
        raise OdmowaMiesiacaRecznego(
            f"Program nie zna podstawy emerytalnej i rentowej za {', '.join(nieznane)}, bo tych miesięcy nie liczy. "
            f"Od niej zależy, ile z rocznego limitu {rejestr_regul.liczba_tekst(rejestr_regul.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ, date(rok, 1, 1))} zł "
            f"zostało na {miesiac}, a program tego nie zgaduje. Suma składek wpisana ręcznie za te miesiące "
            f"nie wskazuje jednej podstawy. Za {miesiac} wpisz sumę składek (`podatki skladka-reczna`): z niej "
            "liczy się zaliczka PIT; DRA za ten miesiąc złóż w e-Płatniku albo PUE ZUS.",
            kod="podatki.zakres_skladek_nieobslugiwany",
            miesiac=miesiac,
            kod_tytulu=wynik.kod_tytulu,
        )
    pozostalo = max(Decimal("0.00"), limit - pewne)
    return _przytnij_er_do_limitu(wynik, pozostalo, date(rok, mies, 1))


def _wymagaj_koniec_zgodny_z_okresem(conn: sqlite3.Connection, wlasciciel: int, data_zakonczenia: date) -> None:
    """Najnowszy okres właściciela obowiązujący na `data_zakonczenia` nie może kończyć się później niż
    działalność. Inaczej tytuł do ubezpieczenia trwa dłużej niż działalność, a program nie wybiera między dwiema datami końca."""
    obowiazujace = [
        o for o in podatki_ubezpieczenie.okresy_osoby(conn, wlasciciel) if o.obowiazuje_od <= data_zakonczenia
    ]
    if not obowiazujace:
        return
    najnowszy = max(obowiazujace, key=lambda o: o.obowiazuje_od)
    if najnowszy.obowiazuje_do is not None and najnowszy.obowiazuje_do > data_zakonczenia:
        raise PodatkiError(
            f"Koniec okresu ubezpieczenia i data zakończenia działalności są różne: okres nr {najnowszy.id} "
            f"kończy się {najnowszy.obowiazuje_do.strftime('%d.%m.%Y')}, a działalność kończy się "
            f"{data_zakonczenia.strftime('%d.%m.%Y')}. Popraw jedną z nich: koniec okresu poleceniem "
            f"`podatki okres-zamknij --okres {najnowszy.id} --do {data_zakonczenia.isoformat()}`, "
            "a datę zakończenia działalności w config.toml w [dzialalnosc] data_zakonczenia.",
            kod="podatki.koniec_tytulu_rozjazd",
        )


def _skladki_miesiaca_bez_limitu(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    data_zakonczenia: date | None = None,
    pamiec: PamiecMiesiecy | None = None,
) -> SkladkiSpoleczne:
    """Składki za `miesiac` z pamięcią przebiegu, jeśli została podana. Wyjątek nie trafia do pamięci,
    więc odmowa za ten sam miesiąc wraca przy każdym wywołaniu."""
    klucz = (miesiac, data_zakonczenia)
    if pamiec is not None and klucz in pamiec:
        return pamiec[klucz]
    wynik = _skladki_miesiaca_bez_limitu_policz(conn, miesiac, data_zakonczenia=data_zakonczenia)
    if pamiec is not None:
        pamiec[klucz] = wynik
    return wynik


def _skladki_miesiaca_bez_limitu_policz(
    conn: sqlite3.Connection, miesiac: str, *, data_zakonczenia: date | None = None
) -> SkladkiSpoleczne:
    """Składki społeczne z działalności za `miesiac` ('RRRR-MM') —
    rozstrzygnięte z kartoteki ubezpieczeń i rejestr reguł.

    Wszystkie okresy nachodzące na miesiąc muszą mieć TEN SAM tryb
    (cztery pierwsze cyfry kodu); zmiana tytułu w połowie miesiąca
    kończy się odmową — DRA za taki miesiąc liczy ZUS z dwóch tytułów
    naraz, a Załącznik 1 przewiduje jedną parę kodu i kwot na blok X.

    Odmowy: `podatki.brak_okresu_ubezpieczenia` (brak właściciela, brak
    okresu, dziury w pokryciu, brak PESEL-u na próg FP), `podatki
    .ubezpieczony` (kilka właścicieli, zły PESEL), `podatki
    .zakres_skladek_nieobslugiwany`
    (tytuł poza zakresem, mieszane tryby w miesiącu, różne zakresy składek
    w miesiącu, ulga bez zapisu,
    podstawa bez zapisu albo poza granicami, limit 36/60 MZP, okres
    zaczynający się w trakcie miesiąca przy Małym ZUS Plus albo przy podstawie
    wyższej niż najniższa)."""

    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    poczatek = date(rok, mies, 1)
    koniec = date(
        rok + (mies == 12), 1 if mies == 12 else mies + 1, 1
    ) - timedelta(days=1)
    # Wspólnik z wybranym tytułem płaci składki z kodu 05 43 00, a nie z okresów JDG: tytuł
    # rozstrzyga zbieg (art. 9 ust. 3 u.s.u.s.), więc przed kartoteką JDG.
    wspolnik_w_miesiacu = podatki_wspolnik.okres_nachodzacy_na_miesiac(conn, poczatek)
    tytul_w_miesiacu = (
        None
        if wspolnik_w_miesiacu is None
        else podatki_wspolnik.tytul_skladek_na_miesiac(conn, wspolnik_w_miesiacu.id, poczatek)
    )
    # Po zakończeniu JDG zbieg już nie istnieje, więc tytuł nie rozstrzyga: składki liczą się jak przy tytule
    # wspólnik, a tytuł `jdg` albo brak tytułu nie daje zera ani odmowy. Przed zakończeniem wybór rozstrzyga jak dotychczas.
    if wspolnik_w_miesiacu is not None and (
        po_zakonczeniu(miesiac, data_zakonczenia) or tytul_w_miesiacu == podatki_wspolnik.TYTUL_WSPOLNIK
    ):
        return _skladki_wspolnika(conn, poczatek, wspolnik_w_miesiacu)
    if wspolnik_w_miesiacu is not None and tytul_w_miesiacu is None:
        raise PodatkiError(
            f"W miesiącu {miesiac} nakłada się okres JDG i okres wspólnika jednoosobowej spółki z o.o., "
            "a nie wybrano tytułu składek. Składki z działalności albo składki wspólnika płaci się z jednego "
            "tytułu (art. 9 ust. 3 u.s.u.s.). Wybierz tytuł: CLI `podatki wspolnik-okres --tytul-skladek "
            "jdg|wspolnik`.",
            kod=podatki_wspolnik.KOD_TYTUL_NIEUSTALONY,
        )

    # Art. 36a ust. 2 i 3 ustawy o systemie ubezpieczeń: w zawieszeniu
    # przedsiębiorca nie opłaca składek za siebie, więc miesiąc objęty zawieszeniem
    # w całości nie ma tytułu do składek. Sprawdza się to przed kartoteką, bo po
    # zawieszeniu okres ubezpieczenia zwykle się kończy i brak okresu nie jest tu błędem.
    # Po zakończeniu działalności tytułu nie ma, więc kartoteka za ten miesiąc nie jest potrzebna (zapis
    # `sprawdz_okres_nie_po_zakonczeniu`). Odliczenie za taki miesiąc to zero.
    if po_zakonczeniu(miesiac, data_zakonczenia):
        return _zlote_bez_skladki("")
    if podatki_profil.zawieszony_caly_okres(conn, poczatek, koniec):
        return _zlote_bez_skladki("")
    wlasciciel = _id_wlasciciela(conn)
    # Okres zamknięty w dniu zakończenia działalności obejmuje cały czas tytułu: dni po nim nie są dziurą w
    # kartotece, tylko częścią miesiąca bez ubezpieczenia (art. 18 ust. 9 i 10 u.s.u.s.).
    koniec_tytulu = koniec
    if data_zakonczenia is not None and poczatek <= data_zakonczenia < koniec:
        _wymagaj_koniec_zgodny_z_okresem(conn, wlasciciel, data_zakonczenia)
        koniec_tytulu = data_zakonczenia
    okresy = _okresy_w_miesiacu(conn, wlasciciel, poczatek, koniec_tytulu)

    tryby = {o.kod_tytulu[:4] for o in okresy}
    if len(tryby) > 1:
        kody = ", ".join(
            podatki_ubezpieczenie.sformatuj_do_czytania(o.kod_tytulu) for o in okresy
        )
        raise PodatkiError(
            f"W miesiącu {miesiac} nakładają się okresy o różnych trybach "
            f"tytułu ({kody}). DRA i zaliczka potrzebują jednego tytułu na "
            "miesiąc — miesiąc ze zmianą tytułu w połowie złóż w e-Płatniku "
            "samodzielnie. "
            f"{podatki_ubezpieczenie.ZAKRES_SKLADEK}", kod="podatki.zakres_skladek_nieobslugiwany"
        )

    tryb = tryby.pop()
    okres = okresy[0]
    wakacje = _wakacje_w_miesiacu(conn, okresy, poczatek, koniec)
    if wakacje:
        _wymagaj_jednych_wakacji_w_roku(conn, wlasciciel, miesiac)
    dni_podlegania = _dni_podlegania_w_miesiacu(conn, okresy, poczatek, koniec_tytulu)
    dni_miesiaca = (koniec - poczatek).days + 1
    if wakacje and tryb not in (*KOD_STANDARADOWE, *KOD_MALY_ZUS_PLUS, *KOD_PREFERENCYJNE):
        raise PodatkiError(
            f"W miesiącu {miesiac} jest zwolnienie z art. 17a (wakacje składkowe), "
            f"a tytuł {podatki_ubezpieczenie.sformatuj_do_czytania(okres.kod_tytulu)} "
            "nie jest pełnym ZUS, Małym ZUS Plus ani składkami preferencyjnymi. Wakacje przysługują tylko "
            "przy tych tytułach (art. 18d u.s.u.s.).", kod="podatki.zakres_skladek_nieobslugiwany"
        )

    if tryb in KOD_STANDARADOWE:
        if wakacje:
            # Kontrola chorobowej przed zwolnieniem z art. 17a, tak jak w gałęziach ulgowych (art. 9 ust. 1 i 1a,
            # art. 11 ust. 2): etat od minimum nie pozwala na dobrowolne chorobowe z działalności także w tym miesiącu.
            if "chorobowe" in okres.zakres_skladek:
                _odmow_chorobowej_przy_etacie(conn, wlasciciel, miesiac)
            return _wakacje_pelny(conn, okres, okresy, poczatek, miesiac)
        # Pełny ZUS albo zbieg — rozstrzyga kartoteka: zapisana podstawa
        # albo zakres z emerytalnym znaczy pełny ZUS; zakres wyłącznie
        # zdrowotny bez podstawy znaczy zbieg. Cokolwiek pomiędzy — odmowa,
        # nie zgadywanie.
        ma_podstawe = okres.podstawa_deklarowana is not None
        pelny = ma_podstawe or "emerytalne" in okres.zakres_skladek
        podstawy = {o.podstawa_deklarowana for o in okresy}
        if len(podstawy) > 1:
            raise PodatkiError(
                f"W miesiącu {miesiac} okresy o kodach standardowych mają "
                "różne zadeklarowane podstawy — DRA potrzebuje jednej "
                "podstawy na miesiąc; miesiąc ze zmianą podstawy złóż "
                "w e-Płatniku.", kod="podatki.zakres_skladek_nieobslugiwany"
            )
        _zakres_jeden_w_miesiacu(okresy, miesiac)
        if not pelny:
            if set(okres.zakres_skladek) - {"zdrowotne"}:
                raise PodatkiError(
                    f"Okres ubezpieczenia w {miesiac} z kodem "
                    f"{podatki_ubezpieczenie.sformatuj_do_czytania(okres.kod_tytulu)} "
                    "ma w zakresie składki społeczne, ale nie ma zapisanej "
                    "podstawy (kolumna podstawa_deklarowana, migracja 0056). "
                    "Program nie przyjmie kwoty za twierdzenie bez pokrycia "
                    "— zapisz podstawę (CLI: `podatki okres-ubezpieczenia "
                    "--podstawa-deklarowana`) albo zawęź zakres do "
                    "zdrowotnej, jeśli społeczne idą z innego tytułu.", kod="podatki.zakres_skladek_nieobslugiwany"
                )
            # Zbieg wymaga podstawy z etatu także w miesiącu zamkniętym w KPiR:
            # zamknięcie nie potwierdza zbiegu, więc odmowa za ten miesiąc jest
            # ta sama przed zamknięciem i po nim.
            _wymagaj_zbiegu_w_miesiacu(conn, wlasciciel, miesiac)
            return _zlote_bez_skladki(okres.kod_tytulu)
        if "chorobowe" in okres.zakres_skladek:
            _odmow_chorobowej_przy_etacie(conn, wlasciciel, miesiac)
        if okres.podstawa_deklarowana is None:
            raise PodatkiError(
                f"Okres ubezpieczenia w {miesiac} z kodem "
                f"{podatki_ubezpieczenie.sformatuj_do_czytania(okres.kod_tytulu)} "
                "ma w zakresie składki emerytalne, ale nie ma zapisanej podstawy "
                "(kolumna podstawa_deklarowana, migracja 0056). Program nie "
                "przyjmie kwoty za twierdzenie bez pokrycia, zapisz podstawę "
                "(CLI: `podatki okres-ubezpieczenia --podstawa-deklarowana`).",
                kod="podatki.zakres_skladek_nieobslugiwany",
            )
        # Dolna granica pełnego ZUS to 60% prognozowanego przeciętnego
        # wynagrodzenia (art. 18 ust. 8 u.s.u.s.), NIE minimalne
        # wynagrodzenie: 5 652,00 zł w 2026 r. i 6 019,80 zł w 2027 r.
        # Minimalne wynagrodzenie zostaje progiem składki Funduszu Pracy
        # (art. 259 ust. 2, w `_skladka_fp_fs`) i bazą 30% przy
        # preferencyjnej (art. 18a) i Małym ZUS Plus (art. 18c ust. 2).
        prognoza = rejestr_regul.wartosc(
            rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE, poczatek
        )
        dolna_granica = dolna_granica_pelnego_zus(poczatek)
        # Górnej granicy miesięcznej tu NIE ma. Roczny limit podstawy emerytalnej i rentowej
        # (art. 19 ust. 1 u.s.u.s.) liczy się NARASTAJĄCO w roku kalendarzowym i przycina składki
        # tego miesiąca w `tryb_skladek_w_miesiacu`: od nadwyżki nie pobiera się emerytalnych i
        # rentowych (art. 19 ust. 3 i 5), a program nie czeka na korektę z ZUS.
        podstawa_zadeklarowana = Decimal(str(okres.podstawa_deklarowana))
        if podstawa_zadeklarowana < dolna_granica:
            raise PodatkiError(
                f"Zadeklarowana podstawa {podstawa_zadeklarowana} zł jest niższa niż "
                f"dolna granica {dolna_granica} zł (60% prognozowanego "
                f"przeciętnego wynagrodzenia {prognoza} zł, "
                f"{poczatek.isoformat()}, art. 18 ust. 8 u.s.u.s.). "
                f"Zwiększ podstawę (dolna granica obowiązuje od 1 stycznia {poczatek.year}). Gdy okres ma już "
                "rozliczony miesiąc, nie poprawiaj jej wstecz: zamknij okres na ostatnim dniu rozliczonego miesiąca "
                "i dodaj nowy okres z nową podstawą.",
                kod="podatki.zakres_skladek_nieobslugiwany"
            )
        podstawa = _podstawa_za_miesiac_startu(
            dni_podlegania=dni_podlegania,
            dni_miesiaca=dni_miesiaca,
            zadeklarowana=podstawa_zadeklarowana,
            najnizsza=dolna_granica,
            miesiac=miesiac,
            kod_tytulu=okres.kod_tytulu,
        )
        chorobowe_oplacana = "chorobowe" in okres.zakres_skladek
        wynik = _kwoty_od_zadeklarowanej(
            conn,
            okres.kod_tytulu,
            podstawa,
            poczatek,
            chorobowe_oplacana=chorobowe_oplacana,
        )
        return _z_fp_fs(
            wynik, conn, podstawa, poczatek, podstawa_miesieczna=podstawa_zadeklarowana
        )

    if tryb == KOD_WSPOLPRACUJACY:
        raise PodatkiError(
            f"Okres ubezpieczenia w {miesiac} ma kod tytułu "
            f"{podatki_ubezpieczenie.sformatuj_do_czytania(okres.kod_tytulu)}, "
            "a to kod OSOBY WSPÓŁPRACUJĄCEJ z prowadzącym działalność — nie "
            "tytuł właściciela działalności. Właściciel zgłasza się z kodem "
            "05 10 (składki standardowe) albo kodem ulgi (05 40/05 70/05 90). "
            f"{podatki_ubezpieczenie.ZAKRES_SKLADEK}", kod="podatki.zakres_skladek_nieobslugiwany"
        )

    if tryb == KOD_ULGA_NA_START:
        for o in okresy:
            if _ulga_nadajaca(conn, o.id, "ulga_na_start", poczatek, koniec) is None:
                raise PodatkiError(
                    f"Okres ubezpieczenia od {o.obowiazuje_od.isoformat()} ma "
                    f"kod tytułu ulgi na start "
                    f"({podatki_ubezpieczenie.sformatuj_do_czytania(o.kod_tytulu)}), "
                    "ale kartoteka nie ma zapisanej ulgi „ulga_na_start” "
                    "obejmującej ten miesiąc. Zapisz ulgę (CLI: `podatki "
                    "ulga-skladkowa`), bo kod tytułu bez zapisu ulgi to "
                    "twierdzenie bez pokrycia.", kod="podatki.zakres_skladek_nieobslugiwany"
                )
        return _zlote_bez_skladki(okres.kod_tytulu)

    if tryb in KOD_PREFERENCYJNE:
        poczatek_preferencji: date | None = None
        for o in okresy:
            ulga = _ulga_nadajaca(conn, o.id, "preferencyjne_skladki", poczatek, koniec)
            if ulga is None:
                raise PodatkiError(
                    f"Okres ubezpieczenia od "
                    f"{o.obowiazuje_od.isoformat()} ma kod tytułu preferencyjnej "
                    f"podstawy ({podatki_ubezpieczenie.sformatuj_do_czytania(o.kod_tytulu)}), "
                    "ale kartoteka nie ma zapisanej ulgi „preferencyjne_skladki” "
                    "obejmującej ten miesiąc. Zapisz ulgę (CLI: `podatki "
                    "ulga-skladkowa`) z datą początku pierwotnej ulgi, jeśli okres dzieli poprzedni "
                    "(24 miesiące nie zaczynają się od nowa). Kod tytułu bez zapisu ulgi to "
                    "twierdzenie bez pokrycia.", kod="podatki.zakres_skladek_nieobslugiwany"
                )
            # Licznik idzie od najwcześniejszej ulgi preferencyjnej całej ciągłej działalności, a nie tylko okresu
            # z tego miesiąca: okres 05 70 po 05 70 nie zaczyna liczenia od nowa. `_ulga_nadajaca` zwraca najpóźniejszą
            # z ulg okresu i przy dwóch zapisach zerowałby licznik, więc tu bierze się minimum po wszystkich.
            _, _, ciagla = podatki_ubezpieczenie.ciagla_dzialalnosc(conn, o.id)
            ulgi_ciagle = [w for okres_id in ciagla for w in podatki_ubezpieczenie.ulgi_okresu(conn, okres_id)]
            for wpis in ulgi_ciagle:
                if wpis.rodzaj == "preferencyjne_skladki" and (
                    poczatek_preferencji is None or wpis.poczatek_liczenia < poczatek_preferencji
                ):
                    poczatek_preferencji = wpis.poczatek_liczenia
        assert poczatek_preferencji is not None
        numer = _miesiac_preferencji(poczatek_preferencji, poczatek)
        if numer > PREFERENCJA_MIESIECY:
            raise PodatkiError(
                "Składki preferencyjne przysługują przez 24 miesiące kalendarzowe od ulgi "
                f"z {poczatek_preferencji.isoformat()} (art. 18a ust. 1 "
                f"u.s.u.s.), a {miesiac} to miesiąc nr {numer}. Zakończ okres z kodem "
                "preferencyjnym przed tym miesiącem i zapisz tytuł standardowy: program nie "
                "liczy składek ponad ten limit.", kod="podatki.preferencja_24_miesiace"
            )
        podstawy = {o.podstawa_deklarowana for o in okresy}
        if len(podstawy) > 1:
            raise PodatkiError(
                f"W miesiącu {miesiac} okresy preferencyjne mają różne "
                "zadeklarowane podstawy — DRA potrzebuje jednej podstawy na "
                "miesiąc; miesiąc ze zmianą podstawy złóż w e-Płatniku.", kod="podatki.zakres_skladek_nieobslugiwany"
            )
        _zakres_jeden_w_miesiacu(okresy, miesiac)
        # Art. 9 ust. 1-1a i art. 11 ust. 2 nie zależą od ulgi: preferencyjna podstawa nie zwalnia z tej odmowy.
        if "chorobowe" in okres.zakres_skladek:
            _odmow_chorobowej_przy_etacie(conn, wlasciciel, miesiac)
        if not podatki_ubezpieczenie.okres_ma_pelne_skladki(okres):
            return _zbieg_bez_skladek_spolecznych(
                conn, wlasciciel, miesiac, kod_tytulu=okres.kod_tytulu, wakacje=wakacje
            )
        if wakacje:
            # Art. 18d: za miesiąc wakacji podstawą jest najniższa podstawa preferencyjna z art. 18a,
            # czyli 30 % minimalnego wynagrodzenia, a nie zadeklarowana.
            najnizsza = _grosz(
                rejestr_regul.wartosc(rejestr_regul.MINIMALNE_WYNAGRODZENIE, poczatek) * Decimal("0.3")
            )
            return _na_budzet_panstwa(
                _kwoty_od_zadeklarowanej(
                    conn, okres.kod_tytulu, najnizsza, poczatek,
                    chorobowe_oplacana="chorobowe" in okres.zakres_skladek,
                )
            )
        wynik = _kwoty_preferencyjne(
            conn, okres, poczatek, dni_podlegania, dni_miesiaca, miesiac
        )
        return _z_fp_fs(
            wynik,
            conn,
            wynik.podstawa,
            poczatek,
            podstawa_miesieczna=Decimal(str(okres.podstawa_deklarowana)),
        )

    if tryb in KOD_MALY_ZUS_PLUS:
        for o in okresy:
            if _ulga_nadajaca(conn, o.id, "maly_zus_plus", poczatek, koniec) is None:
                raise PodatkiError(
                    f"Okres ubezpieczenia od "
                    f"{o.obowiazuje_od.isoformat()} ma kod tytułu Małego ZUS "
                    f"Plus ({podatki_ubezpieczenie.sformatuj_do_czytania(o.kod_tytulu)}), "
                    "ale kartoteka nie ma zapisanej ulgi „maly_zus_plus” "
                    "obejmującej ten miesiąc. Zapisz ulgę (CLI: `podatki "
                    "ulga-skladkowa`), bo kod tytułu bez zapisu ulgi to "
                    "twierdzenie bez pokrycia.", kod="podatki.zakres_skladek_nieobslugiwany"
                )
        # Podstawa MZP jest na rok kalendarzowy (art. 18c ust. 3 u.s.u.s.), wpisana osobno,
        # nie w okresie. Brak wpisu na ten rok to odmowa, bez podstawy z roku poprzedniego.
        podstawa_roku = podatki_ubezpieczenie.podstawa_mzp_roku(
            conn, ubezpieczony_id=wlasciciel, rok=poczatek.year
        )
        if podstawa_roku is None:
            raise PodatkiError(
                f"Okres Małego ZUS Plus nie ma podstawy na {poczatek.year} rok. Podstawę ustala "
                "się na rok kalendarzowy z dochodu roku poprzedniego (art. 18c ust. 3 u.s.u.s.), "
                "a program nie zgaduje jej z innego roku. Wpisz ją poleceniem `podatki mzp-zapisz "
                f"--ubezpieczony ID --rok {poczatek.year} --kwota KWOTA` (wyliczenie: `podatki "
                "mzp-podstawa`).", kod="podatki.podstawa_mzp_brak"
            )
        _zakres_jeden_w_miesiacu(okresy, miesiac)
        if "chorobowe" in okres.zakres_skladek:
            _odmow_chorobowej_przy_etacie(conn, wlasciciel, miesiac)
        if not podatki_ubezpieczenie.okres_ma_pelne_skladki(okres):
            return _zbieg_bez_skladek_spolecznych(
                conn, wlasciciel, miesiac, kod_tytulu=okres.kod_tytulu, wakacje=wakacje
            )
        _odmowa_niepelnego_miesiaca(okres, poczatek, miesiac, dni_podlegania, dni_miesiaca)
        # Widełki art. 18c ust. 2 wiążą podstawę zadeklarowaną: poniżej 30% minimalnego
        # z 1 stycznia roku przyjmuje się 30%, powyżej 60% prognozy 60%. To granice
        # przepisu, nie wpis właściciela, więc program nie odmawia, tylko ich pilnuje.
        dolna, gorna = granice_mzp(poczatek)
        podstawa = min(max(podstawa_roku, dolna), gorna)
        _warunki_mzp_ust11(conn, wlasciciel, poczatek.year - 1, poczatek)
        _limit_mzp_36_z_60(conn, wlasciciel, poczatek)
        chorobowe_oplacana = "chorobowe" in okres.zakres_skladek
        wynik = _kwoty_od_zadeklarowanej(
            conn,
            okres.kod_tytulu,
            podstawa,
            poczatek,
            chorobowe_oplacana=chorobowe_oplacana,
        )
        wynik = _z_fp_fs(wynik, conn, podstawa, poczatek)
        if wakacje:
            # Art. 18d: za miesiąc wakacji podstawą jest ta sama podstawa z art. 18c.
            return _na_budzet_panstwa(wynik)
        return wynik

    raise PodatkiError(
        f"Okres ubezpieczenia właściciela obowiązujący w {miesiac} ma kod "
        f"tytułu {podatki_ubezpieczenie.sformatuj_do_czytania(okresy[0].kod_tytulu)} "
        "— to nie jest tytuł prowadzenia działalności gospodarczej "
        "obsługiwany przez program. "
        f"{podatki_ubezpieczenie.ZAKRES_SKLADEK}", kod="podatki.zakres_skladek_nieobslugiwany"
    )


def _skladki_wspolnika(
    conn: sqlite3.Connection, poczatek: date, okres: podatki_wspolnik.OkresWspolnika
) -> SkladkiSpoleczne:
    """Składki wspólnika za miesiąc, gdy wybrano jego tytuł (kod 05 43 00).

    Podstawa to najniższa podstawa pełnego ZUS (art. 18 ust. 8 u.s.u.s.), bez preferencji 05 70 i
    Małego ZUS Plus: art. 18a i 18c odnoszą się do osób z art. 8 ust. 6 pkt 1, a wspólnik to pkt 4.
    Chorobowa jest dobrowolna (art. 11 ust. 2 u.s.u.s.): odpowiedź właściciela w okresie decyduje o 2,45%.
    Brak odpowiedzi to odmowa, bo program nie zgaduje. Okres, który nie obejmuje całego miesiąca,
    daje odmowę za miesiąc (`OdmowaMiesiacaRecznego`), którą zastępuje kwota ręczna. Przy etacie co najmniej
    minimalnym składki społeczne są dobrowolne (art. 9 ust. 1 u.s.u.s.): zero z kodem 05 43 00 i bez pytania o
    chorobową, bo dobrowolna chorobowa wymaga obowiązkowych emerytalnego i rentowych (art. 11 ust. 2). Dobrowolność
    sprawdza się przed kartoteką okresu, więc niepełny miesiąc z etatem nie daje odmowy."""
    if dobrowolne_skladki_wspolnika(conn, poczatek) is not None:
        return _zlote_bez_skladki(podatki_wspolnik.KOD_TYTULU)
    miesiac = poczatek.strftime("%Y-%m")
    try:
        podatki_wspolnik.okres_obejmujacy_miesiac(conn, poczatek)
    except PodatkiError as blad:
        if blad.kod != podatki_wspolnik.KOD_MIESIAC_NIEPELNY:
            raise
        raise OdmowaMiesiacaRecznego(
            f"Okres wspólnika zaczyna się albo kończy w trakcie miesiąca {miesiac}. Składki społeczne wspólnika "
            "liczą się za pełny miesiąc, a program nie ma reguły proporcji dla nich. CO ZROBIĆ: złóż DRA za ten "
            "miesiąc w PUE ZUS albo Płatniku i wpisz kwotę ręczną składek za ten miesiąc (CLI "
            "`podatki skladka-reczna`, okno, strona). Zdrowotna wspólnika liczy się osobno.",
            kod=podatki_wspolnik.KOD_MIESIAC_NIEPELNY,
            miesiac=miesiac,
            kod_tytulu=podatki_wspolnik.KOD_TYTULU,
        ) from blad
    chorobowa = podatki_wspolnik.chorobowa_w_miesiacu(conn, okres, poczatek)
    if chorobowa is None:
        raise PodatkiError(
            f"Okres wspólnika od {okres.obowiazuje_od.isoformat()} nie ma odpowiedzi o dobrowolną chorobową "
            "(art. 11 ust. 2 u.s.u.s.). Program nie zgaduje, czy została zgłoszona: wpisz ją poleceniem "
            "`podatki wspolnik-okres --chorobowa tak|nie`.",
            kod=podatki_wspolnik.KOD_CHOROBOWA_NIEUSTALONA,
        )
    podstawa = dolna_granica_pelnego_zus(poczatek)
    wynik = _kwoty_od_zadeklarowanej(
        conn,
        podatki_wspolnik.KOD_TYTULU,
        podstawa,
        poczatek,
        chorobowe_oplacana=chorobowa,
    )
    return _z_fp_fs(wynik, conn, podstawa, poczatek)
def _wymagaj_jednych_wakacji_w_roku(conn: sqlite3.Connection, wlasciciel: int, miesiac: str) -> None:
    """Zwolnienie z art. 17a przysługuje za jeden miesiąc kalendarzowy w roku (art. 17b ust. 1 u.s.u.s.).
    Zapis odmawia drugiego miesiąca, ale wpisy sprzed tej kontroli mogą go mieć. Program nie wybiera, który
    wpis jest błędny, więc odmawia za każdy miesiąc wakacji tego roku, zanim kwota trafi do budżetu."""
    rok = miesiac[:4]
    miesiace = sorted(
        {
            ulga.obowiazuje_od.strftime("%Y-%m")
            for o in podatki_ubezpieczenie.okresy_osoby(conn, wlasciciel)
            for ulga in podatki_ubezpieczenie.ulgi_okresu(conn, o.id)
            if ulga.rodzaj == "wakacje_skladkowe" and ulga.obowiazuje_od.strftime("%Y") == rok
        }
    )
    if len(miesiace) > 1:
        raise PodatkiError(
            f"Wakacje składkowe są zapisane za {', '.join(miesiace)} w roku {rok}. Zwolnienie przysługuje "
            "za jeden miesiąc kalendarzowy w roku (art. 17b ust. 1 u.s.u.s.), a program nie wybiera, "
            "który wpis jest błędny. Składki tego roku nie są liczone, dopóki kartoteka ma dwa miesiące wakacji. "
            "Błędny wpis usuń poleceniem `podatki ulga-usun --ulga ID` (ID na ekranie Profile ubezpieczeniowe).",
            kod="podatki.ulga_wakacje_drugi_miesiac",
        )


def _wakacje_w_miesiacu(
    conn: sqlite3.Connection,
    okresy: tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...],
    poczatek: date,
    koniec: date,
) -> bool:
    """Czy kartoteka ma zwolnienie z art. 17a na cały miesiąc (zapis ulgi
    „wakacje_skladkowe”). Zapis dotyczy jednego pełnego miesiąca, więc wystarczy
    pokrycie od pierwszego do ostatniego dnia."""
    for o in okresy:
        for ulga in podatki_ubezpieczenie.ulgi_okresu(conn, o.id):
            if (
                ulga.rodzaj == "wakacje_skladkowe"
                and ulga.obowiazuje_od <= poczatek
                and ulga.obowiazuje_do is not None
                and ulga.obowiazuje_do >= koniec
            ):
                return True
    return False


def _na_budzet_panstwa(wynik: SkladkiSpoleczne) -> SkladkiSpoleczne:
    """Wakacje składkowe: składki za miesiąc finansuje budżet (art. 16 ust. 4a
    u.s.u.s.), więc cała kwota należna trafia do kolumny budżetu, a ubezpieczony
    płaci zero. FP i FS za ten miesiąc są zerowe (art. 259 ust. 1 pkt 4 lit. o
    ustawy o rynku pracy)."""
    return replace(
        wynik,
        fp_fs=Decimal("0.00"),
        odmowa_fp_fs=None,
        budzet_emerytalne=wynik.emerytalne,
        budzet_rentowe=wynik.rentowe,
        budzet_chorobowe=wynik.chorobowe,
        budzet_wypadkowe=wynik.wypadkowe,
    )


def _wakacje_pelny(
    conn: sqlite3.Connection,
    okres: podatki_ubezpieczenie.OkresUbezpieczenia,
    okresy: tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...],
    poczatek: date,
    miesiac: str,
) -> SkladkiSpoleczne:
    """Wakacje składkowe przy pełnym ZUS (kod 05 10/05 12). Podstawą jest najniższa
    obowiązująca podstawa wymiaru (art. 18d u.s.u.s.), czyli 60% prognozowanego
    przeciętnego wynagrodzenia z art. 18 ust. 8, a nie zadeklarowana w kartotece.
    Zbieg bez składek społecznych nie ma czego zwalniać, więc odmowa."""
    pelny = podatki_ubezpieczenie.okres_ma_pelne_skladki(okres)
    if not pelny:
        raise PodatkiError(
            f"Wakacje składkowe w {miesiac} wymagają okresu z pełnymi składkami "
            "społecznymi (zakres z emerytalnym), a ten okres ma tylko zdrowotną. "
            "Zwolnienie z art. 17a nie ma tu czego zwalniać. Błędny wpis usuwa się w Profilach ubezpieczeniowych "
            "(ulga-usun).", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    _zakres_jeden_w_miesiacu(okresy, miesiac)
    kwoty = _kwoty_od_zadeklarowanej(
        conn,
        okres.kod_tytulu,
        dolna_granica_pelnego_zus(poczatek),
        poczatek,
        chorobowe_oplacana="chorobowe" in okres.zakres_skladek,
    )
    return _na_budzet_panstwa(kwoty)


def _kwoty_preferencyjne(
    conn: sqlite3.Connection,
    okres: podatki_ubezpieczenie.OkresUbezpieczenia,
    poczatek: date,
    dni_podlegania: int,
    dni_miesiaca: int,
    miesiac: str,
) -> SkladkiSpoleczne:
    """Kwoty składek od ZADEKLAROWANEJ podstawy preferencyjnej (art. 18a u.s.u.s.),
    za miesiąc startu w trakcie miesiąca od najniższej podstawy proporcjonalnej do dni."""
    if okres.podstawa_deklarowana is None:
        raise PodatkiError(
            "Okres ubezpieczenia z kodem 05 70 xx nie ma zapisanej podstawy "
            "preferencyjnej (kolumna podstawa_deklarowana, migracja 0056). "
            "Program nie przyjmie najniższej dopuszczalnej kwoty za "
            "twierdzenie bez pokrycia — uzupełnij podstawę w kartotece "
            "(CLI: `podatki okres-ubezpieczenia --podstawa-deklarowana`).", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    minimum = rejestr_regul.wartosc(rejestr_regul.MINIMALNE_WYNAGRODZENIE, poczatek)
    dolna_granica = (
        minimum
        * rejestr_regul.wartosc(
            rejestr_regul.ZUS_PREFERENCYJNE_MINIMUM_UDZIAL, poczatek
        )
    ).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    podstawa = Decimal(str(okres.podstawa_deklarowana))
    if podstawa < dolna_granica:
        raise PodatkiError(
            f"Zadeklarowana podstawa preferencyjna {podstawa} zł jest niższa "
            f"niż dolna granica {dolna_granica} zł (30% minimalnego "
            f"wynagrodzenia {minimum} zł na {poczatek.isoformat()}, art. 18a "
            "ust. 1 u.s.u.s.). Gdy okres ma już rozliczony miesiąc, nie poprawiaj podstawy wstecz: zamknij okres "
            "na ostatnim dniu rozliczonego miesiąca i dodaj nowy okres z nową podstawą. Ulgę „preferencyjne_skladki” "
            "zapisz w nowym okresie z datą początku pierwotnej ulgi, bo 24 miesiące nie zaczynają się od nowa.", kod="podatki.zakres_skladek_nieobslugiwany"
        )
    podstawa_miesiaca = _podstawa_za_miesiac_startu(
        dni_podlegania=dni_podlegania,
        dni_miesiaca=dni_miesiaca,
        zadeklarowana=podstawa,
        najnizsza=dolna_granica,
        miesiac=miesiac,
        kod_tytulu=okres.kod_tytulu,
    )
    chorobowe_oplacana = "chorobowe" in okres.zakres_skladek
    return _kwoty_od_zadeklarowanej(
        conn,
        okres.kod_tytulu,
        podstawa_miesiaca,
        poczatek,
        chorobowe_oplacana=chorobowe_oplacana,
    )
