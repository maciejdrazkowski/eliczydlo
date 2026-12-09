"""Danina solidarnościowa za rok podatkowy — art. 30h ustawy o PIT:
4% nadwyżki podstawy ponad 1 000 000 zł, liczonej od SUMY dochodów
opodatkowanych skalą (art. 27) i liniowo (art. 30c) razem w jednym roku.

## Zakres: katalog z art. 30h ust. 2

Podstawa daniny to nadwyżka ponad próg sumy dochodów z katalogu art. 30h
ust. 2 ustawy o PIT: dochodu skali (art. 27 ust. 1, 9 i 9a), podatku
liniowego (art. 30c), kapitałów pieniężnych (art. 30b), zagranicznej
jednostki kontrolowanej (art. 30f) oraz od daniny za rok 2027 także IP Box
(art. 30ca ust. 3). Program liczy z tego katalogu dwie kategorie: skalę i
liniowy. Pozostałych nie prowadzi w żadnej ewidencji, więc są w tym
obliczeniu NIEOBECNE, nie zaokrąglone do zera. Podatnik, który takie
dochody miał, dostanie daninę ZANIŻONĄ. Ta luka jest nazwana w
`formatuj_wydruk`, a nie przemilczona.

Od daniny za rok 2027 katalog i ust. 2a pochodzą z ustawy
(Dz.U. 2026 poz. 1585, art. 1 pkt 14 lit. a i b; art. 4 ust. 1 pkt 4: po
raz pierwszy do daniny z terminem zapłaty 2.05.2028). Do daniny za rok 2026
obowiązuje ust. 2 z t.j. Dz.U. 2026 poz. 592. Program nie odlicza niczego
spoza katalogu, więc ust. 2a nie zmienia jego wyniku. IP Box zmienia
podstawę od daniny za 2027, a program go nie prowadzi. Straty z art. 9 program
odlicza w PIT i uwzględnia w daninie zgodnie z sekcją niżej.

## Zakres: odliczenia od dochodu (art. 30h ust. 2 pkt 1; od daniny za rok 2027 lit. b i c)

Składki społeczne z art. 26 ust. 1 pkt 2 i 2a program NIE ewidencjonuje.
Składki społeczne z działalności są w programie zerem (stała
`SKLADKI_SPOLECZNE_Z_DZIALALNOSCI` w modułach stawek), bo program liczy
zbieg tytułów z umową o pracę (kod 05 10). Pomniejszenia o składki
społeczne nie ma więc w liczbie wyjściowej.

Składka zdrowotna z art. 30c ust. 2 pkt 2 odlicza się od dochodu
liniowego, do limitu rocznego z rejestru reguł (14 100 zł za 2026,
15 100 zł za 2027). To odliczenie robi `pit36l_roczny`. Program nie
odlicza składki zdrowotnej od dochodu skali: art. 30c ust. 2 pkt 2 lit. a
obejmuje składkę tylko z działalności opodatkowanej liniowo. Mówi o tym
`formatuj_wydruk`.

## Zakres: straty (art. 9), IP Box i ust. 2a

Za rok 2026 strata z art. 9 NIE pomniejsza podstawy daniny: art. 30h ust. 2 w
brzmieniu z Dz.U. 2026 poz. 592 wymienia tylko składki i kwoty z art. 30f ust. 5.
Program liczy więc podstawę PRZED odliczeniem straty
(`podstawa_przed_strata` w PIT-36 i PIT-36L). Od daniny za rok 2027 strata
pomniejsza podstawę (art. 30h ust. 2 pkt 1 lit. a w brzmieniu z Dz.U. 2026
poz. 1585, po raz pierwszy do daniny z terminem zapłaty 2.05.2028); wtedy
podstawą jest `podstawa_opodatkowania` z PIT. Ust. 2a zamyka katalog
pomniejszeń: poza wymienionymi w ust. 2 nie pomniejsza się niczego.

IP Box (art. 30ca ust. 3) wchodzi do podstawy od daniny za rok 2027.
Program nie prowadzi IP Box, więc ten dochód jest w obliczeniu nieobecny.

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
liniowego (art. 30h ust. 2) — inaczej niż PIT-36/PIT-36L/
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

from eliczydlo.bledy import PodatkiError
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import pit36_roczny, pit36l_roczny, rejestr_regul, stawki

_GROSZ = Decimal("0.01")

__all__ = ["PodatkiError", "DaninaSolidarnosciowa", "wylicz", "formatuj_wydruk"]


@dataclass(frozen=True)
class DaninaSolidarnosciowa:
    rok: int
    #: Forma jednolita całego roku, tak jak rozstrzygnięta przez
    #: `pit36_roczny.formy_wystepujace_w_roku` — 'skala' albo 'liniowy'.
    forma: str
    #: Podstawa z `DaneRoczneP36`/`DaneRoczneP36L` tej formy: przed odliczeniem
    #: straty za rok 2026, po odliczeniu od 2027 (`_podstawa_daniny`). Forma —
    #: patrz "Rok o mieszanej formie" w docstringu modułu dla uzasadnienia, dlaczego
    #: to dziś jest CAŁA suma kategorii, które program prowadzi (skala i liniowy),
    #: nie jeden z dwóch składników.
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


#: Pierwszy rok, od którego strata z art. 9 pomniejsza podstawę daniny: Dz.U. 2026
#: poz. 1585, art. 1 pkt 14 lit. a (nowe brzmienie art. 30h ust. 2 z pkt 1 lit. a) w
#: zw. z art. 4 ust. 1 pkt 4 — stosuje się po raz pierwszy do daniny z terminem zapłaty
#: 2 maja 2028 r., czyli do daniny za 2027. Za rok 2026 strata nie pomniejsza podstawy.
ROK_PIERWSZEJ_DANINY_ZE_STRATA = 2027


def _podstawa_daniny(
    pit: pit36_roczny.DaneRoczneP36 | pit36l_roczny.DaneRoczneP36L, rok: int
) -> Decimal:
    """Podstawa daniny z rocznego rozliczenia. Za rok przed
    `ROK_PIERWSZEJ_DANINY_ZE_STRATA` to dochód PRZED odliczeniem straty z
    art. 9 (art. 30h ust. 2 w brzmieniu z Dz.U. 2026 poz. 592 nie wymienia
    straty). Od tego roku to podstawa PO odliczeniu straty."""
    if rok < ROK_PIERWSZEJ_DANINY_ZE_STRATA:
        return pit.podstawa_przed_strata
    return pit.podstawa_opodatkowania


def wylicz(conn: sqlite3.Connection, rok: int) -> DaninaSolidarnosciowa:
    """Liczy daninę solidarnościową za `rok`. Kolejność odmów TA SAMA co
    w `pit36_roczny.wylicz`/`pit36l_roczny.wylicz` (/):

    1. modułu stawek dla `rok` (`podatki.stawki.pobierz_modul_stawek`,
       rozstrzygane PRZED czymkolwiek innym);
    2. KOMPLETNEGO roku (`kpir_zamkniecie_roku.waliduj_kompletnosc_roku`
       — oba remanenty I każdy miesiąc formalnie zamknięty);
    3. jednolitej formy 'skala' ALBO 'liniowy' przez cały rok
       (`podatki.rok_o_formie_niejednolitej` inaczej — patrz docstring modułu,
       sekcja "Rok o mieszanej formie");
    4. progu i stawki w `rejestr_regul` dla `rok` (`podatki.brak_reguly`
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
    pit: pit36_roczny.DaneRoczneP36 | pit36l_roczny.DaneRoczneP36L
    if formy == {"skala"}:
        forma = "skala"
        pit = pit36_roczny.wylicz(conn, rok)
    elif formy == {"liniowy"}:
        forma = "liniowy"
        pit = pit36l_roczny.wylicz(conn, rok)
    else:
        raise PodatkiError(
            f"Rok {rok} obejmuje formę/formy opodatkowania {sorted(formy)!r} — "
            "danina solidarnościowa (art. 30h ustawy o PIT) sumuje dochód "
            "skali i liniowego RAZEM, ale ten silnik dziś liczy sumę wyłącznie "
            "dla roku o JEDNEJ formie przez cały okres (patrz docstring modułu, "
            "sekcja \"Rok o mieszanej formie\" — to samo ograniczenie co "
            "`pit36_roczny`/`pit36l_roczny`/`skladka_roczna`, nie nowe).", kod="podatki.rok_o_formie_niejednolitej"
        )

    podstawa_zrodlowa = _podstawa_daniny(pit, rok)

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
    # UWAGA: ROUND_HALF_UP tutaj nie ma dziś NIC do rozstrzygania.
    # `podstawa_zrodlowa` pochodzi WYŁĄCZNIE z `pit36_roczny.wylicz` albo
    # `pit36l_roczny.wylicz` (patrz wyżej) — OBIE już kwantują swoją
    # `podstawa_opodatkowania` do pełnych złotych (_ZLOTY), zanim ten moduł
    # ją zobaczy. `prog` jest też całkowity, więc `nadwyzka` jest zawsze
    # całkowitą liczbą złotych, a stawka 4% ma dokładnie dwa miejsca po
    # przecinku — całkowita * 0,04 nigdy nie wytwarza trzeciej cyfry po
    # przecinku, więc quantize niżej jest dziś operacją tożsamościową,
    # niezależną od trybu (pilnuje tego test w
    # test_podatki_danina_solidarnosciowa.py). Jeśli ktoś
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
    if dane.rok < ROK_PIERWSZEJ_DANINY_ZE_STRATA:
        opis_podstawy = "przed odliczeniem straty z art. 9"
        zdanie_o_stracie = (
            f"Straty z art. 9 za rok {dane.rok} NIE pomniejszają podstawy daniny (art. 30h ust. 2 "
            "w brzmieniu z Dz.U. 2026 poz. 592 ich nie wymienia). Podstawa jest więc PRZED odliczeniem "
            "straty, nawet gdy PIT-36 albo PIT-36L odlicza stratę z lat ubiegłych."
        )
    else:
        opis_podstawy = "po odliczeniu straty z art. 9"
        zdanie_o_stracie = (
            "Straty z art. 9 odliczone w roku pomniejszają podstawę daniny (art. 30h ust. 2 pkt 1 lit. a "
            "w brzmieniu z Dz.U. 2026 poz. 1585). Program odlicza je z tej samej podstawy co PIT."
        )

    if not dane.czy_nalezna:
        werdykt = (
            f"## Danina solidarnościowa NIE JEST należna za rok {dane.rok}\n\n"
            f"Podstawa obliczenia daniny ({dane.podstawa_zrodlowa} zł, dochód "
            f"opodatkowany wg {forma_nazwa}) NIE PRZEKRACZA progu "
            f"{dane.prog} zł (art. 30h ust. 2 ustawy o PIT) — nadwyżka wynosi "
            "0,00 zł, więc danina wynosi 0,00 zł. Wynik liczy się z danych "
            "programu (dochód z działalności); dochodu z umowy o pracę i innych "
            "pozycji z zastrzeżeń niżej program nie zna."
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
| Podstawa obliczenia (z rozliczenia rocznego {"PIT-36" if dane.forma == "skala" else "PIT-36L"}, {opis_podstawy}) | {dane.podstawa_zrodlowa} zł |
| Próg (art. 30h ust. 2) | {dane.prog} zł |
| Nadwyżka ponad próg | {dane.nadwyzka} zł |
| Stawka (art. 30h ust. 1) | {dane.stawka * 100}% |
| **Danina należna** | **{dane.danina_nalezna} zł** |

## Zastrzeżenia — czego ta liczba NIE obejmuje

Podstawa to dochód ze skali albo z podatku liniowego. Na liniowym odlicza
się składkę zdrowotną do limitu rocznego (art. 30c ust. 2 pkt 2). Poza tym
program NIE ujmuje poniższego:

- Dochodu z kapitałów pieniężnych (art. 30b), z zagranicznej jednostki
  kontrolowanej (art. 30f) i, od daniny za rok 2027, z IP Box
  (art. 30ca ust. 3). Program nie prowadzi ewidencji tych dochodów. Kwota jest przez to
  ZANIŻONA, jeżeli podatnik takie dochody miał.
- {zdanie_o_stracie}
- Składki społeczne z działalności (art. 26 ust. 1 pkt 2 i 2a). Program
  przyjmuje je jako zero, bo przy zbiegu tytułów z umową o pracę ich nie ma.
  Przy innym tytule ubezpieczenia program odmawia obliczenia i nie podaje kwoty.
- Dochodów ze skali z innych źródeł niż działalność (umowa o pracę, zlecenie,
  najem opodatkowany skalą, emerytura, renta). Art. 27 ust. 1 obejmuje cały
  dochód skali, a program tych dochodów nie sumuje, więc kwota jest
  ZANIŻONA, jeżeli łączny dochód przekracza próg. Przy zbliżeniu do
  1 000 000 zł daninę trzeba przeliczyć ręcznie, z tymi dochodami po
  odliczeniu składek społecznych (PIT-11).

Składka zdrowotna na skali: program jej nie odlicza od podstawy daniny i
zgodnie z ustawą: art. 30c ust. 2 pkt 2 lit. a obejmuje składkę tylko z
działalności opodatkowanej liniowo (ust. 1 tego artykułu).

Rok musi mieć JEDNOLITĄ formę opodatkowania (skala ALBO liniowy) przez
cały okres — silnik dziś nie umie rozdzielić roku mieszanego na dwa
zeznania (patrz docstring modułu `podatki.danina_solidarnosciowa`).
"""
