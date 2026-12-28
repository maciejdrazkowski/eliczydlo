"""Dane do PIT-36L za rok podatkowy — zadanie: dochód roczny z
korektą o różnicę remanentów, zapłacona składka zdrowotna, zaliczki
zapłacone narastająco, kwota do dopłaty albo zwrotu.

`podatki` jest czystym konsumentem ("podatki [...]
Zależy od: core, kpir (odczyt)") — ten moduł woła WYŁĄCZNIE funkcje
odczytowe `kpir.zamkniecie_roku` (`dochod_roczny`, `wartosc_remanentu`,
`miesiac_startowy_roku`) i `podatki.deklaracja.wylicz_narastajaco`
— nigdy nie księguje ani nie zamyka
niczego samodzielnie. Zamknięcie roku (`kpir.zamkniecie_roku.zamknij_
rok`) jest osobną, świadomą operacją wołaną z CLI, nie efektem ubocznym
liczenia danych do PIT-36L (dane te ma sens liczyć/podglądać także PRZED
formalnym zamknięciem roku).

USTALENIE ZNAKU KOREKTY REMANENTOWEJ — zweryfikowane wprost z art. 24
ust. 2 ustawy o PIT, wyprowadzone i przetestowane (oba znaki) w
`kpir.zamkniecie_roku.dochod_roczny` (docstring tamtego modułu cytuje
przepis). Ten moduł tylko WOŁA tamtą funkcję — jedno źródło prawdy dla
wzoru, żeby dochód roczny w PIT-36L i P_4 w JPK_PKPiR (`jpk/pkpir.py`,
który czyta tę samą funkcję) nigdy się nie rozjechały.

Rozróżnienie zaliczek od dochodu rocznego: zaliczki miesięczne na PIT-36L
liczone są narastająco BEZ korekty remanentowej (art. 44 ustawy o PIT —
korekta remanentowa dotyczy wyłącznie DOCHODU ROCZNEGO w zeznaniu, art.
24 ust. 2, nie podstawy zaliczek w trakcie roku) — to jest już tak
zaimplementowane w `podatki.deklaracja.wylicz_narastajaco`, ten
moduł tego nie zmienia, tylko czyta wynik dla grudnia jako sumę zaliczek
zapłaconych w całym roku.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import deklaracja, obliczenia, pit36_roczny, pit36_ulgi, skladki_spoleczne, stawki, straty, wplaty, zaliczki_sposob


@dataclass(frozen=True)
class DaneRoczneP36L:
    rok: int
    przychod_roczny: Decimal
    koszty_roczne: Decimal
    remanent_poczatkowy: Decimal
    remanent_koncowy: Decimal
    korekta_remanentowa: Decimal
    dochod_roczny: Decimal
    #: Składki społeczne właściciela zapłacone w roku (kasowo). Odejmują się od
    #: dochodu PRZED składką zdrowotną i stratą (art. 26 ust. 1 pkt 2 lit. a i
    #: art. 30c ust. 2 pkt 1 ustawy o PIT).
    odliczenie_skladek_spolecznych: Decimal
    #: Składka NALEŻNA za miesiące roku KALENDARZOWEGO, wyliczona z księgi
    #: — do porównania z tym, co faktycznie zapłacono. Do zeznania NIE
    #: wchodzi.
    #:
    #: NIE JEST to suma z rocznego rozliczenia składki zdrowotnej wobec
    #: ZUS i nie wolno jej tam użyć: tamto porównanie idzie po roku
    #: SKŁADKOWYM (1 lutego – 31 stycznia, art. 81 ust. 2i/2j u.ś.o.z.), a
    #: ta suma obejmuje styczeń tego roku — należący jeszcze do
    #: poprzedniego roku składkowego — i nie obejmuje stycznia roku
    #: następnego, który do rozliczanego roku składkowego należy. Od
    #: rozliczenia rocznego składki jest `podatki.skladka_roczna`.
    skladka_zdrowotna_roczna: Decimal
    #: Składka faktycznie ZAPŁACONA w roku (rejestr `podatki.wplaty`,
    #: liczona kasowo wg dnia obciążenia rachunku). To ona wchodzi do
    #: odliczenia — art. 30c ust. 2 ustawy o PIT.
    skladka_zdrowotna_zaplacona_w_roku: Decimal
    odliczenie_skladki_zdrowotnej: Decimal
    #: Dochód z działalności PO odliczeniu składki zdrowotnej, NIE zaokrąglony
    #: i nie mniej niż zero. Danina solidarnościowa dodaje do niego dochód z
    #: PIT-11 i zaokrągla sumę raz (art. 63 Ordynacji podatkowej).
    dochod_po_odliczeniu: Decimal
    #: Podstawa PRZED odliczeniem straty z lat ubiegłych (dochód minus składka
    #: zdrowotna, zaokrąglona do pełnych złotych). To podstawa daniny
    #: solidarnościowej za rok 2026, bo art. 30h ust. 2 w brzmieniu z Dz.U. 2026
    #: poz. 592 nie wymienia straty z art. 9.
    podstawa_przed_strata: Decimal
    #: Strata z lat ubiegłych odliczona w tym roku (art. 9 ust. 3), 0.00 gdy brak.
    strata_odliczona: Decimal
    #: Podstawa liniowa = dochód z działalności po składce zdrowotnej, w pełnych
    #: złotych. Dochodu ze stosunku pracy z PIT-11 TU NIE MA: PIT-36L (wzór
    #: PIT-36L(21) i broszura za 2025 r.) nie ma pozycji na dochód z umowy o pracę,
    #: więc go nie łączy. Opodatkowany skalą dochód z pracy jest poza tym wzorem.
    podstawa_opodatkowania: Decimal
    podatek_nalezny_roczny: Decimal
    #: Zaliczki NALEŻNE za rok, narastająco z księgi.
    zaliczki_nalezne_rocznie: Decimal
    #: Zaliczki faktycznie ZAPŁACONE za okresy tego roku (rejestr
    #: `podatki.wplaty`, liczone per OKRES — zaliczka za grudzień płatna
    #: do 20 stycznia należy do rozliczenia roku, którego dotyczy).
    #: To ona odejmuje się od podatku należnego.
    zaliczki_zaplacone_rocznie: Decimal
    kwota_do_doplaty: Decimal  # > 0: dopłata do US; < 0: nadpłata (zwrot)

    @property
    def kierunek_rozliczenia(self) -> str:
        """"DOPŁATA" / "NADPŁATA (zwrot)" — pochodna znaku `kwota_do_
        doplaty`, wydzielona jako właściwość, żeby GUI nie
        musiało interpretować znaku samo (GUI podaje/
        odbiera napisy albo gotowe struktury, nigdy nie liczy). Ten sam
        podział znaku, jaki `formatuj_wydruk` niżej już stosuje dla CLI."""
        return "DOPŁATA" if self.kwota_do_doplaty >= 0 else "NADPŁATA (zwrot)"

    @property
    def kwota_rozliczenia(self) -> Decimal:
        """Wartość bezwzględna `kwota_do_doplaty` — do pokazania razem z
        `kierunek_rozliczenia` (znak jest już wyrażony słownie w
        kierunku, nie trzeba go powtarzać minusem w kwocie)."""
        return abs(self.kwota_do_doplaty)


def wymagaj_bez_ulg(conn: sqlite3.Connection, rok: int) -> None:
    """PIT-36L nie odlicza wpłat na IKZE (art. 26 ust. 1 pkt 2b ustawy o PIT) ani darowizny na kształcenie zawodowe
    (art. 26 ust. 1 pkt 9 lit. d). Wpis takiej ulgi za `rok` to odmowa, a nie cichy pominięty odliczenie, bo zeznanie
    wyszłoby z zawyżonym podatkiem. Wołający sprawdza to przed `wylicz`, tak samo w oknie, na stronie i w CLI."""
    ulgi = pit36_ulgi.wczytaj(conn, rok)
    if ulgi.ikze:
        raise PodatkiError(
            f"Za {rok} wpisano wpłaty na IKZE, a PIT-36L tej ulgi nie odlicza (art. 26 ust. 1 pkt 2b ustawy o PIT). "
            "Rozlicz ją poza programem albo usuń wpis poleceniem `podatki pit36-ulgi usun --rok "
            f"{rok} --rodzaj ikze --id N` (N z `pokaz`).",
            kod="podatki.pit36l_ulgi",
        )
    if any(d.rodzaj == "ksztalcenia" for d in ulgi.darowizny):
        raise PodatkiError(
            f"Za {rok} wpisano darowiznę na kształcenie zawodowe, a PIT-36L jej nie odlicza (art. 26 ust. 1 pkt 9 lit. d "
            "ustawy o PIT). Rozlicz ją poza programem albo usuń wpis poleceniem `podatki pit36-ulgi usun --rok "
            f"{rok} --rodzaj darowizna --id N` (N z `pokaz`).",
            kod="podatki.pit36l_ulgi",
        )


def _zaliczka_kwartalna_po_koncu(
    conn: sqlite3.Connection,
    rok: int,
    *,
    koniec_dzialalnosci: date | None,
    od_dzialalnosci: date | None,
) -> Decimal:
    """Zaliczka za kwartał, którego miesiąc 3 wypada po końcu działalności (art. 44 ust. 3g i 3h ustawy o PIT).
    Przebieg roczny kończy się przy końcu, więc ta zaliczka nie jest w `wynik_grudzien`, a musi być w należnych,
    żeby zgadzała się z zapłaconymi (rozliczenie per okres). Poza tym przypadkiem zero."""
    if koniec_dzialalnosci is None or koniec_dzialalnosci.year != rok:
        return Decimal("0")
    miesiac = zaliczki_sposob.miesiac_3_kwartalu(koniec_dzialalnosci)
    if not deklaracja.kwartal_platny_po_koncu(
        conn, miesiac, koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci
    ):
        return Decimal("0")
    wynik = deklaracja.wylicz_miesiac_zaliczki(
        conn,
        f"{rok}-01",
        miesiac,
        od_dzialalnosci=od_dzialalnosci,
        koniec_dzialalnosci=koniec_dzialalnosci,
    )
    return wynik.zaliczka_biezaca


def wylicz(
    conn: sqlite3.Connection,
    rok: int,
    *,
    od_dzialalnosci: date | None = None,
    data_zakonczenia: date | None = None,
) -> DaneRoczneP36L:
    """Liczy komplet danych do PIT-36L za `rok`. Wymaga zapisanych obu
    remanentów (poczatkowy, koncowy) dla `rok` I każdego miesiąca roku
    FORMALNIE ZAMKNIĘTEGO (`kpir_zamkniecie_roku.waliduj_kompletnosc_roku`
    — patrz jej docstring) — ale NIE wymaga formalnego zamknięcia ROKU
    (`zamknij_rok`, z pieczęcią i hashem): dane mają sens jako podgląd
    przed zamknięciem, dopóki księga za każdy miesiąc jest już zamknięta.

    NAPRAWIONE (ten sam defekt co `podatki.pit36_roczny`
     już unikał od początku): do tego dnia funkcja sprawdzała
    WYŁĄCZNIE oba remanenty, nie sprawdzała, czy każdy miesiąc jest
    zamknięty — rok z zapomnianym, niezamkniętym miesiącem przechodził
    jako kompletny i liczył podatek od niepełnej podstawy, cicho. Miesiąc
    bez wpisów, ale też bez zamknięcia, nie jest miesiącem z zerowym
    dochodem — jest miesiącem, o którym program niczego nie wie.

    Stawki są rozstrzygane PRZED jakimkolwiek liczeniem przez
    `podatki.stawki.pobierz_modul_stawek(rok)` — brak modułu stawek dla
    `rok` podnosi `podatki.brak_stawek_dla_roku` tu, zanim ruszy choćby odczyt
    remanentów. Nigdy cichy powrót do stawek innego roku.

    NAPRAWIONE (ten sam kształt braku co wyżej):
    do tego dnia funkcja nie sprawdzała w ogóle, czy 'rok' ma jedną
    formę opodatkowania — rok, w którym forma zmieniła się w trakcie
    (np. 'skala' styczeń-czerwiec, 'liniowy' lipiec-grudzień) liczył
    się w całości płaską stawką liniowca, cicho, także za miesiące,
    które faktycznie były na skali. Ten sam wzorzec bramki co
    `pit36_roczny.wylicz`/`skladka_roczna.wylicz`/`danina_solidarnosciowa
    .wylicz` (te trzy już odmawiały) — ten moduł był jedynym z czterech
    rocznych funkcji w 'podatki/' bez niej. Wymaga jednolitej formy
    'liniowy' przez cały rok (`podatki.rok_o_formie_niejednolitej` inaczej,
    wspólny wyjątek z `pit36_roczny` — nie nowy typ dla tego samego
    pytania)."""
    modul = stawki.pobierz_modul_stawek(rok)
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)

    formy = pit36_roczny.formy_wystepujace_w_roku(conn, rok, od_dzialalnosci=od_dzialalnosci)
    if formy != {"liniowy"}:
        segmenty: list[str] = []
        forma_segmentu: str | None = None
        poczatek_segmentu = ""
        poprzedni_miesiac = ""
        for m in kpir_zamkniecie_roku.miesiace_do_zamkniecia(conn, rok):
            f = deklaracja.forma_w_okresie(conn, m)
            if f != forma_segmentu:
                if forma_segmentu is not None:
                    segmenty.append(
                        f"{poczatek_segmentu} – {poprzedni_miesiac}: {forma_segmentu!r}"
                    )
                forma_segmentu = f
                poczatek_segmentu = m
            poprzedni_miesiac = m
        segmenty.append(f"{poczatek_segmentu} – {poprzedni_miesiac}: {forma_segmentu!r}")
        raise PodatkiError(
            f"Rok {rok} obejmuje formę/formy opodatkowania {sorted(formy)!r} "
            f"({'; '.join(segmenty)}), nie wyłącznie 'liniowy' — PIT-36L "
            "dla roku o mieszanej formie (albo formie innej niż liniowy) "
            "wymagałby złożenia go z zeznań za poszczególne fragmenty "
            "roku, czego ten silnik jeszcze nie liczy.", kod="podatki.rok_o_formie_niejednolitej"
        )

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
    # Przebieg do miesiąca remanentu końcowego, nie do grudnia (C070#5, jak w `pit36_roczny`).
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

    # Składki społeczne zapłacone w roku odejmują się od dochodu przed składką
    # zdrowotną i przed stratą (art. 26 ust. 1 pkt 2 lit. a, art. 30c ust. 2 pkt 1).
    odliczenie_skladek_spolecznych = skladki_spoleczne.odliczenie_zaplacone_w_roku(
        conn,
        rok=rok,
        miesiac_startowy=miesiac_startowy,
        miesiac_koncowy=miesiac_koncowy,
        data_zakonczenia=koniec_dzialalnosci,
    )
    dochod_po_skladkach = dochod_roczny - odliczenie_skladek_spolecznych

    skladka_zdrowotna_roczna = wynik_grudzien.skladka_zdrowotna_narastajaco
    # Odliczeniu podlega składka ZAPŁACONA, nie należna (art. 30c ust. 2
    # ustawy o PIT), wpłacona do 31.12 tego roku, także po zakończeniu działalności (przebieg
    # kończy się miesiącem remanentu, wpłaty nie). Wpłata z stycznia następnego roku wchodzi
    # w zeznanie za rok następny, bo liczy się dzień wpłaty (`suma_zaplacona_do_miesiaca`).
    skladka_zaplacona = wplaty.suma_zaplacona_do_miesiaca(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        rok=rok,
        do_miesiaca=f"{rok}-12",
        forma="liniowy",
    )
    odliczenie = obliczenia.odliczenie_skladki_zdrowotnej(
        skladka_zaplacona, limit_roczny=modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    )

    # Dochód po odliczeniu składki, NIE zaokrąglony: danina solidarnościowa
    # dodaje do niego składnik z PIT-11 i zaokrągla sumę raz.
    dochod_po_odliczeniu = obliczenia.dochod_po_odliczeniu_skladki(
        dochod_po_skladkach,
        skladka_zaplacona,
        limit_roczny=modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    # Zaokrąglenia zeznania rocznego (art. 63 § 1 Ordynacji podatkowej) idą
    # tymi samymi funkcjami co zaliczka miesięczna: `podstawa_zaliczki`
    # zaokrągla podstawę, `podatek_liniowy` podatek od niej. Drugiej kopii
    # tej arytmetyki w tym module nie ma, żeby roczny PIT-36L i miesięczny
    # silnik nie mogły dać różnych kwot.
    # Strata z lat ubiegłych obniża dochód roku ze źródła (art. 9 ust. 3); liniowy
    # podatek liczy się od podstawy po stracie (art. 30c ust. 2 odsyła do art. 9
    # ust. 2–3b). Kwota jest już sprawdzona przez `straty.odliczone_w_roku`: wobec
    # ksiąg, limitów i dochodu roku.
    strata_odliczona = straty.odliczone_w_roku(conn, rok)
    podstawa_przed_strata = obliczenia.podstawa_zaliczki(
        dochod_po_skladkach,
        skladka_zaplacona,
        limit_roczny=modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    podstawa_opodatkowania = obliczenia.podstawa_zaliczki(
        dochod_po_skladkach - strata_odliczona,
        skladka_zaplacona,
        limit_roczny=modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    podatek_nalezny_roczny = obliczenia.podatek_liniowy(
        podstawa_opodatkowania, stawka_pit=modul.PIT_LINIOWY_STAWKA
    )

    # Suma zaliczek NALEŻNYCH za cały rok (art. 44 ust. 3f ustawy o PIT), nie
    # podatek narastająco: przy miesiącu ze stratą te dwie wielkości różnią się.
    zaliczki_nalezne_rocznie = wynik_grudzien.zaliczki_nalezne_narastajaco + _zaliczka_kwartalna_po_koncu(
        conn, rok, koniec_dzialalnosci=koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci
    )
    # Od podatku odejmują się zaliczki FAKTYCZNIE wpłacone, nie należne —
    # inaczej zeznanie pokazywałoby zerową dopłatę komuś, kto przez cały
    # rok nie wpłacił ani złotówki. Zaliczki liczą się PER OKRES, nie
    # kasowo: grudniowa, płatna do 20 stycznia, należy do tego roku.
    # Zaliczki liczą się PER OKRES do 31.12 (art. 44 ust. 6): zaliczka za okres po zakończeniu
    # działalności (np. kwartał zamknięty 30.06, wpłacony w lipcu) wchodzi do rozliczenia roku.
    zaliczki_zaplacone_rocznie = wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok, do_miesiaca=f"{rok}-12"
    )
    kwota_do_doplaty = podatek_nalezny_roczny - zaliczki_zaplacone_rocznie

    return DaneRoczneP36L(
        rok=rok,
        przychod_roczny=przychod_roczny,
        koszty_roczne=koszty_roczne,
        remanent_poczatkowy=remanent_poczatkowy,
        remanent_koncowy=remanent_koncowy,
        korekta_remanentowa=korekta_remanentowa,
        dochod_roczny=dochod_roczny,
        odliczenie_skladek_spolecznych=odliczenie_skladek_spolecznych,
        skladka_zdrowotna_roczna=skladka_zdrowotna_roczna,
        skladka_zdrowotna_zaplacona_w_roku=skladka_zaplacona,
        odliczenie_skladki_zdrowotnej=odliczenie,
        dochod_po_odliczeniu=dochod_po_odliczeniu,
        podstawa_przed_strata=podstawa_przed_strata,
        strata_odliczona=strata_odliczona,
        podstawa_opodatkowania=podstawa_opodatkowania,
        podatek_nalezny_roczny=podatek_nalezny_roczny,
        zaliczki_nalezne_rocznie=zaliczki_nalezne_rocznie,
        zaliczki_zaplacone_rocznie=zaliczki_zaplacone_rocznie,
        kwota_do_doplaty=kwota_do_doplaty,
    )


def formatuj_wydruk(dane: DaneRoczneP36L) -> str:
    """Wydruk czytelny dla człowieka — dane do PRZEPISANIA do PIT-36L +
    PIT/B w e-Deklaracje/e-US (program NIE wysyła zeznania PIT
    samodzielnie). Formatowanie osobno od wyliczenia (`wylicz`), zgodnie
    z zasadą "funkcje zwracają dane (dataclass), formatowanie osobno".
    `dane.rok` ma już
    zagwarantowane istniejące stawki — `wylicz` nie zwróciłby `dane`,
    gdyby `podatki.stawki.pobierz_modul_stawek(dane.rok)` rzucił."""
    modul = stawki.pobierz_modul_stawek(dane.rok)
    kierunek = "DOPŁATA do urzędu" if dane.kwota_do_doplaty >= 0 else "NADPŁATA (zwrot)"
    kwota_kierunku = abs(dane.kwota_do_doplaty)
    zdanie_o_zaliczkach = (
        straty.ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE + "\n\n" if dane.strata_odliczona != 0 else ""
    )
    # Przy stracie dochód roczny jest ujemny, więc wiersz i zdanie pokazują kwotę straty
    # wprost i mówią, gdzie ją wpisać, zamiast zostawiać samą ujemną liczbę.
    wiersz_straty = (
        f"| Strata roku z działalności (PIT-36L poz. 31, PIT/B poz. 10, 25 i 33) | {-dane.dochod_roczny} zł |\n"
        if dane.dochod_roczny < 0
        else ""
    )
    zdanie_o_stracie = (
        f"Strata roku nie obniża dochodu tego roku. Wpisz ją do ewidencji strat po zamknięciu roku "
        f"(`straty z-ksiag --rok-powstania {dane.rok}`). Najwyższą kwotę odliczenia w kolejnych latach "
        "podaje `straty maks`, a odliczenie wpisuje `straty odlicz`.\n\n"
        if dane.dochod_roczny < 0
        else ""
    )

    return f"""# Dane do PIT-36L + PIT/B za rok {dane.rok}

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
{wiersz_straty}
## Podatek (PIT-36L, liniowy {modul.PIT_LINIOWY_STAWKA * 100}%)

| Pozycja | Kwota |
|---|---|
| Odliczenie składek społecznych zapłaconych w roku (art. 26 ust. 1 pkt 2 lit. a) | {dane.odliczenie_skladek_spolecznych} zł |
| Składka zdrowotna należna w roku | {dane.skladka_zdrowotna_roczna} zł |
| Składka zdrowotna ZAPŁACONA w roku (ewidencja wpłat, kasowo) | {dane.skladka_zdrowotna_zaplacona_w_roku} zł |
| Odliczenie składki zdrowotnej (limit roczny {modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY} zł) | {dane.odliczenie_skladki_zdrowotnej} zł |
| Podstawa przed odliczeniem straty (zaokrąglona do pełnych złotych) | {dane.podstawa_przed_strata} zł |
| Strata z lat ubiegłych odliczona (art. 9 ust. 3) | {dane.strata_odliczona} zł |
| Podstawa opodatkowania (zaokrąglona do pełnych zł) | {dane.podstawa_opodatkowania} zł |
| **Podatek należny roczny** | **{dane.podatek_nalezny_roczny} zł** |
| Zaliczki należne za rok (narastająco) | {dane.zaliczki_nalezne_rocznie} zł |
| Zaliczki ZAPŁACONE za okresy roku (ewidencja wpłat) | {dane.zaliczki_zaplacone_rocznie} zł |
| **{kierunek}** | **{kwota_kierunku} zł** |

## Zastrzeżenie

Kwoty policzone z zapisów KPIR zamkniętych do dnia wygenerowania tego
pliku i z remanentu końcowego zapisanego dla roku {dane.rok}. Kwoty
zapłacone pochodzą z ewidencji wpłat — program zna
wyłącznie wpłaty tam wpisane, nie pobiera salda z PUE ZUS ani stanu
mikrorachunku podatkowego. Zanim przepiszesz cokolwiek do zeznania,
porównaj wiersze „należna" i „ZAPŁACONA": rozbieżność znaczy albo
brakujący wpis w ewidencji, albo faktyczną zaległość.

{zdanie_o_stracie}{zdanie_o_zaliczkach}Dwie różne reguły przypisania do roku, celowo — nie pomyl ich przy
przełomie roku. Składka zdrowotna liczy się KASOWO (dzień obciążenia
rachunku), więc składka za grudzień zapłacona w styczniu odliczy się
dopiero w zeznaniu za rok następny. Zaliczki liczą się PER OKRES, więc
zaliczka za grudzień, płatna do 20 stycznia, należy do TEGO roku.
"""
