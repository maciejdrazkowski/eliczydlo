"""Dane do PIT-36 za rok podatkowy dla podatku wg SKALI — mirror
`podatki.pit36l_roczny` (podatek liniowy), ale z dwiema różnicami, obie
są przepisem, nie wyborem implementacyjnym:

1. **Podstawą jest dochód roczny WPROST, bez odliczenia składki
   zdrowotnej.** Od 2022 r. (Polski Ład) składka zdrowotna NIE
   pomniejsza podstawy opodatkowania na skali — dokładnie ten sam fakt,
   który `podatki.obliczenia.zaliczka_narastajaco_calkowita_skala` już
   dokumentuje dla zaliczki miesięcznej. Ten moduł liczy podatek roczny
   TĄ SAMĄ funkcją (`obliczenia.zaliczka_narastajaco_calkowita_skala`),
   tylko karmioną dochodem ROCZNYM (po korekcie remanentowej, art. 24
   ust. 2 ustawy o PIT) zamiast dochodem narastająco miesiąc po
   miesiącu — jedno źródło wzoru skali, nie druga kopia progów i kwoty
   zmniejszającej.
2. **Rok musi być jednolicie 'skala'.** `podatki.skladka_roczna.wylicz`
   już odmawia rocznego rozliczenia SKŁADKI dla roku o mieszanej formie
   (/) — ten moduł stosuje TĘ SAMĄ regułę do PODATKU, żeby nie
   wymyślać drugiej reguły dla tego samego zjawiska (jedna forma na
   miesiąc jest dziś rozstrzygalna, ALE zeznanie roczne opisuje CAŁY rok
   jednym formularzem; rok, w którym forma się zmieniła, wymaga PIT-36
   za część 'skala' i PIT-36L za część 'liniowy' — to jest złożenie
   dwóch zeznań, którego ten program dziś nie umie policzyć, więc
   odmawia zamiast zgadywać, które miesiące gdzie wrzucić).
3. **Skala łączna z PIT-11.** Podstawa to dochód z działalności (nie mniej niż
   zero) plus dochód ze stosunku pracy z PIT-11 po składkach społecznych
   (`podatki.pit37.skladnik_skali`), zaokrąglone do pełnych złotych RAZ na
   sumie (art. 63 § 1 Ordynacji podatkowej). Podatek ze skali (art. 27 ust. 1
   ustawy o PIT) liczy się na tej łącznej podstawie, więc kwota zmniejszająca
   3 600 zł i próg 120 000 zł działają jeden raz, a nie osobno dla każdego
   źródła. Zaliczki pobrane przez płatników odlicza się od podatku razem z
   zaliczkami wpłaconymi (art. 45 ust. 4 pkt 1 ustawy o PIT).

`podatki` jest czystym konsumentem — ten moduł woła
WYŁĄCZNIE funkcje odczytowe `kpir.zamkniecie_roku`, `podatki.deklaracja`
(`forma_na_dzien`, `wylicz_narastajaco`) i `podatki.pit37.skladnik_skali`
(informacje od płatnika), nigdy nie księguje ani nie zamyka niczego
samodzielnie — ten sam podział jak `pit36l_roczny`.

## Kompletność roku — "nieznane nigdy nie liczy się jako spełnione"

`wylicz` woła `kpir_zamkniecie_roku.waliduj_kompletnosc_roku` PRZED
czymkolwiek innym: wymaga OBU remanentów I każdego miesiąca roku
FORMALNIE ZAMKNIĘTEGO (`kpir.model.czy_miesiac_zamkniety`), nie tylko
"ma jakieś wpisy". Miesiąc bez wpisów, jeszcze nieprzejrzany i
niezamknięty, nie jest miesiącem z zerowym dochodem — jest miesiącem, o
którym program niczego nie wie. Policzenie podatku od takiej "zerowej"
podstawy byłoby cichym zaniżeniem, nieodróżnialnym od prawdziwego zera.
`pit36l_roczny.wylicz` ma dziś DOKŁADNIE TĘ SAMĄ bramkę — tę samą
funkcję `waliduj_kompletnosc_roku`, wołaną w tym samym miejscu, PRZED
jakimkolwiek liczeniem — ale trafiła tam później: ten moduł miał ją od
początku, `pit36l_roczny` dostał ją dopiero później, gdy
się okazało, że starszy, już używany moduł sprawdzał wyłącznie oba
remanenty i cicho liczył podatek od roku z zapomnianym, niezamkniętym
miesiącem. Oba moduły mają dziś po jednym teście tego samego wzorca,
o tej samej nazwie: `test_odmawia_dla_roku_z_niezamknietym_miesiacem`."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import deklaracja, obliczenia, pit37, rejestr_regul, skladki_spoleczne, stawki, straty, wplaty
from eliczydlo.podatki import profil as podatki_profil


@dataclass(frozen=True)
class DaneRoczneP36:
    rok: int
    przychod_roczny: Decimal
    koszty_roczne: Decimal
    remanent_poczatkowy: Decimal
    remanent_koncowy: Decimal
    korekta_remanentowa: Decimal
    dochod_roczny: Decimal
    #: Składki społeczne właściciela zapłacone w roku (kasowo), odejmowane od
    #: `dochod_roczny` przed podstawą (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT).
    odliczenie_skladek_spolecznych: Decimal
    #: Dochód z DZIAŁALNOŚCI po składkach społecznych, nie mniej niż zero, NIE zaokrąglony. Sam, bez
    #: PIT-11: składki odejmuje się od sumy z PIT-11 (patrz `podstawa_przed_strata`), więc nadwyżka
    #: składek nad tym dochodem nie przepada. Strata nie kompensuje dochodu z pracy.
    dochod_dzialalnosci: Decimal
    #: Podstawa (działalność + PIT-11) zaokrąglona do pełnych złotych, PRZED
    #: odliczeniem straty z lat ubiegłych. To podstawa daniny solidarnościowej
    #: za rok 2026: art. 30h ust. 2 w brzmieniu z Dz.U. 2026 poz. 592 nie
    #: wymienia straty z art. 9.
    podstawa_przed_strata: Decimal
    #: Strata z lat ubiegłych odliczona w tym roku (art. 9 ust. 3), 0.00 gdy brak.
    strata_odliczona: Decimal
    #: Podstawa opodatkowania = dochód z działalności + dochód ze stosunku
    #: pracy z PIT-11 po składkach, MINUS strata z lat ubiegłych, zaokrąglone
    #: do pełnych złotych RAZ na sumie. BEZ odliczenia składki zdrowotnej —
    #: na skali, od 2022 r., składka zdrowotna nie pomniejsza podstawy
    #: (patrz docstring modułu, punkt 1). Pole nazwane tak samo jak w
    #: `DaneRoczneP36L`.
    podstawa_opodatkowania: Decimal
    podatek_nalezny_roczny: Decimal
    #: Zaliczki NALEŻNE za rok, narastająco z księgi (wg wzoru skali —
    # `deklaracja.wylicz_narastajaco` jest już świadome formy od).
    zaliczki_nalezne_rocznie: Decimal
    #: Zaliczki faktycznie ZAPŁACONE za okresy tego roku (rejestr
    #: `podatki.wplaty`, per OKRES — zaliczka za grudzień, płatna do 20
    #: stycznia, należy do rozliczenia roku, którego dotyczy).
    zaliczki_zaplacone_rocznie: Decimal
    #: Składka zdrowotna ZAPŁACONA w roku (wg dnia przelewu), narastająco z ewidencji wpłat.
    skladka_zdrowotna_zaplacona_w_roku: Decimal
    #: Dochód ze stosunku pracy z PIT-11 po składkach społecznych, już
    #: wliczony do `podstawa_opodatkowania` (skala łączna, art. 27 ust. 1).
    podstawa_z_pracy: Decimal
    #: Zaliczki pobrane przez płatników z PIT-11 (art. 45 ust. 4 pkt 1
    #: ustawy o PIT); odliczane od podatku w `kwota_do_doplaty`.
    zaliczki_z_pracy: Decimal
    kwota_do_doplaty: Decimal  # > 0: dopłata do US; < 0: nadpłata (zwrot)

    @property
    def kierunek_rozliczenia(self) -> str:
        """"DOPŁATA" / "NADPŁATA (zwrot)" — ta sama właściwość, tym samym
        podziałem znaku, co `DaneRoczneP36L.kierunek_rozliczenia`."""
        return "DOPŁATA" if self.kwota_do_doplaty >= 0 else "NADPŁATA (zwrot)"

    @property
    def kwota_rozliczenia(self) -> Decimal:
        """Wartość bezwzględna `kwota_do_doplaty` — patrz `DaneRoczneP36L
        .kwota_rozliczenia`."""
        return abs(self.kwota_do_doplaty)


def formy_wystepujace_w_roku(
    conn: sqlite3.Connection, rok: int, *, od_dzialalnosci: date | None
) -> set[str]:
    """Zbiór form opodatkowania obowiązujących w miesiącach `rok`, w których działalność trwała:
    od jej rozpoczęcia (`od_dzialalnosci` z configu, a bez niego dzień najstarszego profilu) do grudnia,
    a gdy rok ma remanent końcowy, do jego miesiąca.
    Jeden odczyt na miesiąc przez `deklaracja.forma_w_okresie`.

    Miesiące bierze się z działalności, a nie z wpisów KPiR: rok na ryczałcie prowadzi ewidencję, nie
    KPiR, więc `kpir_zamkniecie_roku.miesiace_roku` rzucałby brak wpisów i rok nie miałby formy. Rok
    sprzed rozpoczęcia działalności to odmowa, bo nie ma w nim nic do rozliczenia.

    Publiczna (bez `_`) od: `podatki.danina_solidarnosciowa` potrzebuje
    DOKŁADNIE tego samego rozstrzygnięcia — „jaka forma/formy obowiązywały
    ten rok" — a danina musi zaakceptować zarówno czystą 'skala', jak i
    czystą 'liniowy' (art. 30h ustawy o PIT liczy podstawę od sumy obu),
    więc nie może użyć gotowego refuzu `wylicz` niżej (ten akceptuje
    WYŁĄCZNIE 'skala'). Druga niezależna kopia tej samej pętli po
    miesiącach byłaby trzecim miejscem liczącym to samo pytanie — stąd
    ta funkcja, nie nowa."""
    start = podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci)
    if start.year > rok:
        raise PodatkiError(
            f"Rok {rok} jest przed rozpoczęciem działalności ({start.isoformat()}), "
            "więc nie ma w nim formy do rozliczenia.",
            kod="podatki.przed_rozpoczeciem",
        )
    poczatek = max(start, date(rok, 1, 1))
    # Rok z remanentem końcowym kończy się w jego miesiącu (C070#5: zakończenie działalności przed grudniem).
    # Bez remanentu (rok otwarty albo ryczałt bez KPiR) miesiące idą do grudnia.
    ostatni = 12
    if kpir_model.czy_remanent_istnieje(conn, rok, "koncowy"):
        ostatni = int(kpir_zamkniecie_roku.miesiac_koncowy_roku(conn, rok)[5:7])
    return {
        deklaracja.forma_w_okresie(conn, f"{rok:04d}-{m:02d}", od_dzialalnosci)
        for m in range(poczatek.month, ostatni + 1)
    }


def wylicz(
    conn: sqlite3.Connection,
    rok: int,
    *,
    od_dzialalnosci: date | None = None,
    data_zakonczenia: date | None = None,
) -> DaneRoczneP36:
    """Liczy komplet danych do PIT-36 za `rok` — WYŁĄCZNIE dla roku, w
    którym CAŁY okres (od miesiąca startowego księgi do grudnia) ma formę
    'skala'. Wymaga:

    1. modułu stawek dla `rok` (`podatki.stawki.pobierz_modul_stawek`,
       rozstrzygane PRZED czymkolwiek innym — `podatki.brak_stawek_dla_roku`
       zanim ruszy choćby odczyt remanentów);
    2. KOMPLETNEGO roku (`kpir_zamkniecie_roku.waliduj_kompletnosc_roku`
       — oba remanenty I każdy miesiąc formalnie zamknięty; patrz
       docstring modułu, sekcja "Kompletność roku");
    3. jednolitej formy 'skala' przez cały rok (`RokOFormieNiejednolitej
       Error` inaczej — patrz docstring modułu, punkt 2).

    `data_zakonczenia` z configu przechodzi przez `kpir.zamkniecie_roku.koniec_dzialalnosci`, który dokłada koniec
    z wpisu przekształcenia i odmawia, gdy oba źródła dają różne dni. Ten sam koniec idzie do przebiegu i do składki."""
    modul = stawki.pobierz_modul_stawek(rok)
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)

    formy = formy_wystepujace_w_roku(conn, rok, od_dzialalnosci=od_dzialalnosci)
    if formy != {"skala"}:
        raise PodatkiError(
            f"Rok {rok} obejmuje formę/formy opodatkowania {sorted(formy)!r}, "
            "nie wyłącznie 'skala' — PIT-36 dla roku o mieszanej formie (albo "
            "formie innej niż skala) wymagałby złożenia go z zeznań za "
            "poszczególne fragmenty roku, czego ten silnik jeszcze nie liczy.", kod="podatki.rok_o_formie_niejednolitej"
        )

    # Składnik z PIT-11 (skala łączna): odmowa, gdy wpis ma stratę albo gdy
    # przy zbiegu tytułów brakuje umowy o pracę. Przed odczytem remanentów,
    # żeby odmowa o brakującym dochodzie nie zależała od KPiR.
    skladnik = pit37.skladnik_skali(conn, rok)

    remanent_poczatkowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "poczatkowy")
    remanent_koncowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "koncowy")
    assert remanent_poczatkowy is not None and remanent_koncowy is not None, (
        "waliduj_kompletnosc_roku wyżej już to zagwarantował"
    )

    przychod_roczny = kpir_zamkniecie_roku.suma_przychodu_rok(conn, rok)
    koszty_roczne = kpir_zamkniecie_roku.suma_kosztow_rok(conn, rok)
    korekta_remanentowa = remanent_koncowy - remanent_poczatkowy
    dochod_roczny = kpir_zamkniecie_roku.dochod_roczny(conn, rok)

    miesiac_startowy = kpir_zamkniecie_roku.miesiac_startowy_roku(conn, rok)
    # Przebieg idzie do miesiąca remanentu końcowego, nie do grudnia: w roku zamkniętym wcześniej
    # miesiące po zamknięciu nie mają okresu ubezpieczenia (C070#5). Nazwa `wynik_grudzien` zostaje dla
    # zmiennej używanej niżej, a znaczy wynik na koniec roku z KPiR.
    miesiac_koncowy = kpir_zamkniecie_roku.miesiac_koncowy_roku(conn, rok)
    # Koniec działalności z tej samej funkcji co zaliczka miesięczna: bez daty w configu i przy wpisie
    # przekształcenia to dzień przed wpisem. Surowe `data_zakonczenia` (None) dawałoby składkę za cały
    # ostatni miesiąc, której zaliczka już nie liczy.
    koniec_dzialalnosci = kpir_zamkniecie_roku.koniec_dzialalnosci(conn, data_zakonczenia)
    wynik_grudzien = deklaracja.wylicz_narastajaco(
        conn,
        miesiac_startowy,
        miesiac_koncowy,
        rok=rok,
        od_dzialalnosci=od_dzialalnosci,
        koniec_przebiegu=True,
        data_zakonczenia=koniec_dzialalnosci,
        wplaty_do=deklaracja.wplaty_do_konca_dzialalnosci(conn, koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci),
    )

    # Sanity (nie test, asercja architektoniczna): przychód i koszty z sum SQL
    # (kpir.zamkniecie_roku) muszą się zgadzać z akumulacją miesiąc po miesiącu
    # (podatki.deklaracja). Dochodu narastająco nie porównujemy wprost: przebieg
    # miesięczny odejmuje już składki społeczne z kartoteki, więc dochód miesięczny
    # jest pomniejszony o nie, a dochód roczny z KPiR nie.
    assert przychod_roczny == wynik_grudzien.przychod_narastajaco, (
        f"Rozjazd przychodu: kpir.zamkniecie_roku={przychod_roczny} vs "
        f"podatki.deklaracja narastająco={wynik_grudzien.przychod_narastajaco}"
    )
    assert koszty_roczne == wynik_grudzien.koszty_narastajaco, (
        f"Rozjazd kosztów: kpir.zamkniecie_roku={koszty_roczne} vs "
        f"podatki.deklaracja narastająco={wynik_grudzien.koszty_narastajaco}"
    )

    # Progi skali czytane na ten sam dzień, na który `wylicz_narastajaco`
    # czyta je dla grudnia tego roku (`pierwszy_dzien_docelowy` wewnątrz
    # tamtej funkcji = 1. dzień grudnia) — inny dzień odczytu dałby dwie
    # różne wersje tych samych reguł w jednym zeznaniu, gdyby akurat na
    # przełomie roku obowiązywała zmiana progów.
    dzien_odczytu_progow = date(rok, 12, 1)
    stawka_i = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_I, dzien_odczytu_progow)
    stawka_ii = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_II, dzien_odczytu_progow)
    prog = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_PROG, dzien_odczytu_progow)
    kwota_zmniejszajaca = rejestr_regul.wartosc(
        rejestr_regul.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, dzien_odczytu_progow
    )

    # Zaokrąglenie do pełnych złotych PRZED zastosowaniem progów (art. 63
    # Ordynacji podatkowej: "podstawy opodatkowania [...] zaokrągla się
    # do pełnych złotych") — ten sam moment zaokrąglenia co w
    # `pit36l_roczny.wylicz`. BEZ odliczenia składki zdrowotnej (punkt 1
    # docstringu modułu — Polski Ład, od 2022 r., dotyczy skali).
    # Strata z lat ubiegłych obniża dochód roku ze źródła (art. 9 ust. 3). Kwota
    # już jest sprawdzona przez `straty.odliczone_w_roku`: w całości wobec ksiąg
    # i limitów, a suma nie przekracza dochodu roku.
    strata_odliczona = straty.odliczone_w_roku(conn, rok)
    odliczenie_skladek_spolecznych = skladki_spoleczne.odliczenie_zaplacone_w_roku(
        conn,
        rok=rok,
        miesiac_startowy=miesiac_startowy,
        miesiac_koncowy=miesiac_koncowy,
        data_zakonczenia=koniec_dzialalnosci,
    )
    # Dochód z działalności do wydruku (nie mniej niż zero, strata nie kompensuje pracy).
    dochod_dzialalnosci = max(dochod_roczny - odliczenie_skladek_spolecznych, Decimal("0"))
    # Składki społeczne odejmuje się od SUMY dochodów z działalności i PIT-11 (art. 9 ust. 1a i art. 26
    # ust. 1 pkt 2 lit. a ustawy o PIT), a nie od samej działalności: nadwyżka składek nad dochodem z
    # działalności obniża dochód z PIT-11. Dochód z działalności przed składkami nie jest mniejszy od zera.
    # Podstawę zaokrągla się RAZ na sumie (art. 63 § 1 Ordynacji), nie osobno dla każdego źródła.
    suma_po_skladkach = max(
        max(dochod_roczny, Decimal("0")) + skladnik.podstawa - odliczenie_skladek_spolecznych,
        Decimal("0"),
    )
    podstawa_przed_strata = obliczenia.podstawa_skali(suma_po_skladkach)
    podstawa_opodatkowania = obliczenia.podstawa_skali(suma_po_skladkach - strata_odliczona)
    # Ta sama funkcja, którą `wylicz_narastajaco` woła dla zaliczki
    # miesiąc po miesiącu — tu wywołana RAZ, na podstawie już
    # skorygowanej remanentowo, zamiast na dochodzie narastająco
    # nieskorygowanym. Jedno źródło wzoru skali, nie druga kopia progów.
    podatek_nalezny_roczny = obliczenia.zaliczka_narastajaco_calkowita_skala(
        podstawa_opodatkowania,
        stawka_i=stawka_i,
        stawka_ii=stawka_ii,
        prog=prog,
        kwota_zmniejszajaca_roczna=kwota_zmniejszajaca,
    )

    # Suma zaliczek NALEŻNYCH za rok (art. 44 ust. 3 pkt 3 ustawy o PIT), nie
    # podatek narastająco: przy miesiącu ze stratą te dwie wielkości różnią się.
    # Zaliczka za niepełny kwartał kończący się przy końcu działalności (koniec_przebiegu wyżej) już jest w sumie
    # narastającej; drugie dodanie dublowałoby ją w należnych.
    zaliczki_nalezne_rocznie = wynik_grudzien.zaliczki_nalezne_narastajaco
    # Wpłaty do 31.12 tego roku, także po zakończeniu działalności (art. 44 ust. 6 i art. 30c ust. 2 ustawy o PIT).
    zaliczki_zaplacone_rocznie = wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok, do_miesiaca=f"{rok}-12"
    )
    skladka_zdrowotna_zaplacona_w_roku = wplaty.suma_zaplacona_do_miesiaca(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        rok=rok,
        do_miesiaca=f"{rok}-12",
        forma="skala",
    )
    kwota_do_doplaty = (
        podatek_nalezny_roczny - zaliczki_zaplacone_rocznie - skladnik.zaliczki
    )

    return DaneRoczneP36(
        rok=rok,
        przychod_roczny=przychod_roczny,
        koszty_roczne=koszty_roczne,
        remanent_poczatkowy=remanent_poczatkowy,
        remanent_koncowy=remanent_koncowy,
        korekta_remanentowa=korekta_remanentowa,
        dochod_roczny=dochod_roczny,
        odliczenie_skladek_spolecznych=odliczenie_skladek_spolecznych,
        dochod_dzialalnosci=dochod_dzialalnosci,
        podstawa_przed_strata=podstawa_przed_strata,
        strata_odliczona=strata_odliczona,
        podstawa_opodatkowania=podstawa_opodatkowania,
        podatek_nalezny_roczny=podatek_nalezny_roczny,
        zaliczki_nalezne_rocznie=zaliczki_nalezne_rocznie,
        zaliczki_zaplacone_rocznie=zaliczki_zaplacone_rocznie,
        skladka_zdrowotna_zaplacona_w_roku=skladka_zdrowotna_zaplacona_w_roku,
        podstawa_z_pracy=skladnik.podstawa,
        zaliczki_z_pracy=skladnik.zaliczki,
        kwota_do_doplaty=kwota_do_doplaty,
    )


def formatuj_wydruk(dane: DaneRoczneP36) -> str:
    """Wydruk czytelny dla człowieka — dane do PRZEPISANIA do PIT-36 +
    PIT/B w e-Deklaracje/e-US (program NIE wysyła zeznania samodzielnie —
    ten sam zastrzeżony wzorzec co `pit36l_roczny.formatuj_wydruk`).
    Formatowanie osobno od wyliczenia, zgodnie z tą samą zasadą."""
    kierunek = "DOPŁATA do urzędu" if dane.kwota_do_doplaty >= 0 else "NADPŁATA (zwrot)"
    kwota_kierunku = abs(dane.kwota_do_doplaty)
    zdanie_o_zaliczkach = (
        straty.ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE + "\n\n" if dane.strata_odliczona != 0 else ""
    )
    # Dochód z działalności na wydruku to zero przy stracie, więc kwotę straty pokazuje
    # osobny wiersz i zdanie o ewidencji strat, a nie sam dochód roczny.
    wiersz_straty = (
        f"| Strata roku z działalności (numeru pozycji wzoru PIT-36 program nie zna) | {-dane.dochod_roczny} zł |\n"
        if dane.dochod_roczny < 0
        else ""
    )
    zdanie_o_stracie = (
        f"Strata roku nie obniża dochodu tego roku. Wpisz ją do ewidencji strat po zamknięciu roku "
        f"(`straty z-ksiag --rok-powstania {dane.rok}`). Najwyższą kwotę odliczenia w kolejnych "
        "latach podaje `straty maks`, a odliczenie wpisuje `straty odlicz`.\n\n"
        if dane.dochod_roczny < 0
        else ""
    )

    return f"""# Dane do PIT-36 + PIT/B za rok {dane.rok}

Dokument roboczy wygenerowany programem. Program NIE wysyła zeznania do
urzędu — poniższe kwoty służą do ręcznego przepisania w e-Deklaracje
albo e-Urzędzie Skarbowym.

## Ustalenie dochodu rocznego (PIT/B)

| Pozycja | Kwota |
|---|---|
| Przychód roczny | {dane.przychod_roczny} zł |
| Koszty uzyskania przychodu roczne (kol. 12+13+16 KPIR) | {dane.koszty_roczne} zł |
| Remanent początkowy roku | {dane.remanent_poczatkowy} zł |
| Remanent końcowy roku (spis na 31.12) | {dane.remanent_koncowy} zł |
| Korekta remanentowa (art. 24 ust. 2 ustawy o PIT) | {dane.korekta_remanentowa:+} zł |
| **Dochód roczny (po korekcie remanentowej)** | **{dane.dochod_roczny} zł** |

## Podatek (PIT-36, skala podatkowa)

Składka zdrowotna NIE pomniejsza tej podstawy — od 2022 r. (Polski Ład)
odliczenie składki zdrowotnej dotyczy wyłącznie podatku liniowego (art.
30c ust. 2 ustawy o PIT), nie skali.

| Pozycja | Kwota |
|---|---|
| Odliczenie składek społecznych zapłaconych w roku (art. 26 ust. 1 pkt 2 lit. a) | {dane.odliczenie_skladek_spolecznych} zł |
| Dochód z działalności po składkach społecznych (nie mniej niż zero) | {dane.dochod_dzialalnosci} zł |
{wiersz_straty}| Dochód ze stosunku pracy z PIT-11 po składkach (art. 27 ust. 1) | {dane.podstawa_z_pracy} zł |
| Podstawa przed odliczeniem straty (zaokrąglona do pełnych zł) | {dane.podstawa_przed_strata} zł |
| Strata z lat ubiegłych odliczona (art. 9 ust. 3) | {dane.strata_odliczona} zł |
| Podstawa opodatkowania (suma zaokrąglona do pełnych zł) | {dane.podstawa_opodatkowania} zł |
| **Podatek należny roczny** | **{dane.podatek_nalezny_roczny} zł** |
| Zaliczki należne za rok (narastająco) | {dane.zaliczki_nalezne_rocznie} zł |
| Zaliczki ZAPŁACONE za okresy roku (ewidencja wpłat) | {dane.zaliczki_zaplacone_rocznie} zł |
| Zaliczki pobrane przez płatników z PIT-11 | {dane.zaliczki_z_pracy} zł |
| **{kierunek}** | **{kwota_kierunku} zł** |

## Zastrzeżenie

Wydruk nie uwzględnia ulg (na dzieci, IKZE, darowizn, internetu) ani wspólnego rozliczenia
z małżonkiem, także wtedy, gdy są wpisane w programie. Kwoty z tego wydruku nie są zeznaniem z ulgami:
przy ulgach zeznanie wylicza `podatki pit36-xml`, a te kwoty nie nadają się do przepisania.

Kwoty policzone z zapisów KPIR zamkniętych do dnia wygenerowania tego
pliku i z remanentu końcowego zapisanego dla roku {dane.rok}. Dochód ze
stosunku pracy pochodzi z informacji PIT-11 wpisanych w programie
(`pit37 informacja-dodaj`); program ich nie sprawdza u płatnika. Zaliczki
zapłacone pochodzą z ewidencji wpłat — program zna
wyłącznie wpłaty tam wpisane, nie pobiera salda z e-US ani stanu
mikrorachunku podatkowego.

{zdanie_o_stracie}{zdanie_o_zaliczkach}Zaliczki liczą się PER OKRES, nie kasowo: zaliczka za grudzień, płatna
do 20 stycznia, należy do TEGO roku — tak samo jak w rozliczeniu
liniowca (PIT-36L).
"""
