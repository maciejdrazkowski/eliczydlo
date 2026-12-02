"""Danina solidarnościowa za rok podatkowy — art. 30h ustawy o PIT:
4% nadwyżki podstawy ponad 1 000 000 zł, liczonej od SUMY dochodów
opodatkowanych skalą (art. 27) i liniowo (art. 30c) razem w jednym roku.

## Zakres: dwie kategorie z co najmniej czterech wymienionych w art. 30h ust. 2

Ustawa liczy do podstawy KILKA kategorii dochodu (art. 30h ust. 2,
sprawdzone na żywo, arslege.pl): skala — art. 27 ust. 1, 9 i
9a (pkt 1), liniowy — art. 30c (pkt 2), kapitały pieniężne opodatkowane
19% — art. 30b (pkt 3), zagraniczna jednostka kontrolowana — art. 30f
(pkt 4) — plus kolejne kategorie dopisane późniejszymi nowelizacjami
(m.in. waluty wirtualne), których treści ten program nie zweryfikował,
bo są mu obojętne z tego samego powodu co pkt 3 i 4: nie prowadzi dla
nich żadnej ewidencji. Program NIE prowadzi ewidencji kapitałów
pieniężnych ani zagranicznych jednostek kontrolowanych (ani żadnej innej
kategorii poza skalą i liniowym) — te kategorie są tu NIEOBECNE, nie
zaokrąglone do zera. Podatnik, który miałby taki dochód, dostałby z tego
modułu daninę ZANIŻONĄ — to jest świadomie nieusunięta luka schematu
(ten sam kształt co "wpłacono VAT zawsze zero" w `uslugi.podatki
.dane_platnosci` — program nie ma skąd wziąć danych, które nigdy nie
wpłynęły), a nie przemilczenie: nazwana tutaj i w `formatuj_wydruk` niżej.

## Zakres: odliczenie składek społecznych (art. 30h ust. 3) NIE jest liczone

Ustawa pozwala pomniejszyć sumę dochodów o zapłacone, a nieodliczone przy
liczeniu tamtych dochodów, składki na ubezpieczenia emerytalne i rentowe
(art. 26 ust. 1 pkt 2 i 2a, art. 30c ust. 2 pkt 2 ustawy o PIT). Program
NIE prowadzi ewidencji składek SPOŁECZNYCH w ogóle — `podatki.wplaty` i
`podatki.skladka_roczna` znają wyłącznie składkę ZDROWOTNĄ (ZUS DRA),
inny przepis i inna kwota. Pomijając to odliczenie, `wylicz` niżej
liczy podstawę o tyle ZA WYSOKĄ, o ile podatnik faktycznie opłacił takie
składki — nazwane w `formatuj_wydruk`, nie ukryte pod cichym zerem.

## Rok o mieszanej formie — ZAŁOŻENIE Z TERMINEM WAŻNOŚCI

Reguła odmowy roku niejednolitego ISTNIEJE JUŻ w dwóch miejscach —
`podatki.skladka_roczna.wylicz` (/, dla składki) i `podatki.
pit36_roczny.wylicz` (dla PIT-36) — obie liczą dziś wyłącznie dla
roku o JEDNEJ formie przez cały okres, bo forma na miesiąc jest
rozstrzygalna, ale zeznanie roczne opisuje CAŁY rok jednym formularzem, a
rok mieszany wymagałby złożenia dwóch (albo trzech) deklaracji, których
ten silnik nie umie rozdzielić. Ten moduł NIE PISZE TRZECIEJ reguły —
woła `podatki.pit36_roczny.formy_wystepujace_w_roku` (publiczna od 
właśnie z tego powodu) i akceptuje dokładnie dwa wyniki: rok czysto
'skala' albo czysto 'liniowy'.

Danina solidarnościowa jest z definicji przepisu SUMĄ dochodu skali i
liniowego (art. 30h ust. 2 pkt 1 i 2) — inaczej niż PIT-36/PIT-36L/
składka roczna, którym mieszana forma wystarczy odrzucić raz na zawsze.
DOPÓKI program wymusza jedną formę na rok (patrz `podatki.profil` —
BAZA nawet nie ma dziś sposobu zapisania dwóch równoległych profili),
"suma" i "podstawa z jedynej obowiązującej formy" są tym samym liczbowo,
więc `wylicz` niżej dziś wybiera JEDEN `podstawa_opodatkowania`
(z `pit36_roczny` albo z `pit36l_roczny`), nie sumuje dwóch.

TO ZAŁOŻENIE MA TERMIN WAŻNOŚCI. W dniu, w którym rok mieszany stanie
się policzalny — ktoś zbuduje w `pit36_roczny`/`pit36l_roczny` rozdział
roku na fragment 'skala' i fragment 'liniowy' zamiast dzisiejszej odmowy
— TEN MODUŁ jest miejscem, które ma przestać odmawiać i zacząć SUMOWAĆ
`podstawa_opodatkowania` obu fragmentów, zamiast wybierać jeden. Nie ma
dziś nic do zsumowania: drugi składnik ZAWSZE jest odmową (`RokOFormie
NiejednolitejError`), nie zerem — sumowanie z zerem zamiast z odmową
byłoby dokładnie tym cichym zaniżeniem, przed którym ostrzega `kpir.
zamkniecie_roku.waliduj_kompletnosc_roku` gdzie indziej w tym pakiecie.
Ktokolwiek naprawi mieszany rok w `pit36_roczny`/`pit36l_roczny`, MUSI
wrócić tutaj i zmienić `wylicz` niżej — inaczej ta funkcja zacznie
cicho liczyć daninę od POŁOWY prawdziwego dochodu, dla podatników,
których dotyczy to najbardziej (ci ponad progiem miliona złotych).

`podatki` jest czystym konsumentem — ten moduł woła
WYŁĄCZNIE funkcje odczytowe `kpir.zamkniecie_roku`, `podatki.pit36_roczny`
i `podatki.pit36l_roczny`, nigdy nie księguje ani nie zamyka niczego
samodzielnie."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import pit36_roczny, pit36l_roczny, rejestr_regul, stawki
from eliczydlo.podatki.pit36_roczny import RokOFormieNiejednolitejError

_GROSZ = Decimal("0.01")

__all__ = ["RokOFormieNiejednolitejError", "DaninaSolidarnosciowa", "wylicz", "formatuj_wydruk"]


@dataclass(frozen=True)
class DaninaSolidarnosciowa:
    rok: int
    #: Forma jednolita całego roku, tak jak rozstrzygnięta przez
    #: `pit36_roczny.formy_wystepujace_w_roku` — 'skala' albo 'liniowy'.
    forma: str
    #: `podstawa_opodatkowania` z `DaneRoczneP36`/`DaneRoczneP36L` tej
    #: formy — patrz "Rok o mieszanej formie" w docstringu modułu dla
    #: uzasadnienia, dlaczego to dziś jest CAŁA suma z art. 30h ust. 2
    #: pkt 1+2, nie jeden z dwóch składników.
    podstawa_zrodlowa: Decimal
    prog: Decimal
    stawka: Decimal
    #: `max(podstawa_zrodlowa - prog, 0)` — zero, gdy podstawa nie
    #: przekracza progu. To jest NORMALNY, oczekiwany wynik dla
    #: jednoosobowej działalności, nie przypadek brzegowy.
    nadwyzka: Decimal
    danina_nalezna: Decimal

    @property
    def czy_nalezna(self) -> bool:
        """`False` jest tu PRAWDZIWĄ ODPOWIEDZIĄ, nie ciszą — patrz
        `formatuj_wydruk`, który mówi to wprost, z progiem i podstawą,
        zamiast pokazać samo „0,00 zł" nie do odróżnienia od błędu."""
        return self.danina_nalezna > 0


def wylicz(conn: sqlite3.Connection, rok: int) -> DaninaSolidarnosciowa:
    """Liczy daninę solidarnościową za `rok`. Kolejność odmów TA SAMA co
    w `pit36_roczny.wylicz`/`pit36l_roczny.wylicz` (/):

    1. modułu stawek dla `rok` (`podatki.stawki.pobierz_modul_stawek`,
       rozstrzygane PRZED czymkolwiek innym);
    2. KOMPLETNEGO roku (`kpir_zamkniecie_roku.waliduj_kompletnosc_roku`
       — oba remanenty I każdy miesiąc formalnie zamknięty);
    3. jednolitej formy 'skala' ALBO 'liniowy' przez cały rok
       (`RokOFormieNiejednolitejError` inaczej — patrz docstring modułu,
       sekcja "Rok o mieszanej formie");
    4. progu i stawki w `rejestr_regul` dla `rok` (`BrakRegulyError`
       inaczej, propagowany bez przechwycenia — ten sam wzorzec co
       braki stawek: program odmawia zamiast zgadywać kwotę).

    Delegowanie do `pit36_roczny.wylicz`/`pit36l_roczny.wylicz` PO
    ustaleniu formy (nie odwrotnie — próba/przechwycenie w drugą stronę
    nie zadziała: `pit36l_roczny.wylicz` NIE sprawdza dziś formy wcale,
    więc "sukces" tamtej funkcji nie dowodzi, że rok jest czysto
    liniowy — zgłoszone osobno, nie naprawiane tutaj).
    """
    stawki.pobierz_modul_stawek(rok)
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)

    formy = pit36_roczny.formy_wystepujace_w_roku(conn, rok)
    if formy == {"skala"}:
        forma = "skala"
        podstawa_zrodlowa = pit36_roczny.wylicz(conn, rok).podstawa_opodatkowania
    elif formy == {"liniowy"}:
        forma = "liniowy"
        podstawa_zrodlowa = pit36l_roczny.wylicz(conn, rok).podstawa_opodatkowania
    else:
        raise RokOFormieNiejednolitejError(
            f"Rok {rok} obejmuje formę/formy opodatkowania {sorted(formy)!r} — "
            "danina solidarnościowa (art. 30h ustawy o PIT) sumuje dochód "
            "skali i liniowego RAZEM, ale ten silnik dziś liczy sumę wyłącznie "
            "dla roku o JEDNEJ formie przez cały okres (patrz docstring modułu, "
            "sekcja \"Rok o mieszanej formie\" — to samo ograniczenie co "
            "`pit36_roczny`/`pit36l_roczny`/`skladka_roczna`, nie nowe)."
        )

    # Dzień odczytu progu/stawki — 1 grudnia `rok`, TEN SAM dzień, na
    # który `pit36_roczny.wylicz`/`pit36l_roczny.wylicz` czytają progi
    # skali/stawkę liniową (patrz ich docstringi) — inny dzień odczytu
    # dałby dwie różne wersje tych samych przepisów w jednym rozliczeniu,
    # gdyby akurat na przełomie roku obowiązywała zmiana progu daniny.
    dzien_odczytu_progow = date(rok, 12, 1)
    prog = rejestr_regul.wartosc(rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG, dzien_odczytu_progow)
    stawka_daniny = rejestr_regul.wartosc(
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_STAWKA, dzien_odczytu_progow
    )

    nadwyzka = max(podstawa_zrodlowa - prog, Decimal("0"))
    # ZNALEZISKO: ROUND_HALF_UP tutaj nie ma dziś NIC do rozstrzygania.
    # `podstawa_zrodlowa` pochodzi WYŁĄCZNIE z `pit36_roczny.wylicz` albo
    # `pit36l_roczny.wylicz` (patrz wyżej) — OBIE już kwantują swoją
    # `podstawa_opodatkowania` do pełnych złotych (_ZLOTY), zanim ten moduł
    # ją zobaczy. `prog` jest też całkowity, więc `nadwyzka` jest zawsze
    # całkowitą liczbą złotych, a stawka 4% ma dokładnie dwa miejsca po
    # przecinku — całkowita * 0,04 nigdy nie wytwarza trzeciej cyfry po
    # przecinku, więc quantize niżej jest dziś operacją tożsamościową,
    # niezależną od trybu (dowiedzione testem i mutacją w
    # test_podatki_danina_solidarnosciowa.py, karta). Jeśli ktoś
    # kiedyś zmieni `pit36_roczny`/`pit36l_roczny` tak, żeby przepuszczały
    # grosze zamiast zaokrąglać do złotych PRZED zwróceniem, to zdanie
    # przestanie być prawdziwe — uśpiona decyzja o zaokrągleniu tu się
    # obudzi i będzie potrzebować własnego testu na połówce.
    danina_nalezna = (nadwyzka * stawka_daniny).quantize(_GROSZ, rounding=ROUND_HALF_UP)

    return DaninaSolidarnosciowa(
        rok=rok,
        forma=forma,
        podstawa_zrodlowa=podstawa_zrodlowa,
        prog=prog,
        stawka=stawka_daniny,
        nadwyzka=nadwyzka,
        danina_nalezna=danina_nalezna,
    )


def formatuj_wydruk(dane: DaninaSolidarnosciowa) -> str:
    """Wydruk czytelny dla człowieka — dane do PRZEPISANIA do deklaracji
    DSF-1 w e-Deklaracje/e-US (program NIE wysyła deklaracji samodzielnie
    — ten sam zastrzeżony wzorzec co `pit36_roczny.formatuj_wydruk`).

    Stan „nie należy się" jest NORMALNYM, oczekiwanym wynikiem dla
    jednoosobowej działalności (patrz `DaninaSolidarnosciowa.czy_nalezna`)
    — wydruk mówi to WPROST, z progiem i policzoną podstawą, zamiast
    ciszy nie do odróżnienia od błędu wyliczenia."""
    forma_nazwa = "skala podatkowa" if dane.forma == "skala" else "podatek liniowy"

    if not dane.czy_nalezna:
        werdykt = (
            f"## Danina solidarnościowa NIE JEST należna za rok {dane.rok}\n\n"
            f"Podstawa obliczenia daniny ({dane.podstawa_zrodlowa} zł, dochód "
            f"opodatkowany wg {forma_nazwa}) NIE PRZEKRACZA progu "
            f"{dane.prog} zł (art. 30h ust. 2 ustawy o PIT) — nadwyżka wynosi "
            "0,00 zł, więc danina wynosi 0,00 zł. To jest normalny wynik dla "
            "działalności o tej skali, nie brak danych."
        )
    else:
        werdykt = (
            f"## Danina solidarnościowa NALEŻNA za rok {dane.rok}: "
            f"**{dane.danina_nalezna} zł**\n\n"
            f"Podstawa {dane.podstawa_zrodlowa} zł przekracza próg {dane.prog} zł "
            f"o {dane.nadwyzka} zł (dochód opodatkowany wg {forma_nazwa}); "
            f"{dane.danina_nalezna} zł = {dane.nadwyzka} zł × {dane.stawka * 100}%."
        )

    return f"""# Danina solidarnościowa za rok {dane.rok} (art. 30h ustawy o PIT)

Dokument roboczy wygenerowany programem. Program NIE wysyła deklaracji
DSF-1 do urzędu — poniższe dane służą do ręcznego przepisania.

{werdykt}

## Ustalenie podstawy

| Pozycja | Kwota |
|---|---|
| Forma opodatkowania roku | {forma_nazwa} |
| Podstawa obliczenia (= `podstawa_opodatkowania` z rozliczenia rocznego {"PIT-36" if dane.forma == "skala" else "PIT-36L"}) | {dane.podstawa_zrodlowa} zł |
| Próg (art. 30h ust. 2) | {dane.prog} zł |
| Nadwyżka ponad próg | {dane.nadwyzka} zł |
| Stawka (art. 30h ust. 1) | {dane.stawka * 100}% |
| **Danina należna** | **{dane.danina_nalezna} zł** |

## Zastrzeżenia — czego ta liczba NIE obejmuje

Art. 30h ust. 2 sumuje do podstawy KILKA kategorii dochodu; program zna i
sumuje wyłącznie DWIE — skalę (art. 27) i liniowy (art. 30c), bo tylko
te dwie prowadzi w księdze. Kapitały pieniężne (art. 30b), dochód
zagranicznej jednostki kontrolowanej (art. 30f) i pozostałe kategorie
dopisane późniejszymi nowelizacjami NIE są tu uwzględnione — program nie
ma o nich żadnej ewidencji. Kwota wyżej jest przez to ZANIŻONA, jeżeli
podatnik miał którykolwiek z tych dochodów w tym roku.

Art. 30h ust. 3 pozwala pomniejszyć podstawę o zapłacone, a nieodliczone
gdzie indziej, składki na ubezpieczenia emerytalne i rentowe (art. 26
ust. 1 pkt 2 i 2a, art. 30c ust. 2 pkt 2 ustawy o PIT). Program NIE
prowadzi ewidencji składek SPOŁECZNYCH (tylko zdrowotnej, ZUS DRA) — to
odliczenie NIE jest tu zastosowane. Kwota wyżej jest przez to ZAWYŻONA o
tyle, ile podatnik faktycznie zapłacił takich składek w tym roku.

Rok musi mieć JEDNOLITĄ formę opodatkowania (skala ALBO liniowy) przez
cały okres — silnik dziś nie umie rozdzielić roku mieszanego na dwa
zeznania (patrz docstring modułu `podatki.danina_solidarnosciowa`).
"""
