"""Rejestr reguł przepisowych z datami obowiązywania.

Do tej pory kwoty z przepisów mieszkały w plikach `stawki_{rok}.py` —
jeden plik na rok kalendarzowy. To wystarcza tylko dopóki każda reguła
zaczyna się 1 stycznia i kończy 31 grudnia, a właśnie tak NIE jest:

* minimalna składka zdrowotna obowiązuje przez **rok składkowy**, czyli
  od 1 lutego do 31 stycznia roku następnego (komunikat ZUS o podstawie
  wymiaru składki),
* stawka PIT liniowego nie zmienia się od lat i przepisywanie jej do
  kolejnego pliku co roku to kopiowanie bez powodu,
* limit odliczenia składki zdrowotnej jest ogłaszany osobno i bywa
  waloryzowany w trakcie.

Skutek starego układu jest konkretny, nie estetyczny: składka za
**styczeń 2027** liczy się kwotą z roku składkowego 2026/2027 (432,54
zł), a nie kwotą z `stawki_2027.py`. Plik-na-rok kalendarzowy albo
trzymałby tę samą liczbę w dwóch miejscach — i rozjechałby się przy
pierwszej poprawce — albo liczyłby styczeń nową kwotą, czyli źle.

Dlatego reguła ma tu DATY, nie rok. Pytanie brzmi „co obowiązywało tego
dnia", bo dokładnie takie pytanie zadaje się przy liczeniu zaliczki i
przy kontroli po latach.

Każda reguła nosi źródło z datą sprawdzenia (zasada programu). Reguła bez
źródła jest cudzą pamięcią, nie przepisem."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from eliczydlo.bledy import PodatkiError
from hashlib import sha256


#: Do czego reguła jest w ogóle brana pod uwagę. `wersja_regul`
#: odpowiada na pytanie „czym POLICZONO TEN MIESIĄC" — reguła, która w
#: miesięcznym wyliczeniu nigdy nie bierze udziału, nie ma prawa zmieniać
#: jego stempla, choćby i tak realnie „obowiązywała" tego dnia.
#:
#: `MIESIECZNY` jest wartością domyślną i obejmuje każdą regułę sprzed
#: bez wyjątku — łącznie z tymi, które mają „roczny" w samej nazwie
#: klucza (np. `SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY`,
#: `PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA`): obie naprawdę wchodzą do
#: liczenia miesięcznej zaliczki (`podatki/obliczenia.py`,
#: `podatki/deklaracja.py`), „roczny" opisuje tam tylko okres, do którego
#: odnosi się KWOTA limitu, nie zakres jej UŻYCIA. Nazwa klucza to za
#: mało, żeby o zakresie wyrokować — trzeba sprawdzić realnych wołających.
#:
#: `ROCZNY` obejmuje daninę solidarnościową: to rozliczenie z art. 30h
#: liczone od PODSTAWY ROCZNEJ (`podatki/danina_solidarnosciowa.py`), progi
#: i procenty składki zdrowotnej ryczałtu (art. 81 ust. 2e-2f), kwota przeciętnego
#: wynagrodzenia z IV kwartału, z której ta składka się liczy, oraz ewidencję
#: strat z lat ubiegłych (art. 9 ust. 3, `podatki/straty.py`). Do nich żaden
#: miesięczny moduł (`obliczenia.py`, `deklaracja.py`, `uslugi/rozliczenie.py`)
#: się nie odwołuje; gdy któryś zacznie, zakres trzeba przenieść, bo zmieni
#: to stempel miesiąca.
# `CIT` — reguła toru podatku dochodowego od osób prawnych (
# i macierzy). Trzeci zakres, a nie `MIESIECZNY`, i to
#: jest rozstrzygnięcie, nie porządkowanie: `wersja_regul` odpowiada
#: na pytanie „czym policzono TEN MIESIĄC" i jest stemplem zamknięcia
#: miesiąca KPiR (`kpir/zamkniecie.py`) oraz okresu obrotowego
#: (`ksiegi/zamkniecie.py`). Ani jedno, ani drugie zamknięcie nie liczy
#: CIT-u — zamknięcie okresu przeksięgowuje wynik RACHUNKOWY, a dochód
#: podatkowy powstaje dopiero z niego, osobno. Stawka CIT wpuszczona do
#: tamtego skrótu zmieniłaby stempel każdego miesiąca jednoosobowej
#: działalności, twierdząc, że policzono nią PIT — czyli dokładnie to
#: fałszywe zdanie, przed którym broni filtr zakresu.
#:
#: Własny stempel toru CIT liczy `wersja_regul_cit` niżej — z tych i
#: tylko tych reguł.
#:
#: `INFORMACYJNY` — reguła, z której NIC nie jest liczone i żaden
#: stempel nie zależy. Podaje liczbę do pozycji skrzynki albo na wydruk
#: (np. próg odsetek za zwłokę w ZUS na wydruku zaliczki), więc
#: wpuszczenie jej do `MIESIECZNY` zmieniałoby stempel każdego
#: zamkniętego miesiąca bez jednej zmienionej kwoty; nie jest też
#: rozliczeniem rocznym ani torem CIT. Okna ROKU KALENDARZOWEGO (od
#: 1 stycznia do 31 grudnia), bo o tym, czy kwota „obowiązuje" w danym
#: roku, rozstrzyga rok podatkowy, nie rok składkowy.
ZAKRES_INFORMACYJNY = "informacyjny"
#: `WEZWANIA` — reguła czytana przy odsetkach od zaległości i przy wezwaniu do
#: zapłaty (`faktury.wezwanie`). Okna są obwieszczeniami M.P. (półrocznymi albo od dnia ogłoszenia),
#: więc roku kalendarzowego nie da się mieć kompletnego w grudniu poprzedzającym.
#: Dlatego reguła nie wchodzi do inwentarza gotowości roku (`inwentarz`).
#: Kompletności pilnuje `obowiazujaca`: dzień bez obwieszczenia to odmowa
#: `PodatkiError`, nigdy stara stawka. Poza stemplem `wersja_regul` (filtr
#: `zakres ==`), więc żadna kwota podatkowa i żaden stempel miesiąca nie
#: zależy od odsetek za opóźnienie w transakcjach handlowych.
ZAKRES_WEZWANIA = "wezwania"
#: Przeciętne wynagrodzenie ogłaszane przez GUS w obwieszczeniach po kwartale albo po roku (PFRON, ZFŚS).
#: Wartość za rok kalendarzowy pojawia się dopiero po jego zakończeniu, więc rok w grudniu poprzedzającym
#: nie da się mieć kompletnym. Brak wartości program zgłasza w czasie wyliczenia (odmowa), nie w gotowości roku.
ZAKRES_OBWIESZCZENIA = "obwieszczenia"
ZAKRES_MIESIECZNY = "miesieczny"
ZAKRES_ROCZNY = "roczny"
#: Reguła historyczna: kwota z przepisu, który przestał obowiązywać, a z którego program czyta tylko jedną funkcję
#: (art. 83 ust. 2b ustawy o świadczeniach: zaliczka PIT w brzmieniu z 31.12.2021; ulga internetowa po 31.12.2027).
#: Poza stemplami miesiąca i roku. Inwentarz gotowości roku ją wymienia, ale nie liczy jako braku: przepis się nie
#: zmienia, a brak wartości po końcu jego okresu nie jest brakiem przepisu (`StanKlucza.historyczna`).
ZAKRES_HISTORYCZNY = "historyczny"
ZAKRES_CIT = "cit"
#: Estoński CIT (ryczałt od dochodów spółek): osobny zakres, bo jego stawki nie wchodzą do stempla CIT.
ZAKRES_CIT_ESTONSKI = "cit_estonski"
#: Terminy zgłoszeń (zmiana danych w CEIDG i NIP-8), a nie kwoty podatku: poza
#: stemplem `wersja_regul`, bo żaden podatek od nich nie zależy.
ZAKRES_TERMINY = "terminy"
#: `VAT`: stawki podatku od towarów i usług (art. 146ef ust. 1 ustawy o VAT,
#: okres warunku obronnego). Osobny zakres, nie `MIESIECZNY`: dopisanie
#: stawki nie może zmienić stempla zamkniętego miesiąca, dopóki żaden miesięczny
#: moduł jej nie liczy. Faktury czytają stawkę na dzień P_6 przy wystawieniu i
#: zapisują kwotę VAT w pozycji faktury, więc zamknięty miesiąc nie przelicza
#: podatku z reguły. Dlatego stempel miesiąca zostaje bez tego zakresu.
ZAKRES_VAT = "vat"
#: Zryczałtowany podatek przy wypłacie (dywidenda, zaliczka, odsetki od pożyczki wspólnika):
#: liczony przy wypłacie, a nie w miesięcznym stemplu, więc nowa stawka nie zmienia stempla
#: zamkniętego miesiąca. Osobny zakres jak `ZAKRES_VAT`.
ZAKRES_WYPLATY = "wyplaty"

#: `MALY_PODATNIK`: progi małego podatnika (PIT i VAT). Nie kwota podatku, tylko
#: odmowa albo dopuszczenie sposobu rozliczenia: zaliczki kwartalne i JPK_V7K.
#: Próg nie zmienia ani jednej kwoty wyliczonego miesiąca, więc nie wchodzi do
#: `wersja_regul`. Wejście do stempla zamkniętego miesiąca dopisałoby do skrótu
#: klucz, który dla większości podatników nie ma żadnego znaczenia.
ZAKRES_MALY_PODATNIK = "maly_podatnik"
#: `AMORTYZACJA`: współczynniki i rok zmiany stawek amortyzacyjnych na rok (art. 22i ust. 2 i 9
#: ustawy o PIT, art. 16i ust. 2 i 9 ustawy o CIT). Osobny zakres z tego samego powodu co `VAT`:
#: dopisanie tych wartości nie może zmienić stempla zamkniętego miesiąca.
ZAKRES_AMORTYZACJA = "amortyzacja"
#: `PLACE`: wartości modułu płac, które program czyta przy liczeniu zasiłków (ustawa zasiłkowa i wypadkowa),
#: ekwiwalentu za urlop, PPK, granicy wieku studenta i progu ubezpieczonych wypadkowego. Osobny zakres, nie
#: `MIESIECZNY`: moduł płac nie wchodzi do stempla `wersja_regul`, więc dopisanie tych wartości nie zmienia
#: stempla zamkniętego miesiąca. Nie jest to `ROCZNY`, bo zasiłek liczy się miesięcznie w liście płac.
ZAKRES_PLACE = "place"


@dataclass(frozen=True)
class Podstawa:
    """Miejsce w akcie, z którego bierze się wartość reguły.

    `eli` to identyfikator aktu w ELI, `DU/rok/poz` albo `MP/rok/poz`.
    Zawsze akt bazowy albo akt z wartością (obwieszczenie, rozporządzenie,
    ustawa budżetowa), nigdy tekst jednolity: `t.j.` zmienia się co rok,
    a nowelizacja zostaje w `zrodlo` reguły.

    `jednostka` to jedno miejsce w akcie, zapisane tak:

    * `art. 27 ust. 1`, `art. 4 pkt 1 lit. a`, `art. 18c ust. 7`:
      artykuł z numerem i literą, po nim opcjonalnie `ust.`, `pkt`
      (numer z literą) albo `lit.` (jedna litera),
    * `§ 6 ust. 2`, `§ 1`: paragraf rozporządzenia, po nim opcjonalnie `ust.`,
    * `pkt 2`: punkt obwieszczenia, który ma numerowane punkty,
    * `zał. 1`: załącznik nr 1 do ustawy o PIT (Wykaz stawek amortyzacyjnych),
    * `poz. 1098`: obwieszczenie bez numerowanych punktów, wskazane przez
      pozycję w Monitorze Polskim; podstawę prawną takiego obwieszczenia
      podaje osobna `Podstawa` z artykułem ustawy.

    Części oddziela się pojedynczą spacją, bez „i" i bez zakresów. Kilka
    miejsc w akcie to kilka `Podstawa`. Format pilnuje
    `tests/test_podatki_rejestr_regul.py`.
    """

    eli: str
    jednostka: str


@dataclass(frozen=True)
class Regula:
    """Jedna kwota albo stawka z przepisu, ważna w konkretnym oknie dat."""

    klucz: str
    wartosc: Decimal
    obowiazuje_od: date
    #: `None` znaczy „do odwołania" — reguła nie ma jeszcze końca.
    #: To NIE to samo co „na pewno nigdy się nie skończy".
    obowiazuje_do: date | None
    zrodlo: str
    #: Akty, z których bierze się wartość. Brak wartości domyślnej: reguła
    #: bez podstawy nie jest przepisem. Kilka aktów jest dozwolone, np. akt
    #: bazowy i ustawa budżetowa dla tej samej stawki.
    podstawy: tuple[Podstawa, ...]
    #: Czy reguła bierze udział w miesięcznym stemplu `wersja_regul`.
    #: Domyślnie TAK dla każdej reguły — patrz komentarz przy
    #: `ZAKRES_MIESIECZNY`/`ZAKRES_ROCZNY` wyżej, gdzie jest uzasadnienie.
    zakres: str = ZAKRES_MIESIECZNY

    def obowiazuje(self, dzien: date) -> bool:
        if dzien < self.obowiazuje_od:
            return False
        return self.obowiazuje_do is None or dzien <= self.obowiazuje_do

    @property
    def opis_okresu(self) -> str:
        koniec = self.obowiazuje_do.isoformat() if self.obowiazuje_do else "do odwołania"
        return f"{self.obowiazuje_od.isoformat()} – {koniec}"


#: Klucze reguł. Stałe, nie napisy w wywołaniach — literówka w kluczu ma
#: się kończyć błędem importu, a nie cichym `podatki.brak_reguly` w dniu
#: liczenia zaliczki.
PIT_LINIOWY_STAWKA = "pit_liniowy_stawka"
PCC_UMOWA_SPOLKI_STAWKA = "pcc_umowa_spolki_stawka"
PCC_RUCHOMOSCI_STAWKA = "pcc_ruchomosci_stawka"
PCC_RUCHOMOSCI_PROG_ZWOLNIENIA = "pcc_ruchomosci_prog_zwolnienia"
PCC_POZYCZKA_STAWKA = "pcc_pozyczka_stawka"
PCC_POZYCZKA_PROG_ZWOLNIENIA = "pcc_pozyczka_prog_zwolnienia"
DYWIDENDA_PIT_STAWKA = "dywidenda_pit_stawka"
ODSETKI_POZYCZKA_PIT_STAWKA = "odsetki_pozyczka_pit_stawka"
#: Zlecenie i dzieło wypłacane nierezydentowi przez spółkę: ryczałt bez kosztów (art. 29 ust. 1 pkt 1 PIT).
ART29_RYCZALT_NIEREZYDENT_STAWKA = "art29_ryczalt_nierezydent_stawka"
#: Estoński CIT: stawka ryczałtu od podzielonego zysku i ukrytych zysków (art. 28o ust. 1).
CIT_EST_STAWKA_MALY = "cit_est_stawka_maly"
CIT_EST_STAWKA_POZOSTALY = "cit_est_stawka_pozostaly"
#: Udział ryczałtu od zysku podzielonego, o który pomniejsza się PIT wspólnika (art. 30a ust. 19).
PIT_EST_POMNIEJSZENIE_MALY = "pit_est_pomniejszenie_maly"
PIT_EST_POMNIEJSZENIE_POZOSTALY = "pit_est_pomniejszenie_pozostaly"
SKLADKA_ZDROWOTNA_STAWKA = "skladka_zdrowotna_stawka"
SKLADKA_ZDROWOTNA_STAWKA_OGOLNA = "skladka_zdrowotna_stawka_ogolna"
SKLADKA_ZDROWOTNA_MINIMUM = "skladka_zdrowotna_minimum"
PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ = "podstawa_minimalna_skladki_zdrowotnej"
#: Minimalne wynagrodzenie za pracę w roku kalendarzowym (art. 2 ust. 4
#: ustawy o minimalnym wynagrodzeniu za pracę: obwieszczenie; art. 2 ust. 5:
#: rozporządzenie Rady Ministrów, gdy brak uzgodnienia). Kwota zmienia się
#: od 1 stycznia, a przy wskaźniku cen co najmniej 105 % także od 1 lipca
#: (art. 3 tej ustawy). Używa jej m.in. próg odsetek za zwłokę w ZUS
#: (art. 23 ust. 1a ustawy o systemie ubezpieczeń społecznych, 1% tej kwoty).
#: Nie wolno go czytać z `PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ`: tamta
#: obowiązuje w roku składkowym od lutego do stycznia i służy kwocie
#: składki.
MINIMALNE_WYNAGRODZENIE = "minimalne_wynagrodzenie"
#: Minimalna stawka godzinowa umowy zlecenia w roku kalendarzowym (art. 8a ust. 1
#: ustawy o minimalnym wynagrodzeniu za pracę, wartość z rozporządzenia RM o
#: minimalnym wynagrodzeniu na dany rok, § 2). Wynagrodzenie za każdą godzinę
#: zlecenia nie może być niższe od niej, więc program czyta ją przy każdej
#: pozycji zlecenia.
MINIMALNA_STAWKA_GODZINOWA = "minimalna_stawka_godzinowa"
SWIADCZENIE_RODZICIELSKIE_MIESIECZNE = "swiadczenie_rodzicielskie_miesieczne"
SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY = "skladka_zdrowotna_limit_odliczenia_roczny"
#: Składka zdrowotna ryczałtu, art. 81 ust. 2e i 2f ustawy o świadczeniach.
#: Progi przychodów narastająco od 1 stycznia i procent przeciętnego
#: wynagrodzenia dla trzech przedziałów.
RYCZALT_ZDROWOTNA_PROG_NISKI = "ryczalt_zdrowotna_prog_niski"
RYCZALT_ZDROWOTNA_PROG_WYSOKI = "ryczalt_zdrowotna_prog_wysoki"
RYCZALT_ZDROWOTNA_PROCENT_NISKI = "ryczalt_zdrowotna_procent_niski"
RYCZALT_ZDROWOTNA_PROCENT_SREDNI = "ryczalt_zdrowotna_procent_sredni"
#: Procent przeciętnego wynagrodzenia, od którego liczy się składkę zdrowotną wspólnika
#: jedynego w spółce z o.o. (art. 81 ust. 2za): 100 %.
ZDROWOTNA_WSPOLNIKA_PROCENT_PRZECIETNEGO = "zdrowotna_wspolnika_procent_przecietnego"
RYCZALT_ZDROWOTNA_PROCENT_WYSOKI = "ryczalt_zdrowotna_procent_wysoki"
#: Udział składek zdrowotnych zapłaconych w roku, o który przychód ryczałtu może być pomniejszony (art. 11 ust. 1a).
RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL = "ryczalt_zdrowotna_odliczenie_udzial"
#: Przeciętne miesięczne wynagrodzenie w sektorze przedsiębiorstw z IV kwartału roku poprzedniego
#: (art. 5 pkt 31 ustawy o świadczeniach), z którego liczy się podstawa tej składki za dany rok.
#: Ogłasza je GUS w Monitorze Polskim na początku roku, więc okno jest roczne.
RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW = "ryczalt_zdrowotna_przecietne_iv_kw"
ULGA_NA_START_LIMIT_MIESIECY = "ulga_na_start_limit_miesiecy"
#: Wniosek o zmianę wpisu w CEIDG w terminie 7 dni od zmiany danych, art. 15 ust. 1 pkt 1 lit. a.
#: Ten wniosek aktualizuje też dane zgłoszenia NIP (art. 9 ust. 6 pkt 2 ustawy o NIP), więc drugiego terminu nie ma.
ZMIANA_DANYCH_CEIDG_TERMIN_DNI = "zmiana_danych_ceidg_termin_dni"
#: Zgłoszenie informacji do CRBR i ich aktualizacja (art. 60 ust. 1 i 1a ustawy o przeciwdziałaniu
#: praniu pieniędzy), liczone w dniach roboczych. Liczba dni zmieniła się raz: 7 do 9.11.2022,
#: 14 od 10.11.2022, więc reguła ma dwa okna dat.
CRBR_TERMIN_DNI_ROBOCZYCH = "crbr_termin_dni_roboczych"

#: Dni terminów podatkowych i składkowych (ZAKRES_TERMINY): dzień miesiąca albo liczba dni,
#: od której zależy termin. Terminarz czyta wartość na pierwszy dzień okresu, za który termin
#: (`terminarz.model.dzien_terminu`), więc zmiana przepisu zmienia termin bez zmiany kodu.
DRA_DZIEN_POZOSTALI = "dra_dzien_pozostali"
DRA_DZIEN_OSOBY_PRAWNEJ = "dra_dzien_osoby_prawnej"
ZALICZKA_PIT_DZIEN = "zaliczka_pit_dzien"
#: Płace: wpłata na PFRON (art. 21 ust. 1 ustawy o rehabilitacji). Stawka, próg zatrudnienia,
#: wskaźnik 6 % i dzień wpłaty są w rejestrze; kwoty z komunikatów GUS o przeciętnym wynagrodzeniu
#: w kwartale (`PRZECIETNE_KWARTALNE_PFRON`) to osobny klucz z oknami dat.
PFRON_STAWKA_WPLATY = "pfron_stawka_wplaty"
PFRON_PROG_ZATRUDNIENIA = "pfron_prog_zatrudnienia"
PFRON_WSKAZNIK_ZATRUDNIENIA = "pfron_wskaznik_zatrudnienia"
PFRON_DZIEN_WPLATY = "pfron_dzien_wplaty"
PRZECIETNE_KWARTALNE_PFRON = "przecietne_kwartalne_pfron"
#: Płace: Zakładowy Fundusz Świadczeń Socjalnych (ustawa o ZFŚS). Próg etatów z art. 3 ust. 1,
#: odpis z art. 5 ust. 2, pierwsza rata z art. 6 ust. 2 i dwie podstawy z obwieszczenia GUS (art. 5 ust. 7).
ZFSS_PROG_ETATOW = "zfss_prog_etatow"
ZFSS_PROCENT_ODPISU = "zfss_procent_odpisu"
ZFSS_PROCENT_PIERWSZEJ_RATY = "zfss_procent_pierwszej_raty"
ZFSS_PRZECIETNE_ROK = "zfss_przecietne_rok"
ZFSS_PRZECIETNE_II_POLROCZE = "zfss_przecietne_ii_polrocze"
PIT4_DZIEN_ZALICZKI = "pit4_dzien_zaliczki"
ZALICZKA_CIT_DZIEN = "zaliczka_cit_dzien"
JPK_VAT_DZIEN = "jpk_vat_dzien"
JPK_V7K_EWIDENCJA_DZIEN = "jpk_v7k_ewidencja_dzien"
JPK_V7K_KWARTAL_DZIEN = "jpk_v7k_kwartal_dzien"
#: Termin na korektę po doręczeniu zawiadomienia z art. 200 § 3 Ordynacji (art. 81b § 1a): liczba dni od doręczenia.
KOREKTA_119G_TERMIN_DNI = "korekta_119g_termin_dni"
VAT_UE_DZIEN = "vat_ue_dzien"
ZAWIADOMIENIE_KWARTALNE_VAT_DZIEN = "zawiadomienie_kwartalne_vat_dzien"
ZAPIS_PRZYCHODU_KPIR_DZIEN = "zapis_przychodu_kpir_dzien"
WYCENA_SPISU_DNI = "wycena_spisu_dni"
PPK_WPLATY_DZIEN = "ppk_wplaty_dzien"
#: Najkrótsze zawieszenie działalności wpisane do CEIDG (art. 23 ust. 1 ustawy Prawo
#: przedsiębiorców). Wyjątek z art. 23 ust. 3 (zawieszenie obejmujące wyłącznie pełny luty)
#: nie jest osobną wartością: usługa zawieszenia liczy go z kalendarza, nie z rejestru.
ZAWIESZENIE_MINIMALNY_OKRES_DNI = "zawieszenie_minimalny_okres_dni"
#: Najdłuższe zawieszenie działalności wpisanej do KRS (art. 23 ust. 2 Prawa przedsiębiorców): 24 miesiące.
ZAWIESZENIE_KRS_MAKS_MIESIECY = "zawieszenie_krs_maks_miesiecy"
#: Termin zgłoszenia PCC i zapłaty podatku w dniach od powstania obowiązku (art. 10 ust. 1 ustawy o PCC).
PCC_ZGLOSZENIE_TERMIN_DNI = "pcc_zgloszenie_termin_dni"
#: Wiek, do którego uczeń albo student wyłączony z emerytalnego i rentowego (art. 6 ust. 4 ustawy o systemie ubezpieczeń społecznych).
ZUS_STUDENT_WIEK_DO_LAT = "zus_student_wiek_do_lat"
#: Zwolnienie JDG z przesyłania ewidencji środków trwałych i WNiP (JPK_ST) za rok, osobno dla ksiąg (art. 24a)
#: i dla ryczałtu (wykaz z art. 15 ust. 12). Wartość 1 znaczy zwolnienie za rok, 0 brak zwolnienia.
#: Okno to lata, nie dni: `zwolnienie_na_dzien` sprawdza 1 stycznia roku.
JPK_ST_PIT_ZWOLNIENIE = "jpk_st_pit_zwolnienie"
#: Zwolnienie spółki z części ksiąg w zakresie ewidencji środków trwałych i WNiP (JPK_KR_PD).
#: Ta sama konwencja wartości co `JPK_ST_PIT_ZWOLNIENIE`, a okno liczone od początku okresu
#: obrotowego. Warunek z art. 9 ust. 1d CIT nie jest tu kluczem: program go nie zna w całości.
KSIEGI_ST_CIT_ZWOLNIENIE = "ksiegi_st_cit_zwolnienie"
# Skala podatkowa (12%/32%). Cztery klucze, nie jeden, bo próg,
#: obie stawki i kwota zmniejszająca to cztery niezależne liczby, które
#: ustawa może w przyszłości zmienić osobno (tak jak już raz zmieniła
#: samą kwotę zmniejszającą, zostawiając próg i stawki bez zmian).
PIT_SKALA_STAWKA_I = "pit_skala_stawka_i"
PIT_SKALA_STAWKA_II = "pit_skala_stawka_ii"
PIT_SKALA_PROG = "pit_skala_prog"
PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA = "pit_skala_kwota_zmniejszajaca_roczna"
#: Skala PIT z 31.12.2021 (art. 27 ust. 1 w brzmieniu z obwieszczenia Marszałka Sejmu z 15.06.2021, Dz.U. 2021
#: poz. 1128). Osobne klucze, bo 2022 r. zmienił skalę i ich okna nie mogą się zlewać. Czyta je tylko
#: `zaliczka_art_83` w `place/obliczenia.py`.
PIT2021_STAWKA_I = "pit2021_stawka_i"
PIT2021_STAWKA_II = "pit2021_stawka_ii"
PIT2021_PROG = "pit2021_prog"
#: Kwota zmniejszająca podatek w zaliczkach (art. 27 ust. 1b pkt 1): 525,12 zł rocznie, czyli 1/12 miesięcznie
#: z art. 32 ust. 3 dla pracownika z oświadczeniem PIT-2.
PIT2021_KWOTA_ZMNIEJSZAJACA_ROCZNA = "pit2021_kwota_zmniejszajaca_roczna"
#: Koszty uzyskania przychodu na liście płac — stałe kwoty miesięczne
#: (art. 22 ust. 2 ustawy o PIT: podstawowe 250 zł przy jednym stosunku
#: pracy, podwyższone 300 zł przy dojeździe) i procent dla zlecenia
#: (art. 22 ust. 9 pkt 4: 20% przychodu pomniejszonego o składki społeczne).
#: Wynagrodzenie z art. 13 pkt 7 (powołanie) ma koszt z ust. 2 pkt 1
#: przez odesłanie w ust. 9 pkt 5, czyli tę samą kwotę co podstawowe.
KUP_PODSTAWOWE = "kup_podstawowe"
KUP_PODWYZSZONE = "kup_podwyzszone"
KUP_PROCENT_ZLECENIA = "kup_procent_zlecenia"
RYCZALT_ZLECENIA_STAWKA = "ryczalt_zlecenia_stawka"
RYCZALT_ZLECENIA_PROG = "ryczalt_zlecenia_prog"
PIT_ZRYCZALT_30A_STAWKA = "pit_zryczalt_30a_stawka"
ZWOLNIENIE_MLODYCH_LIMIT = "zwolnienie_mlodych_limit"
ZWOLNIENIE_MLODYCH_WIEK = "zwolnienie_mlodych_wiek"
#: Zwolnienia z art. 21 ust. 1 pkt 152–154: liczba lat z pkt 152 (od roku powrotu), liczba dzieci z pkt 153
#: i wiek z pkt 154 (60 lat kobieta, 65 mężczyzna). Limit wspólny z pkt 148 to ZWOLNIENIE_MLODYCH_LIMIT.
ZWOLNIENIE_POWROT_LAT = "zwolnienie_powrot_lat"
ZWOLNIENIE_RODZINA_DZIECI = "zwolnienie_rodzina_dzieci"
ZWOLNIENIE_EMERYT_WIEK_KOBIETA = "zwolnienie_emeryt_wiek_kobieta"
ZWOLNIENIE_EMERYT_WIEK_MEZCZYZNA = "zwolnienie_emeryt_wiek_mezczyzna"
#: Samochód służbowy do celów prywatnych (art. 12 ust. 2a pkt 1 i 2): wartość miesięczna
#: natury, zależna od mocy silnika albo napędu elektrycznego.
SAMOCHOD_PRYWATNY_DO_60KW = "samochod_prywatny_do_60kw"
SAMOCHOD_PRYWATNY_POZOSTALE = "samochod_prywatny_pozostale"
#: KUP 50% przychodu z praw autorskich (art. 22 ust. 9 pkt 3). Roczny limit tych kosztów
#: to pierwszy przedział skali (art. 22 ust. 9a), czytany z PIT_SKALA_PROG.
KUP_PROCENT_TWORCA = "kup_procent_tworca"
#: Dzielniki kwoty zmniejszającej z art. 31b ust. 1 i 3: 1/12 u jednego płatnika, 1/24 u dwóch,
#: 1/36 u trzech. Roczna kwota zmniejszająca dzielona przez dzielnik daje miesięczne pomniejszenie.
PIT2_DZIELNIK_1 = "pit2_dzielnik_1"
#: Próg dochodu u płatnika, po którym wniosek o niepobieranie zaliczek przestaje działać (art. 31c ust. 2 i 3).
WNIOSEK_31C_PROG_DOCHODU = "wniosek_31c_prog_dochodu"
PIT2_DZIELNIK_2 = "pit2_dzielnik_2"
PIT2_DZIELNIK_3 = "pit2_dzielnik_3"
#: Danina solidarnościowa — art. 30h ustawy o PIT. Dwa klucze, nie
#: jeden, z tego samego powodu co skala wyżej: próg i stawka to dwie
#: niezależne liczby, które ustawa mogłaby kiedyś zmienić osobno.
PIT_DANINA_SOLIDARNOSCIOWA_PROG = "pit_danina_solidarnosciowa_prog"
PIT_DANINA_SOLIDARNOSCIOWA_STAWKA = "pit_danina_solidarnosciowa_stawka"
#: Wynagrodzenie płatnika za terminowe wpłacanie pobranego PIT (art. 28 § 1 Ordynacji
#: podatkowej). Zakres ROCZNY: liczy je PIT-4R, miesięczne moduły nie.
PIT_WYNAGRODZENIE_PLATNIKA_STAWKA = "pit_wynagrodzenie_platnika_stawka"
#: Ewidencja strat z lat ubiegłych — art. 9 ust. 3 ustawy o PIT. Trzy klucze,
#: bo udział w roku, limit jednorazowego odliczenia i liczba lat to trzy
#: niezależne liczby tego samego ustępu. Zakres ROCZNY: liczą je wyłącznie
#: rozliczenia roczne (PIT-36, PIT-36L), nie zaliczki miesięczne.
PIT_STRATA_UDZIAL_ROCZNY = "pit_strata_udzial_roczny"
PIT_STRATA_LIMIT_JEDNORAZOWY = "pit_strata_limit_jednorazowy"
PIT_STRATA_LATA = "pit_strata_lata"
#: Limit roczny wynagrodzenia za czas choroby płatnika (art. 92 § 1 pkt 1 Kodeksu pracy): 33 dni w roku
#: kalendarzowym, a 14 dni dla pracownika, który ukończył 50 lat, w latach po roku ukończenia 50 lat (§ 5).
#: Zakres ROCZNY: limit liczy się w roku kalendarzowym, a czytają go wyłącznie listy płac.
CHOROBOWE_LIMIT_DNI = "chorobowe_limit_dni"
CHOROBOWE_LIMIT_DNI_PO_50 = "chorobowe_limit_dni_po_50"
#: Zasiłki z ubezpieczenia chorobowego i wypadkowego (ustawa zasiłkowa DU/1999/636, ustawa wypadkowa DU/2002/1673).
#: Wszystkie czyta `place/zasilki.py` na dzień zasiłku; żaden z nich nie wchodzi do stempla miesiąca KPiR.
ZASILEK_CHOROBOWY_STOPA = "zasilek_chorobowy_stopa"
ZASILEK_CHOROBOWY_STOPA_100 = "zasilek_chorobowy_stopa_100"
ZASILEK_DNI_MIESIACA_ZASILKOWEGO = "zasilek_dni_miesiaca_zasilkowego"
ZASILEK_MIESIECY_PODSTAWY = "zasilek_miesiecy_podstawy"
ZASILEK_ODLICZENIE_OD_PRZYCHODU = "zasilek_odliczenie_od_przychodu"
ZASILEK_PROG_LICZBY_UBEZPIECZONYCH = "zasilek_prog_liczby_ubezpieczonych"
ZASILEK_WYPADKOWY_STOPA = "zasilek_wypadkowy_stopa"
ZASILEK_WYNAGRODZENIE_PLATNIKA_STOPA = "zasilek_wynagrodzenie_platnika_stopa"
ZASILEK_MACIERZYNSKI_STOPA_100 = "zasilek_macierzynski_stopa_100"
ZASILEK_MACIERZYNSKI_STOPA_RODZICIELSKI = "zasilek_macierzynski_stopa_rodzicielski"
ZASILEK_MACIERZYNSKI_STOPA_ART_30A = "zasilek_macierzynski_stopa_art_30a"
ZASILEK_OPIEKUNCZY_STOPA = "zasilek_opiekunczy_stopa"
ZASILEK_TERMIN_WNIOSKU_30A_DNI = "zasilek_termin_wniosku_30a_dni"
ZASILEK_OPIEKA_LIMIT_GRUPA_A = "zasilek_opieka_limit_grupa_a"
ZASILEK_OPIEKA_LIMIT_GRUPA_B = "zasilek_opieka_limit_grupa_b"
ZASILEK_OPIEKA_LIMIT_GRUPA_C = "zasilek_opieka_limit_grupa_c"
ZASILEK_OPIEKA_LIMIT_LACZNY = "zasilek_opieka_limit_laczny"
ZASILEK_OPIEKA_LIMIT_BEZ_GRUPY_A = "zasilek_opieka_limit_bez_grupy_a"
#: Wiek chorego dziecka, przy którym wyjątek z art. 34 zdanie drugie (opieka mimo innych członków gospodarstwa) obowiązuje.
ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT = "zasilek_opieka_chore_dziecko_wiek_lat"
#: Wspólny dzielnik ekwiwalentu za urlop: § 19 ust. 2 rozporządzenia o urlopach (DU/1997/14), w każdym roku.
EKWIWALENT_DZIELNIK_WSPOLCZYNNIKA = "ekwiwalent_dzielnik_wspolczynnika"
#: Ustawa o PPK: wpłaty co 4 lata (art. 23 ust. 5 i 6), a pierwszy cykl od 1 stycznia 2023 r. (art. 144 pkt 4).
PPK_CYKL_REZYGNACJI_LAT = "ppk_cykl_rezygnacji_lat"
PPK_ROK_POCZATKU_CYKLU = "ppk_rok_poczatku_cyklu"
#: Student w ubezpieczeniu emerytalnym i rentowym do ukończenia 26 lat (art. 6 ust. 4 ustawy o systemie ubezpieczeń społecznych).
STUDENT_WIEK_DO_UKONCZENIA = "student_wiek_do_ukonczenia"
#: Próg ubezpieczonych, od którego stopę wypadkową płatnika ustala ZUS (art. 28 ust. 2 ustawy wypadkowej).
WYPADKOWA_PROG_IWA_UBEZPIECZONYCH = "wypadkowa_prog_iwa_ubezpieczonych"
#: Udział w najwyższej stopie wypadkowej dla płatnika do dziewięciu ubezpieczonych (art. 28 ust. 1 ustawy wypadkowej).
ZUS_UDZIAL_WYPADKOWEJ_DO_DZIEWIECIU = "zus_udzial_wypadkowej_do_dziewieciu"
#: Dzień miesiąca, do którego wynagrodzenie za poprzedni miesiąc wypada wypłacić (art. 85 § 2 KP).
WYNAGRODZENIE_TERMIN_WYPLATY_DNIA = "wynagrodzenie_termin_wyplaty_dnia"
#: Straty z lat ubiegłych CIT (art. 7 ust. 5): te same trzy liczby co w PIT, ale z własnym
#: przepisem, więc osobne klucze.
CIT_STRATA_UDZIAL_ROCZNY = "cit_strata_udzial_roczny"
CIT_STRATA_LIMIT_JEDNORAZOWY = "cit_strata_limit_jednorazowy"
CIT_STRATA_LATA = "cit_strata_lata"
#: Zeznanie PIT-36 (skala) za 2026: odliczenia i ulga na dzieci z załącznika PIT/O.
PIT_IKZE_LIMIT_JDG = "pit_ikze_limit_jdg"
PIT_ULGA_DZIECKO_KWOTA_1_2 = "pit_ulga_dziecko_kwota_1_2"
PIT_ULGA_DZIECKO_KWOTA_3 = "pit_ulga_dziecko_kwota_3"
PIT_ULGA_DZIECKO_KWOTA_4 = "pit_ulga_dziecko_kwota_4"
PIT_ULGA_DZIECKO_PROG_MALZENSKI = "pit_ulga_dziecko_prog_malzenski"
PIT_ULGA_DZIECKO_PROG_SAMOTNY = "pit_ulga_dziecko_prog_samotny"
PIT_INTERNET_LIMIT = "pit_internet_limit"
PIT_DAROWIZNA_PROCENT = "pit_darowizna_procent"
# CIT klasyczny (decyzja budujemy CIT
#: klasyczny, estońskiego nie). Dwie stawki, dwa klucze — to są dwie
#: niezależne liczby z dwóch punktów tego samego ustępu i ustawa
#: zmieniała już jedną bez drugiej (15% → 9% w 2019 r., przy
#: niezmienionych 19%).
#:
#: STATUS małego podatnika (art. 4a pkt 10) program NIE sprawdza: jego
#: limit dotyczy przychodu POPRZEDNIEGO roku, którego ta baza nie zna,
#: więc status wpisuje CZŁOWIEK w `profil_cit` i podaje w kolumnie
#: `podstawa`, skąd go ma.
#: LIMIT ROKU z art. 19 ust. 1 pkt 2 lit. a to co innego: program sprawdza
#: go sam, bo przychód bieżącego roku ma w księgach. Kwota w euro leży tutaj;
#: złote liczy `kursy.nbp.przelicz_euro` kursem z dnia, który wskazuje przepis.
CIT_STAWKA_PODSTAWOWA = "cit_stawka_podstawowa"
CIT_STAWKA_OBNIZONA = "cit_stawka_obnizona"
CIT_LIMIT_PRZYCHODOW_EURO = "cit_limit_przychodow_euro"
#: Progi przychodów roku poprzedniego z art. 38ae ust. 4 pkt 3 i ust. 5 (podwyższona stawka
#: CIT dla sektora paliwowo-energetycznego). Zakres CIT: liczy je tor podatku spółki, nie stempel miesiąca.
CIT_ART38AE_PROG_PRZYCHODOW_EURO = "cit_art38ae_prog_przychodow_euro"
CIT_ART38AE_PROG_GRUPY_EURO = "cit_art38ae_prog_grupy_euro"
UOR_MIKRO_AKTYWA_ZL = "uor_mikro_aktywa_zl"
UOR_MIKRO_PRZYCHODY_ZL = "uor_mikro_przychody_zl"
UOR_MIKRO_ZATRUDNIENIE = "uor_mikro_zatrudnienie"
UOR_MALA_AKTYWA_ZL = "uor_mala_aktywa_zl"
UOR_MALA_PRZYCHODY_ZL = "uor_mala_przychody_zl"
UOR_MALA_ZATRUDNIENIE = "uor_mala_zatrudnienie"
UOR_BADANIE_AKTYWA_EURO = "uor_badanie_aktywa_euro"
UOR_BADANIE_PRZYCHODY_EURO = "uor_badanie_przychody_euro"
UOR_BADANIE_ZATRUDNIENIE = "uor_badanie_zatrudnienie"
#: Zaliczka CIT, której podatek pomniejszony o wpłacone zaliczki nie przekracza tej
#: kwoty, nie musi być wpłacona (art. 25 ust. 18). Okno od 1.01.2018: ust. 18 dodała
#: ustawa z 27.10.2017 (Dz.U. 2017 poz. 2175, art. 2 pkt 28 lit. b), która wchodzi w życie tego dnia (art. 15).
CIT_PROG_NIE_WPLACANIA_ZALICZKI = "cit_prog_nie_wplacania_zaliczki"
#: Limit małego podatnika w euro dla PIT (art. 5a pkt 20) i VAT (art. 2 pkt 25 lit. a). Kwota
#: w euro idzie przez `podatki.maly_podatnik`, która przelicza ją kursem z pierwszego dnia
#: roboczego października roku poprzedzającego rok podatkowy.
MALY_PODATNIK_PIT_EURO = "maly_podatnik_pit_euro"
MALY_PODATNIK_VAT_EURO = "maly_podatnik_vat_euro"
#: Limit dla pośrednika, agenta i zleceniobiorcy z art. 2 pkt 25 lit. b (45 000 euro zamiast 2 000 000).
MALY_PODATNIK_VAT_POSREDNIK_EURO = "maly_podatnik_vat_posrednik_euro"
#: Limit kwartalnego VAT dla spółki na ryczałcie od dochodów spółek (art. 99 ust. 3 pkt 2 ustawy o VAT).
VAT_KWARTALNY_RYCZALT_SPOLKI_EURO = "vat_kwartalny_ryczalt_spolki_euro"
#: Limit zwolnienia podmiotowego z VAT — art. 113 ust. 1 ustawy o VAT.
#: Kwota z USTAWY (zmieniana nowelizacjami, nie ogłaszana co roku
#: rozporządzeniem), więc okna mają końce rokolarne tylko po to, żeby
#: grudniowa karta gotowości roku pytała o R+1 i nikt nie wciągnął
#: starej kwoty w nowy rok bez sprawdzenia Dziennika Ustaw. Liczbę tę
#: czyta wyłącznie licznik pozycji skrzynki (`uslugi.zwolnienie_vat`)
#: i pozycja skrzynki (`uslugi.skrzynka`), więc zakres INFORMACYJNY:
#: żadna kwota podatkowa i żaden stempel nie zależą od tej reguły.
LIMIT_ZWOLNIENIA_VAT_ART113 = "limit_zwolnienia_vat_art113"
#: Roczny obrót na terytorium UE, którego przekroczenie kończy zwolnienie SME (art. 113b ust. 1 w zw.
#: z art. 113a ust. 1 pkt 1). Liczy się w euro, a obrót w złotych przelicza kursem euro z tabeli NBP.
SME_LIMIT_OBROTU_UE = "sme_limit_obrotu_ue"
#: Dni robocze na informację kwartalną po przekroczeniu limitu SME (art. 113b ust. 17).
SME_DNI_INFORMACJI_PO_PRZEKROCZENIU = "sme_dni_informacji_po_przekroczeniu"
#: Próg procedury OSS dla sprzedaży na odległość do konsumentów w innych państwach UE
#: (art. 22a ust. 1 pkt 3 i art. 28k ust. 2 pkt 3 ustawy o VAT), w euro. Próg liczy się w
#: roku bieżącym i poprzednim osobno; kwota w euro jest tu do opisu, liczy się równowartość w złotych.
OSS_PROG_SPRZEDAZY_EUR = "oss_prog_sprzedazy_eur"
#: Ten sam próg w złotych dla podatnika z siedzibą w kraju (art. 22a ust. 1 pkt 3, art. 28k ust. 2 pkt 3).
#: Kwota z USTAWY; program porównuje z nią sumę netto w złotych (faktury w euro po kursie NBP z faktury).
OSS_PROG_SPRZEDAZY_PLN = "oss_prog_sprzedazy_pln"
#: Stawki VAT z art. 146ef ust. 1 pkt 1 i 2 ustawy o VAT: 23 % i 8 % w okresie
#: warunku obronnego. Dwa klucze, bo to dwa punkty tego ustępu. Koniec okresu
#: ustala obwieszczenie z ust. 2, które w rejestrze nie jest zapisane, więc
#: reguła nie ma daty końca i liczy się do odwołania.
VAT_STAWKA_PODSTAWOWA = "vat_stawka_podstawowa"
VAT_STAWKA_OBNIZONA_8 = "vat_stawka_obnizona_8"
#: Stawka 5 % dla towarów z załącznika nr 10 (art. 41 ust. 2a): stała, bez okresu przejściowego.
VAT_STAWKA_OBNIZONA_5 = "vat_stawka_obnizona_5"
#: Stawka zryczałtowanego zwrotu podatku przy nabyciu produktów rolnych od rolnika ryczałtowego
#: (art. 115 ust. 2, art. 116 ust. 2 pkt 9 i 10 ustawy o VAT). Zakres VAT: ta sama podstawa co
#: stawki z art. 146ef, a przy wystawieniu faktury VAT RR czytana na dzień nabycia.
VAT_ZWROT_ROLNIK_STAWKA = "vat_zwrot_rolnik_stawka"
VAT_LATA_KOREKTY_SRODKA = "vat_lata_korekty_srodka"
VAT_LATA_KOREKTY_NIERUCHOMOSCI = "vat_lata_korekty_nieruchomosci"
VAT_MIESIECY_KOREKTY_7C = "vat_miesiecy_korekty_7c"
#: Art. 90 ust. 10 pkt 1 i 2: progi proporcji, przy których podatnik może przyjąć 100 % albo 0 %.
VAT_PROG_PROPORCJI_100 = "vat_prog_proporcji_100"
VAT_PROG_PROPORCJI_0 = "vat_prog_proporcji_0"
VAT_PROG_NIEODLICZONEGO_UST10 = "vat_prog_nieodliczonego_ust10"
VAT_PROG_OBROTU_UST8 = "vat_prog_obrotu_ust8"
VAT_UDZIAL_POJAZDU_MIESZANEGO = "vat_udzial_pojazdu_mieszanego"
VAT_PROG_KORYGOWANIA_SRODKA = "vat_prog_korygowania_srodka"
VAT_MIESIECY_KOREKTY_POJAZDU = "vat_miesiecy_korekty_pojazdu"
VAT_PROG_POJAZDU_UST6 = "vat_prog_pojazdu_ust6"
VAT_MIESIECY_POJAZDU_UST6 = "vat_miesiecy_pojazdu_ust6"
VAT_DNI_ULGI_ZLE_DLUGI = "vat_dni_ulgi_zle_dlugi"
VAT_DZIEN_DEKLARACJI = "vat_dzien_deklaracji"
VAT_DNI_FAKTURY_BUDOWLANEJ = "vat_dni_faktury_budowlanej"
#: Dni od wykonania usługi albo wydania towaru, do których obowiązek przy metodzie kasowej musi
#: powstać, gdy nabywca nie jest czynnym podatnikiem VAT (art. 21 ust. 1 pkt 2 ustawy o VAT).
VAT_DNI_KASOWA_NABYWCA_NIECZYNNY = "vat_dni_kasowa_nabywca_nieczynny"
VAT_PROG_MPP_BRUTTO = "vat_prog_mpp_brutto"
VAT_MPP_NUMER_KSEF_W_KOMUNIKACIE = "vat_mpp_numer_ksef_w_komunikacie"
PRAWO_PRZEDS_PROG_TRANSAKCJI = "prawo_przedsiebiorcow_prog_transakcji"
BIALA_LISTA_DNI_ZAW_NR = "biala_lista_dni_zaw_nr"
BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT = "biala_lista_zaplata_spoza_wykazu_wyklucza_koszt"
#: Dodatkowe zobowiązanie za zapłatę poza MPP (art. 108a ust. 7 ustawy o VAT), w ułamku kwoty podatku.
VAT_ZAPLATA_POZA_MPP_STAWKA = "vat_zaplata_poza_mpp_stawka"
#: Koszt z faktury zapłaconej z pominięciem MPP (art. 22p ust. 1 pkt 3 PIT, art. 15d ust. 1 pkt 3 CIT).
MPP_ZAPLATA_POZA_MPP_WYKLUCZA_KOSZT = "mpp_zaplata_poza_mpp_wyklucza_koszt"
#: Termin naczelnika na postanowienie o przekazaniu środków z rachunku VAT (art. 108b ust. 3), dni od złożenia wniosku.
VAT_RACHUNEK_TERMIN_POSTANOWIENIA_DNI = "vat_rachunek_termin_postanowienia_dni"
#: Próg udziału zapłat MPP w podatku naliczonym, od którego nie stosuje się art. 56b OP (art. 108c ust. 2).
VAT_RACHUNEK_PROG_UDZIALU_MPP = "vat_rachunek_prog_udzialu_mpp"
#: Dzielnik we wzorze obniżenia zobowiązania przy zapłacie z rachunku VAT przed terminem (art. 108d ust. 1).
VAT_RACHUNEK_DZIELNIK_OBNIZENIA = "vat_rachunek_dzielnik_obnizenia"
#: Stawki ryczałtu od przychodów ewidencjonowanych — art. 12 ust. 1 ustawy
#: o zryczałtowanym podatku dochodowym. Jeden klucz na punkt. Stawki liczy
#: ewidencja przychodów (`podatki/ryczalt.py`), nie miesięczny stempel KPiR,
#: więc zakres INFORMACYJNY: zamknięte miesiące nie mogą zmienić stempla przez
#: dopisanie stawki, której KPiR nie używa. Punkt 1 ma dwie reguły pod tym
#: samym kluczem, rozdzielone granicą 31.12.2026/1.01.2027 (zmiana z Dz.U.
#: 2026 poz. 1585). Punktów 4 i 8 nie ma tu wcale: program je odmawia, a nie
#: nie zna ich stawki (`podatki/ryczalt.py`).
RYCZALT_STAWKA_PKT_1 = "ryczalt_stawka_pkt_1"
RYCZALT_STAWKA_PKT_2 = "ryczalt_stawka_pkt_2"
RYCZALT_STAWKA_PKT_2A = "ryczalt_stawka_pkt_2a"
RYCZALT_STAWKA_PKT_2B = "ryczalt_stawka_pkt_2b"
RYCZALT_STAWKA_PKT_3 = "ryczalt_stawka_pkt_3"
RYCZALT_STAWKA_PKT_5 = "ryczalt_stawka_pkt_5"
RYCZALT_STAWKA_PKT_6 = "ryczalt_stawka_pkt_6"
RYCZALT_STAWKA_PKT_7 = "ryczalt_stawka_pkt_7"
#: Punkt 1 lit. b art. 12 ust. 1 od 1.01.2027: najem, dzierżawa i własność intelektualna od podmiotu powiązanego.
RYCZALT_STAWKA_PKT_1B = "ryczalt_stawka_pkt_1b"
#: Punkt 4 art. 12 ust. 1: stawka do progu i od nadwyżki ponad próg, oraz od 1.01.2027 od nadwyżki dla podmiotu powiązanego.
RYCZALT_STAWKA_PKT_4_NISKA = "ryczalt_stawka_pkt_4_niska"
RYCZALT_STAWKA_PKT_4_WYSOKA = "ryczalt_stawka_pkt_4_wysoka"
RYCZALT_STAWKA_PKT_4_POWIAZANY = "ryczalt_stawka_pkt_4_powiazany"
RYCZALT_PROG_PKT_4 = "ryczalt_prog_pkt_4"

#: Odsetki ustawowe za opóźnienie w transakcjach handlowych dla
#: dłużnika, który NIE jest podmiotem publicznym będącym podmiotem
#: leczniczym — art. 4 pkt 3 lit. b ustawy o przeciwdziałaniu nadmiernym
#: opóźnieniom w transakcjach handlowych (suma stopy referencyjnej NBP
#: i dziesięciu punktów procentowych), wysokość ogłaszana co pół roku
#: obwieszczeniem Ministra w Monitorze Polskim (art. 11c tej ustawy).
#: Odmiana z podmiotem leczniczym (art. 4 pkt 3 lit. a, o osiem punktów
#: procentowych mniej) ma osobne stawki w każdym obwieszczeniu i świadomie
#: nie ma klucza: program wytwarza wezwania wierzyciela z faktur własnej
#: sprzedaży, a o tym, że dłużnikiem jest podmiot publiczny leczniczy,
#: rozstrzyga człowiek, nie odczyt faktury. Zakres `ZAKRES_WEZWANIA`: odsetki
#: wchodzą do dokumentu wezwania, a żadna kwota podatkowa i żaden stempel
#: miesiąca od nich nie zależy. Okna są PÓŁROCZNE, dokładnie jak okna
#: obwieszczeń (1 stycznia do 30 czerwca, 1 lipca do 31 grudnia). Dzień bez
#: obwieszczenia odmawia `obowiazujaca`; gotowość roku ich nie liczy.
ODSETEKI_HANDLOWE_STOPA = "odsetki_handlowe_stopa"
#: Stawka odsetek za zwłokę od zaległości podatkowych i składek (art. 56 § 1 OP,
#: obwieszczenie w M.P. z art. 56d). Czyta ją `uslugi.zaleglosci` przy odsetkach
#: od pozycji zaległości. Okno nie ma końca: stawka obowiązuje do ogłoszenia
#: następnego obwieszczenia. Art. 56c OP zmienia stawkę już od dnia zmiany stopy
#: lombardowej NBP, więc między taką zmianą a obwieszczeniem program liczy starą
#: stawkę; czujka przepisów pilnuje obwieszczeń, a nie kursu NBP.
ODSETKI_ZA_ZWLOKE_STAWKA = "odsetki_za_zwloke_stawka"
#: Obniżona stawka odsetek za zwłokę (art. 56a § 1 OP): 50 % stawki. Opłatę prolongacyjną przy odroczeniu i ratach liczy się tą stawką (art. 57 § 2 OP), a jej wysokość stawką z dnia decyzji (art. 57 § 3 OP).
ODSETKI_OBNIZONE_ULAMEK = "odsetki_obnizone_ulamek"
#: Ułamek stawki odsetek za zwłokę w przypadkach z art. 56b OP: 1,5.
ODSETKI_PODWYZSZONE_ULAMEK = "odsetki_podwyzszone_ulamek"
#: Przypadki art. 56b Ordynacji, które karta podaje w parametrze `przypadek` liczenia `podwyzszona_stawka`:
#: pkt 1 (zaniżenie ujawnione przez organ), pkt 2 (korekta po czynnościach, zawiadomieniu albo upoważnieniu),
#: pkt 3 (niezłożona deklaracja i brak zapłaty).
PRZYPADKI_ART_56B = frozenset({"ujawnione_przez_organ", "korekta", "niezlozona_deklaracja"})
#: Przypadki z progiem 25 % i pięciokrotnością minimalnego wynagrodzenia (pkt 2 i pkt 1). Przy pkt 3 progu nie ma.
PRZYPADKI_Z_PROGIEM_ART_56B = frozenset({"ujawnione_przez_organ", "korekta"})
#: Opłata operatora wyznaczonego za traktowanie przesyłki listowej jako poleconej
#: (art. 54 § 1 pkt 5 OP): odsetek nie nalicza się, jeżeli nie przekraczają jej
#: trzykrotności. Wartość z cennika usług powszechnych, nie z ustawy.
OPLATA_ZA_POLECENIE = "oplata_za_polecenie"
#: Dodatkowe zobowiązanie VAT przy zaniżeniu (art. 112b ust. 1, 2 i 2a ustawy o VAT): najwyżej 30 %, 20 % i 15 %
#: kwoty zaniżenia. Wariant zależy od tego, czy była kontrola i czy podatnik złożył korektę przed nią.
SANKCJA_VAT_PELNA = "sankcja_vat_pelna"
SANKCJA_VAT_PO_KONTROLI = "sankcja_vat_po_kontroli"
SANKCJA_VAT_CELNO_SKARBOWA = "sankcja_vat_celno_skarbowa"
#: Koszty egzekucji administracyjnej (art. 64 ustawy o postępowaniu egzekucyjnym w administracji): opłata
#: manipulacyjna przy wszczęciu egzekucji administracyjnej, opłata egzekucyjna dobrowolna (po wszczęciu, 5 %)
#: i przymusowa (10 %) oraz ich limity na jeden tytuł wykonawczy.
EGZEKUCJA_OPLATA_MANIPULACYJNA = "egzekucja_oplata_manipulacyjna"
EGZEKUCJA_OPLATA_DOBROWOLNA = "egzekucja_oplata_dobrowolna"
EGZEKUCJA_OPLATA_DOBROWOLNA_MAKS = "egzekucja_oplata_dobrowolna_maks"
EGZEKUCJA_OPLATA_PRZYMUSOWA = "egzekucja_oplata_przymusowa"
EGZEKUCJA_OPLATA_PRZYMUSOWA_MAKS = "egzekucja_oplata_przymusowa_maks"

#: Składki społeczne przedsiębiorcy — stawki składek (art. 22 ust. 1
#: u.s.u.s.), prognozowane przeciętne wynagrodzenie i roczny limit
#: 30-krotności
#: (ogłaszane co roku w Monitorze Polskim), minimalne wynagrodzenie
#: (rozporządzenie RM) i stawka wypadkowa płatnika nie zatrudniającego
#: pracowników. Progi ulg (art. 18a, art. 18c u.s.u.s.) doszły przy
#: torach, które je liczą — klucz bez wołającego do rejestru nie trafia.
#: (rozporządzenie RM — klucz `MINIMALNE_WYNAGRODZENIE` wyżej)
ZUS_PROGNOZOWANE_WYNAGRODZENIE = "zus_prognozowane_wynagrodzenie"
ZUS_KWOTA_OGRANICZENIA_ROCZNEJ = "zus_kwota_ograniczenia_rocznej"
ZUS_STAWKA_EMERYTALNA = "zus_stawka_emerytalna"
ZUS_STAWKA_RENTOWA = "zus_stawka_rentowa"
ZUS_STAWKA_CHOROBOWA = "zus_stawka_chorobowa"
ZUS_NAJWYZSZA_STOPA_WYPADKOWA = "zus_najwyzsza_stopa_wypadkowa"
#: Zakres stopy składki wypadkowej płatnika, który program przyjmuje przy wpisie (art. 22 ust. 1 pkt 4
#: ustawy o systemie ubezpieczeń społecznych).
ZUS_STOPA_WYPADKOWA_MIN = "zus_stopa_wypadkowa_min"
ZUS_STOPA_WYPADKOWA_MAX = "zus_stopa_wypadkowa_max"
#: Dolna granica podstawy preferencyjnej jako udział w minimalnym
#: wynagrodzeniu (art. 18a ust. 1 u.s.u.s.).
ZUS_PREFERENCYJNE_MINIMUM_UDZIAL = "zus_preferencyjne_minimum_udzial"
#: Podział składek społecznych między ubezpieczonego i płatnika (art. 16
#: u.s.u.s.). Sumy stawek mają klucze ZUS_STAWKA_* wyżej; tu są połowy i
#: części, z których składa się kwota za każdego ubezpieczonego na liście
# płac: emerytalne w równych częściach (ust. 1, część wspólna po pkt 12), rentowe 1,5%/6,5%
#: (ust. 1b), chorobowe w całości finansowane przez ubezpieczonego (ust. 2 —
#: kwota to stawka ZUS_STAWKA_CHOROBOWA).
ZUS_UDZIAL_EMERYTALNY_UBEZPIECZONEGO = "zus_udzial_emerytalny_ubezpieczonego"
ZUS_UDZIAL_EMERYTALNY_PLATNIKA = "zus_udzial_emerytalny_platnika"
ZUS_UDZIAL_RENTOWY_UBEZPIECZONEGO = "zus_udzial_rentowy_ubezpieczonego"
ZUS_UDZIAL_RENTOWY_PLATNIKA = "zus_udzial_rentowy_platnika"
#: Stawki składek na Fundusz Pracy (art. 259–261 ustawy o rynku pracy i
#: służbach zatrudnienia; art. 260 każe stawkę na dany rok określić
#: ustawie budżetowej) i na Fundusz Solidarnościowy (art. 4 ust. 2 ustawy
#: o Funduszu Solidarnościowym: stawka też w ustawie budżetowej; art. 5
#: ust. 2 — FP i FS liczy się ŁĄCZNIE sumą stóp i wykazuje w deklaracji
#: w jednej kwocie). Dwa klucze, bo stawki pochodzą z dwóch osobnych
#: artykułów ustawy budżetowej i mogą się zmienić jedna bez drugiej;
#: sumę liczy `podatki.skladki_spoleczne._skladka_fp_fs`. Stawki są
#: roczne: brak reguły na dany rok = brak ustawy budżetowej = kwota FP
#: nieznana (`fp_fs` None). Odmowa pada przy jej użyciu, czyli w DRA i kwocie
#: do zapłaty, a nie przy odliczeniu do PIT.
FP_STAWKA = "fp_stawka"
FS_STAWKA = "fs_stawka"
#: Składka na Fundusz Gwarantowanych Świadczeń Pracowniczych (art. 29 ust. 2
#: ustawy o ochronie roszczeń pracowniczych: wysokość określa USTAWA
#: BUDŻETOWA na dany rok). Jedna stawka dla wszystkich płatników — dawny
#: podział 0,67%/0,13%/0,10% według liczby pracowników uchylono (art. 29
#: ust. 3 uchylony). Pracownikiem w tej ustawie jest też zleceniobiorca
#: podlegający obowiązkowi ubezpieczeń emerytalnego i rentowych (art. 10),
#: więc składka idzie od każdej podstawy E/R w liście płac, nie tylko od
#: etatu; zwolnienie wiekowe 55/60 patrz art. 9b ust. 2. Na rok bez ustawy
#: budżetowej program odmawia, jak przy FP_STAWKA i FS_STAWKA.
FGSP_STAWKA = "fgsp_stawka"
#: Składka na Fundusz Emerytur Pomostowych (art. 36 ust. 1 ustawy o emeryturach pomostowych): 1,5 %
#: podstawy wymiaru składek emerytalnej i rentowej po limicie (art. 36 ust. 2-3). Płatnik finansuje ją w całości (art. 36 ust. 4).
FEP_STAWKA = "fep_stawka"
#: Roczny limit przychodu dla Małego ZUS Plus (art. 18c ust. 1 i ust. 7 u.s.u.s.),
#: proporcjonalny do dni prowadzenia działalności.
ZUS_MZP_LIMIT_ROCZNEJ_BAZY = "zus_mzp_limit_rocznej_bazy"
#: Wpłata podstawowa PPK finansowana przez podmiot zatrudniający (art. 26 ust. 1
#: ustawy o pracowniczych planach kapitałowych): 1,5% wynagrodzenia, czyli podstawy
#: wymiaru E/R (art. 2 pkt 40 tej ustawy).
PPK_WPLATA_PRACODAWCY_STAWKA = "ppk_wplata_pracodawcy_stawka"
#: Wpłata podstawowa PPK finansowana przez uczestnika (art. 27 ust. 1): 2% wynagrodzenia.
#: Obniżenie do 0,5% (art. 27 ust. 2) wymaga deklaracji, której program nie przyjmuje.
PPK_WPLATA_UCZESTNIKA_STAWKA = "ppk_wplata_uczestnika_stawka"
# --- środki trwałe: Wykaz stawek amortyzacyjnych (załącznik nr 1 do ustawy o PIT) ---
#
# Wiersz wiąże symbol KŚT ze stawką. Stawka obowiązuje wszystkie symbole pod nią w tabeli
# (komórka z rozpiętością wierszy), a ten sam symbol może mieć dwie stawki (745: 14 % i 18 %).
# Wyboru nie robi program: wołający podaje stawkę wprost, a `kpir.kst` odmawia z komunikatem.
# Wiersz z `wezszy_niz_rodzaj` obejmuje tylko część rodzaju KŚT (np. kioski w 103, garaże podziemne
# w 102): jego stawki nie wolno podać całemu rodzajowi, więc bez stawki wprost symbol jest odmową.
# Symbole, których numeracja Wykazu nie zgadza się z KŚT 2016 (110, 202, 010, 21), też są oznaczone,
# żeby cudza stawka nie poszła po cichu na inny rodzaj.
# Pary, które razem pokrywają cały rodzaj (745: 14 % i 18 %; 511: 20 % i 25 %; 581: 20 %), nie są węższe:
# ich stawki są jedynymi dla symbolu, więc to odmowa niejednoznaczna. Wiersze 2, 46, 47 są ogólne z wyjątkami
# (`reszta`): obejmują resztę rodzaju. Wyjątek wyłączony w całości (472, 473, 461) dostaje resztę z wiersza 4;
# wyjątek wyłączony tylko w części (469, 475, 479) zostaje w rodzaju ogólnym, więc resztą jest 14 % z 46 albo 47.
WYKAZ_STAWEK_OBOWIAZUJE_OD = date(2026, 1, 1)


@dataclass(frozen=True)
class WierszWykazu:
    """Jeden wiersz Wykazu rocznych stawek amortyzacyjnych (t.j. Dz.U. 2026 poz. 592,
    załącznik nr 1 do ustawy o PIT)."""

    symbol_kst: str
    stawka: Decimal
    nazwa: str
    wezszy_niz_rodzaj: bool = False
    #: Wiersz ogólny z wyjątkami (2, 46, 47): obejmuje resztę rodzaju poza wyjątkami, które mają
    #: własne wiersze. Dłuższy symbol pod nim dostaje jego stawkę; sam symbol zostaje odmową.
    reszta: bool = False
    #: Symbole wyłączone z wiersza `reszta` (tekst wykazu: "z wyjątkiem ..."). Wyłączony symbol nie dostaje
    #: stawki tego wiersza, tylko stawkę wyższego, ogólniejszego wiersza.
    wyjatki: tuple[str, ...] = ()

    @property
    def podstawa(self) -> Podstawa:
        return Podstawa("DU/1991/350", "zał. 1")


WYKAZ_STAWEK_AMORTYZACYJNYCH: tuple[WierszWykazu, ...] = (
    WierszWykazu("10", Decimal("0.025"), "Budynki niemieszkalne"),
    WierszWykazu("110", Decimal("0.025"), "Placówki opiekuńczo-wychowawcze, domy opieki społecznej bez opieki medycznej", wezszy_niz_rodzaj=True),
    WierszWykazu("121", Decimal("0.025"), "Lokale niemieszkalne"),
    WierszWykazu("102", Decimal("0.045"), "Podziemne garaże i zadaszone parkingi oraz budynki kontroli ruchu powietrznego (wieże)", wezszy_niz_rodzaj=True),
    WierszWykazu("104", Decimal("0.045"), "Zbiorniki, silosy oraz magazyny podziemne, zbiorniki i komory podziemne (z wyłączeniem budynków magazynowych i naziemnych)", wezszy_niz_rodzaj=True),
    WierszWykazu("103", Decimal("0.1"), "Kioski towarowe o kubaturze poniżej 500 m3 – trwale związane z gruntem", wezszy_niz_rodzaj=True),
    WierszWykazu("109", Decimal("0.1"), "Domki kempingowe, budynki zastępcze – trwale związane z gruntem", wezszy_niz_rodzaj=True),
    WierszWykazu("010", Decimal("0.1"), "Plantacje wikliny", wezszy_niz_rodzaj=True),
    WierszWykazu("224", Decimal("0.025"), "Budowle wodne, z wyłączeniem urządzeń melioracji wodnych, doków stałych zalądowionych, wałów i grobli", wezszy_niz_rodzaj=True),
    WierszWykazu("21", Decimal("0.025"), "Budowle sklasyfikowane jako budowle do uzdatniania wód, z wyjątkiem studni wierconych", wezszy_niz_rodzaj=True),
    WierszWykazu("290", Decimal("0.025"), "Budowle sportowe i rekreacyjne, z wyłączeniem ogrodów i parków publicznych, skwerów, ogrodów botanicznych i zoologicznych", wezszy_niz_rodzaj=True),
    WierszWykazu("291", Decimal("0.025"), "Wieże przeciwpożarowe", wezszy_niz_rodzaj=True),
    WierszWykazu("225", Decimal("0.025"), "Urządzenia melioracji wodnych podstawowych"),
    WierszWykazu("226", Decimal("0.025"), "Urządzenia melioracji wodnych szczegółowych"),
    WierszWykazu("2", Decimal("0.045"), "Obiekty inżynierii lądowej i wodnej, z wyłączeniem ogrodów i parków publicznych, skwerów, ogrodów botanicznych i zoologicznych", wezszy_niz_rodzaj=True, reszta=True),
    WierszWykazu("211", Decimal("0.1"), "Przewody sieci technologicznych wewnątrzzakładowych", wezszy_niz_rodzaj=True),
    WierszWykazu("221", Decimal("0.1"), "Urządzenia zabezpieczające ruch pociągów", wezszy_niz_rodzaj=True),
    WierszWykazu("202", Decimal("0.14"), "Wieże ekstrakcyjne", wezszy_niz_rodzaj=True),
    WierszWykazu("200", Decimal("0.2"), "Wieże wiertnicze, wieżomaszty", wezszy_niz_rodzaj=True),
    WierszWykazu("3", Decimal("0.07"), "Kotły i maszyny energetyczne"),
    WierszWykazu("322", Decimal("0.14"), "Silniki spalinowe na paliwo lekkie (niezespolone)"),
    WierszWykazu("323", Decimal("0.14"), "Silniki spalinowe na paliwo ciężkie (niezespolone)"),
    WierszWykazu("324", Decimal("0.14"), "Silniki spalinowe na paliwo gazowe (niezespolone)"),
    WierszWykazu("325", Decimal("0.14"), "Silniki powietrzne", wezszy_niz_rodzaj=True),
    WierszWykazu("343", Decimal("0.14"), "Zespoły elektroenergetyczne przenośne z silnikami spalinowymi na paliwo lekkie", wezszy_niz_rodzaj=True),
    WierszWykazu("344", Decimal("0.14"), "Zespoły elektroenergetyczne z silnikami spalinowymi na paliwo"),
    WierszWykazu("349", Decimal("0.14"), "Reaktory jądrowe"),
    WierszWykazu("431", Decimal("0.07"), "Filtry (prasy) błotniarki Cedzidła mechaniczne", wezszy_niz_rodzaj=True),
    WierszWykazu("450", Decimal("0.07"), "Piece do przerobu surowców (z wyjątkiem pieców do przerobu surowców wielokomorowych)", wezszy_niz_rodzaj=True),
    WierszWykazu("451", Decimal("0.07"), "Piece do przetwarzania paliw (z wyjątkiem pieców koksowniczych)", wezszy_niz_rodzaj=True),
    WierszWykazu("454", Decimal("0.07"), "Piece do wypalania tunelowe", wezszy_niz_rodzaj=True),
    WierszWykazu("473", Decimal("0.07"), "Aparaty bębnowe"),
    WierszWykazu("475", Decimal("0.07"), "Suszarki komorowe (z wyjątkiem suszarek z półkami obrotowymi i zgarniaczami)", wezszy_niz_rodzaj=True),
    WierszWykazu("4", Decimal("0.1"), "Maszyny, urządzenia i aparaty ogólnego zastosowania"),
    WierszWykazu("41", Decimal("0.14"), "Obrabiarki do metali"),
    WierszWykazu("44", Decimal("0.14"), "Maszyny i urządzenia do przetłaczania i sprężania cieczy i gazów"),
    WierszWykazu("46", Decimal("0.14"), "Aparaty do wymiany ciepła (z wyjątkiem wymienników przeponowych rurowych oraz chłodnic odmulin i prób kołowych rozkładni gazu)", wezszy_niz_rodzaj=True, reszta=True, wyjatki=("461",)),
    WierszWykazu("47", Decimal("0.14"), "Maszyny, urządzenia i aparaty do operacji i procesów materiałowych, w tym suszarki z półkami obrotowymi i zgarniaczami (z wyjątkiem: – kolumn, – aparatów bębnowych, – suszarek komorowych bezpółkowych, tradycyjnych, owiewnych, półkowych owiewnych, próżniowych z grzejnymi półkami, suszarek z górnym i dolnym rozpylaniem cieczy oraz suszarek z pneumatycznym rozpylaczem ciał stałych i innych suszarek, – odbieralnic hydraulicznych rozkładni gazu)", wezszy_niz_rodzaj=True, reszta=True, wyjatki=("472", "473")),
    WierszWykazu("449", Decimal("0.18"), "Urządzenia dystrybucyjne do benzyny i olejów elektryczne i przepływomierze składowe do cieczy i paliw płynnych", wezszy_niz_rodzaj=True),
    WierszWykazu("461", Decimal("0.18"), "Wymienniki płynów obiegowych przy produkcji sody", wezszy_niz_rodzaj=True),
    WierszWykazu("469", Decimal("0.18"), "Chłodnice odmulin i prób kołowych rozkładni gazu", wezszy_niz_rodzaj=True),
    WierszWykazu("472", Decimal("0.18"), "Kolumny nitracyjne i denitracyjne", wezszy_niz_rodzaj=True),
    WierszWykazu("479", Decimal("0.18"), "Odbieralnice hydrauliczne rozkładni gazu", wezszy_niz_rodzaj=True),
    WierszWykazu("481", Decimal("0.18"), "Aparaty i urządzenia do powierzchniowej obróbki metali sposobem"),
    WierszWykazu("482", Decimal("0.18"), "Aparaty i urządzenia do powierzchniowej obróbki metali sposobem"),
    WierszWykazu("484", Decimal("0.18"), "Urządzenia do spawania i napawania łukowego w ochronie gazów oraz do spawania i napawania plazmowego Wytwornice acetylenowe przenośne wysokiego ciśnienia Zgrzewarki oporowe i tarcicowe Urządzenia do metalizacji natryskowej i do natryskiwania tworzywami sztucznymi", wezszy_niz_rodzaj=True),
    WierszWykazu("486", Decimal("0.18"), "Maszyny i urządzenia do przygotowywania maszynowych"),
    WierszWykazu("488", Decimal("0.18"), "Samodzielne urządzenia do automatycznej regulacji i sterowania"),
    WierszWykazu("489", Decimal("0.18"), "Roboty przemysłowe"),
    WierszWykazu("434", Decimal("0.2"), "Maszyny do zamykania słoi Maszyny do zamykania puszek", wezszy_niz_rodzaj=True),
    WierszWykazu("461", Decimal("0.2"), "Wymienniki przeponowe rurowe sklasyfikowane jako chłodnice kwasu siarkowego", wezszy_niz_rodzaj=True),
    WierszWykazu("487", Decimal("0.3"), "Zespoły komputerowe"),
    WierszWykazu("506", Decimal("0.07"), "Aparaty do rektyfikacji powietrza", wezszy_niz_rodzaj=True),
    WierszWykazu("507", Decimal("0.07"), "Krystalizatory Komory potne", wezszy_niz_rodzaj=True),
    WierszWykazu("548", Decimal("0.07"), "Maszyny, urządzenia i aparaty do produkcji materiału zecerskiego", wezszy_niz_rodzaj=True),
    WierszWykazu("583", Decimal("0.07"), "Koparki i zwałowarki w kopalniach odkrywkowych węgla Koparki w piaskowniach przemysłu węglowego", wezszy_niz_rodzaj=True),
    WierszWykazu("512", Decimal("0.1"), "Maszyny i urządzenia do eksploatacji otworów wiertniczych"),
    WierszWykazu("513", Decimal("0.1"), "Maszyny i urządzenia do przeróbki mechanicznej rud i węgla"),
    WierszWykazu("514", Decimal("0.1"), "Maszyny i urządzenia aglomerowni"),
    WierszWykazu("520", Decimal("0.1"), "Maszyny i urządzenia dla przemysłu kamieniarskiego:"),
    WierszWykazu("523", Decimal("0.1"), "Maszyny i urządzenia dla przemysłu cementowego"),
    WierszWykazu("525", Decimal("0.1"), "Autoklawy", wezszy_niz_rodzaj=True),
    WierszWykazu("529", Decimal("0.1"), "Maszyny i urządzenia do produkcji elementów z lastriko i sztucznego kamienia", wezszy_niz_rodzaj=True),
    WierszWykazu("56", Decimal("0.1"), "Maszyny, urządzenia i aparaty dla przemysłu rolnego"),
    WierszWykazu("582", Decimal("0.1"), "Maszyny do robót drogowych: pojemniki do bitumu stalowe o pojemności powyżej 20 000 l odśnieżarki dróg, ulic i placów o mocy silników powyżej 120 KM", wezszy_niz_rodzaj=True),
    WierszWykazu("50", Decimal("0.14"), "Maszyny, urządzenia i aparaty dla przemysłu chemicznego"),
    WierszWykazu("517", Decimal("0.14"), "Maszyny i urządzenia torfiarskie"),
    WierszWykazu("52", Decimal("0.14"), "Maszyny dla przemysłu surowców mineralnych"),
    WierszWykazu("53", Decimal("0.14"), "Maszyny do produkcji wyrobów z metali i tworzyw sztucznych"),
    WierszWykazu("54", Decimal("0.14"), "Maszyny, urządzenia i aparaty do obróbki i przerobu drewna,"),
    WierszWykazu("55", Decimal("0.14"), "Maszyny i urządzenia do produkcji wyrobów włókienniczych"),
    WierszWykazu("561", Decimal("0.14"), "Maszyny, urządzenia i aparaty do produkcji napojów", wezszy_niz_rodzaj=True),
    WierszWykazu("568", Decimal("0.14"), "Maszyny, urządzenia i aparaty dla przemysłu piekarniczego (z wyjątkiem pieców ceramicznych, cyklotermicznych i specjalnych)", wezszy_niz_rodzaj=True),
    WierszWykazu("57", Decimal("0.14"), "Maszyny, urządzenia i aparaty dla przemysłu spożywczego"),
    WierszWykazu("59", Decimal("0.14"), "Maszyny, urządzenia i narzędzia rolnicze i gospodarki leśnej"),
    WierszWykazu("505", Decimal("0.18"), "Piece prażalnicze fluidezyjne", wezszy_niz_rodzaj=True),
    WierszWykazu("51", Decimal("0.18"), "Maszyny, urządzenia i aparaty wiertnicze, górnicze, gazownicze,"),
    WierszWykazu("58", Decimal("0.18"), "Maszyny do robót ziemnych, budowlanych i drogowych"),
    WierszWykazu("506", Decimal("0.2"), "Odgazowywacze", wezszy_niz_rodzaj=True),
    WierszWykazu("510", Decimal("0.2"), "Maszyny i urządzenia wiertnicze"),
    WierszWykazu("511", Decimal("0.2"), "Obudowy zmechanizowane"),
    WierszWykazu("518", Decimal("0.2"), "Aparaty i urządzenia do: pomiarów magnetycznych, pomiarów geologicznych, pomiarów sejsmicznych i radiometrycznych, elektrycznego profilowania odwiertów, karotażu gazowego, perforacji otworów wiertniczych", wezszy_niz_rodzaj=True),
    WierszWykazu("535", Decimal("0.2"), "Aparaty specjalne do wytwarzania kwasu wolframowego i maszyny do redukcyjnych, próżniowych i specjalnych wytopów metali Maszyny do produkcji węglanów i past emulsyjnych Urządzenia do produkcji półprzewodników", wezszy_niz_rodzaj=True),
    WierszWykazu("579", Decimal("0.2"), "Dystrybutory Młynki młotkowe Maszyny i urządzenia do przerobu odpadów zwierzęcych na mąkę pastewną i tłuszcze utylizacyjne Inne maszyny i urządzenia do przerobu odpadów zwierzęcych", wezszy_niz_rodzaj=True),
    WierszWykazu("580", Decimal("0.2"), "Maszyny do robót ziemnych i fundamentowych"),
    WierszWykazu("581", Decimal("0.2"), "Maszyny do robót budowlanych"),
    WierszWykazu("582", Decimal("0.2"), "Szczotki mechaniczne i osprzęt do utrzymania dróg", wezszy_niz_rodzaj=True),
    WierszWykazu("501", Decimal("0.25"), "Aparaty szklane i porcelanowe do destylacji Porcelanowe młyny kulowe", wezszy_niz_rodzaj=True),
    WierszWykazu("511", Decimal("0.25"), "Maszyny górnicze, z wyłączeniem obudów zmechanizowanych"),
    WierszWykazu("524", Decimal("0.25"), "Piece do topienia żużla wielkopiecowego i bazaltu", wezszy_niz_rodzaj=True),
    WierszWykazu("571", Decimal("0.25"), "Autoklawy do hydrolizy Neutralizatory stalowe oraz neutralizatory i hydrolizatory betonowe lub murowane", wezszy_niz_rodzaj=True),
    WierszWykazu("581", Decimal("0.25"), "Wibratory Wibromłoty oraz zacieraczki do tynku", wezszy_niz_rodzaj=True),
    WierszWykazu("600", Decimal("0.045"), "Zbiorniki naziemne ceglane", wezszy_niz_rodzaj=True),
    WierszWykazu("601", Decimal("0.045"), "Zbiorniki naziemne betonowe (z wyjątkiem wyposażonych w wykładzinę chemoodporną dla kwasu ponitracyjnego)", wezszy_niz_rodzaj=True),
    WierszWykazu("623", Decimal("0.045"), "Urządzenia telefoniczne systemów nośnych na liniach WN", wezszy_niz_rodzaj=True),
    WierszWykazu("641", Decimal("0.045"), "Wyciągi kopalniane (bez wyciągów przy głębieniu szybów)", wezszy_niz_rodzaj=True),
    WierszWykazu("648", Decimal("0.045"), "Towarowe kolejki linowe i dźwignice linowe", wezszy_niz_rodzaj=True),
    WierszWykazu("656", Decimal("0.045"), "Akumulatory hydrauliczne"),
    WierszWykazu("660", Decimal("0.045"), "Wagi pojazdowe, wagonowe i inne wbudowane"),
    WierszWykazu("6", Decimal("0.1"), "Urządzenia techniczne"),
    WierszWykazu("61", Decimal("0.18"), "Urządzenia rozdzielcze i aparatura energii elektrycznej przewoźna", wezszy_niz_rodzaj=True),
    WierszWykazu("641", Decimal("0.18"), "Dźwigniki, wciągarki i wciągniki przejezdne oraz nieprzejezdne, kołowroty, wyciągniki (z wyjątkiem kołowrotów szybowych oraz wyciągników kopalnianych łącznie z wyciągami przy głębieniu szybów, a także wyciągi kolei i kolejek linowych)", wezszy_niz_rodzaj=True),
    WierszWykazu("662", Decimal("0.18"), "Projektory przenośne 16 mm i 35 mm", wezszy_niz_rodzaj=True),
    WierszWykazu("681", Decimal("0.18"), "Kontenery"),
    WierszWykazu("629", Decimal("0.2"), "Telefony komórkowe", wezszy_niz_rodzaj=True),
    WierszWykazu("669", Decimal("0.2"), "Kasy fiskalne i rejestrujące (z wyjątkiem zaliczonych do poz. 04 – zespoły komputerowe)", wezszy_niz_rodzaj=True),
    WierszWykazu("633", Decimal("0.2"), "Baterie akumulatorów elektrycznych stacjonarnych Baterie akumulatorów elektrycznych zasadowych", wezszy_niz_rodzaj=True),
    WierszWykazu("662", Decimal("0.2"), "Ekrany kinowe", wezszy_niz_rodzaj=True),
    WierszWykazu("644", Decimal("0.2"), "Przenośniki w kopalniach i zakładach przetwórczych rud i węgla", wezszy_niz_rodzaj=True),
    WierszWykazu("664", Decimal("0.2"), "Urządzenia do przeprowadzania badań technicznych", wezszy_niz_rodzaj=True),
    WierszWykazu("644", Decimal("0.25"), "Przenośniki zgrzebłowe ciężkie i lekkie", wezszy_niz_rodzaj=True),
    WierszWykazu("70", Decimal("0.07"), "Tabor kolejowy naziemny"),
    WierszWykazu("71", Decimal("0.07"), "Tabor kolejowy podziemny"),
    WierszWykazu("72", Decimal("0.07"), "Tabor tramwajowy"),
    WierszWykazu("73", Decimal("0.07"), "Pozostały tabor szynowy naziemny"),
    WierszWykazu("77", Decimal("0.07"), "Tabor pływający"),
    WierszWykazu("700", Decimal("0.14"), "Drezyny i przyczepy do drezyn", wezszy_niz_rodzaj=True),
    WierszWykazu("710", Decimal("0.14"), "Lokomotywy akumulatorowe Lokomotywy ognioszczelne i typu „Karlik” Wozy kopalniane", wezszy_niz_rodzaj=True),
    WierszWykazu("770", Decimal("0.14"), "Kontenerowce", wezszy_niz_rodzaj=True),
    WierszWykazu("773", Decimal("0.14"), "Wodoloty", wezszy_niz_rodzaj=True),
    WierszWykazu("780", Decimal("0.14"), "Samoloty"),
    WierszWykazu("781", Decimal("0.14"), "Śmigłowce"),
    WierszWykazu("743", Decimal("0.14"), "Samochody specjalne"),
    WierszWykazu("745", Decimal("0.14"), "Trolejbusy i samochody ciężarowe o napędzie elektrycznym"),
    WierszWykazu("746", Decimal("0.14"), "Ciągniki"),
    WierszWykazu("747", Decimal("0.14"), "Naczepy i przyczepy"),
    WierszWykazu("76", Decimal("0.14"), "Pozostały tabor bezszynowy (wózki jezdniowe akumulatorowe,"),
    WierszWykazu("745", Decimal("0.18"), "Pozostałe samochody o napędzie elektrycznym"),
    WierszWykazu("783", Decimal("0.18"), "Balony"),
    WierszWykazu("789", Decimal("0.18"), "Pozostałe środki transportu lotniczego"),
    WierszWykazu("79", Decimal("0.18"), "Pozostałe środki transportu"),
    WierszWykazu("740", Decimal("0.2"), "Motocykle, przyczepy i wózki motocyklowe"),
    WierszWykazu("741", Decimal("0.2"), "Samochody osobowe"),
    WierszWykazu("742", Decimal("0.2"), "Samochody ciężarowe"),
    WierszWykazu("744", Decimal("0.2"), "Autobusy i autokary"),
    WierszWykazu("782", Decimal("0.2"), "Szybowce"),
    WierszWykazu("805", Decimal("0.1"), "Wyposażenie kin, teatrów, placówek kulturalno-oświatowych"),
    WierszWykazu("806", Decimal("0.1"), "Kioski, budki, baraki, domki kempingowe – niezwiązane trwale z gruntem", wezszy_niz_rodzaj=True),
    WierszWykazu("803", Decimal("0.14"), "Maszyny biurowe piszące, liczące i licząco-piszące Dalekopisy do maszyn matematycznych", wezszy_niz_rodzaj=True),
    WierszWykazu("8", Decimal("0.2"), "Narzędzia, przyrządy, ruchomości i wyposażenie"),
    WierszWykazu("801", Decimal("0.25"), "Elektroniczna aparatura kontrolno-pomiarowa do przeprowadzania badań laboratoryjnych", wezszy_niz_rodzaj=True),
    WierszWykazu("802", Decimal("0.25"), "Aparaty i sprzęt do hydro- i mechanoterapii", wezszy_niz_rodzaj=True),
    WierszWykazu("804", Decimal("0.25"), "Wyposażenie cyrkowe", wezszy_niz_rodzaj=True),
)

# Pozostałe liczby amortyzacji z ustawy o PIT: współczynnik degresywny, limity
# jednorazowego odpisu i limity samochodu osobowego (art. 23 ust. 1 pkt 4).
AMORT_DEGRESYWNA_WSPOLCZYNNIK = "amort_degresywna_wspolczynnik"
#: Ten sam współczynnik w CIT (art. 16k ust. 1). Osobny klucz: CIT sprawdzono wstecz do 2000 r.,
#: a PIT (art. 22k) obowiązuje od 2018 r., jak w rejestrze.
AMORT_DEGRESYWNA_WSPOLCZYNNIK_CIT = "amort_degresywna_wspolczynnik_cit"
AMORT_JEDNORAZOWY_LIMIT_EURO = "amort_jednorazowy_limit_euro"
AMORT_JEDNORAZOWY_PROG_ZL = "amort_jednorazowy_prog_zl"
#: Najkrótsze okresy amortyzacji wartości niematerialnych i prawnych (art. 22m ust. 1), w miesiącach.
WNIP_OKRES_LICENCJA_PROGRAM = "wnip_okres_licencja_program"
WNIP_OKRES_LICENCJA_FILM_EMISJA = "wnip_okres_licencja_film_emisja"
WNIP_OKRES_PRACE_ROZWOJOWE = "wnip_okres_prace_rozwojowe"
WNIP_OKRES_POZOSTALE = "wnip_okres_pozostale"
SAMOCHOD_LIMIT_KAT_A = "samochod_limit_kat_a"
SAMOCHOD_LIMIT_KAT_B = "samochod_limit_kat_b"
SAMOCHOD_LIMIT_KAT_C = "samochod_limit_kat_c"
#: Lit. c dla samochodu wprowadzonego do ewidencji przed `NOWE_LIMITY_SAMOCHODU_OD`: dotychczasowe
#: 150 000 zł (art. 30 ustawy z 2.12.2021, Dz.U. 2021 poz. 2269). Klucz wybiera się po dacie
#: wprowadzenia do ewidencji, nie po miesiącu odpisu: `kpir.srodki_trwale.klucz_limitu_kategorii`.
SAMOCHOD_LIMIT_KAT_C_PRZED_2026 = "samochod_limit_kat_c_przed_2026"
#: Data, od której obowiązują nowe limity z art. 23 ust. 1 pkt 4 lit. b i c oraz pkt 47a (art. 41 pkt 4
#: ustawy z 2.12.2021). Samochód wprowadzony wcześniej zachowuje dotychczasowe przepisy.
NOWE_LIMITY_SAMOCHODU_OD = date(2026, 1, 1)
#: Zmiana stawki amortyzacyjnej na rok (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT): pierwszy rok
#: podatkowy, w którym wolno ją zmienić, i współczynniki podwyższenia z ust. 2 pkt 1–3.
AMORT_ZMIANA_STAWKI_OD_ROKU = "amort_zmiana_stawki_od_roku"
AMORT_PODWYZSZENIE_BUDYNKI_POGORSZONE = "amort_podwyzszenie_budynki_pogorszone"
AMORT_PODWYZSZENIE_BUDYNKI_ZLE = "amort_podwyzszenie_budynki_zle"
AMORT_PODWYZSZENIE_INTENSYWNE = "amort_podwyzszenie_intensywne"
AMORT_PODWYZSZENIE_SZYBKI_POSTEP = "amort_podwyzszenie_szybki_postep"
SAMOCHOD_LIMIT_UBEZPIECZENIE = "samochod_limit_ubezpieczenie"
SAMOCHOD_UDZIAL_WYLACZONY_46A = "samochod_udzial_wylaczony_46a"
SAMOCHOD_UDZIAL_POZA_MAJATKIEM = "samochod_udzial_poza_majatkiem"
#: Limity CIT (art. 16 ust. 1 pkt 4 lit. a–c, pkt 49a i ust. 5e). Osobne klucze, bo ustawa o CIT
#: zapisuje je osobno; wartości są równe limitom PIT, ale każdy ma własną podstawę prawną.
CIT_SAMOCHOD_LIMIT_KAT_A = "cit_samochod_limit_kat_a"
CIT_SAMOCHOD_LIMIT_KAT_B = "cit_samochod_limit_kat_b"
CIT_SAMOCHOD_LIMIT_KAT_C = "cit_samochod_limit_kat_c"
#: Odpowiednik `SAMOCHOD_LIMIT_KAT_C_PRZED_2026` dla art. 16 ust. 1 pkt 4 lit. c CIT (art. 30 ustawy z 2.12.2021).
CIT_SAMOCHOD_LIMIT_KAT_C_PRZED_2026 = "cit_samochod_limit_kat_c_przed_2026"
CIT_SAMOCHOD_UDZIAL_WYLACZONY_51 = "cit_samochod_udzial_wylaczony_51"
#: Ulga na złe długi (art. 18f CIT): liczba dni od terminu płatności i okres, w którym wierzytelność można odnieść do ulgi.
CIT_ZLE_DLUGI_DNI = "cit_zle_dlugi_dni"
CIT_ZLE_DLUGI_LAT_OD_FAKTURY = "cit_zle_dlugi_lat_od_faktury"

#: Próg nadpłaty, powyżej którego korekta deklaracji składa się z pisemnym
#: uzasadnieniem przyczyn korekty (art. 81 § 2b OP). Czyta go wyłącznie
#: `podatki/korekta.py`. Zakres INFORMACYJNY: kwota decyduje o przyjęciu
#: korekty, nie wchodzi do żadnego obliczenia, więc nie zmienia stempla miesiąca.
#: Obowiązuje od 1.10.2026 (art. 35 ustawy Dz.U. 2026 poz. 846). Przed tą datą reguły
#: nie ma i `korekta.sprawdz` nie wymaga uzasadnienia, więc nie odmawia za jej brak.
KOREKTA_PROG_UZASADNIENIA = "korekta_prog_uzasadnienia"
#: Lata przedawnienia zobowiązania podatkowego, licząc od końca roku, w którym upłynął termin
#: płatności (art. 70 § 1 OP). Czyta go wyłącznie `podatki/przechowywanie.py`. Zakres
#: INFORMACYJNY: liczba nie wchodzi do żadnego podatku, więc nie zmienia stempla miesiąca.
PRZEDAWNIENIE_ZOBOWIAZANIA_LAT = "przedawnienie_zobowiazania_lat"
#: Przedawnienie należności z tytułu składek: 5 lat od dnia, w którym stały się wymagalne
#: (art. 24 ust. 4 ustawy o SUS). Liczy się od terminu, nie od końca roku jak podatek.
PRZEDAWNIENIE_SKLADEK_LAT = "przedawnienie_skladek_lat"
#: Termin zwrotu nadpłaty po skorygowaniu deklaracji po terminie: 2 miesiące od złożenia korekty
#: (art. 77 § 1 pkt 6 lit. a OP w brzmieniu z Dz.U. 2026 poz. 846). Dolnej granicy 3 miesięcy od deklaracji
#: pierwotnej dla VAT nie ma: pkt 6 odnosi ją do zeznań i deklaracji z art. 73 § 2 OP. Obowiązuje od 1.10.2026;
#: wcześniejsza korekta ma 3 miesiące od korekty (art. 22 tej ustawy), więc `nadplaty` przed tą datą tego klucza nie czyta.
ZWROT_NADPLATY_MIESIECY_KOREKTA = "zwrot_nadplaty_miesiecy_korekta"
#: 3 miesiące: termin po korekcie złożonej przed upływem terminu na deklarację (art. 77 § 2 pkt 3 OP),
#: oraz po korekcie złożonej przed 1.10.2026 także po terminie na deklarację (art. 77 § 2 pkt 3 OP, art. 22 ustawy
#: Dz.U. 2026 poz. 846).
ZWROT_NADPLATY_MIESIECY_ZLOZENIA = "zwrot_nadplaty_miesiecy_zlozenia"
#: Wniosek RZS-R o zwrot nadpłaty składki zdrowotnej (art. 81 ust. 2m–2n ustawy o świadczeniach). Wartość 1
#: znaczy, że wniosek za rok dochodu składa się według TERMINU wniosku, który wypada przed 17.09.2027; wartość 0
#: znaczy, że od tej daty zwrot idzie z urzędu i wniosku nie ma.
ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R = "zwrot_nadplaty_skladki_wniosek_rzs_r"
#: Termin zapłaty 14 dni od doręczenia decyzji ustalającej zobowiązanie (art. 47 § 1 OP). Termin raty po jej
#: niezapłaceniu nie wraca do niego dla podatków samoobliczanych: tam obowiązuje art. 47 § 3 OP (art. 49 § 2 OP).
ZAPLATA_DNI_OD_DORECZENIA = "zaplata_dni_od_doreczenia"
#: Limity prezentów o małej wartości, art. 7 ust. 4 ustawy o VAT (dokument wewnętrzny w `rejestr_vat`).
VAT_PREZENT_LIMIT_ROCZNY_EWIDENCJA = "vat_prezent_limit_roczny_ewidencja"
VAT_PREZENT_LIMIT_JEDNOSTKOWY = "vat_prezent_limit_jednostkowy"
#: Próg sprzedaży na rzecz osób fizycznych nieprowadzących działalności, od którego zwolnienie z obowiązku kas przestaje działać (rozporządzenie DU/2024/1902).
KASY_LIMIT_SPRZEDAZY_KONSUMENTOM = "kasy_limit_sprzedazy_konsumentom"
REGULY: tuple[Regula, ...] = (
    # Art. 7 ust. 4 pkt 1 ustawy o VAT (t.j. Dz.U. 2026 poz. 1263, stan prawny na 15.12.2026): prezent o małej
    # wartości przekazany na cele działalności wyłączony z art. 7 ust. 2, gdy łączna wartość prezentów tej
    # osoby w roku podatkowym, przy prowadzonej ewidencji, nie przekracza 100 zł bez podatku. Kwota bez
    # waloryzacji, więc reguła jest bezterminowa. Zakres ROCZNY: czyta ją rejestr VAT dokumentu wewnętrznego,
    # a nie miesięczny wynik KPiR, który stempluje `wersja_regul`. Zakres miesięczny zmieniłby skrót każdego
    # zamkniętego miesiąca bez jednej zmienionej kwoty KPiR.
    Regula(
        klucz=VAT_PREZENT_LIMIT_ROCZNY_EWIDENCJA,
        wartosc=Decimal("100.00"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_ROCZNY,
        zrodlo=(
            "art. 7 ust. 4 pkt 1 ustawy o VAT (t.j. Dz.U. 2026 poz. 1263): łączna wartość w roku "
            "podatkowym nieprzekraczająca 100 zł bez podatku, przy ewidencji pozwalającej ustalić "
            "tożsamość osób. Stan prawny na 15.12.2026."
        ),
        podstawy=(
            Podstawa("DU/2004/535", "art. 7 ust. 4 pkt 1"),
        ),
    ),
    # Art. 7 ust. 4 pkt 2 ustawy o VAT: prezent, którego nie ujęto w ewidencji z pkt 1, wyłączony z art. 7 ust. 2,
    # gdy jednostkowa cena nabycia (bez podatku) nie przekracza 20 zł. Kwota bez waloryzacji, reguła bezterminowa.
    # Zakres ROCZNY z tego samego powodu co próg roczny wyżej.
    Regula(
        klucz=VAT_PREZENT_LIMIT_JEDNOSTKOWY,
        wartosc=Decimal("20.00"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_ROCZNY,
        zrodlo=(
            "art. 7 ust. 4 pkt 2 ustawy o VAT (t.j. Dz.U. 2026 poz. 1263): jednostkowa cena nabycia "
            "towaru (bez podatku) nieprzekraczająca 20 zł, których przekazania nie ujęto w ewidencji. "
            "Stan prawny na 15.12.2026."
        ),
        podstawy=(
            Podstawa("DU/2004/535", "art. 7 ust. 4 pkt 2"),
        ),
    ),
    # § 3 ust. 1 pkt 1 rozporządzenia w sprawie zwolnień z obowiązku prowadzenia ewidencji sprzedaży przy
    # zastosowaniu kas rejestrujących (DU/2024/1902, w mocy od 1.01.2025): zwolnienie przysługuje, gdy wartość
    # sprzedaży na rzecz osób fizycznych nieprowadzących działalności w poprzednim roku nie przekroczyła 20 000 zł.
    # Samo zwolnienie wygasa najpóźniej 31.12.2027 (§ 3 ust. 1). Próg ma tę samą datę końcową co
    # zwolnienie, bo bramka raportu kasy sprawdza obowiązywanie reguły, a po wygaśnięciu zwolnienia
    # nie wolno zakładać, że próg obowiązuje dalej.
    # Zakres ROCZNY: próg jest porównywany z sumą roku poprzedniego, a nie z miesięcznym stemplem.
    Regula(
        klucz=KASY_LIMIT_SPRZEDAZY_KONSUMENTOM,
        wartosc=Decimal("20000.00"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zakres=ZAKRES_ROCZNY,
        zrodlo=(
            "§ 3 ust. 1 pkt 1 rozporządzenia Ministra Finansów w sprawie zwolnień z obowiązku prowadzenia "
            "ewidencji sprzedaży przy zastosowaniu kas rejestrujących (DU/2024/1902): sprzedaż na rzecz osób "
            "fizycznych nieprowadzących działalności w poprzednim roku podatkowym nieprzekraczająca 20 000 zł, "
            "nie dłużej niż do 31 grudnia 2027 r. Utrata zwolnienia po § 5 ust. 1 pkt 1 (dwa miesiące po miesiącu "
            "przekroczenia). Stan prawny sprawdzony w ELI na 2026 r.: akt zmieniający DU/2026/420 nie zmienia § 3."
        ),
        podstawy=(
            Podstawa("DU/2024/1902", "§ 3 ust. 1 pkt 1"),
            Podstawa("DU/2024/1902", "§ 5 ust. 1 pkt 1"),
        ),
    ),
    # Art. 17c ust. 5 ustawy o świadczeniach rodzinnych (t.j. Dz.U. 2026 poz. 1240, stan prawny na 5.08.2026):
    # 1000,00 zł miesięcznie, bez wskaźnika waloryzacji, więc reguła jest bezterminowa: nie wymaga wpisu na
    # każdy rok, a rok 2027 nie jest luką. Zmiana tej kwoty w ustawie wymaga ręcznego domknięcia reguły datą
    # (`StanKlucza.bezterminowa`). Dz.U. 2026 poz. 1542 wchodzi w życie 31.12.2027, ale jego art. 11 zmienia
    # tylko art. 3 pkt 1 lit. c ustawy o świadczeniach rodzinnych, nie art. 17c. Zakres ROCZNY, nie MIESIĘCZNY:
    # zasiłki ZUS płatnika nie wchodzą do stempla KPiR.
    Regula(
        klucz=SWIADCZENIE_RODZICIELSKIE_MIESIECZNE,
        wartosc=Decimal("1000.00"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 17c ust. 5 ustawy z dnia 28 listopada 2003 r. o świadczeniach rodzinnych (t.j. Dz.U. 2026 "
            "poz. 1240, stan prawny na 5.08.2026): świadczenie rodzicielskie przysługuje w wysokości 1000,00 zł "
            "miesięcznie, bez waloryzacji. Podwyższenie zasiłku macierzyńskiego do tej kwoty: art. 31 ust. 3a "
            "ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854)."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2003/2255", "art. 17c ust. 5"),
            Podstawa("DU/1999/636", "art. 31 ust. 3a"),
        ),
    ),
    Regula(
        klucz=PIT_LINIOWY_STAWKA,
        wartosc=Decimal("0.19"),
        obowiazuje_od=date(2004, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30c ust. 1 ustawy o PIT (tekst jednolity Dz.U. 2026 poz. "
            "592) — stawka 19% niezmieniona od wprowadzenia podatku "
            "liniowego. Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 30c ust. 1"),
        ),
    ),
    Regula(
        klucz=SKLADKA_ZDROWOTNA_STAWKA,
        wartosc=Decimal("0.049"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 79a ust. 1 ustawy o świadczeniach opieki zdrowotnej "
            "finansowanych ze środków publicznych (tekst jednolity Dz.U. "
            "2025 poz. 1461) — 4,9% podstawy wymiaru składki przy "
            "podatku liniowym. Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/2004/2135", "art. 79a ust. 1"),
        ),
    ),
    # Stawka OGÓLNA, nie liniowa. Nie służy do liczenia składki
    # miesięcznej liniowca (od tego jest 4,9% wyżej) — wchodzi w dwóch
    # miejscach: przy progu minimalnym (9% podstawy minimalnej daje kwotę
    # minimalnej składki) i przy MINIMALNEJ SKŁADCE ROCZNEJ w rozliczeniu
    # rocznym (art. 79a ust. 1 pkt 2: nie mniej niż 9% iloczynu liczby
    # miesięcy i minimalnego wynagrodzenia). Pomylenie jej z 4,9% zaniża
    # próg o niemal połowę.
    Regula(
        klucz=SKLADKA_ZDROWOTNA_STAWKA_OGOLNA,
        wartosc=Decimal("0.09"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 79 ust. 1 ustawy o świadczeniach opieki zdrowotnej "
            "finansowanych ze środków publicznych (tekst jednolity Dz.U. "
            "2025 poz. 1461) — składka wynosi 9% podstawy wymiaru. "
            "Stawka 9% obowiązuje od 1.01.2007: pierwotny przepis "
            "przejściowy (art. 242 ustawy z 27.08.2004, Dz.U. 2004 nr 210 "
            "poz. 2135) dawał stawki 8,25% (reszta 2004), 8,5% (2005) "
            "i 8,75% (2006). Data od 1.01.2022 to początek stanu "
            "prawnego kodowanego przez program, nie pierwsza data "
            "obowiązywania stawki; wcześniejsza data weszłaby do "
            "stempla reguł bez zmiany jakiejkolwiek liczby. "
            "Sprawdzone 06.12.2026 (t.j. i pierwotny akt)"
        ),
        podstawy=(
            Podstawa("DU/2004/2135", "art. 79 ust. 1"),
        ),
    ),
    # Rok składkowy, nie kalendarzowy — to jest ta reguła, dla której
    # cały ten rejestr powstał. Poprzedni rok składkowy jest tu ujęty
    # nie dlatego, że program liczy tamte miesiące (działalność ruszyła
    # w lipcu 2026), tylko dlatego, że rozliczenie ROCZNE przechodzi
    # pętlą po wszystkich miesiącach roku — łącznie ze styczniem, który
    # należy jeszcze do poprzedniego roku składkowego. Bez tej reguły
    # zeznanie za 2026 r. wywracałoby się na pierwszym miesiącu.
    Regula(
        klucz=SKLADKA_ZDROWOTNA_MINIMUM,
        wartosc=Decimal("314.96"),
        obowiazuje_od=date(2025, 2, 1),
        obowiazuje_do=date(2026, 1, 31),
        zrodlo=(
            "rok składkowy 01.02.2025–31.01.2026: 9% z 3 499,50 zł, czyli z "
            "75% minimalnego wynagrodzenia (4 666,00 zł — Dz.U. 2024 poz. "
            "1362 § 1). Obniżenie do 75% było przepisem JEDNORAZOWYM na ten "
            "jeden rok składkowy: art. 4 ustawy z 6.12.2024 (Dz.U. 2024 poz. "
            "1915); od 01.02.2026 wraca 100%. Kwotę potwierdza ZUS wprost "
            "(„314,96 zł za styczeń 2026 — ostatni miesiąc roku "
            "składkowego\"). POTWIERDZONE U ŹRÓDŁA 28.08.2026 — wcześniej "
            "reguła była tu oznaczona jako niepotwierdzona"
        ),
        podstawy=(
            Podstawa("DU/2024/1915", "art. 4 pkt 1 lit. a"),
            Podstawa("DU/2024/1915", "art. 4 pkt 2 lit. a"),
            Podstawa("DU/2004/2135", "art. 79a ust. 1 pkt 1"),
            Podstawa("DU/2004/2135", "art. 79 ust. 1"),
        ),
    ),
    Regula(
        klucz=SKLADKA_ZDROWOTNA_MINIMUM,
        wartosc=Decimal("432.54"),
        obowiazuje_od=date(2026, 2, 1),
        obowiazuje_do=date(2027, 1, 31),
        zrodlo=(
            "ZUS, komunikat „Informacja w sprawie podstawy wymiaru składki "
            "oraz kwoty składki na ubezpieczenie zdrowotne w 2026 r.\" — "
            "9% z 4 806,00 zł za miesiące od lutego 2026 do stycznia 2027; "
            "pobrane ze strony zus.pl 25.08.2026"
        ),
        podstawy=(
            Podstawa("DU/2004/2135", "art. 79a ust. 1 pkt 1"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2d"),
            Podstawa("DU/2004/2135", "art. 79 ust. 1"),
        ),
    ),
    Regula(
        klucz=SKLADKA_ZDROWOTNA_MINIMUM,
        wartosc=Decimal("445.50"),
        obowiazuje_od=date(2027, 2, 1),
        obowiazuje_do=date(2028, 1, 31),
        zrodlo=(
            "rok składkowy 01.02.2027–31.01.2028: 9% z 4 950,00 zł, czyli z "
            "100% minimalnego wynagrodzenia obowiązującego w pierwszym dniu "
            "roku składkowego — § 1 rozporządzenia Rady Ministrów z "
            "14.09.2026 r. w sprawie wysokości minimalnego wynagrodzenia za "
            "pracę oraz wysokości minimalnej stawki godzinowej w 2027 r. "
            "(Dz.U. 2026 poz. 1213); podstawa ustawowa: art. 79a ust. 1 pkt 1 "
            "i art. 81 ust. 2 ustawy o świadczeniach opieki zdrowotnej "
            "finansowanych ze środków publicznych (t.j. Dz.U. 2025 poz. 1461). "
            "Kwota wynika z tych dwóch aktów; komunikat ZUS na 2027 r. nie "
            "był ogłoszony 06.12.2026. Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/2004/2135", "art. 79a ust. 1 pkt 1"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2d"),
            Podstawa("DU/2004/2135", "art. 79 ust. 1"),
        ),
    ),
    # Roczna podstawa minimalna za rok składkowy 2025: 75% minimalnego wynagrodzenia, bo art. 4
    # ustawy z 6.12.2024 (Dz.U. 2024 poz. 1915) obniżył ją na ten jeden rok składkowy (pkt 1 lit. b
    # i pkt 1 lit. c: iloczyn liczby miesięcy i 75% minimalnego wynagrodzenia z pierwszego dnia roku
    # składkowego, czyli 4666 zł z Dz.U. 2024 poz. 1362 § 1). Mnożona przez miesiące roku dochodu
    # w `skladka_roczna.wylicz`: 3499,50 × 12 = 41 994,00 zł.
    Regula(
        klucz=PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
        wartosc=Decimal("3499.50"),
        obowiazuje_od=date(2025, 2, 1),
        obowiazuje_do=date(2026, 1, 31),
        zrodlo=(
            "rok składkowy 01.02.2025–31.01.2026: 75% minimalnego wynagrodzenia (4 666,00 zł, Dz.U. 2024 "
            "poz. 1362 § 1) = 3 499,50 zł; art. 4 pkt 1 lit. b i c ustawy z 6.12.2024 (Dz.U. 2024 poz. 1915) "
            "— jednorazowe obniżenie na ten rok składkowy; poradnik ZUS DRA, rozdział o rocznej podstawie: "
            "„mnożąc kwotę 75% minimalnego wynagrodzenia przez liczbę miesięcy”. Sprawdzone 10.12.2026"
        ),
        podstawy=(
            Podstawa("DU/2024/1915", "art. 4 pkt 1 lit. a"),
            Podstawa("DU/2024/1915", "art. 4 pkt 1 lit. b"),
            Podstawa("DU/2024/1915", "art. 4 pkt 1 lit. c"),
            Podstawa("DU/2024/1915", "art. 4 pkt 2 lit. a"),
            Podstawa("DU/2004/2135", "art. 81"),
        ),
    ),
    Regula(
        klucz=PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
        wartosc=Decimal("4806.00"),
        obowiazuje_od=date(2026, 2, 1),
        obowiazuje_do=date(2027, 1, 31),
        zrodlo=(
            "ZUS, ten sam komunikat — 100% minimalnego wynagrodzenia "
            "obowiązującego w pierwszym dniu roku składkowego (4 806,00 zł "
            "od 01.01.2026, rozporządzenie Dz.U. 2025 poz. 1242 § 1); "
            "podstawa ustawowa: art. 79a ust. 1 pkt 1 i art. 81 ust. 2d "
            "u.ś.o.z. Pobrane 25.08.2026, podstawa prawna sprawdzona "
            "28.08.2026"
        ),
        podstawy=(
            Podstawa("DU/2025/1242", "§ 1"),
            Podstawa("DU/2004/2135", "art. 81"),
        ),
    ),
    # Okna tego klucza biegną od 1 stycznia do 31 grudnia, bo tak ustala
    # minimalne wynagrodzenie ustawa (rok kalendarzowy), a nie rok
    # składkowy jak w regułach składki zdrowotnej wyżej. Zakres MIESIĘCZNY,
    # nie informacyjny: próg składki FP (art. 259 ust. 2 ustawy o rynku
    # pracy) i dolna granica podstawy preferencyjnej i MZP LICZĄ z tej
    # kwoty — po wygaśnięciu okna program odmawia, nie liczy z zeszłorocznej.
    Regula(
        klucz=MINIMALNE_WYNAGRODZENIE,
        wartosc=Decimal("4666.00"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "§ 1 rozporządzenia Rady Ministrów z 12.09.2024 r. w sprawie "
            "wysokości minimalnego wynagrodzenia za pracę w 2025 r. (Dz.U. "
            "2024 poz. 1362): od 1 stycznia 2025 r. 4666 zł. Próg odsetek "
            "w ZUS to 1% tej kwoty (art. 23 ust. 1a ustawy o systemie "
            "ubezpieczeń społecznych). Tekst aktu: Dz.U. 2024 poz. 1362, s. 1 PDF."
        ),
        podstawy=(
            Podstawa("DU/2002/1679", "art. 2 ust. 5"),
            Podstawa("DU/2024/1362", "§ 1"),
        ),
    ),
    Regula(
        klucz=MINIMALNE_WYNAGRODZENIE,
        wartosc=Decimal("4806.00"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "§ 1 rozporządzenia Rady Ministrów z 11.09.2025 r. w sprawie "
            "wysokości minimalnego wynagrodzenia za pracę w 2026 r. (Dz.U. "
            "2025 poz. 1242): od dnia 1 stycznia 2026 r. 4806 zł. Próg "
            "odsetek w ZUS to 1% tej kwoty (art. 23 ust. 1a ustawy o "
            "systemie ubezpieczeń społecznych, t.j. Dz.U. 2026 poz. 1474), "
            "czyli 48,06 zł (§ 1 rozporządzenia, Dz.U. 2025 poz. 1242)."
        ),
        podstawy=(
            Podstawa("DU/2002/1679", "art. 2 ust. 5"),
            Podstawa("DU/2025/1242", "§ 1"),
        ),
    ),
    Regula(
        klucz=MINIMALNE_WYNAGRODZENIE,
        wartosc=Decimal("4950.00"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "§ 1 rozporządzenia Rady Ministrów z 14.09.2026 r. w sprawie "
            "wysokości minimalnego wynagrodzenia za pracę w 2027 r. (Dz.U. "
            "2026 poz. 1213): od dnia 1 stycznia 2027 r. 4950 zł. Próg "
            "odsetek w ZUS to 1% tej kwoty (art. 23 ust. 1a ustawy o "
            "systemie ubezpieczeń społecznych), czyli 49,50 zł (§ 1 "
            "rozporządzenia, Dz.U. 2026 poz. 1213)."
        ),
        podstawy=(
            Podstawa("DU/2002/1679", "art. 2 ust. 5"),
            Podstawa("DU/2026/1213", "§ 1"),
        ),
    ),
    Regula(
        klucz=MINIMALNA_STAWKA_GODZINOWA,
        wartosc=Decimal("30.50"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "§ 2 rozporządzenia Rady Ministrów z 12.09.2024 r. w sprawie wysokości minimalnego "
            "wynagrodzenia za pracę oraz wysokości minimalnej stawki godzinowej w 2025 r. (Dz.U. "
            "2024 poz. 1362): od dnia 1 stycznia 2025 r. minimalna stawka godzinowa 30,50 zł."
        ),
        podstawy=(
            Podstawa("DU/2002/1679", "art. 2 ust. 5"),
            Podstawa("DU/2024/1362", "§ 2"),
        ),
    ),
    Regula(
        klucz=MINIMALNA_STAWKA_GODZINOWA,
        wartosc=Decimal("31.40"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "§ 2 rozporządzenia Rady Ministrów z 11.09.2025 r. w sprawie "
            "wysokości minimalnego wynagrodzenia za pracę w 2026 r. (Dz.U. "
            "2025 poz. 1242): od dnia 1 stycznia 2026 r. minimalna stawka "
            "godzinowa 31,40 zł."
        ),
        podstawy=(
            Podstawa("DU/2002/1679", "art. 2 ust. 5"),
            Podstawa("DU/2025/1242", "§ 2"),
        ),
    ),
    Regula(
        klucz=MINIMALNA_STAWKA_GODZINOWA,
        wartosc=Decimal("32.30"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "§ 2 rozporządzenia Rady Ministrów z 14.09.2026 r. w sprawie "
            "wysokości minimalnego wynagrodzenia za pracę w 2027 r. (Dz.U. "
            "2026 poz. 1213): od dnia 1 stycznia 2027 r. minimalna stawka "
            "godzinowa 32,30 zł."
        ),
        podstawy=(
            Podstawa("DU/2002/1679", "art. 2 ust. 5"),
            Podstawa("DU/2026/1213", "§ 2"),
        ),
    ),
    Regula(
        klucz=PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
        wartosc=Decimal("4950.00"),
        obowiazuje_od=date(2027, 2, 1),
        obowiazuje_do=date(2028, 1, 31),
        zrodlo=(
            "minimalne wynagrodzenie 4 950,00 zł od 01.01.2027 — § 1 "
            "rozporządzenia Rady Ministrów z 14.09.2026 r. (Dz.U. 2026 poz. "
            "1213); pierwszym dniem roku składkowego 2027/2028 jest "
            "01.02.2027 (art. 81 ust. 2), a podstawa nie może być niższa od "
            "100% tego wynagrodzenia (art. 79a ust. 1 pkt 1), t.j. Dz.U. "
            "2025 poz. 1461. Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/2026/1213", "§ 1"),
            Podstawa("DU/2004/2135", "art. 81"),
        ),
    ),
    Regula(
        klucz=SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
        wartosc=Decimal("14100.00"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "Obwieszczenie Ministra Finansów i Gospodarki z 12.12.2025 r. w "
            "sprawie wysokości kwoty składki na ubezpieczenie zdrowotne "
            "zaliczanej do kosztów uzyskania przychodów lub odliczanej od "
            "dochodu, w roku 2026 (M.P. 2025 poz. 1274). Kwota ogłaszana "
            "co roku osobnym obwieszczeniem, więc na 2027 r. będzie inna. "
            "Sprawdzone 27.08.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 30c ust. 2b"),
            Podstawa("DU/1991/350", "art. 30c ust. 2c"),
            Podstawa("MP/2025/1274", "poz. 1274"),
        ),
    ),
    Regula(
        klucz=SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
        wartosc=Decimal("15100.00"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "Obwieszczenie Ministra Finansów i Gospodarki z 16.11.2026 r. w "
            "sprawie wysokości kwoty składki na ubezpieczenie zdrowotne "
            "zaliczanej do kosztów uzyskania przychodów lub odliczanej od "
            "dochodu, w roku 2027 (M.P. 2026 poz. 1163): 15 100 zł. Podstawa "
            "ogłoszenia: art. 30c ust. 2c ustawy o PIT (t.j. Dz.U. 2026 poz. "
            "592). Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 30c ust. 2b"),
            Podstawa("DU/1991/350", "art. 30c ust. 2c"),
            Podstawa("MP/2026/1163", "poz. 1163"),
        ),
    ),
    # Prognozowane przeciętne wynagrodzenie (art. 19 ust. 10 u.s.u.s.):
    # z niego bierze się 60% podstawy pełnego ZUS, 250% granicy chorobowej
    # dobrowolnej i 30-krotność rocznego limitu. Obwieszczenie MRiPS
    # ogłasza GO RAZEM z kwotą ograniczenia rocznej podstawy.
    Regula(
        klucz=ZUS_PROGNOZOWANE_WYNAGRODZENIE,
        wartosc=Decimal("8673.00"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "obwieszczenie Ministra Rodziny, Pracy i Polityki Społecznej "
            "z 10.12.2024 r. w sprawie kwoty ograniczenia rocznej podstawy "
            "wymiaru składek na rok 2025 (M.P. 2024 poz. 1051): 8 673 zł, "
            "zgodnie z art. 24 ustawy budżetowej na 2025 (Dz.U. 2025 poz. 63, s. 4 PDF: "
            "prognozowane przeciętne miesięczne wynagrodzenie brutto 8 673 zł)."
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 19 ust. 10"),
            Podstawa("MP/2024/1051", "poz. 1051"),
        ),
    ),
    Regula(
        klucz=ZUS_PROGNOZOWANE_WYNAGRODZENIE,
        wartosc=Decimal("9420.00"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "obwieszczenie Ministra Rodziny, Pracy i Polityki Społecznej "
            "z 19.11.2025 r. w sprawie kwoty ograniczenia rocznej podstawy "
            "wymiaru składek na ubezpieczenia emerytalne i rentowe w roku "
            "2026 oraz przyjętej do jej ustalenia kwoty prognozowanego "
            "przeciętnego wynagrodzenia (M.P. 2025 poz. 1206): 9 420 zł. "
            "PDF pobrany z dziennikustaw.gov.pl 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 19 ust. 10"),
            Podstawa("MP/2025/1206", "poz. 1206"),
        ),
    ),
    Regula(
        klucz=ZUS_PROGNOZOWANE_WYNAGRODZENIE,
        wartosc=Decimal("10033.00"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "obwieszczenie Ministra Rodziny, Pracy i Polityki Społecznej "
            "z 3.11.2026 r. w sprawie kwoty ograniczenia rocznej podstawy "
            "wymiaru składek na ubezpieczenia emerytalne i rentowe w roku "
            "2027 oraz przyjętej do jej ustalenia kwoty prognozowanego "
            "przeciętnego wynagrodzenia (M.P. 2026 poz. 1098): 10 033 zł. "
            "PDF pobrany z dziennikustaw.gov.pl 06.12.2026. Kwota wiąże dziś "
            "(art. 18 ust. 8 i art. 19 ust. 10 u.s.u.s.), ale art. 19 ust. 1 "
            "wiąże kwotę ograniczenia z prognozą z ustawy budżetowej, "
            "prowizorium albo ich projektów: gdyby ustawa budżetowa na 2027 "
            "r. przyjęła wyższą prognozę, minister ogłosi nową kwotę i "
            "podstawa 60% (art. 18 ust. 8) wzrośnie od 1.01.2027 — DO "
            "PONOWNEGO ODCZYTU po ogłoszeniu ustawy budżetowej na 2027 r. "
            "(w 2026 r. ogłoszona 20.01, Dz.U. 2026 poz. 62)"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 19 ust. 10"),
            Podstawa("MP/2026/1098", "poz. 1098"),
        ),
    ),
    # Kwota ograniczenia rocznej podstawy wymiaru (art. 19 ust. 1 i 10
    # u.s.u.s.) — 30-krotność prognozowanego wynagrodzenia, ogłoszona
    # WPROST tymi samymi obwieszczeniami co wynagrodzenie wyżej.
    Regula(
        klucz=ZUS_KWOTA_OGRANICZENIA_ROCZNEJ,
        wartosc=Decimal("260190.00"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "obwieszczenie MRiPS z 10.12.2024 r. (M.P. 2024 poz. 1051): "
            "kwota ograniczenia rocznej podstawy wymiaru składek "
            "emerytalnych i rentowych w 2025 r. wynosi 260 190 zł (30 × "
            "8 673 zł, art. 19 ust. 1 i 10 u.s.u.s.). Tekst obwieszczenia: M.P. 2024 poz. 1051, s. 1 PDF."
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 19 ust. 1"),
            Podstawa("DU/1998/887", "art. 19 ust. 10"),
            Podstawa("MP/2024/1051", "poz. 1051"),
        ),
    ),
    Regula(
        klucz=ZUS_KWOTA_OGRANICZENIA_ROCZNEJ,
        wartosc=Decimal("282600.00"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "obwieszczenie MRiPS z 19.11.2025 r. (M.P. 2025 poz. 1206): "
            "kwota ograniczenia rocznej podstawy wymiaru składek emerytalnych "
            "i rentowych w 2026 r. wynosi 282 600 zł (30 × 9 420 zł, "
            "art. 19 ust. 1 i 10 u.s.u.s.). Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 19 ust. 1"),
            Podstawa("DU/1998/887", "art. 19 ust. 10"),
            Podstawa("MP/2025/1206", "poz. 1206"),
        ),
    ),
    Regula(
        klucz=ZUS_KWOTA_OGRANICZENIA_ROCZNEJ,
        wartosc=Decimal("300990.00"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "obwieszczenie MRiPS z 3.11.2026 r. (M.P. 2026 poz. 1098): "
            "kwota ograniczenia rocznej podstawy wymiaru składek emerytalnych "
            "i rentowych w 2027 r. wynosi 300 990 zł (30 × 10 033 zł, "
            "art. 19 ust. 1 i 10 u.s.u.s.). Sprawdzone 06.12.2026. DO "
            "PONOWNEGO ODCZYTU po ogłoszeniu ustawy budżetowej na 2027 r. — "
            "razem z prognozą (art. 19 ust. 1 u.s.u.s.)"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 19 ust. 1"),
            Podstawa("DU/1998/887", "art. 19 ust. 10"),
            Podstawa("MP/2026/1098", "poz. 1098"),
        ),
    ),
    # Stawki składek społecznych (art. 22 ust. 1 u.s.u.s.). Stawki nie zmieniały
    # się od wprowadzenia ustawy z 13.10.1998 r.; data 2022-01-01 to —
    # jak przy SKLADKA_ZDROWOTNA_STAWKA_OGOLNA wyżej — początek stanu
    # prawnego kodowanego przez program, nie pierwsza data obowiązywania.
    Regula(
        klucz=ZUS_STAWKA_EMERYTALNA,
        wartosc=Decimal("0.1952"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22 ust. 1 pkt 1 ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474): 19,52% podstawy wymiaru na "
            "ubezpieczenie emerytalne. Sprawdzone 06.12.2026 (t.j., strona 44)"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 22 ust. 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=ZUS_STAWKA_RENTOWA,
        wartosc=Decimal("0.08"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22 ust. 1 pkt 2 ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474): 8,00% podstawy wymiaru na "
            "ubezpieczenia rentowe. Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 22 ust. 1 pkt 2"),
        ),
    ),
    Regula(
        klucz=ZUS_STAWKA_CHOROBOWA,
        wartosc=Decimal("0.0245"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22 ust. 1 pkt 3 ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474): 2,45% podstawy wymiaru na "
            "ubezpieczenie chorobowe (dobrowolne dla przedsiębiorcy, "
            "art. 11 ust. 2). Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 22 ust. 1 pkt 3"),
        ),
    ),
    # Stawka wypadkowa płatnika z do 9 ubezpieczonymi: 50% najwyższej stopy dla
    # grup działalności (art. 28 ust. 1 ustawy wypadkowej). Od 10 ubezpieczonych
    # stopę ustala ZUS (art. 28 ust. 2), więc tę wartość bierze się tylko przy
    # dziewięciu albo mniej. Najwyższa stopa grupy to 3,33%, a połowa to 1,665%,
    # które § 6 ust. 2 rozporządzenia zaokrągla matematycznie do 1,67%.
    Regula(
        klucz=ZUS_NAJWYZSZA_STOPA_WYPADKOWA,
        wartosc=Decimal("0.0333"),
        obowiazuje_od=date(2018, 4, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 28 ust. 1 ustawy z 30.10.2002 r. o ubezpieczeniu "
            "społecznym z tytułu wypadków przy pracy i chorób zawodowych "
            "(t.j. Dz.U. 2025 poz. 1644) — 50% najwyższej stopy dla grup "
            "działalności; § 3 i załącznik nr 2 rozporządzenia MPiPS z 29.11.2002 r. "
            "w sprawie różnicowania stopy procentowej składki wypadkowej (Dz.U. 2002 "
            "nr 200 poz. 1692, tekst jednolity: obwieszczenie w Dz.U. 2025 poz. 1874) "
            "podają najwyższą stopę 3,33%; "
            "ZUS, poradnik „Ustalanie stopy procentowej składki na "
            "ubezpieczenie wypadkowe”, stan prawny 1.01.2026 (zus.pl): "
            "„stopa zryczałtowana ... od 1 kwietnia 2018 r. wynosi 1,67%”. "
            "Sprawdzone 06.12.2026 (t.j. obu aktów i poradnik pobrane)"
        ),
        podstawy=(
            Podstawa("DU/2002/1673", "art. 28 ust. 1"),
            Podstawa("DU/2002/1692", "§ 3 zał. 2"),
            Podstawa("DU/2002/1692", "§ 6 ust. 2"),
        ),
    ),
    # Zakres stopy płatnika przy wpisie: 0,40 % do 8,12 % (art. 22 ust. 1 pkt 4 ustawy o systemie
    # ubezpieczeń społecznych, t.j. Dz.U. 2026 poz. 1474). Brzmienia z wcześniejszych lat nie
    # sprawdzono, więc zakres liczy się od wejścia ustawy (1.01.1999), by nie odrzucać wpisów za lata
    # wcześniejsze.
    Regula(
        klucz=ZUS_STOPA_WYPADKOWA_MIN,
        wartosc=Decimal("0.0040"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 22 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych (t.j. Dz.U. 2026 poz. 1474): od 0,40 %",
        podstawy=(Podstawa("DU/1998/887", "art. 22 ust. 1 pkt 4"),),
    ),
    Regula(
        klucz=ZUS_STOPA_WYPADKOWA_MAX,
        wartosc=Decimal("0.0812"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 22 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych (t.j. Dz.U. 2026 poz. 1474): do 8,12 %",
        podstawy=(Podstawa("DU/1998/887", "art. 22 ust. 1 pkt 4"),),
    ),
    # Dolna granica podstawy preferencyjnej (art. 18a ust. 1 u.s.u.s.).
    Regula(
        klucz=ZUS_PREFERENCYJNE_MINIMUM_UDZIAL,
        wartosc=Decimal("0.30"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 18a ust. 1 ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474): podstawę preferencyjną stanowi "
            "zadeklarowana kwota, nie niższa niż 30% kwoty minimalnego "
            "wynagrodzenia; okres pierwszych 24 miesięcy kalendarzowych "
            "(ust. 1) i warunki wyłączenia (ust. 2) pilnuje zapis ulgi "
            "w kartotece. Sprawdzone 06.12.2026 (t.j., strony 23-24)"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 18a ust. 1"),
        ),
    ),
    # Podział składek społecznych między ubezpieczonego i płatnika
    # (art. 16 u.s.u.s.) — t.j., strony 17-18: emerytalne finansują
    # „w równych częściach" (ust. 1, część wspólna po pkt 12), czyli po połowie stawki
    # 19,52% z art. 22 ust. 1 pkt 1; rentowe 1,5% ubezpieczony i 6,5%
    # płatnik (ust. 1b); chorobowe w całości finansuje ubezpieczony
    # (ust. 2, kwota to stawka ZUS_STAWKA_CHOROBOWA). Odczytuje je
    # licznik pozycji listy płac (`place/obliczenia.py`).
    Regula(
        klucz=ZUS_UDZIAL_EMERYTALNY_UBEZPIECZONEGO,
        wartosc=Decimal("0.0976"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 16 ust. 1 (część wspólna po pkt 12) ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474, strona 17): składki emerytalne "
            "finansują ubezpieczeni i płatnicy w równych częściach — połowa "
            "stawki 19,52% (art. 22 ust. 1 pkt 1), czyli 9,76%. "
            "Sprawdzone 09.12.2026 (PDF t.j.)"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 16 ust. 1"),
            Podstawa("DU/1998/887", "art. 22 ust. 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=ZUS_UDZIAL_EMERYTALNY_PLATNIKA,
        wartosc=Decimal("0.0976"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 16 ust. 1 (część wspólna po pkt 12) ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474, strona 17): druga równa część "
            "stawki 19,52% — 9,76% po stronie płatnika. Sprawdzone 09.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 16 ust. 1"),
            Podstawa("DU/1998/887", "art. 22 ust. 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=ZUS_UDZIAL_RENTOWY_UBEZPIECZONEGO,
        wartosc=Decimal("0.015"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 16 ust. 1b ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474, strona 18): rentowe w wysokości "
            "1,5% podstawy wymiaru finansuje ubezpieczony. Sprawdzone 09.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 16 ust. 1b"),
        ),
    ),
    Regula(
        klucz=ZUS_UDZIAL_RENTOWY_PLATNIKA,
        wartosc=Decimal("0.065"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 16 ust. 1b ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474, strona 18): rentowe w wysokości "
            "6,5% podstawy wymiaru finansuje płatnik. Sprawdzone 09.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 16 ust. 1b"),
        ),
    ),
    # Składki na Fundusz Pracy i Fundusz Solidarnościowy — DWA klucze, z
    # tego samego powodu dla którego CIT ma dwa klucze stawek: stawki
    # pochodzą z dwóch osobnych artykułów ustawy budżetowej i mogą się
    # zmienić jedna bez drugiej. FP: od 1.06.2025 art. 259–261 ustawy z
    # 20.03.2025 r. o rynku pracy i służbach zatrudnienia (t.j. Dz.U. 2026
    # poz. 1575) — przysługuje od podstawy emerytalno-rentowych (art. 259
    # ust. 1) wynoszącej co najmniej minimalne wynagrodzenie (ust. 2), a
    # stawkę określa ustawa budżetowa (art. 260). FS: art. 4 ust. 2 ustawy
    # o Funduszu Solidarnościowym (t.j. Dz.U. 2024 poz. 1848) — stawka też
    # w ustawie budżetowej; art. 5 ust. 2 każe liczyć obie ŁĄCZNIE sumą
    # stóp i wykazywać w deklaracji w jednej kwocie — tę sumę stawia
    # `_skladka_fp_fs`, więc blok VII DRA ma nadal jedną kwotę. Na 2026 r.:
    # art. 25 (FP 1,0%) i art. 26 (FS 1,45%) ustawy budżetowej na rok 2026
    # (Dz.U. 2026 poz. 62) = razem 2,45% — zgodnie ze stroną zus.pl
    # „Wysokość składek…” (2,45% od podstawy 5 652 zł = 138,47 zł, kopia w
    # katalogu źródeł). Prog wiekowy (kobiety 55+, mężczyźni 60+) i
    # wyłączenia pilnuje `podatki.skladki_spoleczne`. Na 2027 r. ustawy
    # budżetowej nie ma (ELI: aktu brak; projekt budżetu to druk
    # sejmowy 3150, a druk aktem nie jest) — reguł nie wolno założyć,
    # program odmówi za każdy miesiąc 2027 i czeka na ogłoszenie
    # (w 2026 r. ustawa: uchwalona 9.01, ogłoszona 20.01).
    # Stawki 2025 z ustawy budżetowej na 2025 (Dz.U. 2025 poz. 63, ELI
    # DU/2025/63, validFrom 2025-01-01, status: wygaśnięcie aktu 31.12.2025).
    # Moc wsteczna od 1.01.2025 (art. 39 ustawy). Bez tych okien zatwierdzenie
    # listy za 2025 r. odmawia, a podstawa zasiłku z 12 miesięcy (art. 36 ust. 1
    # ustawy zasiłkowej) nie do policzenia. Stawka 1,0% + 1,45% = 2,45% i 0,10%
    # jak w 2026.
    Regula(
        klucz=FP_STAWKA,
        wartosc=Decimal("0.010"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "art. 25 ustawy budżetowej na rok 2025 (Dz.U. 2025 poz. 63): "
            "składka na Fundusz Pracy 1,0% podstawy wymiaru (art. 104 ust. 2 "
            "ustawy o promocji zatrudnienia i instytucjach rynku pracy). "
            "Tekst aktu: Dz.U. 2025 poz. 63, s. 4 PDF."
        ),
        podstawy=(
            Podstawa("DU/2025/63", "art. 25"),
            Podstawa("DU/2025/620", "art. 260"),
        ),
    ),
    Regula(
        klucz=FP_STAWKA,
        wartosc=Decimal("0.010"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 25 ustawy budżetowej na rok 2026 (Dz.U. 2026 poz. 62): "
            "składka na Fundusz Pracy 1,0% podstawy wymiaru. Podstawę, próg "
            "minimalnego wynagrodzenia i wyłączenia określają art. 259–261 "
            "ustawy o rynku pracy i służbach zatrudnienia (t.j. Dz.U. 2026 "
            "poz. 1575), a wysokość stawki na dany rok — ustawa budżetowa "
            "(art. 260). Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/2026/62", "art. 25"),
            Podstawa("DU/2025/620", "art. 260"),
        ),
    ),
    Regula(
        klucz=FS_STAWKA,
        wartosc=Decimal("0.0145"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "art. 26 ustawy budżetowej na rok 2025 (Dz.U. 2025 poz. 63): "
            "składka na Fundusz Solidarnościowy 1,45% podstawy wymiaru "
            "(art. 4 ust. 2 ustawy o Funduszu Solidarnościowym). "
            "Tekst aktu: Dz.U. 2025 poz. 63, s. 4 PDF."
        ),
        podstawy=(
            Podstawa("DU/2025/63", "art. 26"),
            Podstawa("DU/2018/2192", "art. 4 ust. 2"),
        ),
    ),
    Regula(
        klucz=FS_STAWKA,
        wartosc=Decimal("0.0145"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 26 ustawy budżetowej na rok 2026 (Dz.U. 2026 poz. 62): "
            "składka na Fundusz Solidarnościowy 1,45% podstawy wymiaru. "
            "Podstawa wspólna z Funduszem Pracy (art. 5 ust. 2 ustawy o "
            "Funduszu Solidarnościowym, t.j. Dz.U. 2024 poz. 1848: FP i FS "
            "liczy się łącznie sumą stóp i wykazuje w deklaracji w łącznej "
            "kwocie), a wysokość stawki na dany rok — ustawa budżetowa "
            "(art. 4 ust. 2). Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/2026/62", "art. 26"),
            Podstawa("DU/2018/2192", "art. 4 ust. 2"),
        ),
    ),
    # FGŚP — stawka z USTAWY BUDŻETOWEJ (art. 29 ust. 2 ustawy o ochronie
    # roszczeń pracowniczych), więc okno rokolarne: brak reguły na rok =
    # brak ustawy budżetowej = odmowa, jak przy FP i FS. Na 2026 r.
    # art. 27 ustawy budżetowej ustala JEDNĄ stawkę 0,10% podstawy
    # wymiaru składek emerytalnych i rentowych — podział na 0,67/0,13/0,10
    # według liczby pracowników uchylono (art. 29 ust. 3 uchylony).
    Regula(
        klucz=FGSP_STAWKA,
        wartosc=Decimal("0.001"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "art. 27 ustawy budżetowej na rok 2025 (Dz.U. 2025 poz. 63): "
            "0,10% podstawy wymiaru składek emerytalnych i rentowych "
            "(art. 29 ust. 2 ustawy o ochronie roszczeń pracowniczych). "
            "Tekst aktu: Dz.U. 2025 poz. 63, s. 4 PDF."
        ),
        podstawy=(
            Podstawa("DU/2025/63", "art. 27"),
            Podstawa("DU/2006/1121", "art. 29 ust. 2"),
        ),
    ),
    Regula(
        klucz=FGSP_STAWKA,
        wartosc=Decimal("0.001"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 27 ustawy budżetowej na rok 2026 (Dz.U. 2026 poz. 62): "
            "0,10% podstawy wymiaru składek na ubezpieczenia emerytalne "
            "i rentowe; art. 29 ust. 1-2 ustawy z 13.07.2006 r. o ochronie "
            "roszczeń pracowniczych w razie niewypłacalności pracodawcy "
            "(t.j. Dz.U. 2026 poz. 186): składka od wypłat będących "
            "podstawą E/R bez limitu 30-krotności, wysokość w ustawie "
            "budżetowej. Pracownikiem tej ustawy jest też zleceniobiorca "
            "z obowiązkowym E/R — art. 10 (t.j. Dz.U. 2026 poz. 186): "
            "„Pracownikiem, o którym mowa w art. 9, jest osoba fizyczna, "
            "która ... wykonuje pracę ... na podstawie umowy agencyjnej "
            "lub umowy zlecenia ... – jeżeli z tego tytułu podlega "
            "obowiązkowi ubezpieczeń emerytalnego i rentowych”; "
            "zwolnienie wiekowe 55/60 — art. 9b ust. 2: „nie opłaca "
            "składek na Fundusz za pracowników, którzy osiągnęli wiek "
            "wynoszący co najmniej 55 lat dla kobiet i co najmniej "
            "60 lat dla mężczyzn”. Na 2027 r. ustawy budżetowej w Dz.U. "
            "jeszcze nie ma — program odmawia do ogłoszenia. "
            "Sprawdzone 09.12.2026 (PDF obu aktów, status ELI: 433 "
            "wygasła 18.02.2026, nowszy t.j. poz. 186)"
        ),
        podstawy=(
            Podstawa("DU/2026/62", "art. 27"),
            Podstawa("DU/2006/1121", "art. 29 ust. 2"),
        ),
    ),
    # Roczny limit przychodu dla Małego ZUS Plus (art. 18c ust. 1 u.s.u.s.),
    # z proporcjonalnym skróceniem do dni prowadzenia działalności
    # (ust. 7). Stała ustawowa — data to początek obowiązywania art. 18c
    # (ustawa z 29.10.2021 r., Dz.U. poz. 1951, w mocy od 1.11.2021), nie
    # data kodowania; t.j. Dz.U. 2026 poz. 1474.
    Regula(
        klucz=ZUS_MZP_LIMIT_ROCZNEJ_BAZY,
        wartosc=Decimal("120000.00"),
        obowiazuje_od=date(2021, 11, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 18c ust. 1 ustawy o systemie ubezpieczeń społecznych "
            "(t.j. Dz.U. 2026 poz. 1474, strony 23-24): roczny przychód nie "
            "wyższy niż 120 000 zł; limit proporcjonalny do dni — ust. 7"
        ),
        podstawy=(
            Podstawa("DU/1998/887", "art. 18c ust. 1"),
            Podstawa("DU/1998/887", "art. 18c ust. 7"),
        ),
    ),
    # Art. 11 ust. 1a ustawy o ryczałcie: przychody pomniejsza się o 50 % składek zdrowotnych zapłaconych w roku.
    # Zakres roczny jak pozostałe wartości składki zdrowotnej ryczałtu: dopisanie klucza do zakresu miesięcznego
    # zmieniłoby skrót każdego zamkniętego miesiąca.
    Regula(
        klucz=RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL,
        wartosc=Decimal("0.5"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zakres=ZAKRES_ROCZNY,
        zrodlo=(
            "art. 11 ust. 1a ustawy o zryczałtowanym podatku dochodowym od niektórych przychodów osiąganych przez "
            "osoby fizyczne (t.j. Dz.U. 2025 poz. 843): przychody mogą być pomniejszone o 50 % składek na "
            "ubezpieczenie zdrowotne zapłaconych w roku podatkowym. Sprawdzone 17.12.2026. Wcześniejszych brzmień "
            "nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        podstawy=(Podstawa("DU/1998/930", "art. 11 ust. 1a"),),
    ),
    Regula(
        klucz=RYCZALT_ZDROWOTNA_PROG_NISKI,
        wartosc=Decimal("60000"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 81 ust. 2e pkt 1 i 2 oraz ust. 2f pkt 1 i 2 ustawy o "
            "świadczeniach opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461): "
            "przychody narastająco do 60 000 zł. Brzmienie obowiązuje od "
            "składek za okres po 31.12.2024 (art. 3 ustawy zmieniającej "
            "Dz.U. 2024 poz. 1915). Akty z 2026 r. (poz. 26, 203, 791, 972, "
            "986, 1007, 1540) nie zmieniają art. 81 ust. 2e-2f"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/2135", "art. 81 ust. 2e pkt 1"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2f pkt 1"),
        ),
    ),
    Regula(
        klucz=RYCZALT_ZDROWOTNA_PROG_WYSOKI,
        wartosc=Decimal("300000"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 81 ust. 2e pkt 2 i 3 oraz ust. 2f pkt 2 i 3 ustawy o "
            "świadczeniach opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461): "
            "przychody narastająco powyżej 300 000 zł. Ta sama podstawa "
            "co próg niski, bez zmian w aktach z 2026 r."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/2135", "art. 81 ust. 2e pkt 2"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2e pkt 3"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2f pkt 2"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2f pkt 3"),
        ),
    ),
    Regula(
        klucz=RYCZALT_ZDROWOTNA_PROCENT_NISKI,
        wartosc=Decimal("0.6"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 81 ust. 2e pkt 1 i ust. 2f pkt 1 ustawy o świadczeniach "
            "opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461): 60 % przeciętnego "
            "miesięcznego wynagrodzenia w IV kwartale roku poprzedniego"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/2135", "art. 81 ust. 2e pkt 1"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2f pkt 1"),
        ),
    ),
    Regula(
        klucz=RYCZALT_ZDROWOTNA_PROCENT_SREDNI,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 81 ust. 2e pkt 2 i ust. 2f pkt 2 ustawy o świadczeniach "
            "opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461): cała kwota "
            "przeciętnego miesięcznego wynagrodzenia w IV kwartale roku "
            "poprzedniego (100 %)"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/2135", "art. 81 ust. 2e pkt 2"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2f pkt 2"),
        ),
    ),
    Regula(
        klucz=RYCZALT_ZDROWOTNA_PROCENT_WYSOKI,
        wartosc=Decimal("1.8"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 81 ust. 2e pkt 3 i ust. 2f pkt 3 ustawy o świadczeniach "
            "opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461): 180 % przeciętnego "
            "miesięcznego wynagrodzenia w IV kwartale roku poprzedniego"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/2135", "art. 81 ust. 2e pkt 3"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2f pkt 3"),
        ),
    ),
    # Obwieszczenie Prezesa GUS z 22.01.2026 (M.P. 2026 poz. 117): przeciętne wynagrodzenie w IV kwartale 2025 r.
    # to podstawa składki zdrowotnej ryczałtu za cały 2026 r., więc okno obejmuje rok kalendarzowy. Brak
    # obwieszczenia na nowy rok to odmowa wyliczenia, nie kwota z poprzedniego roku.
    Regula(
        klucz=RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
        wartosc=Decimal("9228.64"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "obwieszczenie Prezesa Głównego Urzędu Statystycznego z 22.01.2026 r. w sprawie przeciętnego "
            "miesięcznego wynagrodzenia w sektorze przedsiębiorstw, włącznie z wypłatami z zysku, w czwartym "
            "kwartale 2025 r. (M.P. 2026 poz. 117): 9228,64 zł, w związku z art. 5 pkt 31 ustawy o świadczeniach "
            "opieki zdrowotnej finansowanych ze środków publicznych (t.j. Dz.U. 2025 poz. 1461). Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/2135", "art. 5 pkt 31"),
            Podstawa("MP/2026/117", "poz. 117"),
        ),
    ),
    Regula(
        klucz=ZDROWOTNA_WSPOLNIKA_PROCENT_PRZECIETNEGO,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 81 ust. 2za ustawy o świadczeniach opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461): "
            "podstawa wymiaru składki wspólnika jednoosobowej spółki z o.o. (art. 8 ust. 6 pkt 4 "
            "ustawy o systemie ubezpieczeń społecznych) to kwota przeciętnego miesięcznego "
            "wynagrodzenia w sektorze przedsiębiorstw w IV kwartale roku poprzedniego, czyli 100 %"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/2135", "art. 81 ust. 2za"),
        ),
    ),
    # Nie kwota, tylko LICZBA MIESIĘCY — ale to jest przepis dokładnie w
    # tym samym sensie co stawka: ma źródło, ma datę początku i może
    # kiedyś dostać datę końca, gdyby ustawa się zmieniła. Wartość
    # przeniesiona tu z `podatki/ubezpieczenie.py`, gdzie mieszkała
    # tymczasowo jako zaszyta stała — właściwe miejsce od początku.
    Regula(
        klucz=ULGA_NA_START_LIMIT_MIESIECY,
        wartosc=Decimal("6"),
        obowiazuje_od=date(2018, 4, 30),
        obowiazuje_do=None,
        zrodlo=(
            "art. 18 ust. 1 ustawy z 6.03.2018 r. — Prawo przedsiębiorców "
            "(Dz.U. 2018 poz. 646, w życie od 30.04.2018 wraz z całym "
            "pakietem „Konstytucji Biznesu\") — zwolnienie z obowiązkowych "
            "ubezpieczeń społecznych trwa 6 miesięcy od dnia podjęcia "
            "działalności. Sprawdzone 06.12.2026 (Dz.U. 2018 poz. 646, "
            "art. 18 ust. 1)"
        ),
        podstawy=(
            Podstawa("DU/2018/646", "art. 18 ust. 1"),
        ),
    ),
    # Skala podatkowa — cztery liczby jednego przepisu. Obowiązują
    # od 1.01.2022 mocą przepisów przejściowych ustawy z 9.06.2022 r. o
    # zmianie ustawy o PIT (Dz.U. 2022 poz. 1265, „Polski Ład 2.0",
    # ogłoszona 15.06.2022, ale stosowana do całego roku 2022 wstecz) —
    # data 2022-01-01 tu nie jest datą ogłoszenia, tylko datą, od której
    # ustawa każe te wartości stosować.
    Regula(
        klucz=PIT_SKALA_STAWKA_I,
        wartosc=Decimal("0.12"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27 ust. 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592) w brzmieniu "
            "nadanym ustawą z 9.06.2022 (Dz.U. 2022 poz. 1265, „Polski Ład "
            "2.0”) — stawka pierwszego progu skali obniżona z 17% do 12%, "
            "stosowana od 1.01.2022 mocą przepisów przejściowych. "
            "Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1"),
        ),
    ),
    Regula(
        klucz=PIT_SKALA_STAWKA_II,
        wartosc=Decimal("0.32"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27 ust. 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592) — stawka "
            "drugiego progu skali, 32%, niezmieniona przez „Polski Ład 2.0” "
            "(zmieniła się tylko pierwsza stawka). Data od 1.01.2022 to "
            "kodowany stan prawny rejestru, nie pierwsza data obowiązywania "
            "stawki 32% (w skali była wcześniej); wcześniejsza data "
            "weszłaby do stempla reguł bez zmiany jakiejkolwiek liczby. "
            "Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1"),
        ),
    ),
    Regula(
        klucz=PIT_SKALA_PROG,
        wartosc=Decimal("120000"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27 ust. 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592) — próg "
            "podstawy opodatkowania narastająco, powyżej którego nadwyżka "
            "jest opodatkowana drugą stawką. 120 000 zł od 1.01.2022, "
            "niezmieniony do dziś. Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1"),
        ),
    ),
    Regula(
        klucz=PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA,
        wartosc=Decimal("3600"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27 ust. 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592) — kwota "
            "zmniejszająca podatek pierwszego przedziału skali, roczna, "
            "wynikająca z kwoty wolnej 30 000 zł × 12%. Obniżona ustawą z "
            "9.06.2022 (Dz.U. 2022 poz. 1265) z 5 100 zł do 3 600 zł, "
            "stosowana od 1.01.2022. Dla podatnika liczącego zaliczki "
            "SAMODZIELNIE (art. 44 ust. 3 pkt 1 ustawy o PIT — nie zakład "
            "pracy z PIT-2) potrącana w PEŁNEJ rocznej wysokości od podatku "
            "narastająco od pierwszego miesiąca, w którym podstawa jest "
            "dodatnia — nie w ratach 1/12 miesięcznie (ten rozkład na raty "
            "dotyczy wyłącznie poboru przez zakład pracy, art. 32 ust. 3). "
            "Sprawdzone 06.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1"),
        ),
    ),
    # Odliczenia i ulga na dzieci w zeznaniu PIT-36 za 2026. Zakres roczny: te wartości
    # nie wchodzą do stempla miesięcznego, więc zamknięte miesiące się nie przeliczają.
    Regula(
        klucz=PIT_IKZE_LIMIT_JDG,
        wartosc=Decimal("16956"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 13a ust. 1a ustawy o IKE i IKZE (DU/2004/1205) w "
            "zw. z art. 26 ust. 1 pkt 2b ustawy o PIT: limit wpłat na IKZE osoby "
            "prowadzącej pozarolniczą działalność, 2026 r. = 16 956 zł. Obwieszczenie "
            "MRPiPS z 10.11.2025 (M.P. 2025 poz. 1156, pkt 2)."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/1205", "art. 13a ust. 1a"),
            Podstawa("MP/2025/1156", "pkt 2"),
        ),
    ),
    # Limit na 2027 z obwieszczenia MRPiPS z 27.10.2026 (M.P. 2026 poz. 1062, pkt 2). Okno zamknięte na
    # 31.12.2027: na 2028 program odmawia (brak reguły), a nie liczy kwoty z 2027.
    Regula(
        klucz=PIT_IKZE_LIMIT_JDG,
        wartosc=Decimal("18059.40"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "art. 13a ust. 1a ustawy o IKE i IKZE (DU/2004/1205) w zw. z art. 26 ust. 1 pkt 2b ustawy o PIT: "
            "limit wpłat na IKZE osoby prowadzącej pozarolniczą działalność, 2027 r. = 18 059,40 zł. "
            "Obwieszczenie MRPiPS z 27.10.2026 (M.P. 2026 poz. 1062, pkt 2). Sprawdzone 22.12.2026."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2004/1205", "art. 13a ust. 1a"),
            Podstawa("MP/2026/1062", "pkt 2"),
        ),
    ),
    Regula(
        klucz=PIT_ULGA_DZIECKO_KWOTA_1_2,
        wartosc=Decimal("92.67"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27f ust. 2 pkt 1 i pkt 2 i 3 lit. a ustawy o PIT (t.j. Dz.U. 2026 "
            "poz. 592): kwota miesięczna na jedno dziecko albo na pierwsze i drugie "
            "dziecko w rodzinie."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(Podstawa("DU/1991/350", "art. 27f ust. 2 pkt 1"),),
    ),
    Regula(
        klucz=PIT_ULGA_DZIECKO_KWOTA_3,
        wartosc=Decimal("166.67"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27f ust. 2 pkt 3 lit. b ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "kwota miesięczna na trzecie dziecko."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(Podstawa("DU/1991/350", "art. 27f ust. 2 pkt 3"),),
    ),
    Regula(
        klucz=PIT_ULGA_DZIECKO_KWOTA_4,
        wartosc=Decimal("225"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27f ust. 2 pkt 3 lit. c ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "kwota miesięczna na czwarte i każde kolejne dziecko."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(Podstawa("DU/1991/350", "art. 27f ust. 2 pkt 3"),),
    ),
    Regula(
        klucz=PIT_ULGA_DZIECKO_PROG_MALZENSKI,
        wartosc=Decimal("112000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27f ust. 2 pkt 1 lit. a ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "łączne dochody małżonków pozostających w związku małżeńskim przez cały "
            "rok, nieprzekraczające kwoty 112 000 zł (dochody po składkach, ust. 2a). "
            "Ten sam próg dotyczy też podatnika samotnie wychowującego dziecko (lit. b w zw. z art. 6 ust. 4c i 4g)."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(Podstawa("DU/1991/350", "art. 27f ust. 2 pkt 1"),),
    ),
    Regula(
        klucz=PIT_ULGA_DZIECKO_PROG_SAMOTNY,
        wartosc=Decimal("56000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27f ust. 2 pkt 1 lit. b ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "dochody podatnika niepozostającego w związku małżeńskim, nieprzekraczające "
            "56 000 zł, za wyjątkiem podatnika samotnie wychowującego małoletnie dziecko (art. 6 ust. 4c i 4g), "
            "dla którego stosuje się kwotę z lit. a, 112 000 zł (klucz PIT_ULGA_DZIECKO_PROG_MALZENSKI). "
            "Ust. 2e: przy dziecku z orzeczeniem z art. 26 ust. 7d progu nie ma. Sprawdzone 22.12.2026."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(Podstawa("DU/1991/350", "art. 27f ust. 2 pkt 1"),),
    ),
    Regula(
        klucz=PIT_INTERNET_LIMIT,
        wartosc=Decimal("760"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "art. 26 ust. 1 pkt 6a i ust. 6h ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "wydatki na internet do 760 zł w roku, w dwóch kolejno po sobie "
            "następujących latach. Ustawa z 2026 r. (Dz.U. 2026 poz. 1541) uchyla "
            "pkt 6a od 1.01.2027 (art. 1 pkt 1 lit. a, art. 4 ust. 1), ale art. 5 ust. 1 zachowuje "
            "prawo w zeznaniu za 2027 dla podatnika, który po raz pierwszy skorzystał w zeznaniu "
            "za 2026. Okno zamknięte na 31.12.2027. Od 2028 r. ulga nie przysługuje: "
            "`ulga_internetowa` zwraca 0 bez czytania tej reguły, więc klucz nie jest brakiem na 2028."
        ),
        zakres=ZAKRES_HISTORYCZNY,
        podstawy=(Podstawa("DU/1991/350", "art. 26 ust. 1 pkt 6a"),),
    ),
    Regula(
        klucz=PIT_DAROWIZNA_PROCENT,
        wartosc=Decimal("0.06"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 26 ust. 1 pkt 9 i ust. 5 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "łączna kwota darowizn na cele pkt 9 do 6 % dochodu."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(Podstawa("DU/1991/350", "art. 26 ust. 5"),),
    ),
    # Koszty uzyskania przychodu na liście płac. Kwoty miesięczne z
    # art. 22 ust. 2 ustawy o PIT (250/300 zł, od 1.01.2022 — Polski Ład,
    # Dz.U. 2021 poz. 1505) i procent 20% dla zlecenia z ust. 9 pkt 4.
    # Sprawdzone 09.12.2026 (PDF t.j. Dz.U. 2026 poz. 592, strony 108-109):
    # ust. 9 pkt 5 odsyła wynagrodzenie z art. 13 pkt 7 i 9 do kwoty
    # z ust. 2 pkt 1, więc powołanie ma koszt jak podstawowy.
    Regula(
        klucz=PIT2021_STAWKA_I,
        wartosc=Decimal("0.17"),
        obowiazuje_od=date(2021, 1, 1),
        obowiazuje_do=date(2021, 12, 31),
        zrodlo=(
            "Pierwszy przedział skali PIT z 2021 r.: 17 % podstawy do 85 528 zł (art. 27 ust. 1 w obwieszczeniu "
            "Marszałka Sejmu z 15.06.2021 r., Dz.U. 2021 poz. 1128). Stawka dla zaliczek od zlecenia z art. 41 ust. 1 "
            "(najniższa stawka skali). Sprawdzone 22.12.2026 w tekście obwieszczenia z 15.06.2021 r."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1"),
        ),
        zakres=ZAKRES_HISTORYCZNY,
    ),
    Regula(
        klucz=PIT2021_STAWKA_II,
        wartosc=Decimal("0.32"),
        obowiazuje_od=date(2021, 1, 1),
        obowiazuje_do=date(2021, 12, 31),
        zrodlo=(
            "Drugi przedział skali PIT z 2021 r.: 32 % nadwyżki ponad 85 528 zł (art. 27 ust. 1, ten sam "
            "obwieszczenie, Dz.U. 2021 poz. 1128). Zaliczka pracownika w miesiącu przekroczenia progu i po nim "
            "(art. 32 ust. 1 pkt 2 i 3). Sprawdzone 22.12.2026 w tekście obwieszczenia z 15.06.2021 r."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1"),
            Podstawa("DU/1991/350", "art. 32 ust. 1"),
        ),
        zakres=ZAKRES_HISTORYCZNY,
    ),
    Regula(
        klucz=PIT2021_PROG,
        wartosc=Decimal("85528"),
        obowiazuje_od=date(2021, 1, 1),
        obowiazuje_do=date(2021, 12, 31),
        zrodlo=(
            "Górna granica pierwszego przedziału skali PIT z 2021 r. (art. 27 ust. 1, Dz.U. 2021 poz. 1128). "
            "Próg dochodu narastająco w roku, po którym zaliczka idzie 32 % (art. 32 ust. 1 pkt 2). "
            "Sprawdzone 22.12.2026 w tekście obwieszczenia z 15.06.2021 r."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1"),
            Podstawa("DU/1991/350", "art. 32 ust. 1"),
        ),
        zakres=ZAKRES_HISTORYCZNY,
    ),
    Regula(
        klucz=PIT2021_KWOTA_ZMNIEJSZAJACA_ROCZNA,
        wartosc=Decimal("525.12"),
        obowiazuje_od=date(2021, 1, 1),
        obowiazuje_do=date(2021, 12, 31),
        zrodlo=(
            "Kwota zmniejszająca podatek w zaliczkach z 2021 r.: 525 zł 12 gr rocznie (art. 27 ust. 1b pkt 1). "
            "Pracownik z oświadczeniem PIT-2 ma zaliczkę pomniejszaną o 1/12 tej kwoty w miesiącach, w których "
            "zaliczka idzie z pkt 1 i 2 art. 32 ust. 1 (art. 32 ust. 3). Zlecenie (art. 41) jej nie ma. "
            "Sprawdzone 22.12.2026 w tekście obwieszczenia z 15.06.2021 r."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 27 ust. 1b pkt 1"),
            Podstawa("DU/1991/350", "art. 32 ust. 3"),
        ),
        zakres=ZAKRES_HISTORYCZNY,
    ),
    Regula(
        klucz=KUP_PODSTAWOWE,
        wartosc=Decimal("250.00"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22 ust. 2 pkt 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "250 zł miesięcznie przy jednym stosunku pracy (limit roczny "
            "3000 zł); tej samej wysokości — przez odesłanie w art. 22 "
            "ust. 9 pkt 5 — jest koszt wynagrodzenia członka zarządu "
            "(art. 13 pkt 7). Sprawdzone 09.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22 ust. 2 pkt 1"),
        ),
    ),
    Regula(
        klucz=KUP_PODWYZSZONE,
        wartosc=Decimal("300.00"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22 ust. 2 pkt 3 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "300 zł miesięcznie, gdy miejsce zamieszkania jest poza "
            "miejscowością zakładu pracy i nie ma dodatku za rozłąkę "
            "(limit roczny 3600 zł). Spełnienie warunku deklaruje osoba "
            "w kartotece, program tego nie sprawdza. Sprawdzone 09.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22 ust. 2 pkt 3"),
        ),
    ),
    Regula(
        klucz=KUP_PROCENT_ZLECENIA,
        wartosc=Decimal("0.20"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22 ust. 9 pkt 4 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "20% przychodu z umów zlecenia (art. 13 pkt 8), liczone od "
            "przychodu pomniejszonego o potrącone w danym miesiącu składki "
            "emerytalne, rentowe i chorobowe. Sprawdzone 09.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22 ust. 9 pkt 4"),
        ),
    ),
    Regula(
        klucz=RYCZALT_ZLECENIA_STAWKA,
        wartosc=Decimal("0.12"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30 ust. 1 pkt 5a ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "zaliczka 12% przychodu z umów z art. 13 pkt 2 i 5–9, gdy należność "
            "z umowy zawartej z osobą niebędącą pracownikiem płatnika nie "
            "przekracza progu z tego przepisu. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 30 ust. 1 pkt 5a"),
        ),
    ),
    Regula(
        klucz=RYCZALT_ZLECENIA_PROG,
        wartosc=Decimal("200.00"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30 ust. 1 pkt 5a ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "należność z umowy do 200 zł, zawartej z osobą niebędącą pracownikiem "
            "płatnika. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 30 ust. 1 pkt 5a"),
        ),
    ),
    Regula(
        klucz=PIT_ZRYCZALT_30A_STAWKA,
        wartosc=Decimal("0.19"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30a ust. 1 pkt 1–4 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 19% zryczałtowany "
            "podatek od odsetek od pożyczek, odsetek i dyskonta od papierów wartościowych, odsetek "
            "od środków na rachunku i dywidend. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 30a ust. 1"),
        ),
    ),
    Regula(
        klucz=ZWOLNIENIE_MLODYCH_LIMIT,
        wartosc=Decimal("85528.00"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 pkt 148 i ust. 44 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "suma przychodów zwolnionych od podatku w roku podatkowym nie może "
            "przekroczyć 85 528 zł. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 21 ust. 1 pkt 148"),
            Podstawa("DU/1991/350", "art. 21 ust. 44"),
        ),
    ),
    Regula(
        klucz=ZWOLNIENIE_MLODYCH_WIEK,
        wartosc=Decimal("26"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 pkt 148 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "przychody otrzymane do ukończenia 26. roku życia. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 21 ust. 1 pkt 148"),
        ),
    ),
    Regula(
        klucz=ZWOLNIENIE_POWROT_LAT,
        wartosc=Decimal("4"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 pkt 152 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): przychody podatnika, "
            "który przeniósł miejsce zamieszkania do Polski, w czterech kolejno po sobie następujących "
            "latach podatkowych, licząc od roku przeniesienia albo od roku następnego. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 21 ust. 1 pkt 152"),
        ),
    ),
    Regula(
        klucz=ZWOLNIENIE_RODZINA_DZIECI,
        wartosc=Decimal("4"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 pkt 153 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): rodzic co najmniej "
            "czworga dzieci w rozumieniu art. 6 ust. 4c. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 21 ust. 1 pkt 153"),
        ),
    ),
    Regula(
        klucz=ZWOLNIENIE_EMERYT_WIEK_KOBIETA,
        wartosc=Decimal("60"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 pkt 154 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): przychody po ukończeniu "
            "60. roku życia przez kobietę. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 21 ust. 1 pkt 154"),
        ),
    ),
    Regula(
        klucz=ZWOLNIENIE_EMERYT_WIEK_MEZCZYZNA,
        wartosc=Decimal("65"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 pkt 154 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): przychody po ukończeniu "
            "65. roku życia przez mężczyznę. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 21 ust. 1 pkt 154"),
        ),
    ),
    Regula(
        klucz=SAMOCHOD_PRYWATNY_DO_60KW,
        wartosc=Decimal("250.00"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 2a pkt 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 250 zł miesięcznie "
            "dla samochodu o mocy silnika do 60 kW albo pojazdu elektrycznego lub wodorowego. "
            "Część miesiąca: 1/30 za każdy dzień (ust. 2b). Brak zmiany na 2027 w t.j. "
            "(DU/2026/1585, 1586, 1541, 1609 nie dotyczą art. 12). Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 12 ust. 2a pkt 1"),
            Podstawa("DU/1991/350", "art. 12 ust. 2b"),
        ),
    ),
    Regula(
        klucz=SAMOCHOD_PRYWATNY_POZOSTALE,
        wartosc=Decimal("400.00"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 2a pkt 2 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 400 zł miesięcznie "
            "dla samochodu innego niż z pkt 1. Część miesiąca: 1/30 za każdy dzień (ust. 2b). "
            "Brak zmiany na 2027 w t.j. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 12 ust. 2a pkt 2"),
            Podstawa("DU/1991/350", "art. 12 ust. 2b"),
        ),
    ),
    Regula(
        klucz=KUP_PROCENT_TWORCA,
        wartosc=Decimal("0.50"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22 ust. 9 pkt 3 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 50% przychodu "
            "z praw autorskich (ust. 9b wyznacza rodzaje działalności), od przychodu "
            "pomniejszonego o składki emerytalne, rentowe i chorobowe. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22 ust. 9 pkt 3"),
            Podstawa("DU/1991/350", "art. 22 ust. 9b"),
        ),
    ),
    Regula(
        klucz=WNIOSEK_31C_PROG_DOCHODU,
        wartosc=Decimal("30000.00"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 31c ust. 2 i 3 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): wniosek o niepobieranie "
            "zaliczek, dopóki dochody u płatnika w roku nie przekroczą 30 000 zł. Wartość z tekstu "
            "jednolitego DU/2026/592; od kiedy obowiązuje, program nie sprawdził i przyjmuje 1.01.2022 jak pozostałe "
            "reguły PIT"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 31c ust. 2"),
            Podstawa("DU/1991/350", "art. 31c ust. 3"),
        ),
    ),
    Regula(
        klucz=PIT2_DZIELNIK_1,
        wartosc=Decimal("12"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 31b ust. 3 pkt 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 1/12 kwoty "
            "zmniejszającej podatek. Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 31b ust. 3 pkt 1"),
        ),
    ),
    Regula(
        klucz=PIT2_DZIELNIK_2,
        wartosc=Decimal("24"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 31b ust. 3 pkt 2 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 1/24 kwoty "
            "zmniejszającej podatek (oświadczenie dla dwóch płatników). Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 31b ust. 3 pkt 2"),
        ),
    ),
    Regula(
        klucz=PIT2_DZIELNIK_3,
        wartosc=Decimal("36"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 31b ust. 3 pkt 3 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 1/36 kwoty "
            "zmniejszającej podatek (oświadczenie dla trzech płatników). Sprawdzone 16.12.2026"
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 31b ust. 3 pkt 3"),
        ),
    ),
    # Danina solidarnościowa — rozdział 6a ustawy o PIT (art. 30h),
    # dodany ustawą z 23.10.2018 r. o Solidarnościowym Funduszu Wsparcia
    # Osób Niepełnosprawnych (Dz.U. 2018 poz. 2192), art. 8. Stosuje się
    # do dochodów osiąganych od 1.01.2019 r. — data niżej jest datą, od
    # której przepis dotyczy dochodu, nie datą ogłoszenia ustawy (tak
    # samo jak przy progach skali wyżej).
    Regula(
        klucz=PIT_DANINA_SOLIDARNOSCIOWA_PROG,
        wartosc=Decimal("1000000"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30h ust. 1 i 2 ustawy o PIT: do daniny za rok 2026 ust. 2 w "
            "brzmieniu t.j. Dz.U. 2026 poz. 592; od daniny za rok 2027 ust. 2 "
            "w brzmieniu art. 1 pkt 14 lit. a ustawy z 5.11.2026 (Dz.U. 2026 "
            "poz. 1585) i ust. 2a dodany przez lit. b tej ustawy, stosowane po raz "
            "pierwszy do daniny z terminem zapłaty 2.05.2028, czyli za rok 2027 "
            "(art. 4 ust. 1 pkt 4 tej ustawy). Próg 1 000 000 zł niezmieniony od "
            "wprowadzenia przepisu (ustawa z 23.10.2018 r., Dz.U. 2018 poz. 2192, "
            "do dochodów od 1.01.2019 r.). Sprawdzone 06.12.2026 (t.j. 592) "
            "i 07.12.2026 (poz. 1585)"
        ),
        #: rozliczenie roczne z podstawy rocznej, żaden miesięczny
        # moduł jej nie liczy — patrz komentarz przy ZAKRES_ROCZNY wyżej.
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 30h ust. 2"),
        ),
    ),
    Regula(
        klucz=PIT_DANINA_SOLIDARNOSCIOWA_STAWKA,
        wartosc=Decimal("0.04"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30h ust. 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): stawka "
            "4% podstawy obliczenia daniny solidarnościowej, niezmieniona "
            "od wprowadzenia przepisu (dochody od 1.01.2019 r.); ustawa z "
            "5.11.2026 (Dz.U. 2026 poz. 1585) nie zmienia ust. 1. "
            "Sprawdzone 06.12.2026 (t.j. 592) i 07.12.2026 (poz. 1585)"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 30h ust. 1"),
        ),
    ),
    Regula(
        klucz=PIT_STRATA_UDZIAL_ROCZNY,
        wartosc=Decimal("0.5"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 9 ust. 3 pkt 1 i 2 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "kwota obniżenia w którymkolwiek roku nie może przekroczyć 50% "
            "wysokości straty; w pkt 2 ten limit dotyczy pozostałych lat po roku "
            "jednorazowego odliczenia. Data od 1.01.2026 to pierwszy rok, dla "
            "którego tekst sprawdzono; wcześniejsze lata nie są w programie. "
            "Nowele 2026 r. przejrzane pod kątem art. 9 ust. 3 (Dz.U. poz. 779, 846, 1079, "
            "1098, 1123, 1287, 1347, 1354, 1371, 1585) tego ustępu nie zmieniają; "
            "nowela Dz.U. 2026 poz. 1585 tego ustępu nie zmienia (przywołuje go w art. 30h). Sprawdzone 07.12.2026"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 9 ust. 3 pkt 1"),
            Podstawa("DU/1991/350", "art. 9 ust. 3 pkt 2"),
        ),
    ),
    Regula(
        klucz=PIT_STRATA_LIMIT_JEDNORAZOWY,
        wartosc=Decimal("5000000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 9 ust. 3 pkt 2 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "jednorazowe obniżenie dochodu o kwotę nieprzekraczającą 5 000 000 zł "
            "w jednym z pięciu lat. Zakres dat jak przy PIT_STRATA_UDZIAL_ROCZNY. "
            "Sprawdzone 07.12.2026"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 9 ust. 3 pkt 2"),
        ),
    ),
    Regula(
        klucz=PIT_STRATA_LATA,
        wartosc=Decimal("5"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 9 ust. 3 pkt 1 i 2 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "odliczenie w najbliższych kolejno po sobie następujących pięciu latach "
            "podatkowych po roku powstania straty. Zakres dat jak przy "
            "PIT_STRATA_UDZIAL_ROCZNY. Sprawdzone 07.12.2026"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 9 ust. 3 pkt 1"),
            Podstawa("DU/1991/350", "art. 9 ust. 3 pkt 2"),
        ),
    ),
    Regula(
        klucz=CHOROBOWE_LIMIT_DNI,
        wartosc=Decimal("33"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 92 § 1 pkt 1 Kodeksu pracy (t.j. Dz.U. 2026 poz. 1245): 33 dni w roku "
            "kalendarzowym z 80 % wynagrodzenia. Stan tekstu: DU/2026/1245, bez zmian tej jednostki w 2027 r."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/1974/141", "art. 92 § 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=CHOROBOWE_LIMIT_DNI_PO_50,
        wartosc=Decimal("14"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 92 § 1 pkt 1 i § 5 Kodeksu pracy (t.j. Dz.U. 2026 poz. 1245): 14 dni w roku "
            "kalendarzowym dla pracownika, który ukończył 50 lat, w latach po roku ukończenia. "
            "Stan tekstu: DU/2026/1245, bez zmian tej jednostki w 2027 r."
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/1974/141", "art. 92 § 1 pkt 1"),
            Podstawa("DU/1974/141", "art. 92 § 5"),
        ),
    ),
    Regula(
        klucz=CIT_STRATA_UDZIAL_ROCZNY,
        wartosc=Decimal("0.5"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 7 ust. 5 pkt 1 ustawy o CIT (t.j. Dz.U. 2026 poz. 554): kwota odliczenia "
            "straty w roku nie może przekroczyć 50% jej wysokości. Dotyczy strat powstałych "
            "począwszy od roku podatkowego rozpoczynającego się po 31.12.2018 (art. 38 ust. 2 "
            "ustawy zmieniającej DU/2018/2244, wejście 1.01.2019). Sprawdzone 16.12.2026 w tekście "
            "jednolitym: „obniżyć dochód uzyskany z tego źródła w najbliższych kolejno po sobie "
            "następujących pięciu latach podatkowych, z tym że kwota obniżenia w którymkolwiek z tych "
            "lat nie może przekroczyć 50 % wysokości tej straty, albo”."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 7 ust. 5 pkt 1"),
            Podstawa("DU/2018/2244", "art. 38 ust. 2"),
        ),
    ),
    Regula(
        klucz=CIT_STRATA_LIMIT_JEDNORAZOWY,
        wartosc=Decimal("5000000"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 7 ust. 5 pkt 2 ustawy o CIT (t.j. Dz.U. 2026 poz. 554): jednorazowe "
            "odliczenie straty do 5 000 000 zł w jednym z pięciu lat. Zakres dat jak przy "
            "CIT_STRATA_UDZIAL_ROCZNY (art. 38 ust. 2 DU/2018/2244). Sprawdzone 16.12.2026 w tekście jednolitym: „o kwotę "
            "nieprzekraczającą 5 000 000 zł, nieodliczona kwota podlega rozliczeniu w pozostałych "
            "latach tego pięcioletniego okresu, z tym że kwota obniżenia w którymkolwiek z tych lat "
            "nie może przekroczyć 50 % wysokości tej straty”."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 7 ust. 5 pkt 2"),
        ),
    ),
    Regula(
        klucz=CIT_STRATA_LATA,
        wartosc=Decimal("5"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 7 ust. 5 ustawy o CIT (t.j. Dz.U. 2026 poz. 554): odliczenie w pięciu "
            "kolejnych latach podatkowych po roku powstania straty. Zakres dat jak przy "
            "CIT_STRATA_UDZIAL_ROCZNY (art. 38 ust. 2 DU/2018/2244). Sprawdzone 16.12.2026 w tekście jednolitym: „najbliższych "
            "kolejno po sobie następujących pięciu latach podatkowych”."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 7 ust. 5"),
        ),
    ),
    Regula(
        klucz=CIT_STAWKA_PODSTAWOWA,
        wartosc=Decimal("0.19"),
        obowiazuje_od=date(2004, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 19 ust. 1 pkt 1 ustawy o podatku dochodowym od osób "
            "prawnych (t.j. Dz.U. 2026 poz. 554) — 19% podstawy "
            "opodatkowania, stawka podstawowa, niezmieniona od 2004 r. "
            "Sprawdzone 06.12.2026 w tekście jednolitym, strona 117: "
            "„1) 19 % podstawy opodatkowania"
        ),
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 19 ust. 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=CIT_STAWKA_OBNIZONA,
        wartosc=Decimal("0.09"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 19 ust. 1 pkt 2 ustawy o podatku dochodowym od osób "
            "prawnych (t.j. Dz.U. 2026 poz. 554) — 9% podstawy "
            "opodatkowania od przychodów (dochodów) innych niż z zysków "
            "kapitałowych dla podatników, których przychody w roku "
            "podatkowym nie przekroczyły równowartości 2 000 000 euro, "
            "z wyjątkiem podatników określonych w pkt 5. Obowiązuje od "
            "1.01.2019 r.; w latach 2017–2018 stawka obniżona wynosiła "
            "15%, dlatego reguła NIE sięga wstecz poza 2019 r. "
            "Sprawdzone 06.12.2026 w tekście jednolitym, strona 117: "
            "„2) 9 % podstawy opodatkowania od przychodów (dochodów) "
            "innych niż z zysków kapitałowych"
        ),
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 19 ust. 1 pkt 2"),
        ),
    ),
    Regula(
        klucz=CIT_LIMIT_PRZYCHODOW_EURO,
        wartosc=Decimal("2000000"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 19 ust. 1 pkt 2 lit. a ustawy o podatku dochodowym od osób "
            "prawnych (t.j. Dz.U. 2026 poz. 554) — kwota 2 000 000 euro, do której "
            "przychody roku podatkowego uprawniają do stawki 9%. Przelicza się ją "
            "na złote kursem NBP ogłoszonym na pierwszy dzień roboczy roku "
            "podatkowego, w zaokrągleniu do 1000 zł (lit. b: przy roku innym niż "
            "12-miesięczny ułamek 1/12 razy liczba pełnych miesięcy). Ta sama kwota "
            "jest w art. 4a pkt 10 (status małego podatnika), ale tam chodzi o "
            "przychód POPRZEDNIEGO roku i program jej nie sprawdza. Sprawdzone "
            "15.12.2026 w tekście jednolitym, art. 19 ust. 1 pkt 2 lit. a i b."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 19 ust. 1 pkt 2 lit. a"),
        ),
    ),
    Regula(
        klucz=CIT_ART38AE_PROG_PRZYCHODOW_EURO,
        wartosc=Decimal("50000000"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 38ae ust. 4 pkt 3 ustawy o podatku dochodowym od osób prawnych, wprowadzony "
            "art. 24 ustawy z 5.11.2026 (Dz.U. 2026 poz. 1584): przychody roku podatkowego "
            "poprzedzającego ponad równowartość 50 000 000 euro przeliczone na złote według "
            "średniego kursu NBP z ostatniego dnia roboczego tego roku. Ust. 6: rok poprzedni "
            "krótszy albo dłuższy niż 12 miesięcy ma próg iloczynem 1/12 kwoty i pełnych miesięcy. "
            "Stosowanie od roku rozpoczynającego się po 31.12.2026 (art. 26 tej ustawy)."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/2026/1584", "art. 24"),),
    ),
    Regula(
        klucz=CIT_ART38AE_PROG_GRUPY_EURO,
        wartosc=Decimal("750000000"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 38ae ust. 5 ustawy o podatku dochodowym od osób prawnych, wprowadzony "
            "art. 24 ustawy z 5.11.2026 (Dz.U. 2026 poz. 1584): przy przychodach roku poprzedniego "
            "ponad 750 000 000 euro (kurs NBP jak w ust. 4 pkt 3) warunek z pkt 2, czyli bycie "
            "jednostką składową grupy z ustawy o opodatkowaniu wyrównawczym, nie dotyczy. "
            "Ust. 6 stosuje się także do tego progu."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/2026/1584", "art. 24"),),
    ),
    Regula(
        klucz=UOR_MIKRO_AKTYWA_ZL,
        wartosc=Decimal("2000000"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa z 29.09.1994 o rachunkowości, art. 3 ust. 1 pkt 1a lit. a w brzmieniu z ustawy z "
            "6.12.2024 (Dz.U. 2024 poz. 1863, art. 1 pkt 2 lit. a; tekst z ELI DU/2024/1863): suma aktywów "
            "bilansu jednostki mikro, 2 000 000 zł na koniec roku obrotowego. Od roku obrotowego "
            "rozpoczynającego się po 31.12.2023 (art. 14 ust. 3 tej ustawy). Dla wcześniejszych lat reguly "
            "nie ma, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 1a lit. a"),),
    ),
    Regula(
        klucz=UOR_MIKRO_PRZYCHODY_ZL,
        wartosc=Decimal("4000000"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 3 ust. 1 pkt 1a lit. b w brzmieniu z ustawy z 6.12.2024 (Dz.U. 2024 "
            "poz. 1863, art. 1 pkt 2 lit. a): przychody netto ze sprzedaży towarów i produktów jednostki mikro, "
            "4 000 000 zł za rok obrotowy. Od roku obrotowego rozpoczynającego się po 31.12.2023 (art. 14 ust. 3 "
            "tej ustawy). Dla wcześniejszych lat reguły nie ma, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 1a lit. b"),),
    ),
    Regula(
        klucz=UOR_MIKRO_ZATRUDNIENIE,
        wartosc=Decimal("10"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 3 ust. 1 pkt 1a lit. c w brzmieniu z ustawy z 6.12.2024 (Dz.U. 2024 "
            "poz. 1863, art. 1 pkt 2 lit. a): średnioroczne zatrudnienie w przeliczeniu na pełne etaty jednostki "
            "mikro, 10 osób. Od roku obrotowego rozpoczynającego się po 31.12.2023 (art. 14 ust. 3 tej ustawy). "
            "Dla wcześniejszych lat reguły nie ma, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 1a lit. c"),),
    ),
    Regula(
        klucz=UOR_MALA_AKTYWA_ZL,
        wartosc=Decimal("33000000"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 3 ust. 1 pkt 1b lit. a w brzmieniu z ustawy z 6.12.2024 (Dz.U. 2024 "
            "poz. 1863, art. 1 pkt 2 lit. a): suma aktywów bilansu jednostki małej, 33 000 000 zł na koniec roku "
            "obrotowego. Od roku obrotowego rozpoczynającego się po 31.12.2023 (art. 14 ust. 3 tej ustawy). Dla "
            "wcześniejszych lat reguły nie ma, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 1b lit. a"),),
    ),
    Regula(
        klucz=UOR_MALA_PRZYCHODY_ZL,
        wartosc=Decimal("66000000"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 3 ust. 1 pkt 1b lit. b w brzmieniu z ustawy z 6.12.2024 (Dz.U. 2024 "
            "poz. 1863, art. 1 pkt 2 lit. a): przychody netto ze sprzedaży towarów i produktów jednostki małej, "
            "66 000 000 zł za rok obrotowy. Od roku obrotowego rozpoczynającego się po 31.12.2023 (art. 14 ust. 3 "
            "tej ustawy). Dla wcześniejszych lat reguły nie ma, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 1b lit. b"),),
    ),
    Regula(
        klucz=UOR_MALA_ZATRUDNIENIE,
        wartosc=Decimal("50"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 3 ust. 1 pkt 1b lit. c w brzmieniu z ustawy z 6.12.2024 (Dz.U. 2024 "
            "poz. 1863, art. 1 pkt 2 lit. a): średnioroczne zatrudnienie w przeliczeniu na pełne etaty jednostki "
            "małej, 50 osób. Od roku obrotowego rozpoczynającego się po 31.12.2023 (art. 14 ust. 3 tej ustawy). "
            "Dla wcześniejszych lat reguły nie ma, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 1b lit. c"),),
    ),
    Regula(
        klucz=UOR_BADANIE_AKTYWA_EURO,
        wartosc=Decimal("3125000"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 64 ust. 1 pkt 4 lit. b w brzmieniu z ustawy z 6.12.2024 (Dz.U. 2024 "
            "poz. 1863, art. 1): suma aktywów bilansu równowartość co najmniej 3 125 000 euro, przeliczona kursem "
            "NBP z dnia bilansowego (art. 3 ust. 2). Stosuje się od roku obrotowego rozpoczynającego się po "
            "31.12.2024 (art. 14 ust. 2 tej ustawy). Wcześniejsze lata: brak reguły, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 64 ust. 1 pkt 4 lit. b"),),
    ),
    Regula(
        klucz=UOR_BADANIE_PRZYCHODY_EURO,
        wartosc=Decimal("6250000"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 64 ust. 1 pkt 4 lit. c w brzmieniu z ustawy z 6.12.2024 (Dz.U. 2024 "
            "poz. 1863, art. 1): przychody netto ze sprzedaży towarów i produktów co najmniej 6 250 000 euro, "
            "przeliczone kursem NBP z dnia bilansowego (art. 3 ust. 2). Stosuje się od roku obrotowego rozpoczynającego "
            "się po 31.12.2024 (art. 14 ust. 2 tej ustawy). Wcześniejsze lata: brak reguły, program odmawia. "
            "Próg sprawdzony 22.12.2026 w tekście jednolitym z ELI DU/2026/522."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 64 ust. 1 pkt 4 lit. c"),),
    ),
    Regula(
        klucz=UOR_BADANIE_ZATRUDNIENIE,
        wartosc=Decimal("50"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa o rachunkowości, art. 64 ust. 1 pkt 4 lit. a: średnioroczne zatrudnienie w przeliczeniu na "
            "pełne etaty co najmniej 50 osób w poprzednim roku obrotowym. Tekst jednolity z ELI DU/2026/522 "
            "(sprawdzone 16.12.2026). Ustawa z 6.12.2024 (DU/2024/1863, art. 1) zmienia tylko lit. b i c, więc "
            "start dla lit. a nie jest w niej zapisany. Program stosuje regułę od roku obrotowego po 31.12.2024 "
            "tak jak pozostałe progi badania; wcześniejsze lata odmawiają."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/591", "art. 64 ust. 1 pkt 4 lit. a"),),
    ),
    Regula(
        klucz=CIT_PROG_NIE_WPLACANIA_ZALICZKI,
        wartosc=Decimal("1000"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 25 ust. 18 ustawy o podatku dochodowym od osób prawnych, dodany art. 2 pkt 28 "
            "lit. b ustawy z 27.10.2017 (Dz.U. 2017 poz. 2175), która weszła w życie 1.01.2018 (art. 15 "
            "tej ustawy; ELI DU/2017/2175, entryIntoForce); tekst jednolity: Dz.U. 2026 poz. 554, stan "
            "prawny na 18.03.2026: podatnicy mogą nie wpłacać zaliczki, jeżeli podatek należny od dochodu "
            "od początku roku pomniejszony o sumę zaliczek wpłaconych nie przekracza 1000 zł. Przekroczenie "
            "progu oznacza wpłatę całej różnicy. Przed 1.01.2018 program nie zwalnia z wpłaty."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 25 ust. 18"),
        ),
    ),
    Regula(
        klucz=MALY_PODATNIK_PIT_EURO,
        wartosc=Decimal("2000000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 5a pkt 20 ustawy o podatku dochodowym od osób fizycznych (t.j. Dz.U. 2026 poz. 592): "
            "małym podatnikiem jest podatnik, którego przychód ze sprzedaży (wraz z VAT) "
            "w poprzednim roku podatkowym nie przekroczył równowartości 2 000 000 euro. "
            "Przelicza się średnim kursem NBP z pierwszego dnia roboczego października poprzedniego "
            "roku podatkowego, w zaokrągleniu do 1000 zł. Brzmienie sprawdzone na 15.12.2026 i na 2027 "
            "(tej jednostki nie zmieniały akty z 1.01.2027). Lata przed 2026 program nie liczy."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 5a pkt 20"),
        ),
    ),
    Regula(
        klucz=MALY_PODATNIK_VAT_EURO,
        wartosc=Decimal("2000000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 2 pkt 25 lit. a ustawy o podatku od towarów i usług (t.j. Dz.U. 2026 poz. 1263): "
            "małym podatnikiem jest podatnik, którego wartość sprzedaży (wraz z podatkiem) "
            "w poprzednim roku podatkowym nie przekroczyła równowartości 2 000 000 euro. "
            "Przelicza się średnim kursem NBP z pierwszego dnia roboczego października poprzedniego "
            "roku podatkowego, w zaokrągleniu do 1000 zł. Brzmienie sprawdzone na 15.12.2026 i na 2027. "
            "Lata przed 2026 program nie liczy."
        ),
        podstawy=(
            Podstawa("DU/2004/535", "art. 2 pkt 25 lit. a"),
        ),
    ),
    Regula(
        klucz=MALY_PODATNIK_VAT_POSREDNIK_EURO,
        wartosc=Decimal("45000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 2 pkt 25 lit. b ustawy o podatku od towarów i usług (t.j. Dz.U. 2026 poz. 1263): "
            "małym podatnikiem jest też podmiot prowadzący przedsiębiorstwo maklerskie, zarządzający funduszami "
            "albo będący agentem, zleceniobiorcą lub inną osobą świadczącą usługi o podobnym charakterze "
            "(z wyjątkiem komisu), jeśli kwota prowizji lub innej formy wynagrodzenia za wykonane usługi "
            "(wraz z podatkiem) nie przekroczyła w poprzednim roku podatkowym 45 000 euro. Przeliczenie jak w lit. a: "
            "kurs NBP z pierwszego dnia roboczego października, zaokrąglenie do 1000 zł. Brzmienie sprawdzone na 15.12.2026."
        ),
        podstawy=(
            Podstawa("DU/2004/535", "art. 2 pkt 25 lit. b"),
        ),
        zakres=ZAKRES_MALY_PODATNIK,
    ),
    Regula(
        klucz=VAT_KWARTALNY_RYCZALT_SPOLKI_EURO,
        wartosc=Decimal("4000000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 99 ust. 3 pkt 2 ustawy o podatku od towarów i usług (t.j. Dz.U. 2026 poz. 1263): "
            "podatnicy podlegający ryczałtowi od dochodów spółek (art. 28j ustawy o CIT) mogą składać "
            "kwartalne deklaracje VAT, jeśli wartość sprzedaży (wraz z podatkiem) w poprzednim roku nie przekroczyła "
            "równowartości 4 000 000 euro, po uprzednim zawiadomieniu naczelnika urzędu skarbowego. "
            "Przeliczenie jak w art. 2 pkt 25: kurs NBP z pierwszego dnia roboczego października, zaokrąglenie do 1000 zł."
        ),
        podstawy=(
            Podstawa("DU/2004/535", "art. 99 ust. 3 pkt 2"),
        ),
        zakres=ZAKRES_MALY_PODATNIK,
    ),
    Regula(
        klucz=LIMIT_ZWOLNIENIA_VAT_ART113,
        wartosc=Decimal("240000.00"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 113 ust. 1 ustawy o VAT w brzmieniu nadanym ustawą z "
            "24.06.2025 r. o zmianie ustawy o podatku od towarów i usług "
            "(Dz.U. 2025 poz. 896), która weszła w życie z dniem "
            "1 stycznia 2026 r.; tekst jednolity Dz.U. 2026 poz. 1263: "
            "zwolnienie przysługuje, gdy wartość sprzedaży z wyłączeniem "
            "podatku nie przekroczyła w poprzednim ani bieżącym roku "
            "podatkowym kwoty 240 000 zł (do 31.12.2025 było to 200 000 zł). "
            "Sprawdzone 06.12.2026"
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 113 ust. 1"),
        ),
    ),
    Regula(
        klucz=LIMIT_ZWOLNIENIA_VAT_ART113,
        wartosc=Decimal("240000.00"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        zrodlo=(
            "art. 113 ust. 1 ustawy o VAT (tekst jednolity Dz.U. 2026 "
            "poz. 1263): kwota 240 000 zł na rok 2027 bez zmiany, ale "
            "nowelizacja z Dz.U. 2026 poz. 1270 (art. 1 pkt 29, w życie "
            "z 1.01.2027) dodała art. 113 ust. 1a: od 2027 r. do wartości "
            "sprzedaży z ust. 1 wlicza się też czynności z art. 13 ust. 3 "
            "(przemieszczenie własnych towarów do innego państwa UE); "
            "za rok 2026 obowiązuje stara treść (art. 5 poz. 1270) — okno "
            "ma koniec 31.12.2027, żeby grudzień 2027 zapytał o rok 2028. "
            "Sprawdzone 06.12.2026"
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 113 ust. 1"),
            Podstawa("DU/2004/535", "art. 113 ust. 1a"),
        ),
    ),
    Regula(
        klucz=SME_LIMIT_OBROTU_UE,
        wartosc=Decimal("100000.00"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 113a ust. 1 pkt 1 ustawy o VAT, na który odsyła art. 113b ust. 1 (tekst jednolity "
            "Dz.U. 2026 poz. 1263): roczny obrót na terytorium UE nie przekroczył w poprzednim ani "
            "bieżącym roku podatkowym 100 000 euro. Nowelizacja Dz.U. 2026 poz. 1270 zmieniła w art. 113a "
            "ust. 1 pkt 2 tylko odesłanie do art. 113 (od 1.01.2027), kwoty z pkt 1 nie ruszyła. Obowiązuje od "
            "1.01.2025: art. 10 ustawy z 8.11.2024 (Dz.U. 2024 poz. 1721), która wprowadziła art. 113a i 113b; "
            "tekst jednolity 2026 daty nie podaje."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 113a ust. 1 pkt 1"),
            Podstawa("DU/2004/535", "art. 113b ust. 1"),
            Podstawa("DU/2024/1721", "art. 10"),
        ),
    ),
    Regula(
        klucz=SME_DNI_INFORMACJI_PO_PRZEKROCZENIU,
        wartosc=Decimal("15"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 113b ust. 17 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): po przekroczeniu "
            "100 000 euro podatnik w terminie 15 dni roboczych od dnia przekroczenia składa informację "
            "kwartalną za okres od początku kwartału do dnia przekroczenia. Obowiązuje od 1.01.2025: art. 10 "
            "ustawy z 8.11.2024 (Dz.U. 2024 poz. 1721); tekst jednolity 2026 daty nie podaje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 113b ust. 17"),
            Podstawa("DU/2024/1721", "art. 10"),
        ),
    ),
    Regula(
        klucz=OSS_PROG_SPRZEDAZY_EUR,
        wartosc=Decimal("10000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 22a ust. 1 pkt 3 i art. 28k ust. 2 pkt 3 ustawy o VAT (tekst jednolity "
            "Dz.U. 2026 poz. 1263): suma dostaw towarów wysyłanych do innego państwa UE "
            "i usług telekomunikacyjnych, nadawczych i elektronicznych na rzecz konsumentów "
            "w roku bieżącym i poprzednim nie przekracza 10 000 euro."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 22a ust. 1 pkt 3"),
            Podstawa("DU/2004/535", "art. 28k ust. 2 pkt 3"),
        ),
    ),
    Regula(
        klucz=OSS_PROG_SPRZEDAZY_EUR,
        wartosc=Decimal("10000"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22a ust. 1 pkt 3 i art. 28k ust. 2 pkt 3 ustawy o VAT w brzmieniu z "
            "1.01.2027 (Dz.U. 2026 poz. 1509): próg bez zmiany kwoty, 10 000 euro w roku "
            "bieżącym i poprzednim."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 22a ust. 1 pkt 3"),
            Podstawa("DU/2004/535", "art. 28k ust. 2 pkt 3"),
        ),
    ),
    Regula(
        klucz=OSS_PROG_SPRZEDAZY_PLN,
        wartosc=Decimal("42000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 22a ust. 1 pkt 3 i art. 28k ust. 2 pkt 3 ustawy o VAT (tekst jednolity "
            "Dz.U. 2026 poz. 1263): dla podatnika z siedzibą w kraju równowartość 10 000 euro "
            "to 42 000 zł."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 22a ust. 1 pkt 3"),
            Podstawa("DU/2004/535", "art. 28k ust. 2 pkt 3"),
        ),
    ),
    Regula(
        klucz=OSS_PROG_SPRZEDAZY_PLN,
        wartosc=Decimal("42000"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22a ust. 1 pkt 3 i art. 28k ust. 2 pkt 3 ustawy o VAT w brzmieniu z "
            "1.01.2027 (Dz.U. 2026 poz. 1509): dla podatnika z siedzibą w kraju 42 000 zł "
            "równowartości 10 000 euro."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 22a ust. 1 pkt 3"),
            Podstawa("DU/2004/535", "art. 28k ust. 2 pkt 3"),
        ),
    ),
    # Stawki 23 % i 8 % przed 2024 r. Okna przylegają bez przerwy: 2011-2018 z art. 146a,
    # 2019-2022 z art. 146aa ust. 1 (ust. 1a kończy je niedłużej niż na końcu 2022 r.),
    # 2023 z art. 146ea pkt 1 i 2, od 2024 z art. 146ef ust. 1. Wskaźników z ustawy
    # o finansach publicznych program nie sprawdza.
    Regula(
        klucz=VAT_STAWKA_PODSTAWOWA,
        wartosc=Decimal("0.23"),
        obowiazuje_od=date(2011, 1, 1),
        obowiazuje_do=date(2018, 12, 31),
        zrodlo=(
            "art. 146a pkt 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): "
            "w okresie od 1 stycznia 2011 r. do 31 grudnia 2018 r. stawka z art. 41 ust. 1 "
            "wynosi 23 %. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146a pkt 1"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_PODSTAWOWA,
        wartosc=Decimal("0.23"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=date(2022, 12, 31),
        zrodlo=(
            "art. 146aa ust. 1 pkt 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): "
            "w okresie od 1 stycznia 2019 r. do końca roku następującego po roku wskaźników "
            "stawka z art. 41 ust. 1 wynosi 23 %; wskaźników z ustawy o finansach publicznych "
            "program nie sprawdza. Ust. 1a: „niedłużej niż do końca 2022 r.”. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146aa ust. 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_PODSTAWOWA,
        wartosc=Decimal("0.23"),
        obowiazuje_od=date(2023, 1, 1),
        obowiazuje_do=date(2023, 12, 31),
        zrodlo=(
            "art. 146ea pkt 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): "
            "w roku 2023 stawka z art. 41 ust. 1 i 13, art. 109 ust. 2, art. 110 i art. 138i "
            "ust. 4 wynosi 23 %. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146ea pkt 1"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_PODSTAWOWA,
        wartosc=Decimal("0.23"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 146ef ust. 1 pkt 1 ustawy o VAT (tekst jednolity Dz.U. 2026 "
            "poz. 1263): w okresie od 1 stycznia 2024 r. do końca roku, w którym "
            "wydatki na obronę przekroczą 3 % PKB, stawka z art. 41 ust. 1 i 13 "
            "wynosi 23 %. Koniec okresu ustala obwieszczenie MF z art. 146ef ust. 2; "
            "w M.P. takiego obwieszczenia nie ma (wyszukanie ELI 15.12.2026), więc "
            "reguła nie ma daty końca. Sprawdzone 15.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146ef ust. 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_OBNIZONA_8,
        wartosc=Decimal("0.08"),
        obowiazuje_od=date(2011, 1, 1),
        obowiazuje_do=date(2018, 12, 31),
        zrodlo=(
            "art. 146a pkt 2 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): "
            "w okresie od 1 stycznia 2011 r. do 31 grudnia 2018 r. stawka z art. 41 ust. 2 "
            "wynosi 8 %. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146a pkt 2"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_OBNIZONA_8,
        wartosc=Decimal("0.08"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=date(2022, 12, 31),
        zrodlo=(
            "art. 146aa ust. 1 pkt 2 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): "
            "w okresie od 1 stycznia 2019 r. do końca roku następującego po roku wskaźników "
            "stawka z art. 41 ust. 2 wynosi 8 %; wskaźników z ustawy o finansach publicznych "
            "program nie sprawdza. Ust. 1a: „niedłużej niż do końca 2022 r.”. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146aa ust. 1 pkt 2"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_OBNIZONA_8,
        wartosc=Decimal("0.08"),
        obowiazuje_od=date(2023, 1, 1),
        obowiazuje_do=date(2023, 12, 31),
        zrodlo=(
            "art. 146ea pkt 2 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): "
            "w roku 2023 stawka z art. 41 ust. 2, art. 120 ust. 2 i 3 oraz tytułu załącznika "
            "nr 3 wynosi 8 %. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146ea pkt 2"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_OBNIZONA_8,
        wartosc=Decimal("0.08"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 146ef ust. 1 pkt 2 ustawy o VAT (tekst jednolity Dz.U. 2026 "
            "poz. 1263): w tym samym okresie stawka z art. 41 ust. 2 wynosi 8 %. "
            "Koniec okresu ustala obwieszczenie MF z art. 146ef ust. 2; w M.P. "
            "takiego obwieszczenia nie ma (wyszukanie ELI 15.12.2026), więc reguła "
            "nie ma daty końca. Sprawdzone 15.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146ef ust. 1 pkt 2"),
        ),
    ),
    # Art. 146ef ust. 1 pkt 3 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): w okresie warunku
    # obronnego stawka zryczałtowanego zwrotu podatku z art. 115 ust. 2 wynosi 7 %. Po ustaniu tego okresu
    # obowiązuje art. 115 ust. 2 (6,5 %), ale jego początek ustala obwieszczenie z art. 146ef ust. 2.
    # W M.P. 2026 takiego obwieszczenia nie ma (przeszukanie listy ELI na 17.12.2026), więc reguła nie ma
    # daty końca i liczy się do odwołania, tak jak stawki z art. 146ef ust. 1 pkt 1 i 2.
    Regula(
        klucz=VAT_ZWROT_ROLNIK_STAWKA,
        wartosc=Decimal("0.07"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 146ef ust. 1 pkt 3 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): stawka "
            "zryczałtowanego zwrotu podatku z art. 115 ust. 2 wynosi 7 % w okresie warunku obronnego. "
            "Koniec okresu ustala obwieszczenie MF z art. 146ef ust. 2, którego w M.P. 2026 nie ma "
            "(przeszukanie ELI 17.12.2026). Sprawdzone 17.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 146ef ust. 1 pkt 3"),
        ),
    ),
    Regula(
        klucz=VAT_STAWKA_OBNIZONA_5,
        wartosc=Decimal("0.05"),
        obowiazuje_od=date(2011, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 41 ust. 2a ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): stawka 5 % dla towarów "
            "z załącznika nr 10. Przepis nie ma okresu przejściowego; data od 1 stycznia 2011 r. to data "
            "wejścia tego brzmienia, do potwierdzenia w historii aktu. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 41 ust. 2a"),
        ),
    ),
    Regula(
        klucz=VAT_LATA_KOREKTY_SRODKA,
        wartosc=Decimal("5"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 91 ust. 2 zdanie pierwsze ustawy o VAT (tekst jednolity Dz.U. 2026 "
            "poz. 1263): korekta w ciągu 5 kolejnych lat, licząc od roku oddania do "
            "użytkowania. Sprawdzone 16.12.2026 w tekście z ELI. Wcześniejszego brzmienia "
            "ustępu nie przeglądano, więc data początku to wejście w życie ustawy z 2004 r."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 91 ust. 2"),
        ),
    ),
    Regula(
        klucz=VAT_LATA_KOREKTY_NIERUCHOMOSCI,
        wartosc=Decimal("10"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 91 ust. 2 zdanie pierwsze ustawy o VAT (tekst jednolity Dz.U. 2026 "
            "poz. 1263): w przypadku nieruchomości i praw wieczystego użytkowania gruntów "
            "korekta w ciągu 10 lat, licząc od roku oddania do użytkowania. Sprawdzone "
            "16.12.2026 w tekście z ELI. Wcześniejszego brzmienia ustępu nie przeglądano, "
            "więc data początku to wejście w życie ustawy z 2004 r."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 91 ust. 2"),
        ),
    ),
    Regula(
        klucz=VAT_MIESIECY_KOREKTY_7C,
        wartosc=Decimal("12"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 91 ust. 7c ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): korekty "
            "z ust. 7 nie dokonuje się, jeżeli od końca okresu rozliczeniowego, w którym "
            "wydano towar do użytkowania, upłynęło 12 miesięcy (ust. 7b z zastrzeżeniem ust. 7c). "
            "Sprawdzone 16.12.2026 w tekście z ELI. Wcześniejszego brzmienia ustępu nie "
            "przeglądano, więc data początku to wejście w życie ustawy z 2004 r."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 91 ust. 7c"),
        ),
    ),
    # Art. 90 ust. 10 (progi proporcji) i art. 86a: od 1.05.2004, czyli od wejścia w życie ustawy o VAT.
    # Próg nieodliczonego VAT z pkt 1 ma dwa okna (500 zł do 2022 r., 10 000 zł od 2023 r.). Progi 98 % i 2 % wstecz nie były sprawdzane.
    Regula(
        klucz=VAT_PROG_PROPORCJI_100,
        wartosc=Decimal("0.98"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 90 ust. 10 pkt 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): proporcję "
            "powyżej 98 % wolno uznać za 100 %, gdy nieodliczony VAT w roku jest poniżej 10 000 zł. "
            "Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 90 ust. 10 pkt 1"),
        ),
    ),
    Regula(
        klucz=VAT_PROG_PROPORCJI_0,
        wartosc=Decimal("0.02"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 90 ust. 10 pkt 2 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): proporcję "
            "nie wyższą niż 2 % wolno uznać za 0 %. Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 90 ust. 10 pkt 2"),
        ),
    ),
    Regula(
        klucz=VAT_PROG_NIEODLICZONEGO_UST10,
        wartosc=Decimal("500"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=date(2022, 12, 31),
        zrodlo=(
            "art. 90 ust. 10 pkt 1 ustawy o VAT w brzmieniu sprzed Dz.U. 2023 poz. 1059: nieodliczony "
            "VAT w skali roku poniżej 500 zł warunkuje uznanie proporcji powyżej 98 % za 100 %. "
            "Kwotę 500 zł zastąpiła 10 000 zł ustawa z Dz.U. 2023 poz. 1059 (zmiana art. 90 "
            "ust. 10 pkt 1). Kwotę 10 000 zł sprawdzono 22.12.2026 "
            "w tekście jednolitym z ELI DU/2026/1263. Początek 2004 r. z pierwotnego brzmienia, tekstu sprzed 2023 r. nie sprawdzono."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 90 ust. 10 pkt 1"),
        ),
    ),
    Regula(
        klucz=VAT_PROG_NIEODLICZONEGO_UST10,
        wartosc=Decimal("10000"),
        obowiazuje_od=date(2023, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 90 ust. 10 pkt 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): nieodliczony "
            "VAT w skali roku poniżej 10 000 zł warunkuje uznanie proporcji powyżej 98 % za 100 %. "
            "Brzmienie z 10 000 zł stosuje się od 1.01.2023 (Dz.U. 2023 poz. 1059, przepis przejściowy "
            "ustawy, art. 19). Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 90 ust. 10 pkt 1"),
        ),
    ),
    Regula(
        klucz=VAT_PROG_OBROTU_UST8,
        wartosc=Decimal("30000"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 90 ust. 8 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): obrót poprzedniego "
            "roku poniżej 30 000 zł albo brak obrotu daje proporcję szacunkową. Sprawdzone 16.12.2026 "
            "w tekście z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 90 ust. 8"),
        ),
    ),
    Regula(
        klucz=VAT_UDZIAL_POJAZDU_MIESZANEGO,
        wartosc=Decimal("0.5"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 86a ust. 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): dla wydatku na pojazd "
            "używany także poza działalnością kwota VAT do odliczenia to 50 %. Sprawdzone 16.12.2026 "
            "w tekście z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 86a ust. 1"),
        ),
    ),
    # Art. 91 ust. 2 i 7a: próg wartości początkowej środka trwałego (wyłącznie powyżej 15 000 zł).
    Regula(
        klucz=VAT_PROG_KORYGOWANIA_SRODKA,
        wartosc=Decimal("15000"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 91 ust. 2 i 7a ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): korekta wieloletnia "
            "nie dotyczy środków trwałych i wartości niematerialnych o wartości początkowej nieprzekraczającej "
            "15 000 zł. Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 91 ust. 2"),
            Podstawa("DU/2004/535", "art. 91 ust. 7a"),
        ),
    ),
    # Art. 90b ust. 1 i 4: korekta pojazdu w ciągu 60 miesięcy od miesiąca nabycia, proporcjonalnie do
    # pozostałego okresu korekty.
    Regula(
        klucz=VAT_MIESIECY_KOREKTY_POJAZDU,
        wartosc=Decimal("60"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 90b ust. 1 i 4 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): 60 miesięcy od miesiąca, "
            "w którym pojazd nabyto, sprowadzono albo oddano do używania."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 90b ust. 1"),
            Podstawa("DU/2004/535", "art. 90b ust. 4"),
        ),
    ),
    # Art. 90b ust. 6: pojazd o wartości początkowej do 15 000 zł koryguje się tylko przy zmianie w ciągu 12 miesięcy.
    Regula(
        klucz=VAT_PROG_POJAZDU_UST6,
        wartosc=Decimal("15000"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 90b ust. 6 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): próg wartości początkowej "
            "pojazdu, do którego korekta wymaga zmiany w ciągu 12 miesięcy."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(Podstawa("DU/2004/535", "art. 90b ust. 6"),),
    ),
    Regula(
        klucz=VAT_MIESIECY_POJAZDU_UST6,
        wartosc=Decimal("12"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 90b ust. 6 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): 12 miesięcy od miesiąca "
            "nabycia dla pojazdu do 15 000 zł."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(Podstawa("DU/2004/535", "art. 90b ust. 6"),),
    ),
    # Terminy VAT: zakres TERMINY, poza stemplem miesiąca i poza stemplem CIT.
    Regula(
        klucz=VAT_DNI_ULGI_ZLE_DLUGI,
        wartosc=Decimal("90"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 89a ust. 1a ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): wierzytelność uważa się "
            "za nieściągalną, gdy nie została uregulowana w ciągu 90 dni od terminu płatności. Sprawdzone "
            "16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 89a ust. 1a"),
        ),
    ),
    Regula(
        klucz=VAT_DZIEN_DEKLARACJI,
        wartosc=Decimal("25"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 103 ust. 1 i 2 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): deklarację za okres "
            "miesięczny i kwartalny składa się do 25. dnia miesiąca następującego po okresie. Sprawdzone "
            "16.12.2026 w tekście z ELI. Zmiany ust. 1, 1a i 2 od 1.01.2027 nie zmieniają tego dnia."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 103 ust. 1"),
            Podstawa("DU/2004/535", "art. 103 ust. 2"),
        ),
    ),
    Regula(
        klucz=VAT_DNI_KASOWA_NABYWCA_NIECZYNNY,
        wartosc=Decimal("180"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 pkt 2 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): przy metodzie "
            "kasowej obowiązek podatkowy powstaje z dniem otrzymania całości lub części zapłaty, nie "
            "później niż 180. dnia, licząc od dnia wydania towaru lub wykonania usługi, gdy nabywca nie "
            "jest podatnikiem VAT czynnym (pkt 1 dotyczy czynnego nabywcy, bez limitu). Sprawdzone "
            "17.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 21 ust. 1 pkt 2"),
        ),
    ),
    Regula(
        klucz=VAT_DNI_FAKTURY_BUDOWLANEJ,
        wartosc=Decimal("30"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 106i ust. 3 pkt 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): fakturę za usługę, "
            "o której mowa w art. 19a ust. 5 pkt 3 lit. a, wystawia się najpóźniej 30. dnia od dnia wykonania "
            "usługi. Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 106i ust. 3 pkt 1"),
        ),
    ),
    # Próg MPP: wartość brutto CAŁEJ faktury (kwota należności ogółem), nie suma pozycji z załącznika 15.
    Regula(
        klucz=VAT_PROG_MPP_BRUTTO,
        wartosc=Decimal("15000.00"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 108a ust. 1a ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): przy płatności za towary "
            "i usługi z załącznika nr 15, udokumentowane fakturą, której kwota należności ogółem przekracza "
            "15 000 zł, stosuje się MPP. Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 108a ust. 1a"),
            Podstawa("DU/2004/535", "zał. 15"),
        ),
    ),
    # Komunikat MPP: numer KSeF zamiast numeru faktury dla faktury ustrukturyzowanej od płatności z 1.01.2027.
    Regula(
        klucz=VAT_MPP_NUMER_KSEF_W_KOMUNIKACIE,
        wartosc=Decimal("0"),
        obowiazuje_od=date(2004, 5, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 108a ust. 3 pkt 3 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): numer faktury, a dla "
            "faktury ustrukturyzowanej numer KSeF. Przed 1.01.2027 w komunikacie idzie numer faktury. "
            "Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 108a ust. 3 pkt 3"),
        ),
    ),
    Regula(
        klucz=VAT_MPP_NUMER_KSEF_W_KOMUNIKACIE,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 108a ust. 3 pkt 3 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263) w brzmieniu nadanym "
            "ustawą z 5.08.2025 (Dz.U. 2025 poz. 1203): przepis przejściowy stosuje nowe brzmienie art. 108a "
            "do płatności dokonanych od 1.01.2027. Sprawdzone 16.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 108a ust. 3 pkt 3"),
        ),
    ),
    # Art. 19 pkt 2 Prawa przedsiębiorców: wejście w życie przepisów z 30.04.2018 (DU/2018/650, przypis 15 do DU/2018/646).
    Regula(
        klucz=PRAWO_PRZEDS_PROG_TRANSAKCJI,
        wartosc=Decimal("15000"),
        obowiazuje_od=date(2018, 4, 30),
        obowiazuje_do=None,
        zrodlo=(
            "art. 19 pkt 2 ustawy z 6.03.2018 Prawo przedsiębiorców (tekst jednolity Dz.U. 2026 poz. 1484): "
            "płatność za transakcję o jednorazowej wartości przekraczającej 15 000 zł (albo równowartość) "
            "idzie przez rachunek płatniczy. Wejście w życie 30.04.2018. Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/2018/646", "art. 19 pkt 2"),
        ),
    ),
    # Termin ZAW-NR: 7 dni od zlecenia przelewu. Ten sam termin jest w art. 22p ust. 4 pkt 1 PIT i w art. 15d ust. 4 pkt 1
    # CIT do 31.12.2026; od 1.01.2027 zostaje tylko w Ordynacji (DU/2026/1371 art. 1 pkt 2 lit. c i art. 2 pkt 4 lit. c
    # uchylają ust. 4 art. 22p i art. 15d).
    Regula(
        klucz=BIALA_LISTA_DNI_ZAW_NR,
        wartosc=Decimal("7"),
        obowiazuje_od=date(2018, 4, 30),
        obowiazuje_do=None,
        zrodlo=(
            "art. 117ba § 3 pkt 2 ustawy Ordynacja podatkowa (tekst jednolity Dz.U. 2026 poz. 622): "
            "zawiadomienie ZAW-NR w terminie 7 dni od dnia zlecenia przelewu. Art. 22p ust. 4 pkt 1 PIT "
            "(Dz.U. 2026 poz. 592) i art. 15d ust. 4 pkt 1 CIT (Dz.U. 2026 poz. 554) podają ten sam termin do "
            "31.12.2026. Okno od wejścia w życie przepisów z 2018 r. (DU/2018/650). Sprawdzone 16.12.2026 "
            "w tekstach z ELI."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/1997/926", "art. 117ba § 3 pkt 2"),
            Podstawa("DU/1991/350", "art. 22p ust. 4 pkt 1"),
            Podstawa("DU/1992/86", "art. 15d ust. 4 pkt 1"),
        ),
    ),
    # Płatność spoza wykazu wyłącza koszt tylko dla faktury wystawionej przed 1.01.2027 (DU/2026/1371 art. 3 ust. 2).
    Regula(
        klucz=BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2018, 4, 30),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 22p ust. 1 pkt 2 ustawy o PIT (tekst jednolity Dz.U. 2026 poz. 592) i art. 15d ust. 1 pkt 2 "
            "ustawy o CIT (Dz.U. 2026 poz. 554): płatność na rachunek spoza wykazu wyłącza koszt w tej części. "
            "Dla faktur wystawionych przed 1.01.2027 stosuje się to brzmienie (DU/2026/1371 art. 3 ust. 2). "
            "Sprawdzone 16.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 22p ust. 1 pkt 2"),
            Podstawa("DU/1992/86", "art. 15d ust. 1 pkt 2"),
        ),
    ),
    Regula(
        klucz=BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT,
        wartosc=Decimal("0"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22p ust. 1 ustawy o PIT i art. 15d ust. 1 ustawy o CIT w brzmieniu DU/2026/1371 art. 1 pkt 2 "
            "lit. a i art. 2 pkt 4 (od 1.01.2027): koszt wyłącza tylko płatność bez rachunku płatniczego, a "
            "płatność spoza wykazu rodzi odpowiedzialność z art. 117ba OP. Sprawdzone 16.12.2026 w tekście z ELI."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 22p ust. 1"),
            Podstawa("DU/1992/86", "art. 15d ust. 1"),
        ),
    ),
    # Zapłata poza MPP: 30 % podatku od pozycji z załącznika nr 15 (art. 108a ust. 7). Ust. 7 dodała ustawa
    # z 9.08.2019 (DU/2019/1751 art. 1 pkt 20 lit. c), w życie 1.11.2019; dla tej części nie ma przepisu
    # przejściowego. Wyłączenia z ust. 7 i 8 program nie widzi, więc skrzynka pokazuje pozycję, a nie zapis,
    # i podaje kwotę jako górną granicę.
    Regula(
        klucz=VAT_ZAPLATA_POZA_MPP_STAWKA,
        wartosc=Decimal("0.30"),
        obowiazuje_od=date(2019, 11, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 108a ust. 7 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): 30 % kwoty podatku przypadającej "
            "na nabyte towary lub usługi z załącznika nr 15, wykazanej na fakturze, za płatność z naruszeniem ust. 1a. "
            "Dodany ustawą z 9.08.2019 (Dz.U. 2019 poz. 1751, art. 1 pkt 20 lit. c), w życie 1.11.2019 (art. 18). "
            "Ustawa z 2023 (Dz.U. 2023 poz. 1598, pkt 27) zmienia w art. 108a tylko ust. 3 pkt 3, 3b i 3c, a ustawa "
            "z 2025 (Dz.U. 2025 poz. 1203) zmienia tylko przepis przejściowy tamtej zmiany, więc ust. 7 nie czeka na 2027. "
            "Wyłączenia: ust. 8 (dostawca rozliczył cały podatek) i zdanie drugie ust. 7 (osoby fizyczne ścigane za "
            "wykroczenie albo przestępstwo skarbowe). Sprawdzone 22.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 108a ust. 7"),
            Podstawa("DU/2004/535", "art. 108a ust. 8"),
            Podstawa("DU/2019/1751", "art. 1 pkt 20 lit. c"),
        ),
    ),
    # Koszt z faktury zapłaconej z pominięciem MPP. Okno wg daty wystawienia faktury, jak biała lista:
    # DU/2026/1371 art. 3 ust. 2 zostawia dawne brzmienie art. 22p i art. 15d dla faktur wystawionych przed 1.01.2027.
    Regula(
        klucz=MPP_ZAPLATA_POZA_MPP_WYKLUCZA_KOSZT,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2018, 7, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 22p ust. 1 pkt 3 ustawy o PIT (tekst jednolity Dz.U. 2026 poz. 592) i art. 15d ust. 1 pkt 3 "
            "ustawy o CIT (Dz.U. 2026 poz. 554): płatność z pominięciem MPP przy fakturze z wyrazami \"mechanizm "
            "podzielonej płatności\" nie jest kosztem w tej części. Dla faktur wystawionych przed 1.01.2027 stosuje "
            "się to brzmienie (DU/2026/1371 art. 3 ust. 2). Sprawdzone 17.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 22p ust. 1 pkt 3"),
            Podstawa("DU/1992/86", "art. 15d ust. 1 pkt 3"),
        ),
    ),
    Regula(
        klucz=MPP_ZAPLATA_POZA_MPP_WYKLUCZA_KOSZT,
        wartosc=Decimal("0"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22p ust. 1 ustawy o PIT i art. 15d ust. 1 ustawy o CIT w brzmieniu DU/2026/1371 art. 1 pkt 2 "
            "lit. a i art. 2 pkt 4 lit. a (dla faktur wystawionych od 1.01.2027): koszt wyłącza tylko płatność "
            "bez pośrednictwa rachunku płatniczego, pominięcie MPP już nie. Sprawdzone 17.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 22p ust. 1"),
            Podstawa("DU/1992/86", "art. 15d ust. 1"),
        ),
    ),
    # Rachunek VAT (art. 108b-108d ustawy o VAT). Od wejścia przepisów o rachunkach VAT; tak jak przy art. 108a,
    # okno od daty pierwszej wersji ustawy, a brzmienie zgodne z tekstem jednolitym 2026.
    Regula(
        klucz=VAT_RACHUNEK_TERMIN_POSTANOWIENIA_DNI,
        wartosc=Decimal("60"),
        obowiazuje_od=date(2018, 7, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 108b ust. 3 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): naczelnik wydaje postanowienie "
            "w terminie 60 dni od dnia otrzymania wniosku; liczenie wg art. 12 § 1 i § 5 Ordynacji podatkowej. "
            "Sprawdzone 17.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 108b ust. 3"),
            Podstawa("DU/1997/926", "art. 12 § 1"),
            Podstawa("DU/1997/926", "art. 12 § 5"),
        ),
    ),
    Regula(
        klucz=VAT_RACHUNEK_PROG_UDZIALU_MPP,
        wartosc=Decimal("0.95"),
        obowiazuje_od=date(2018, 7, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 108c ust. 2 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): co najmniej 95 % podatku "
            "naliczonego w deklaracji z faktur zapłaconych w MPP wyłącza art. 56b Ordynacji podatkowej. "
            "Sprawdzone 17.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 108c ust. 2"),
        ),
    ),
    Regula(
        klucz=VAT_RACHUNEK_DZIELNIK_OBNIZENIA,
        wartosc=Decimal("360"),
        obowiazuje_od=date(2018, 7, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 108d ust. 1 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263): wzór S = Z x r x n / 360. "
            "Sprawdzone 17.12.2026 w tekstach z ELI."
        ),
        zakres=ZAKRES_VAT,
        podstawy=(
            Podstawa("DU/2004/535", "art. 108d ust. 1"),
        ),
    ),
    # Punkt 1 przed 1.01.2027: wolne zawody (brzmienie z Dz.U. 2025 poz. 843).
    # Koniec okna to granica zmiany z Dz.U. 2026 poz. 1585, nie koniec
    # obowiązywania stawki — stawka 17% przechodzi na nowe brzmienie.
    Regula(
        klucz=RYCZALT_STAWKA_PKT_1,
        wartosc=Decimal("0.17"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "art. 12 ust. 1 pkt 1 ustawy o zryczałtowanym podatku dochodowym "
            "od niektórych przychodów osiąganych przez osoby fizyczne (tekst "
            "jednolity Dz.U. 2025 poz. 843; w 2026 r. art. 12 bez zmian wg "
            "Dz.U. 2026 poz. 779, 1098 i 1541) — 17% przychodów osiąganych w "
            "zakresie wolnych zawodów. Początek 2022-01-01 to początek kodowanego "
            "stanu prawnego, nie pierwsza data obowiązywania stawki."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 1"),
        ),
    ),
    # Punkt 1 od 1.01.2027: art. 3 pkt 3 lit. a ustawy (Dz.U. 2026 poz. 1585)
    # zmienia lit. a na wolne zawody. Lit. b (17% z najmu, dzierżawy
    # i własności intelektualnej od podmiotu powiązanego) nie jest tu zakodowana:
    # program takiego wpisu nie przyjmuje (`podatki/ryczalt.py`).
    Regula(
        klucz=RYCZALT_STAWKA_PKT_1,
        wartosc=Decimal("0.17"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 1 lit. a ustawy o zryczałtowanym podatku "
            "dochodowym w brzmieniu z art. 3 pkt 3 lit. a ustawy z 5.11.2026 "
            "(Dz.U. 2026 poz. 1585): 17% przychodów osiąganych w zakresie "
            "wolnych zawodów. Ustawa wchodzi w życie 1.01.2027 (art. 6), a "
            "stosuje się do przychodów uzyskanych od 1.01.2027 (art. 4 ust. 1)."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 1 lit. a"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_2,
        wartosc=Decimal("0.15"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 2 ustawy o zryczałtowanym podatku dochodowym "
            "(Dz.U. 2025 poz. 843, bez zmian w 2026 r.): 15% przychodów ze "
            "świadczenia usług wymienionych w lit. a–z (z lit. uchylonymi). "
            "Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 2"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_2A,
        wartosc=Decimal("0.14"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 2a ustawy o zryczałtowanym podatku dochodowym "
            "(Dz.U. 2025 poz. 843, bez zmian w 2026 r.): 14% przychodów ze "
            "świadczenia usług w zakresie opieki zdrowotnej, architektonicznych "
            "i inżynierskich, specjalistycznego projektowania. Początek 2022-01-01 "
            "to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 2a"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_2B,
        wartosc=Decimal("0.12"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 2b ustawy o zryczałtowanym podatku dochodowym "
            "(Dz.U. 2025 poz. 843, bez zmian w 2026 r.): 12% przychodów ze "
            "świadczenia usług związanych z oprogramowaniem i sprzętem "
            "komputerowym. Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 2b"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_3,
        wartosc=Decimal("0.10"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 3 ustawy o zryczałtowanym podatku dochodowym "
            "(Dz.U. 2025 poz. 843, bez zmian w 2026 r.): 10% przychodów ze "
            "świadczenia usług w zakresie kupna i sprzedaży nieruchomości na "
            "własny rachunek. Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 3"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_5,
        wartosc=Decimal("0.085"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 5 ustawy o zryczałtowanym podatku dochodowym "
            "(Dz.U. 2025 poz. 843, bez zmian w 2026 r.): 8,5% przychodów z "
            "działalności usługowej i pozostałych wymienionych w lit. a–h. "
            "Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 5"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_6,
        wartosc=Decimal("0.055"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 6 ustawy o zryczałtowanym podatku dochodowym "
            "(Dz.U. 2025 poz. 843, bez zmian w 2026 r.): 5,5% przychodów z "
            "działalności wytwórczej, robót budowlanych lub przewozów ładunków "
            "taborem powyżej 2 ton, i pozostałych wymienionych w lit. a–c. "
            "Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 6"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_7,
        wartosc=Decimal("0.03"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 7 ustawy o zryczałtowanym podatku dochodowym "
            "(Dz.U. 2025 poz. 843, bez zmian w 2026 r.): 3% przychodów wymienionych "
            "w lit. a–g, m.in. z działalności gastronomicznej i handlu usługowego. "
            "Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 7"),
        ),
    ),
    # Punkt 1 lit. b od 1.01.2027 (Dz.U. 2026 poz. 1585 art. 3 pkt 3 lit. a): najem, dzierżawa
    # i własność intelektualna od podmiotu powiązanego, 17%. Przed 2027 tej części nie ma.
    Regula(
        klucz=RYCZALT_STAWKA_PKT_1B,
        wartosc=Decimal("0.17"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 1 lit. b ustawy o zryczałtowanym podatku dochodowym w brzmieniu z "
            "art. 3 pkt 3 lit. a ustawy z 5.11.2026 (Dz.U. 2026 poz. 1585): 17% przychodów z tytułu "
            "umowy najmu, dzierżawy lub umowy o podobnym charakterze, własności intelektualnej i "
            "podobnych produktów, zawartej z podmiotem powiązanym. Stosuje się do przychodów od "
            "1.01.2027 (art. 4 ust. 1)."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 1 lit. b"),
        ),
    ),
    # Punkt 4: 8,5% przychodów do progu, 12,5% od nadwyżki. Próg 100 000 zł liczy się narastająco
    # w roku z przychodów punktu 4. Od 1.01.2027 nadwyżka od podmiotu powiązanego to 15%.
    Regula(
        klucz=RYCZALT_STAWKA_PKT_4_NISKA,
        wartosc=Decimal("0.085"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym (Dz.U. 2025 poz. 843; "
            "w 2026 r. bez zmian wg Dz.U. 2026 poz. 779, 1098 i 1541): 8,5% przychodów do kwoty "
            "100 000 zł. Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 4"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_4_WYSOKA,
        wartosc=Decimal("0.125"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym (Dz.U. 2025 poz. 843): "
            "12,5% przychodów od nadwyżki ponad kwotę 100 000 zł. Początek 2022-01-01 to początek "
            "kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 4"),
        ),
    ),
    Regula(
        klucz=RYCZALT_STAWKA_PKT_4_POWIAZANY,
        wartosc=Decimal("0.15"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym w brzmieniu z art. 3 "
            "pkt 3 lit. a ustawy z 5.11.2026 (Dz.U. 2026 poz. 1585): 15% przychodów od nadwyżki "
            "ponad kwotę 100 000 zł uzyskanych od podmiotu powiązanego. Stosuje się do przychodów od "
            "1.01.2027 (art. 4 ust. 1)."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 4"),
        ),
    ),
    Regula(
        klucz=RYCZALT_PROG_PKT_4,
        wartosc=Decimal("100000"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym (Dz.U. 2025 poz. 843): kwota "
            "100 000 zł, od której stawka rośnie z 8,5% do 12,5%, liczona narastająco w roku podatkowym. "
            "Początek 2022-01-01 to początek kodowanego stanu prawnego."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 4"),
        ),
    ),
    Regula(
        klucz=ODSETEKI_HANDLOWE_STOPA,
        wartosc=Decimal("0.1575"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=date(2024, 6, 30),
        zrodlo=(
            "obwieszczenie Ministra Rozwoju i Technologii z 22.12.2023 r. "
            "w sprawie wysokości odsetek ustawowych za opóźnienie w "
            "transakcjach handlowych (M.P. 2023 poz. 1465), wydane na "
            "podstawie art. 11c ustawy o przeciwdziałaniu nadmiernym "
            "opóźnieniom w transakcjach handlowych (t.j. Dz.U. 2023 "
            "poz. 1790), pkt 2: 15,75% w stosunku rocznym dla transakcji, "
            "w których dłużnikiem nie jest podmiot publiczny będący "
            "podmiotem leczniczym. Tekst obwieszczenia z API ELI "
            "(api.sejm.gov.pl/eli/acts/MP/2023/1465); ogłoszone w M.P. "
            "27.12.2023 r.; okno obowiązywania 1.01.2024–30.06.2024; sprawdzone w ELI 07.12.2026"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/2013/403", "art. 11c"),
            Podstawa("MP/2023/1465", "pkt 2"),
        ),
    ),
    Regula(
        klucz=ODSETEKI_HANDLOWE_STOPA,
        wartosc=Decimal("0.1575"),
        obowiazuje_od=date(2024, 7, 1),
        obowiazuje_do=date(2024, 12, 31),
        zrodlo=(
            "obwieszczenie Ministra Rozwoju i Technologii z 27.06.2024 r. "
            "w sprawie wysokości odsetek ustawowych za opóźnienie w "
            "transakcjach handlowych (M.P. 2024 poz. 546), wydane na "
            "podstawie art. 11c ustawy o przeciwdziałaniu nadmiernym "
            "opóźnieniom w transakcjach handlowych (t.j. Dz.U. 2023 "
            "poz. 1790), pkt 2: 15,75% w stosunku rocznym dla transakcji, "
            "w których dłużnikiem nie jest podmiot publiczny będący "
            "podmiotem leczniczym. Tekst obwieszczenia z API ELI "
            "(api.sejm.gov.pl/eli/acts/MP/2024/546); ogłoszone w M.P. "
            "28.06.2024 r.; okno obowiązywania 1.07.2024–31.12.2024; sprawdzone w ELI 07.12.2026"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/2013/403", "art. 11c"),
            Podstawa("MP/2024/546", "pkt 2"),
        ),
    ),
    Regula(
        klucz=ODSETEKI_HANDLOWE_STOPA,
        wartosc=Decimal("0.1575"),
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 6, 30),
        zrodlo=(
            "obwieszczenie Ministra Rozwoju i Technologii z 19.12.2024 r. "
            "w sprawie wysokości odsetek ustawowych za opóźnienie w "
            "transakcjach handlowych (M.P. 2024 poz. 1106), wydane na "
            "podstawie art. 11c ustawy o przeciwdziałaniu nadmiernym "
            "opóźnieniom w transakcjach handlowych (t.j. Dz.U. 2023 "
            "poz. 1790), pkt 2: 15,75% w stosunku rocznym dla transakcji, "
            "w których dłużnikiem nie jest podmiot publiczny będący "
            "podmiotem leczniczym. Tekst obwieszczenia z API ELI "
            "(api.sejm.gov.pl/eli/acts/MP/2024/1106); ogłoszone w M.P. "
            "27.12.2024 r.; okno obowiązywania 1.01.2025–30.06.2025"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/2013/403", "art. 11c"),
            Podstawa("MP/2024/1106", "pkt 2"),
        ),
    ),
    Regula(
        klucz=ODSETEKI_HANDLOWE_STOPA,
        wartosc=Decimal("0.1525"),
        obowiazuje_od=date(2025, 7, 1),
        obowiazuje_do=date(2025, 12, 31),
        zrodlo=(
            "obwieszczenie Ministra Rozwoju i Technologii z 20.06.2025 r. "
            "w sprawie wysokości odsetek ustawowych za opóźnienie w "
            "transakcjach handlowych (M.P. 2025 poz. 602), pkt 2: 15,25% "
            "w stosunku rocznym dla transakcji, w których dłużnikiem nie "
            "jest podmiot publiczny będący podmiotem leczniczym. "
            "Tekst obwieszczenia z API ELI "
            "(api.sejm.gov.pl/eli/acts/MP/2025/602)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/2013/403", "art. 11c"),
            Podstawa("MP/2025/602", "pkt 2"),
        ),
    ),
    Regula(
        klucz=ODSETEKI_HANDLOWE_STOPA,
        wartosc=Decimal("0.14"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 6, 30),
        zrodlo=(
            "obwieszczenie Ministra Finansów i Gospodarki z 11.12.2025 r. "
            "w sprawie wysokości odsetek ustawowych za opóźnienie w "
            "transakcjach handlowych (M.P. 2025 poz. 1257), pkt 2: 14% "
            "w stosunku rocznym dla transakcji, w których dłużnikiem nie "
            "jest podmiot publiczny będący podmiotem leczniczym. "
            "Tekst obwieszczenia z API ELI "
            "(api.sejm.gov.pl/eli/acts/MP/2025/1257)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/2013/403", "art. 11c"),
            Podstawa("MP/2025/1257", "pkt 2"),
        ),
    ),
    Regula(
        klucz=ODSETEKI_HANDLOWE_STOPA,
        wartosc=Decimal("0.1375"),
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "obwieszczenie Ministra Finansów i Gospodarki z 22.06.2026 r. "
            "w sprawie wysokości odsetek ustawowych za opóźnienie w "
            "transakcjach handlowych (M.P. 2026 poz. 642), pkt 2: 13,75% "
            "w stosunku rocznym dla transakcji, w których dłużnikiem nie "
            "jest podmiot publiczny będący podmiotem leczniczym. Okno kończy "
            "się 31.12.2026. Obwieszczenie na 1.01.2027 (M.P. 2026 poz. 1231) jest "
            "w następnej regule; rejestr nie zgaduje stawki na okres bez obwieszczenia. "
            "Tekst obwieszczenia z API ELI (api.sejm.gov.pl/eli/acts/MP/2026/642)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/2013/403", "art. 11c"),
            Podstawa("MP/2026/642", "pkt 2"),
        ),
    ),
    Regula(
        klucz=ODSETEKI_HANDLOWE_STOPA,
        wartosc=Decimal("0.1375"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 6, 30),
        zrodlo=(
            "obwieszczenie Ministra Finansów i Gospodarki z 14.12.2026 r. "
            "w sprawie wysokości odsetek ustawowych za opóźnienie w "
            "transakcjach handlowych (M.P. 2026 poz. 1231), pkt 2: 13,75% "
            "w stosunku rocznym dla transakcji, w których dłużnikiem nie "
            "jest podmiot publiczny będący podmiotem leczniczym. Pkt 1 (11,75%, "
            "dłużnik publiczny podmiot leczniczy) nie ma wpisu: założenie wezwania "
            "wyklucza ten przypadek. Tekst obwieszczenia z API ELI "
            "(api.sejm.gov.pl/eli/acts/MP/2026/1231)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/2013/403", "art. 11c"),
            Podstawa("MP/2026/1231", "pkt 2"),
        ),
    ),
    # Stawki wpłat PPK są w ustawie, nie w ogłoszeniu, więc okno bezterminowe. Ustawa wchodzi
    # w życie 1.01.2019 (art. 144); od tej daty wpłata podstawowa wynosi 1,5% (art. 26 ust. 1).
    Regula(
        klucz=PPK_WPLATA_PRACODAWCY_STAWKA,
        wartosc=Decimal("0.015"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 26 ust. 1 ustawy o pracowniczych planach kapitałowych (Dz.U. 2026 poz. 192, "
            "t.j.): wpłata podstawowa finansowana przez podmiot zatrudniający wynosi 1,5% "
            "wynagrodzenia (art. 2 pkt 40: podstawa wymiaru E/R bez limitu 30-krotności). "
            "Wpłaty finansowane przez podmiot zatrudniający nie wchodzą do podstawy E/R (art. 26 ust. 5)"
        ),
        podstawy=(
            Podstawa("DU/2018/2215", "art. 26 ust. 1"),
        ),
    ),
    Regula(
        klucz=PPK_WPLATA_UCZESTNIKA_STAWKA,
        wartosc=Decimal("0.02"),
        obowiazuje_od=date(2019, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 27 ust. 1 ustawy o pracowniczych planach kapitałowych (Dz.U. 2026 poz. 192, "
            "t.j.): wpłata podstawowa finansowana przez uczestnika PPK wynosi 2% wynagrodzenia; "
            "potrącana z wynagrodzenia po opodatkowaniu (art. 27 ust. 9)"
        ),
        podstawy=(
            Podstawa("DU/2018/2215", "art. 27 ust. 1"),
        ),
    ),
    Regula(
        klucz=AMORT_DEGRESYWNA_WSPOLCZYNNIK,
        wartosc=Decimal("2.0"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22k ust. 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): odpis w pierwszym roku "
            "używania maszyny lub środka transportu (bez samochodów osobowych) z podwyższeniem "
            "stawki Wykazu współczynnikiem niewyższym niż 2,0. Od 2018 r. wartość jest ta sama, a wcześniejszych lat reguła nie obejmuje."
        ),
        podstawy=(Podstawa("DU/1991/350", "art. 22k ust. 1"),),
    ),
    Regula(
        klucz=AMORT_DEGRESYWNA_WSPOLCZYNNIK_CIT,
        wartosc=Decimal("2.0"),
        obowiazuje_od=date(2000, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 16k ust. 1 ustawy o CIT (t.j. Dz.U. 2026 poz. 554): odpis w pierwszym roku "
            "używania maszyny lub środka transportu (bez samochodów osobowych) z podwyższeniem "
            "stawki Wykazu współczynnikiem nie wyższym niż 2,0. Ta sama wartość w tekstach jednolitych "
            "Dz.U. 2000 nr 54 poz. 654, 2011 poz. 397, 2016 poz. 1888, 2019 poz. 865, 2021 poz. 1800, "
            "2023 poz. 2805 i 2025 poz. 278. Lata 2001–2010 nie są sprawdzone osobno, a przed 2000 r. "
            "nie sprawdzono wcale."
        ),
        podstawy=(Podstawa("DU/1992/86", "art. 16k ust. 1"),),
        zakres=ZAKRES_AMORTYZACJA,
    ),
    Regula(
        klucz=AMORT_JEDNORAZOWY_LIMIT_EURO,
        wartosc=Decimal("50000"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22k ust. 7 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): limit jednorazowych odpisów "
            "w roku podatkowym, w euro; przeliczenie na złote wg art. 22k ust. 12. Od 2018 r. wartość jest ta sama, a wcześniejszych lat reguła nie obejmuje."
        ),
        podstawy=(Podstawa("DU/1991/350", "art. 22k ust. 7"),),
    ),
    Regula(
        klucz=AMORT_JEDNORAZOWY_PROG_ZL,
        wartosc=Decimal("10000"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22k ust. 9 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): odpisy od wartości początkowej "
            "nieprzekraczającej 10 000 zł nie wchodzą do limitu jednorazowych odpisów. Próg 10 000 zł obowiązuje od 1.01.2018 na podstawie DU/2017/2175."
        ),
        podstawy=(Podstawa("DU/1991/350", "art. 22k ust. 9"),),
    ),
    Regula(
        klucz=AMORT_ZMIANA_STAWKI_OD_ROKU,
        wartosc=Decimal("2027"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22i ust. 9 ustawy o PIT i art. 16i ust. 9 ustawy o CIT (DU/2026/1585 art. 1 pkt 9 "
            "i art. 2 pkt 8): stawkę na dany rok można podwyższyć albo obniżyć do terminu złożenia "
            "zeznania za ten rok; przepis stosuje się do dochodów od 1 stycznia 2027 (art. 4 ust. 1 i 2)."
        ),
        podstawy=(
            Podstawa("DU/2026/1585", "art. 1 pkt 9"),
            Podstawa("DU/2026/1585", "art. 2 pkt 8"),
        ),
        zakres=ZAKRES_AMORTYZACJA,
    ),
    Regula(
        klucz=AMORT_PODWYZSZENIE_BUDYNKI_POGORSZONE,
        wartosc=Decimal("1.2"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22i ust. 2 pkt 1 lit. a ustawy o PIT (t.j. Dz.U. 2026 poz. 592): budynki i budowle "
            "używane w warunkach pogorszonych, współczynnik niewyższy niż 1,2."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 1 lit. a"),
            Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 1 lit. a"),
        ),
        zakres=ZAKRES_AMORTYZACJA,
    ),
    Regula(
        klucz=AMORT_PODWYZSZENIE_BUDYNKI_ZLE,
        wartosc=Decimal("1.4"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22i ust. 2 pkt 1 lit. b ustawy o PIT (t.j. Dz.U. 2026 poz. 592): budynki i budowle "
            "używane w warunkach złych, współczynnik niewyższy niż 1,4."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 1 lit. b"),
            Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 1 lit. b"),
        ),
        zakres=ZAKRES_AMORTYZACJA,
    ),
    Regula(
        klucz=AMORT_PODWYZSZENIE_INTENSYWNE,
        wartosc=Decimal("1.4"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22i ust. 2 pkt 2 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): maszyny, urządzenia i środki "
            "transportu używane bardziej intensywnie niż przeciętnie, współczynnik niewyższy niż 1,4."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 2"),
            Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 2"),
        ),
        zakres=ZAKRES_AMORTYZACJA,
    ),
    Regula(
        klucz=AMORT_PODWYZSZENIE_SZYBKI_POSTEP,
        wartosc=Decimal("2.0"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22i ust. 2 pkt 3 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): maszyny i urządzenia grup 4–6 "
            "i 8 KŚT poddane szybkiemu postępowi technicznemu, współczynnik niewyższy niż 2,0."
        ),
        podstawy=(
            Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 3"),
            Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 3"),
        ),
        zakres=ZAKRES_AMORTYZACJA,
    ),
    Regula(
        klucz=SAMOCHOD_LIMIT_KAT_A,
        wartosc=Decimal("225000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 23 ust. 1 pkt 4 lit. a ustawy o PIT (t.j. Dz.U. 2026 poz. 592): samochód elektryczny lub wodorowy.",
        podstawy=(Podstawa("DU/1991/350", "art. 23 ust. 1 pkt 4 lit. a"),),
    ),
    Regula(
        klucz=SAMOCHOD_LIMIT_KAT_B,
        wartosc=Decimal("150000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 23 ust. 1 pkt 4 lit. b ustawy o PIT (t.j. Dz.U. 2026 poz. 592) w brzmieniu z ustawy "
            "Dz.U. 2026 poz. 1585, art. 1 pkt 10: samochód osobowy z silnikiem spalinowym o emisji CO2 poniżej "
            "50 g/km, potwierdzonej co najmniej jednym z dowodów z tej litery (CEPiK, świadectwo zgodności, "
            "świadectwo indywidualnego dopuszczenia, dokument DTD). Stosuje się do dochodów od 1.01.2026 "
            "(art. 4 ust. 1 pkt 2 tej ustawy); przepis wszedł w życie z dniem ogłoszenia (art. 6)."
        ),
        podstawy=(Podstawa("DU/1991/350", "art. 23 ust. 1 pkt 4 lit. b"),),
    ),
    Regula(
        klucz=SAMOCHOD_LIMIT_KAT_C,
        wartosc=Decimal("100000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 23 ust. 1 pkt 4 lit. c ustawy o PIT (t.j. Dz.U. 2026 poz. 592) w brzmieniu z Dz.U. 2026 "
            "poz. 1585, art. 1 pkt 10: samochodu osobowego innego niż określony w lit. a i b, czyli także o emisji "
            "50 g/km i wyższej albo o emisji poniżej 50 g/km bez dowodu z lit. b. Stosuje się do dochodów od "
            "1.01.2026 (art. 4 ust. 1 pkt 2 tej ustawy); przepis wszedł w życie z dniem ogłoszenia (art. 6)."
        ),
        podstawy=(Podstawa("DU/1991/350", "art. 23 ust. 1 pkt 4 lit. c"),),
    ),
    Regula(
        klucz=SAMOCHOD_LIMIT_KAT_C_PRZED_2026,
        wartosc=Decimal("150000"),
        obowiazuje_od=NOWE_LIMITY_SAMOCHODU_OD,
        obowiazuje_do=None,
        zrodlo=(
            "art. 23 ust. 1 pkt 4 lit. c ustawy o PIT w brzmieniu sprzed nowelizacji Dz.U. 2021 poz. 2269: "
            "150 000 zł dla samochodu osobowego spalinowego wprowadzonego do ewidencji przed 1.01.2026. "
            "Art. 30 tej ustawy: do pojazdów wprowadzonych do ewidencji przed wejściem w życie nowego art. 23 "
            "ust. 1 pkt 4 i 47a stosuje się przepisy dotychczasowe; zmiany od 1.01.2026 (art. 41 pkt 4). "
            "Stosuje się do odpisów samochodu wprowadzonego do ewidencji przed 1.01.2026; wybór po dacie wprowadzenia, nie po miesiącu odpisu. "
            "Leasing operacyjny i najem (pkt 47a) tego klucza nie wybierają: ich samochód nie jest w ewidencji podatnika, a art. 30 obejmuje tylko pojazdy wprowadzone do ewidencji."
        ),
        podstawy=(Podstawa("DU/1991/350", "art. 23 ust. 1 pkt 4 lit. c"),),
    ),
    Regula(
        klucz=SAMOCHOD_LIMIT_UBEZPIECZENIE,
        wartosc=Decimal("150000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 23 ust. 1 pkt 47 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): składki na ubezpieczenie samochodu w proporcji do 150 000 zł.",
        podstawy=(Podstawa("DU/1991/350", "art. 23 ust. 1 pkt 47"),),
    ),
    Regula(
        klucz=SAMOCHOD_UDZIAL_WYLACZONY_46A,
        wartosc=Decimal("0.25"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 23 ust. 1 pkt 46a ustawy o PIT (t.j. Dz.U. 2026 poz. 592): 25 % wydatków na używanie samochodu w użytku mieszanym nie jest kosztem.",
        podstawy=(Podstawa("DU/1991/350", "art. 23 ust. 1 pkt 46a"),),
    ),
    Regula(
        klucz=SAMOCHOD_UDZIAL_POZA_MAJATKIEM,
        wartosc=Decimal("0.20"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 23 ust. 1 pkt 46 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): samochód niebędący składnikiem majątku firmy, koszty w 20 %.",
        podstawy=(Podstawa("DU/1991/350", "art. 23 ust. 1 pkt 46"),),
    ),
    Regula(
        klucz=CIT_SAMOCHOD_LIMIT_KAT_A,
        wartosc=Decimal("225000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 16 ust. 1 pkt 4 lit. a ustawy o CIT (t.j. Dz.U. 2026 poz. 554): samochód elektryczny lub wodorowy; ten sam limit dla pkt 49a (ust. 5e).",
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 4 lit. a"), Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 49a ust. 5e")),
    ),
    Regula(
        klucz=CIT_SAMOCHOD_LIMIT_KAT_B,
        wartosc=Decimal("150000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 16 ust. 1 pkt 4 lit. b ustawy o CIT (t.j. Dz.U. 2026 poz. 554): samochód osobowy "
            "o emisji CO2 silnika spalinowego poniżej 50 g/km; limit dla pkt 49a."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 4 lit. b"), Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 49a")),
    ),
    Regula(
        klucz=CIT_SAMOCHOD_LIMIT_KAT_C,
        wartosc=Decimal("100000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 16 ust. 1 pkt 4 lit. c ustawy o CIT (t.j. Dz.U. 2026 poz. 554): samochód osobowy "
            "o emisji CO2 silnika spalinowego równej lub wyższej niż 50 g/km; limit dla pkt 49a."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 4 lit. c"), Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 49a")),
    ),
    Regula(
        klucz=CIT_SAMOCHOD_LIMIT_KAT_C_PRZED_2026,
        wartosc=Decimal("150000"),
        obowiazuje_od=NOWE_LIMITY_SAMOCHODU_OD,
        obowiazuje_do=None,
        zrodlo=(
            "art. 16 ust. 1 pkt 4 lit. c ustawy o CIT w brzmieniu sprzed nowelizacji Dz.U. 2021 poz. 2269: "
            "150 000 zł dla samochodu osobowego spalinowego wprowadzonego do ewidencji przed 1.01.2026 "
            "(art. 30 tej ustawy, zmiany od 1.01.2026 wg art. 41 pkt 4). Stosuje się do odpisów samochodu wprowadzonego do ewidencji przed 1.01.2026; leasing i najem (pkt 49a) tego klucza nie wybierają, bo ich samochód nie jest w ewidencji podatnika."
        ),
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 4 lit. c"),),
    ),
    Regula(
        klucz=CIT_SAMOCHOD_UDZIAL_WYLACZONY_51,
        wartosc=Decimal("0.25"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 16 ust. 1 pkt 51 ustawy o CIT (t.j. Dz.U. 2026 poz. 554): 25 % wydatków na używanie samochodu osobowego w użytku mieszanym nie jest kosztem.",
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 51"),),
    ),
    Regula(
        klucz=CIT_ZLE_DLUGI_DNI,
        wartosc=Decimal("90"),
        obowiazuje_od=date(2020, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 18f ust. 1 pkt 1 i 2 ustawy o CIT (t.j. Dz.U. 2026 poz. 554): 90 dni od dnia upływu terminu zapłaty, liczonych od pierwszego dnia po terminie (ust. 11).",
        zakres=ZAKRES_CIT,
        podstawy=(
            Podstawa("DU/1992/86", "art. 18f ust. 1 pkt 1"),
            Podstawa("DU/1992/86", "art. 18f ust. 1 pkt 2"),
            Podstawa("DU/1992/86", "art. 18f ust. 11"),
        ),
    ),
    Regula(
        klucz=CIT_ZLE_DLUGI_LAT_OD_FAKTURY,
        wartosc=Decimal("2"),
        obowiazuje_od=date(2020, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 18f ust. 10 pkt 2 ustawy o CIT (t.j. Dz.U. 2026 poz. 554): od daty wystawienia faktury nie mogą upłynąć 2 lata, licząc od końca roku kalendarzowego wystawienia.",
        zakres=ZAKRES_CIT,
        podstawy=(Podstawa("DU/1992/86", "art. 18f ust. 10 pkt 2"),),
    ),
    Regula(
        klucz=KOREKTA_PROG_UZASADNIENIA,
        wartosc=Decimal("10000"),
        obowiazuje_od=date(2026, 10, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa z 29.05.2026 o zmianie ustawy Ordynacja podatkowa (Dz.U. 2026 poz. 846), art. 1 pkt 22 lit. c "
            "(art. 81 § 2b OP): korektę deklaracji, z której wynika nadpłata w wysokości większej niż 10 000 zł, "
            "składa się wraz z pisemnym uzasadnieniem przyczyn korekty. Wchodzi w życie 1.10.2026 (art. 35). "
            "Przed tą datą żaden przepis nie wymaga uzasadnienia; tekst jednolity Dz.U. 2026 poz. 622 "
            "tego paragrafu nie zawiera."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1997/926", "art. 81 § 2b"),),
    ),
    # Art. 70 § 1 OP (tekst jednolity Dz.U. 2026 poz. 622): zobowiązanie podatkowe przedawnia się z upływem
    # 5 lat, licząc od końca roku kalendarzowego, w którym upłynął termin płatności. Okno od 1.01.2026 jak przy
    # progu korekty. Zakres INFORMACYJNY: liczba nie wchodzi do podatku, wyznacza tylko, kiedy wolno usunąć
    # dokument z ksiąg.
    Regula(
        klucz=PRZEDAWNIENIE_ZOBOWIAZANIA_LAT,
        wartosc=Decimal("5"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_INFORMACYJNY,
        zrodlo=(
            "ustawa Ordynacja podatkowa, tekst jednolity Dz.U. 2026 poz. 622 (ELI DU/1997/926), art. 70 § 1: "
            "zobowiązanie podatkowe przedawnia się z upływem 5 lat, licząc od końca roku kalendarzowego, w którym "
            "upłynął termin płatności podatku. Okno od 1.01.2026 jak przy progu korekty."
        ),
        podstawy=(Podstawa("DU/1997/926", "art. 70 § 1"),),
    ),
    Regula(
        klucz=PRZEDAWNIENIE_SKLADEK_LAT,
        wartosc=Decimal("5"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_INFORMACYJNY,
        zrodlo=(
            "ustawa o systemie ubezpieczeń społecznych, tekst jednolity Dz.U. 2026 poz. 1474 (ELI DU/1998/887), "
            "art. 24 ust. 4: należności z tytułu składek przedawniają się po 5 latach od dnia, w którym stały się wymagalne."
        ),
        podstawy=(Podstawa("DU/1998/887", "art. 24 ust. 4"),),
    ),
    Regula(
        klucz=ZWROT_NADPLATY_MIESIECY_KOREKTA,
        wartosc=Decimal("2"),
        obowiazuje_od=date(2026, 10, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_INFORMACYJNY,
        zrodlo=(
            "ustawa z 29.05.2026 o zmianie ustawy Ordynacja podatkowa (Dz.U. 2026 poz. 846), art. 1 pkt 18 lit. a "
            "(art. 77 § 1 pkt 6 lit. a OP): nadpłata ze skorygowanej deklaracji po terminie podlega zwrotowi w "
            "2 miesiące od jej złożenia. Dolna granica 3 miesięcy od złożenia zeznania lub deklaracji pierwotnej dotyczy "
            "tylko zeznań i deklaracji z art. 73 § 2 OP, więc nie dotyczy VAT. "
            "Wchodzi w życie 1.10.2026 (art. 35); korekta złożona wcześniej ma 3 miesiące od korekty (art. 22)."
        ),
        podstawy=(Podstawa("DU/1997/926", "art. 77 § 1"),),
    ),
    Regula(
        klucz=ZWROT_NADPLATY_MIESIECY_ZLOZENIA,
        wartosc=Decimal("3"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_INFORMACYJNY,
        zrodlo=(
            "ustawa Ordynacja podatkowa, tekst jednolity Dz.U. 2026 poz. 622 (ELI DU/1997/926), art. 77 § 2 pkt 3 "
            "(korekta złożona przed upływem terminu na deklarację, a przed 1.10.2026 także po nim): 3 miesiące od korekty. "
            "Dolnej granicy od deklaracji pierwotnej z art. 77 § 1 pkt 6 lit. a w brzmieniu z Dz.U. 2026 poz. 846 nie ma dla VAT: "
            "odnosi się ona do zeznań i deklaracji z art. 73 § 2 OP."
        ),
        podstawy=(Podstawa("DU/1997/926", "art. 77 § 2"),),
    ),
    Regula(
        klucz=ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=date(2027, 9, 16),
        zakres=ZAKRES_TERMINY,
        zrodlo=(
            "ustawa z 27.08.2004 o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych (ELI DU/2004/2135), "
            "art. 81 ust. 2m–2n: zwrot nadpłaty składki zdrowotnej następuje na wniosek RZS-R złożony w terminie miesiąca "
            "od upływu terminu złożenia zeznania; koniec obowiązku 16.09.2027 według ustawy z 19.11.2026 (Dz.U. 2026 poz. 1713), "
            "art. 1 pkt 25 lit. c i art. 11 pkt 2. Data sprawdzenia źródła: 22.12.2026."
        ),
        podstawy=(
            Podstawa("DU/2004/2135", "art. 81 ust. 2m"),
            Podstawa("DU/2004/2135", "art. 81 ust. 2n"),
        ),
    ),
    Regula(
        klucz=ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R,
        wartosc=Decimal("0"),
        obowiazuje_od=date(2027, 9, 17),
        obowiazuje_do=None,
        zakres=ZAKRES_TERMINY,
        zrodlo=(
            "ustawa z 19.11.2026 o zmianie ustawy o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych "
            "oraz niektórych innych ustaw (Dz.U. 2026 poz. 1713), art. 1 pkt 25 lit. c (uchylenie art. 81 ust. 2n–2p) "
            "i art. 11 pkt 2 (wejście w życie po 9 miesiącach od ogłoszenia 16.12.2026, czyli 17.09.2027). "
            "Od tego dnia zwrot idzie z urzędu według art. 81 ust. 2m, bez wniosku. Data sprawdzenia źródła: 22.12.2026."
        ),
        podstawy=(
            Podstawa("DU/2026/1713", "art. 1 pkt 25 lit. c"),
            Podstawa("DU/2026/1713", "art. 11 pkt 2"),
        ),
    ),
    Regula(
        klucz=ZAPLATA_DNI_OD_DORECZENIA,
        wartosc=Decimal("14"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_INFORMACYJNY,
        zrodlo=(
            "ustawa Ordynacja podatkowa, tekst jednolity Dz.U. 2026 poz. 622 (ELI DU/1997/926), art. 47 § 1: "
            "termin płatności wynosi 14 dni od dnia doręczenia decyzji ustalającej wysokość zobowiązania."
        ),
        podstawy=(Podstawa("DU/1997/926", "art. 47 § 1"),),
    ),
    Regula(
        klucz=PCC_UMOWA_SPOLKI_STAWKA,
        wartosc=Decimal("0.005"),
        obowiazuje_od=date(2001, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 7 ust. 1 pkt 9 ustawy z dnia 9 września 2000 r. o podatku od czynności "
            "cywilnoprawnych (t.j. Dz.U. 2026 poz. 191): od umowy spółki 0,5 %. Ustawa wchodzi "
            "w życie 1 stycznia 2001 r. (art. 16)."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2000/959", "art. 7 ust. 1 pkt 9"),),
    ),
    Regula(
        klucz=PCC_RUCHOMOSCI_STAWKA,
        wartosc=Decimal("0.02"),
        obowiazuje_od=date(2001, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 7 ust. 1 pkt 1 lit. a ustawy z dnia 9 września 2000 r. o podatku od czynności "
            "cywilnoprawnych (t.j. Dz.U. 2026 poz. 191): od sprzedaży rzeczy ruchomych 2 %. Tekst "
            "z ELI, stawka bez zmian w tekście jednolitym 2026."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2000/959", "art. 7 ust. 1 pkt 1 lit. a"),),
    ),
    Regula(
        klucz=PCC_RUCHOMOSCI_PROG_ZWOLNIENIA,
        wartosc=Decimal("1000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 11, 2),
        zrodlo=(
            "art. 9 pkt 6 ustawy o podatku od czynności cywilnoprawnych: sprzedaż rzeczy ruchomych "
            "jest zwolniona, gdy podstawa nie przekracza kwoty; przed 3.11.2026 ta kwota to 1000 zł "
            "(DU/2026/1354 art. 3, zastępuje „1000 zł” na „3000 zł”). Okno od 1.01.2026: wcześniejsze "
            "czynności nie były sprawdzone, więc program odmawia ich liczenia."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2000/959", "art. 9 pkt 6"), Podstawa("DU/2026/1354", "art. 3")),
    ),
    Regula(
        klucz=PCC_RUCHOMOSCI_PROG_ZWOLNIENIA,
        wartosc=Decimal("3000"),
        obowiazuje_od=date(2026, 11, 3),
        obowiazuje_do=None,
        zrodlo=(
            "art. 9 pkt 6 ustawy o podatku od czynności cywilnoprawnych w brzmieniu DU/2026/1354 art. 3: "
            "zwolnienie do 3000 zł od 3.11.2026 (art. 11: 14 dni po ogłoszeniu 19.10.2026). Czynności "
            "sprzed tej daty idą według dawnego brzmienia (art. 10 tej ustawy)."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2000/959", "art. 9 pkt 6"), Podstawa("DU/2026/1354", "art. 3")),
    ),
    Regula(
        klucz=PCC_POZYCZKA_STAWKA,
        wartosc=Decimal("0.005"),
        obowiazuje_od=date(2001, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 7 ust. 1 pkt 4 ustawy o podatku od czynności cywilnoprawnych (t.j. Dz.U. 2026 poz. 191): "
            "od umowy pożyczki 0,5 %, z zastrzeżeniem ust. 5 (stawka 20 %, gdy podatek nie został "
            "zapłacony i podatnik powołuje się na pożyczkę przed organem). Stawka z tekstu jednolitego 2026."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2000/959", "art. 7 ust. 1 pkt 4"),),
    ),
    Regula(
        klucz=PCC_POZYCZKA_PROG_ZWOLNIENIA,
        wartosc=Decimal("1000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 9 pkt 10 lit. d ustawy o podatku od czynności cywilnoprawnych (t.j. Dz.U. 2026 poz. 191): "
            "pożyczka między podmiotami innymi niż z lit. b i c jest zwolniona, gdy kwota nie przekracza "
            "1000 zł. Ustawa z 2026 (DU/2026/1354) tej kwoty nie zmienia. Okno od 1.01.2026: wcześniejsze "
            "czynności nie były sprawdzone, więc program odmawia ich liczenia."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2000/959", "art. 9 pkt 10 lit. d"),),
    ),
    Regula(
        klucz=DYWIDENDA_PIT_STAWKA,
        wartosc=Decimal("0.19"),
        obowiazuje_od=date(2004, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30a ust. 1 pkt 4 ustawy o PIT (tekst jednolity Dz.U. 2026 poz. 592): "
            "dywidendy i inne przychody z tytułu udziału w zyskach osób prawnych, 19 %, "
            "pobierane przez płatnika przy wypłacie (art. 41 ust. 4). Zmiana z DU/2026/1585 "
            "od 1.01.2027 (art. 30a ust. 19a) dotyczy pomniejszenia z ust. 19 przy zysku "
            "z ryczałtu, nie stawki. Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_WYPLATY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 30a ust. 1 pkt 4"),
            Podstawa("DU/1991/350", "art. 41 ust. 4"),
        ),
    ),
    Regula(
        klucz=CIT_EST_STAWKA_MALY,
        wartosc=Decimal("0.10"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 28o ust. 1 pkt 1 ustawy o CIT (rozdział 6b, tekst jednolity Dz.U. 2026 poz. 554): "
            "10 % podstawy opodatkowania ryczałtem dla małego podatnika oraz podatnika rozpoczynającego "
            "prowadzenie działalności. Zmiana ustawa z 2021 r. (Dz.U. 2021 poz. 2105, zmiana art. 28o ust. 1 "
            "pkt 1) wchodzi w życie 1.01.2022 (art. 89 tej ustawy, punktu nie ma w wyjątkach); za 2021 r. "
            "program odmawia."
        ),
        zakres=ZAKRES_CIT_ESTONSKI,
        podstawy=(
            Podstawa("DU/1992/86", "art. 28o ust. 1 pkt 1"),
        ),
    ),
    Regula(
        klucz=CIT_EST_STAWKA_POZOSTALY,
        wartosc=Decimal("0.20"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 28o ust. 1 pkt 2 ustawy o CIT (rozdział 6b, tekst jednolity Dz.U. 2026 poz. 554): "
            "20 % podstawy opodatkowania ryczałtem dla podatnika innego niż mały i rozpoczynający. "
            "Zmiana ustawą z 2021 r. (Dz.U. 2021 poz. 2105, zmiana art. 28o ust. 1 pkt 2) wchodzi w życie "
            "1.01.2022 (art. 89); za 2021 r. program odmawia."
        ),
        zakres=ZAKRES_CIT_ESTONSKI,
        podstawy=(
            Podstawa("DU/1992/86", "art. 28o ust. 1 pkt 2"),
        ),
    ),
    Regula(
        klucz=PIT_EST_POMNIEJSZENIE_MALY,
        wartosc=Decimal("0.90"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30a ust. 19 pkt 1 ustawy o PIT (tekst jednolity Dz.U. 2026 poz. 592): "
            "90 % kwoty z iloczynu udziału wspólnika w zysku i należnego ryczałtu od zysku opodatkowanego "
            "stawką 10 % (art. 28o ust. 1 pkt 1 ustawy o CIT). Data początku obowiązywania ustawiona "
            "od 1.01.2022 (Dz.U. 2021 poz. 2105, art. 89), razem z CIT_EST_STAWKA_MALY"
        ),
        zakres=ZAKRES_WYPLATY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 30a ust. 19 pkt 1"),
        ),
    ),
    Regula(
        klucz=PIT_EST_POMNIEJSZENIE_POZOSTALY,
        wartosc=Decimal("0.70"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30a ust. 19 pkt 2 ustawy o PIT (tekst jednolity Dz.U. 2026 poz. 592): "
            "70 % kwoty z iloczynu udziału wspólnika w zysku i należnego ryczałtu od zysku opodatkowanego "
            "stawką 20 % (art. 28o ust. 1 pkt 2 ustawy o CIT). Data początku obowiązywania ustawiona "
            "od 1.01.2022 (Dz.U. 2021 poz. 2105, art. 89), razem z CIT_EST_STAWKA_POZOSTALY"
        ),
        zakres=ZAKRES_WYPLATY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 30a ust. 19 pkt 2"),
        ),
    ),
    Regula(
        klucz=ODSETKI_POZYCZKA_PIT_STAWKA,
        wartosc=Decimal("0.19"),
        obowiazuje_od=date(2004, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 30a ust. 1 pkt 1 ustawy o PIT (tekst jednolity Dz.U. 2026 poz. 592): "
            "odsetki od pożyczek, z wyjątkiem pożyczek udzielanych w ramach działalności "
            "gospodarczej, 19 %, pobierane przez płatnika przy wypłacie (art. 41 ust. 4). "
            "Sprawdzone 16.12.2026"
        ),
        zakres=ZAKRES_WYPLATY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 30a ust. 1 pkt 1"),
            Podstawa("DU/1991/350", "art. 41 ust. 4"),
        ),
    ),
    Regula(
        klucz=ART29_RYCZALT_NIEREZYDENT_STAWKA,
        wartosc=Decimal("0.20"),
        obowiazuje_od=date(2004, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 29 ust. 1 pkt 1 ustawy o PIT w związku z art. 13 pkt 8 (zlecenie i dzieło od osoby "
            "prawnej, tekst jednolity Dz.U. 2026 poz. 592): ryczałt 20 % przychodu od nierezydenta, bez kosztów "
            "uzyskania przychodów. Sprawdzone 17.12.2026"
        ),
        zakres=ZAKRES_WYPLATY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 29 ust. 1 pkt 1"),
            Podstawa("DU/1991/350", "art. 13 pkt 8"),
        ),
    ),
    Regula(
        klucz=PIT_WYNAGRODZENIE_PLATNIKA_STAWKA,
        wartosc=Decimal("0.003"),
        obowiazuje_od=date(2024, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 28 § 1 ustawy z 29.08.1997 Ordynacja podatkowa oraz rozporządzenie MF z 28.06.2022 "
            "w sprawie wynagrodzenia płatnika i inkasenta (Dz.U. 2022 poz. 1377), § 1 pkt 1: 0,3% kwoty "
            "podatków pobranych przez płatnika, od 1.07.2022. Okres 1.07.2022-31.12.2023 ma osobną stawkę "
            "0,6% dla PIT od dochodu ze skali (§ 3), więc program liczy od 2024 r. Tekst aktu z API ELI "
            "(api.sejm.gov.pl/eli/acts/DU/2022/1377): akt obowiązujący, bez zmiany w metadanych. "
            "Sprawdzone 15.12.2026"
        ),
        zakres=ZAKRES_ROCZNY,
        podstawy=(
            Podstawa("DU/2022/1377", "§ 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_ZA_ZWLOKE_STAWKA,
        wartosc=Decimal("0.135"),
        obowiazuje_od=date(2025, 5, 8),
        obowiazuje_do=date(2025, 7, 2),
        zrodlo=(
            "obwieszczenie Ministra Finansów z 9.05.2025 r. w sprawie stawki odsetek za zwłokę od "
            "zaległości podatkowych (M.P. 2025 poz. 457, ogłoszone 16.05.2025), pkt 1: 13,50 % kwoty "
            "zaległości w stosunku rocznym. Stawka zmienia się od dnia zmiany stopy lombardowej NBP "
            "(art. 56c OP): stopa lombardowa 5,75 % obowiązuje od 8.05.2025 (archiwum stóp NBP, pozycja "
            "„lom”, obowiazuje_od=2025-05-08), więc okno zaczyna się 8.05.2025, a nie w dniu ogłoszenia. "
            "Okno kończy się 2.07.2025, dzień przed zmianą stopy lombardowej (3.07.2025)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56 § 1"),
            Podstawa("DU/1997/926", "art. 56c"),
            Podstawa("MP/2025/457", "pkt 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_ZA_ZWLOKE_STAWKA,
        wartosc=Decimal("0.13"),
        obowiazuje_od=date(2025, 7, 3),
        obowiazuje_do=date(2025, 9, 3),
        zrodlo=(
            "obwieszczenie Ministra Finansów z 10.07.2025 r. w sprawie stawki odsetek za zwłokę od "
            "zaległości podatkowych (M.P. 2025 poz. 647, ogłoszone 16.07.2025), pkt 1: 13 % kwoty "
            "zaległości w stosunku rocznym. Stopa lombardowa NBP 5,50 % obowiązuje od 3.07.2025 (archiwum "
            "stóp NBP, pozycja „lom”, obowiazuje_od=2025-07-03), więc okno zaczyna się 3.07.2025 (art. 56c OP). "
            "Okno kończy się 3.09.2025, dzień przed zmianą stopy lombardowej (4.09.2025)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56 § 1"),
            Podstawa("DU/1997/926", "art. 56c"),
            Podstawa("MP/2025/647", "pkt 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_ZA_ZWLOKE_STAWKA,
        wartosc=Decimal("0.125"),
        obowiazuje_od=date(2025, 9, 4),
        obowiazuje_do=date(2025, 10, 8),
        zrodlo=(
            "obwieszczenie Ministra Finansów z 6.09.2025 r. w sprawie stawki odsetek za zwłokę od "
            "zaległości podatkowych (M.P. 2025 poz. 950, ogłoszone 12.09.2025), pkt 1: 12,50 % kwoty "
            "zaległości w stosunku rocznym. Stopa lombardowa NBP 5,25 % obowiązuje od 4.09.2025 (archiwum "
            "stóp NBP, pozycja „lom”, obowiazuje_od=2025-09-04), więc okno zaczyna się 4.09.2025 (art. 56c OP). "
            "Okno kończy się 8.10.2025, dzień przed zmianą stopy lombardowej (9.10.2025)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56 § 1"),
            Podstawa("DU/1997/926", "art. 56c"),
            Podstawa("MP/2025/950", "pkt 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_ZA_ZWLOKE_STAWKA,
        wartosc=Decimal("0.12"),
        obowiazuje_od=date(2025, 10, 9),
        obowiazuje_do=date(2025, 11, 5),
        zrodlo=(
            "obwieszczenie Ministra Finansów z 16.10.2025 r. w sprawie stawki odsetek za zwłokę od "
            "zaległości podatkowych (M.P. 2025 poz. 1105, ogłoszone 22.10.2025), pkt 1: 12 % kwoty "
            "zaległości w stosunku rocznym. Stopa lombardowa NBP 5,00 % obowiązuje od 9.10.2025 (archiwum "
            "stóp NBP, pozycja „lom”, obowiazuje_od=2025-10-09), więc okno zaczyna się 9.10.2025 (art. 56c OP). "
            "Okno kończy się 5.11.2025, dzień przed zmianą stopy lombardowej (6.11.2025)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56 § 1"),
            Podstawa("DU/1997/926", "art. 56c"),
            Podstawa("MP/2025/1105", "pkt 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_ZA_ZWLOKE_STAWKA,
        wartosc=Decimal("0.115"),
        obowiazuje_od=date(2025, 11, 6),
        obowiazuje_do=date(2025, 12, 3),
        zrodlo=(
            "obwieszczenie Ministra Finansów z 22.11.2025 r. w sprawie stawki odsetek za zwłokę od "
            "zaległości podatkowych (M.P. 2025 poz. 1208, ogłoszone 26.11.2025), pkt 1: 11,50 % kwoty "
            "zaległości w stosunku rocznym. Stopa lombardowa NBP 4,75 % obowiązuje od 6.11.2025 (archiwum "
            "stóp NBP, pozycja „lom”, obowiazuje_od=2025-11-06), więc okno zaczyna się 6.11.2025 (art. 56c OP). "
            "Okno kończy się 3.12.2025, dzień przed zmianą stopy lombardowej (4.12.2025)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56 § 1"),
            Podstawa("DU/1997/926", "art. 56c"),
            Podstawa("MP/2025/1208", "pkt 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_ZA_ZWLOKE_STAWKA,
        wartosc=Decimal("0.11"),
        obowiazuje_od=date(2025, 12, 4),
        obowiazuje_do=date(2026, 3, 4),
        zrodlo=(
            "obwieszczenie Ministra Finansów z 12.12.2025 r. w sprawie stawki odsetek za zwłokę od "
            "zaległości podatkowych (M.P. 2025 poz. 1252, ogłoszone 15.12.2025), pkt 1: 11 % kwoty "
            "zaległości w stosunku rocznym. Stopa lombardowa NBP 4,50 % obowiązuje od 4.12.2025 (archiwum "
            "stóp NBP, pozycja „lom”, obowiazuje_od=2025-12-04), więc okno zaczyna się 4.12.2025 (art. 56c OP), "
            "a nie w dniu obwieszczenia. Okno kończy się 4.03.2026, dzień przed zmianą stopy lombardowej (5.03.2026)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56 § 1"),
            Podstawa("DU/1997/926", "art. 56c"),
            Podstawa("MP/2025/1252", "pkt 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_ZA_ZWLOKE_STAWKA,
        wartosc=Decimal("0.105"),
        obowiazuje_od=date(2026, 3, 5),
        obowiazuje_do=None,
        zrodlo=(
            "obwieszczenie Ministra Finansów i Gospodarki z 6.03.2026 r. w sprawie "
            "stawki odsetek za zwłokę od zaległości podatkowych (M.P. 2026 poz. 269, "
            "ogłoszone 10.03.2026), pkt 1: 10,50 % kwoty zaległości w stosunku rocznym. "
            "Stawka zmienia się od dnia zmiany stopy lombardowej NBP (art. 56c Ordynacji podatkowej): "
            "stopa lombardowa 4,25 % obowiązuje od 5.03.2026 (NBP, static.nbp.pl/dane/stopy/stopy_procentowe.xml, "
            "pozycja „lom”, obowiazuje_od=2026-03-05), więc dzień wejścia to 5.03.2026. Poprzednia stawka 11 % "
            "(M.P. 2025 poz. 1252) obowiązywała od 4.12.2025 do 4.03.2026 (okno wyżej). "
            "Stawka obowiązuje do ogłoszenia następnego obwieszczenia (art. 56d). Tekst z API ELI "
            "(api.sejm.gov.pl/eli/acts/MP/2026/269)"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56 § 1"),
            Podstawa("MP/2026/269", "pkt 1"),
        ),
    ),
    Regula(
        klucz=ODSETKI_OBNIZONE_ULAMEK,
        wartosc=Decimal("0.5"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 56a § 1 ustawy Ordynacja podatkowa (tekst jednolity DU/2026/622): obniżona stawka 50 % "
            "stawki odsetek za zwłokę, gdy łącznie złożono skuteczną korektę deklaracji w ciągu 6 miesięcy "
            "od upływu terminu i zapłacono zaległość w ciągu 7 dni od korekty. Art. 57 § 2 OP: stawka opłaty "
            "prolongacyjnej jest równa obniżonej stawce odsetek za zwłokę. Art. 57 § 3 OP: wysokość opłaty oblicza "
            "się stawką obowiązującą w dniu wydania decyzji (program bierze dzień wniosku, patrz koszt_planu). "
            "W programie od 1.01.2026."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1997/926", "art. 56a § 1"),
            Podstawa("DU/1997/926", "art. 57 § 2"),
        ),
    ),
    Regula(
        klucz=ODSETKI_PODWYZSZONE_ULAMEK,
        wartosc=Decimal("1.5"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 56b ustawy Ordynacja podatkowa (tekst jednolity DU/2026/622): podwyższona stawka 150 % stawki "
            "odsetek za zwłokę tylko dla zaległości w VAT i akcyzie, w przypadkach z pkt 1 i 3 oraz z pkt 2 (korekta "
            "po zawiadomieniu o kontroli, w czynnościach sprawdzających albo po upoważnieniu kontroli celno-skarbowej, "
            "gdy zaniżenie przekracza 25 % kwoty należnej i pięciokrotność minimalnego wynagrodzenia). W programie od 1.01.2026."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1997/926", "art. 56b"),),
    ),
    Regula(
        klucz=SANKCJA_VAT_PELNA,
        wartosc=Decimal("0.30"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 112b ust. 1 ustawy o VAT (tekst jednolity DU/2026/1263, sprawdzono 28.12.2026): naczelnik "
            "ustala dodatkowe zobowiązanie do 30 % kwoty zaniżenia. Od 1.01.2026 to granica sprawdzonego tekstu, "
            "nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2004/535", "art. 112b ust. 1"),),
    ),
    Regula(
        klucz=SANKCJA_VAT_PO_KONTROLI,
        wartosc=Decimal("0.20"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 112b ust. 2 pkt 1 ustawy o VAT (tekst jednolity DU/2026/1263, sprawdzono 28.12.2026): po zakończeniu "
            "kontroli, przy korekcie i wpłacie w dniu korekty, do 20 % kwoty zaniżenia. Od 1.01.2026 to granica "
            "sprawdzonego tekstu, nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2004/535", "art. 112b ust. 2 pkt 1"),),
    ),
    Regula(
        klucz=SANKCJA_VAT_CELNO_SKARBOWA,
        wartosc=Decimal("0.15"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 112b ust. 2a ustawy o VAT (tekst jednolity DU/2026/1263, sprawdzono 28.12.2026): naczelnik urzędu "
            "celno-skarbowego, dotyczy deklaracji albo korekty złożonej zgodnie z art. 62 ust. 4 ustawy o KAS, wpłata w dniu złożenia, do 15 % kwoty zaniżenia. Od 1.01.2026 to granica "
            "sprawdzonego tekstu, nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/2004/535", "art. 112b ust. 2a"),),
    ),
    Regula(
        klucz=EGZEKUCJA_OPLATA_MANIPULACYJNA,
        wartosc=Decimal("100"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 64 § 1 ustawy o postępowaniu egzekucyjnym w administracji (tekst jednolity DU/2026/1311, sprawdzono "
            "28.12.2026): opłata manipulacyjna wynosi 40 zł, a przy wszczęciu egzekucji administracyjnej 100 zł. "
            "Od 1.01.2026 to granica sprawdzonego tekstu, nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1966/151", "art. 64 § 1"),),
    ),
    Regula(
        klucz=EGZEKUCJA_OPLATA_DOBROWOLNA,
        wartosc=Decimal("0.05"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 64 § 5 ustawy o postępowaniu egzekucyjnym w administracji (tekst jednolity DU/2026/1311, sprawdzono "
            "28.12.2026): zapłata po wszczęciu egzekucji, opłata egzekucyjna 5 % uzyskanych środków. Od 1.01.2026 "
            "to granica sprawdzonego tekstu, nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1966/151", "art. 64 § 5"),),
    ),
    Regula(
        klucz=EGZEKUCJA_OPLATA_DOBROWOLNA_MAKS,
        wartosc=Decimal("20000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 64 § 5 ustawy o postępowaniu egzekucyjnym w administracji (tekst jednolity DU/2026/1311, sprawdzono "
            "28.12.2026): maksymalna wysokość opłaty z § 5 wynosi 20 000 zł odrębnie dla każdego tytułu wykonawczego. "
            "Od 1.01.2026 to granica sprawdzonego tekstu, nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1966/151", "art. 64 § 5"),),
    ),
    Regula(
        klucz=EGZEKUCJA_OPLATA_PRZYMUSOWA,
        wartosc=Decimal("0.10"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 64 § 4 ustawy o postępowaniu egzekucyjnym w administracji (tekst jednolity DU/2026/1311, sprawdzono "
            "28.12.2026): opłata egzekucyjna 10 % wyegzekwowanych środków. Od 1.01.2026 to granica sprawdzonego "
            "tekstu, nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1966/151", "art. 64 § 4"),),
    ),
    Regula(
        klucz=EGZEKUCJA_OPLATA_PRZYMUSOWA_MAKS,
        wartosc=Decimal("40000"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 64 § 4 ustawy o postępowaniu egzekucyjnym w administracji (tekst jednolity DU/2026/1311, sprawdzono "
            "28.12.2026): maksymalna wysokość opłaty egzekucyjnej wynosi 40 000 zł odrębnie dla każdego tytułu "
            "wykonawczego. Od 1.01.2026 to granica sprawdzonego tekstu, nie data zmiany przepisu."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1966/151", "art. 64 § 4"),),
    ),
    Regula(
        klucz=OPLATA_ZA_POLECENIE,
        wartosc=Decimal("2.90"),
        obowiazuje_od=date(2025, 3, 1),
        obowiazuje_do=None,
        zrodlo=(
            "Cennik usług powszechnych w obrocie krajowym i zagranicznym, Poczta Polska "
            "S.A., obowiązuje od 1.03.2025 r., przypis * do poz. 3: opłata za traktowanie "
            "przesyłki listowej jako poleconej w wysokości 2,90 zł. Plik pobrany 15.12.2026 "
            "z poczta-polska.pl (strona listu poleconego krajowego, zmieniona 18.08.2026, "
            "cennik_uslug_powszechnych_w_obrocie_krajowym_i_zagranicznym_022025.pdf). "
            "Do odwołania: program nie zna późniejszego cennika"
        ),
        zakres=ZAKRES_WEZWANIA,
        podstawy=(Podstawa("DU/1997/926", "art. 54 § 1 pkt 5"),),
    ),
    Regula(
        klucz=ZMIANA_DANYCH_CEIDG_TERMIN_DNI,
        wartosc=Decimal("7"),
        obowiazuje_od=date(2018, 4, 30),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa z 6.03.2018 o Centralnej Ewidencji i Informacji o Działalności Gospodarczej "
            "i Punkcie Informacji dla Przedsiębiorcy, art. 15 ust. 1 pkt 1 lit. a: wniosek o zmianę "
            "wpisu w terminie 7 dni od dnia zmiany danych z art. 5 ust. 1 pkt 1. Tekst jednolity "
            "z API ELI (api.sejm.gov.pl/eli/acts/DU/2018/647, DU/2026/30); obowiazuje_od to dzień "
            "wejścia w życie aktu wg ELI (30.04.2018); w 2027 brak zmiany tego ustępu. "
            "Ten sam wniosek aktualizuje dane zgłoszenia NIP: ustawa o zasadach ewidencji i "
            "identyfikacji podatników i płatników, art. 9 ust. 1 (7 dni od zmiany danych) i ust. 6 pkt 2 "
            "(formularz wniosku o wpis do CEIDG), tekst jednolity DU/2026/151. Od 1.11.2028 ust. 6 pkt 2 "
            "dopisze wniosek z art. 42b ust. 1 (spółka cywilna); dla JDG bez zmiany"
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2018/647", "art. 15 ust. 1 pkt 1 lit. a"),
            Podstawa("DU/1995/702", "art. 9 ust. 1"),
            Podstawa("DU/1995/702", "art. 9 ust. 6 pkt 2"),
        ),
    ),
    # CRBR: termin zgłoszenia zmiany informacji wynosi 7 dni do 9.11.2022 i 14 dni od 10.11.2022,
    # zawsze w dniach roboczych (art. 60 ust. 2). Obowiązek ruszył 13.10.2019, bo wtedy weszła w życie
    # rozdz. 6 (komentarz ELI do DU/2018/723). Zmianę na 14 dni wprowadził art. 40 DU/2022/2185.
    Regula(
        klucz=CRBR_TERMIN_DNI_ROBOCZYCH,
        wartosc=Decimal("7"),
        obowiazuje_od=date(2019, 10, 13),
        obowiazuje_do=date(2022, 11, 9),
        zrodlo=(
            "ustawa z 1.03.2018 o przeciwdziałaniu praniu pieniędzy oraz finansowaniu terroryzmu, "
            "art. 60 ust. 1 pkt 1 i ust. 1a pkt 1 w brzmieniu z tekstu ujednoliconego DU/2022/593 "
            "(obwieszczenie Marszałka Sejmu z 24.02.2022): zgłoszenie informacji o beneficjentach "
            "rzeczywistych do CRBR i ich aktualizacja w terminie 7 dni, bez sobót i dni ustawowo wolnych "
            "(ust. 2). Obowiązek od 13.10.2019 (wejście w życie rozdz. 6, komentarz ELI do DU/2018/723). "
            "Źródło sprawdzone w API ELI 16.12.2026."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2018/723", "art. 60 ust. 1 pkt 1"),
            Podstawa("DU/2018/723", "art. 60 ust. 1a pkt 1"),
            Podstawa("DU/2018/723", "art. 60 ust. 2"),
        ),
    ),
    Regula(
        klucz=CRBR_TERMIN_DNI_ROBOCZYCH,
        wartosc=Decimal("14"),
        obowiazuje_od=date(2022, 11, 10),
        obowiazuje_do=None,
        zrodlo=(
            "art. 60 ust. 1 pkt 1 i ust. 1a pkt 1 ustawy o przeciwdziałaniu praniu pieniędzy "
            "(DU/2018/723) w brzmieniu z art. 40 ustawy z 7.10.2022 o zmianie niektórych ustaw "
            "w celu uproszczenia procedur administracyjnych (DU/2022/2185): 14 dni zamiast 7. "
            "Ustawa ogłoszona 26.10.2022, wchodzi w życie po upływie 14 dni (art. 81), czyli 10.11.2022. "
            "Ust. 2 (bez sobót i dni ustawowo wolnych) bez zmian. Źródło sprawdzone w API ELI 16.12.2026."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2022/2185", "art. 40"),
            Podstawa("DU/2018/723", "art. 60 ust. 2"),
        ),
    ),
    Regula(
        klucz=ZAWIESZENIE_MINIMALNY_OKRES_DNI,
        wartosc=Decimal("30"),
        obowiazuje_od=date(2018, 4, 30),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa z 6.03.2018 Prawo przedsiębiorców, art. 23 ust. 1: zawieszenie wykonywania "
            "działalności wpisanej do CEIDG na czas nieokreślony albo określony, niekrótszy jednak "
            "niż 30 dni. Art. 23 ust. 3 (okres obejmujący wyłącznie pełny luty ma minimum równe "
            "liczbie dni lutego) nie zmienia tej wartości, usługa zawieszenia stosuje go osobno. "
            "Stan wg tekstu jednolitego DU/2026/1484 (API ELI, api.sejm.gov.pl/eli/acts/DU/2018/646); "
            "obowiazuje_od to dzień wejścia w życie ustawy wg ELI (30.04.2018), jak przy wpisie "
            "zmiany danych w CEIDG. Do odwołania."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2018/646", "art. 23 ust. 1"),
            Podstawa("DU/2018/646", "art. 23 ust. 3"),
        ),
    ),
    Regula(
        klucz=ZAWIESZENIE_KRS_MAKS_MIESIECY,
        wartosc=Decimal("24"),
        obowiazuje_od=date(2018, 4, 30),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa z 6.03.2018 Prawo przedsiębiorców, art. 23 ust. 2: przedsiębiorca wpisany do rejestru "
            "przedsiębiorców KRS może zawiesić wykonywanie działalności na okres od 30 dni do 24 miesięcy. "
            "Stan wg tekstu jednolitego DU/2026/1484 (API ELI, api.sejm.gov.pl/eli/acts/DU/2018/646); "
            "obowiazuje_od jak przy ZAWIESZENIE_MINIMALNY_OKRES_DNI (30.04.2018); sprawdzono 16.12.2026. Do odwołania."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2018/646", "art. 23 ust. 2"),
        ),
    ),
    Regula(
        klucz=PCC_ZGLOSZENIE_TERMIN_DNI,
        wartosc=Decimal("14"),
        obowiazuje_od=date(2001, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa z 9.09.2000 o podatku od czynności cywilnoprawnych, art. 10 ust. 1: podatnik "
            "składa deklarację, oblicza i wpłaca podatek w terminie 14 dni od dnia powstania obowiązku "
            "podatkowego. Akt bazowy DU/2000/959, tekst jednolity DU/2026/191 (API ELI, api.sejm.gov.pl/eli/acts/DU/2000/959); sprawdzono 16.12.2026. Do odwołania."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2000/959", "art. 10 ust. 1"),
        ),
    ),
    Regula(
        klucz=ZUS_STUDENT_WIEK_DO_LAT,
        wartosc=Decimal("26"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "ustawa z 13.10.1998 o systemie ubezpieczeń społecznych, art. 6 ust. 4: osoby z art. 6 ust. 1 pkt 4 "
            "nie podlegają obowiązkowo emerytalnemu i rentowym, jeżeli są uczniami szkół ponadpodstawowych "
            "lub studentami do ukończenia 26 lat. Akt DU/1998/887, tekst jednolity DU/2026/1474 (API ELI, "
            "api.sejm.gov.pl/eli/acts/DU/1998/887); sprawdzono 16.12.2026. Do odwołania."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(
            Podstawa("DU/1998/887", "art. 6 ust. 4"),
        ),
    ),
    # Zwolnienia z JPK_ST (ewidencji ŚT i WNiP) z rozporządzeń MFiG z 2026 r. Okno obejmuje lata,
    # więc wpis 0 od 1.01.2029 jest zapisem przepisu (zwolnienie kończy się z 2028 r.), a nie luką.
    Regula(
        klucz=JPK_ST_PIT_ZWOLNIENIE,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2028, 12, 31),
        zrodlo=(
            "rozporządzenie MFiG z 10.12.2026 (Dz.U. 2026 poz. 1695) § 1 pkt 2 w zw. z art. 24a ust. 1e "
            "ustawy o PIT (t.j. Dz.U. 2026 poz. 592): zwolnienie z przesyłania ewidencji środków trwałych "
            "oraz WNiP (art. 22n ust. 2) i części ksiąg w tym zakresie (art. 22n ust. 1) za lata 2026–2028, "
            "dla podmiotów z art. 24a ust. 1 i ust. 2 pkt 2 oraz art. 15 ust. 2. Rozporządzenie wchodzi w życie "
            "dnia następującego po dniu ogłoszenia (§ 2). Dobrowolne przesyłanie pliku nie jest zakazane. "
            "Dla podatników ryczałtu (wykaz środków trwałych, art. 15 ust. 12 ustawy o ryczałcie, "
            "Dz.U. 1998 nr 144 poz. 930) to samo okno daje rozporządzenie MFiG z 10.12.2026 (Dz.U. 2026 poz. 1697) § 1."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2026/1695", "§ 1"),
            Podstawa("DU/2026/1697", "§ 1"),
            Podstawa("DU/1991/350", "art. 24a ust. 1e"),
            Podstawa("DU/1998/930", "art. 15 ust. 12"),
        ),
    ),
    Regula(
        klucz=JPK_ST_PIT_ZWOLNIENIE,
        wartosc=Decimal("0"),
        obowiazuje_od=date(2029, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "rozporządzenia MFiG z 10.12.2026 (Dz.U. 2026 poz. 1695 i 1697) § 1 obejmują wyłącznie lata 2026–2028. "
            "Od roku 2029 nie ma zwolnienia i obowiązek z art. 24a ust. 1e pkt 1 ustawy o PIT "
            "(t.j. Dz.U. 2026 poz. 592) oraz z art. 15 ust. 12 ustawy o ryczałcie wraca. Wartość 0 znaczy brak zwolnienia."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/1991/350", "art. 24a ust. 1e"),
            Podstawa("DU/1998/930", "art. 15 ust. 12"),
        ),
    ),
    Regula(
        klucz=KSIEGI_ST_CIT_ZWOLNIENIE,
        wartosc=Decimal("1"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2028, 12, 31),
        zrodlo=(
            "rozporządzenie MFiG z 29.10.2026 (Dz.U. 2026 poz. 1444) § 1 pkt 1 i 2 w zw. z art. 9 ust. 1c "
            "ustawy o CIT (t.j. Dz.U. 2026 poz. 554): zwolnienie z przesyłania części ksiąg w zakresie danych "
            "z ewidencji środków trwałych oraz WNiP za rok podatkowy (obrotowy) rozpoczynający się po 31.12.2025 "
            "a przed 1.01.2029, dla podatników innych niż z art. 9 ust. 1d oraz spółek niebędących osobami "
            "prawnymi. Warunek z art. 9 ust. 1d nie jest w rejestrze."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2026/1444", "§ 1"),
            Podstawa("DU/1992/86", "art. 9 ust. 1c"),
        ),
    ),
    Regula(
        klucz=KSIEGI_ST_CIT_ZWOLNIENIE,
        wartosc=Decimal("0"),
        obowiazuje_od=date(2029, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "rozporządzenie MFiG z 29.10.2026 (Dz.U. 2026 poz. 1444) § 1 obejmuje rok podatkowy rozpoczynający "
            "się przed 1.01.2029. Od roku rozpoczynającego się 1.01.2029 nie ma zwolnienia i obowiązek z art. 9 "
            "ust. 1c ustawy o CIT (t.j. Dz.U. 2026 poz. 554) wraca. Wartość 0 znaczy brak zwolnienia."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1992/86", "art. 9 ust. 1c"),),
    ),
    # Okresy z art. 22m ust. 1 dotyczą każdej WNiP, także używanej. Program ich nie
    # wylicza, tylko sprawdza stawkę podaną przy przyjęciu, więc zakres INFORMACYJNY:
    # kwota odpisu nie zależy od tych reguł i stempel miesiąca się nie zmienia.
    Regula(
        klucz=WNIP_OKRES_LICENCJA_PROGRAM,
        wartosc=Decimal("24"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22m ust. 1 pkt 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): okres odpisów od licencji "
            "(sublicencji) na programy komputerowe oraz od praw autorskich nie krótszy niż 24 miesiące. Od 2018 r. wartość jest ta sama, a wcześniejszych lat reguła nie obejmuje."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 1"),),
    ),
    Regula(
        klucz=WNIP_OKRES_LICENCJA_FILM_EMISJA,
        wartosc=Decimal("24"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22m ust. 1 pkt 2 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): okres odpisów od licencji "
            "na wyświetlanie filmów oraz na emisję programów radiowych i telewizyjnych nie krótszy niż "
            "24 miesiące (ust. 2: krótszy okres z umowy). Od 2018 r. wartość jest ta sama, a wcześniejszych lat reguła nie obejmuje."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 2"),),
    ),
    Regula(
        klucz=WNIP_OKRES_PRACE_ROZWOJOWE,
        wartosc=Decimal("12"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22m ust. 1 pkt 3 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): okres odpisów od poniesionych "
            "kosztów zakończonych prac rozwojowych nie krótszy niż 12 miesięcy. Od 2018 r. wartość jest ta sama, a wcześniejszych lat reguła nie obejmuje."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 3"),),
    ),
    Regula(
        klucz=WNIP_OKRES_POZOSTALE,
        wartosc=Decimal("60"),
        obowiazuje_od=date(2018, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 22m ust. 1 pkt 4 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): okres odpisów od pozostałych "
            "wartości niematerialnych i prawnych nie krótszy niż 60 miesięcy. Od 2018 r. wartość jest ta sama, a wcześniejszych lat reguła nie obejmuje."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 4"),),
    ),
    # Art. 11 ust. 1 ustawy zasiłkowej (DU/1999/636): miesięczny zasiłek chorobowy wynosi 80 % podstawy wymiaru.
    Regula(
        klucz=ZASILEK_CHOROBOWY_STOPA,
        wartosc=Decimal("0.80"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 11 ust. 1 ustawy z dnia 25 czerwca 1999 r. o świadczeniach pieniężnych z ubezpieczenia społecznego w razie choroby i macierzyństwa (t.j. Dz.U. 2026 poz. 854): 80 % podstawy wymiaru.",
        podstawy=(Podstawa("DU/1999/636", "art. 11 ust. 1"),),
    ),
    # Art. 11 ust. 2 ustawy zasiłkowej: 100 % podstawy w przypadkach z tego ustępu (ciąża, badania dawcy, wypadek w drodze).
    Regula(
        klucz=ZASILEK_CHOROBOWY_STOPA_100,
        wartosc=Decimal("1.00"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 11 ust. 2 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 100 % podstawy wymiaru.",
        podstawy=(Podstawa("DU/1999/636", "art. 11 ust. 2"),),
    ),
    # Art. 11 ust. 5 ustawy zasiłkowej: za miesiąc uważa się 30 dni, a art. 36 ust. 3 dzieli podstawę przez 30.
    Regula(
        klucz=ZASILEK_DNI_MIESIACA_ZASILKOWEGO,
        wartosc=Decimal("30"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 11 ust. 5 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): za miesiąc uważa się 30 dni.",
        podstawy=(
            Podstawa("DU/1999/636", "art. 11 ust. 5"),
            Podstawa("DU/1999/636", "art. 36 ust. 3"),
        ),
    ),
    # Art. 36 ust. 1 ustawy zasiłkowej: podstawa to przeciętne wynagrodzenie za 12 miesięcy kalendarzowych przed miesiącem niezdolności.
    Regula(
        klucz=ZASILEK_MIESIECY_PODSTAWY,
        wartosc=Decimal("12"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 36 ust. 1 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 12 miesięcy kalendarzowych przed miesiącem niezdolności.",
        podstawy=(Podstawa("DU/1999/636", "art. 36 ust. 1"),),
    ),
    # Art. 3 pkt 4 i art. 45 ust. 1 ustawy zasiłkowej: 13,71 % odliczane od przychodu niepracownika i od minimum.
    Regula(
        klucz=ZASILEK_ODLICZENIE_OD_PRZYCHODU,
        wartosc=Decimal("0.1371"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 3 pkt 4 i art. 45 ust. 1 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 13,71 % podstawy wymiaru składki na ubezpieczenie chorobowe.",
        podstawy=(
            Podstawa("DU/1999/636", "art. 3 pkt 4"),
            Podstawa("DU/1999/636", "art. 45 ust. 1"),
        ),
    ),
    # Art. 61 ust. 1 pkt 1 ustawy zasiłkowej: płatnik wypłaca zasiłki, gdy zgłasza powyżej 20 ubezpieczonych.
    Regula(
        klucz=ZASILEK_PROG_LICZBY_UBEZPIECZONYCH,
        wartosc=Decimal("20"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 61 ust. 1 pkt 1 i ust. 2 pkt 2 lit. a ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): płatnik zgłaszający powyżej 20 ubezpieczonych wypłaca zasiłki; przy liczbie niewiększej niż 20 wypłaca ZUS.",
        podstawy=(Podstawa("DU/1999/636", "art. 61 ust. 1 pkt 1"),),
    ),
    # Art. 9 ust. 1 ustawy wypadkowej: zasiłek z ubezpieczenia wypadkowego wynosi 100 % podstawy wymiaru.
    Regula(
        klucz=ZASILEK_WYPADKOWY_STOPA,
        wartosc=Decimal("1.00"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 9 ust. 1 ustawy z dnia 30 października 2002 r. o ubezpieczeniu społecznym z tytułu wypadków przy pracy i chorób zawodowych (t.j. Dz.U. 2025 poz. 1644): 100 % podstawy wymiaru.",
        podstawy=(Podstawa("DU/2002/1673", "art. 9 ust. 1"),),
    ),
    # § 1 rozporządzenia MPiPS z 14.12.1998 (DU/1998/1005): wynagrodzenie płatnika za zadania z zasiłków, 0,1 % wypłaconych świadczeń.
    Regula(
        klucz=ZASILEK_WYNAGRODZENIE_PLATNIKA_STOPA,
        wartosc=Decimal("0.001"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="§ 1 rozporządzenia o wysokości i trybie wypłaty wynagrodzenia płatnikom składek z tytułu zadań z ubezpieczenia społecznego w razie choroby i macierzyństwa (DU/1998/1005, status w ELI: obowiązujący, sprawdzono 2026): 0,1 % kwoty prawidłowo wypłaconych świadczeń.",
        podstawy=(Podstawa("DU/1998/1005", "§ 1"),),
    ),
    # Art. 31 ust. 1 ustawy zasiłkowej: 100 % podstawy za urlop macierzyński, uzupełniający i ojcowski (311, 327).
    Regula(
        klucz=ZASILEK_MACIERZYNSKI_STOPA_100,
        wartosc=Decimal("1.00"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 31 ust. 1 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 100 % podstawy wymiaru.",
        podstawy=(Podstawa("DU/1999/636", "art. 31 ust. 1"),),
    ),
    # Art. 31 ust. 2 ustawy zasiłkowej: 70 % podstawy za urlop rodzicielski (319).
    Regula(
        klucz=ZASILEK_MACIERZYNSKI_STOPA_RODZICIELSKI,
        wartosc=Decimal("0.70"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 31 ust. 2 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 70 % podstawy wymiaru za urlop rodzicielski.",
        podstawy=(Podstawa("DU/1999/636", "art. 31 ust. 2"),),
    ),
    # Art. 31 ust. 3 ustawy zasiłkowej: przy wniosku z art. 30a 81,5 % podstawy za cały urlop macierzyński i rodzicielski.
    Regula(
        klucz=ZASILEK_MACIERZYNSKI_STOPA_ART_30A,
        wartosc=Decimal("0.815"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 31 ust. 3 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 81,5 % podstawy wymiaru przy wniosku z art. 30a.",
        podstawy=(Podstawa("DU/1999/636", "art. 31 ust. 3"),),
    ),
    # Art. 36 ust. 1 ustawy o emeryturach pomostowych: stopa składki na FEP 1,5 % podstawy wymiaru. Jednostka nie
    # zmieniła się w nagłówku t.j. do 2027 r. (jedyna zmiana DU/2024/1243 wchodzi w życie 1.01.2025 i jest już w tekście).
    Regula(
        klucz=FEP_STAWKA,
        wartosc=Decimal("0.015"),
        obowiazuje_od=date(2009, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 36 ust. 1 ustawy o emeryturach pomostowych (t.j. Dz.U. 2024 poz. 1696, sprawdzono 2026): 1,5 % podstawy wymiaru składki na FEP.",
        podstawy=(Podstawa("DU/2008/1656", "art. 36 ust. 1"),),
    ),
    # Art. 35 ust. 1 ustawy zasiłkowej: miesięczny zasiłek opiekuńczy wynosi 80 % podstawy wymiaru.
    Regula(
        klucz=ZASILEK_OPIEKUNCZY_STOPA,
        wartosc=Decimal("0.80"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 35 ust. 1 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 80 % podstawy wymiaru.",
        podstawy=(Podstawa("DU/1999/636", "art. 35 ust. 1"),),
    ),
    # Art. 30a ust. 1 ustawy zasiłkowej: wniosek o zasiłek według 81,5 % składa się niepóźniej niż 21 dni po porodzie.
    Regula(
        klucz=ZASILEK_TERMIN_WNIOSKU_30A_DNI,
        wartosc=Decimal("21"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 30a ust. 1 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): wniosek niepóźniej niż 21 dni po porodzie.",
        podstawy=(Podstawa("DU/1999/636", "art. 30a ust. 1"),),
    ),
    # Art. 33 ust. 1 pkt 1 ustawy zasiłkowej: 60 dni w roku na opiekę nad dziećmi z art. 32 ust. 1 pkt 1 i 2 (grupa A).
    Regula(
        klucz=ZASILEK_OPIEKA_LIMIT_GRUPA_A,
        wartosc=Decimal("60"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 33 ust. 1 pkt 1 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 60 dni w roku kalendarzowym dla grupy A.",
        podstawy=(Podstawa("DU/1999/636", "art. 33 ust. 1 pkt 1"),),
    ),
    # Art. 33 ust. 1 pkt 1a ustawy zasiłkowej: 30 dni w roku na opiekę nad dziećmi z art. 32 ust. 1 pkt 2a i 2b (grupa B).
    Regula(
        klucz=ZASILEK_OPIEKA_LIMIT_GRUPA_B,
        wartosc=Decimal("30"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 33 ust. 1 pkt 1a ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 30 dni w roku kalendarzowym dla grupy B.",
        podstawy=(Podstawa("DU/1999/636", "art. 33 ust. 1 pkt 1a"),),
    ),
    # Art. 33 ust. 1 pkt 2 ustawy zasiłkowej: 14 dni w roku na opiekę nad innymi członkami rodziny (grupa C).
    Regula(
        klucz=ZASILEK_OPIEKA_LIMIT_GRUPA_C,
        wartosc=Decimal("14"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 33 ust. 1 pkt 2 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 14 dni w roku kalendarzowym dla grupy C.",
        podstawy=(Podstawa("DU/1999/636", "art. 33 ust. 1 pkt 2"),),
    ),
    # Art. 33 ust. 2 ustawy zasiłkowej: łącznie 60 dni w roku na opiekę nad dziećmi i członkami rodziny.
    Regula(
        klucz=ZASILEK_OPIEKA_LIMIT_LACZNY,
        wartosc=Decimal("60"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 33 ust. 2 zdanie pierwsze ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): łącznie 60 dni w roku kalendarzowym.",
        podstawy=(Podstawa("DU/1999/636", "art. 33 ust. 2"),),
    ),
    # Art. 33 ust. 2 zdanie drugie ustawy zasiłkowej: 30 dni w roku, gdy opieka dotyczy wyłącznie grup B i C.
    Regula(
        klucz=ZASILEK_OPIEKA_LIMIT_BEZ_GRUPY_A,
        wartosc=Decimal("30"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 33 ust. 2 zdanie drugie ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): 30 dni w roku kalendarzowym, gdy opieka dotyczy wyłącznie osób z art. 32 ust. 1 pkt 2a, 2b i 3.",
        podstawy=(Podstawa("DU/1999/636", "art. 33 ust. 2"),),
    ),
    # Art. 34 zdanie drugie ustawy zasiłkowej: odmowa zasiłku opiekuńczego z powodu innych członków gospodarstwa
    # nie dotyczy opieki nad chorym dzieckiem w wieku do 2 lat.
    Regula(
        klucz=ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT,
        wartosc=Decimal("2"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo=(
            "art. 34 zdanie drugie ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854): zasiłek opiekuńczy nie przysługuje, "
            "gdy poza ubezpieczonym są inni członkowie rodziny mogący zapewnić opiekę, z wyjątkiem opieki nad "
            "chorym dzieckiem w wieku do 2 lat. Sprawdzone 17.12.2026."
        ),
        podstawy=(Podstawa("DU/1999/636", "art. 34"),),
    ),
    # § 19 ust. 2 rozporządzenia o urlopach (DU/1997/14, tekst pierwotny i zmiany z 2002 i 2003 r.): wynik dzieli się przez 12.
    Regula(
        klucz=EKWIWALENT_DZIELNIK_WSPOLCZYNNIKA,
        wartosc=Decimal("12"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="§ 19 ust. 2 rozporządzenia Ministra Pracy i Polityki Socjalnej z 8.01.1997 r. w sprawie szczegółowych zasad udzielania urlopu wypoczynkowego, ustalania i wypłacania wynagrodzenia za czas urlopu oraz ekwiwalentu pieniężnego za urlop (DU/1997/14, status w ELI: obowiązujący, sprawdzono 2026): współczynnik odejmuje dni wolne od liczby dni roku i wynik dzieli się przez 12.",
        podstawy=(Podstawa("DU/1997/14", "§ 19 ust. 2"),),
    ),
    # Art. 23 ust. 5 ustawy o PPK: co 4 lata podmiot informuje o ponownych wpłatach.
    Regula(
        klucz=PPK_CYKL_REZYGNACJI_LAT,
        wartosc=Decimal("4"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 23 ust. 5 i 6 ustawy o pracowniczych planach kapitałowych (t.j. Dz.U. 2026 poz. 192): co 4 lata rezygnacja z PPK wygasa.",
        podstawy=(Podstawa("DU/2018/2215", "art. 23 ust. 5"),),
    ),
    # Art. 144 pkt 4 ustawy o PPK: art. 23 ust. 5 i 6 wchodzą w życie 1 stycznia 2023 r., od tego roku liczy się cykl.
    Regula(
        klucz=PPK_ROK_POCZATKU_CYKLU,
        wartosc=Decimal("2023"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 144 pkt 4 ustawy o pracowniczych planach kapitałowych (t.j. Dz.U. 2026 poz. 192): art. 23 ust. 5 i 6 wchodzą w życie 1 stycznia 2023 r.",
        podstawy=(Podstawa("DU/2018/2215", "art. 144 pkt 4"),),
    ),
    # Art. 6 ust. 4 ustawy o systemie ubezpieczeń społecznych (DU/1998/887): student do ukończenia 26 lat nie podlega emerytalnemu i rentowym.
    Regula(
        klucz=STUDENT_WIEK_DO_UKONCZENIA,
        wartosc=Decimal("26"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 6 ust. 4 ustawy o systemie ubezpieczeń społecznych (t.j. Dz.U. 2026 poz. 1474): studenci do ukończenia 26 lat.",
        podstawy=(Podstawa("DU/1998/887", "art. 6 ust. 4"),),
    ),
    # Art. 28 ust. 2 ustawy wypadkowej (DU/2002/1673): od co najmniej 10 ubezpieczonych stopę ustala ZUS.
    Regula(
        klucz=WYPADKOWA_PROG_IWA_UBEZPIECZONYCH,
        wartosc=Decimal("10"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 28 ust. 2 ustawy z dnia 30 października 2002 r. o ubezpieczeniu społecznym z tytułu wypadków przy pracy i chorób zawodowych (t.j. Dz.U. 2025 poz. 1644): płatnik zgłaszający co najmniej 10 ubezpieczonych.",
        podstawy=(Podstawa("DU/2002/1673", "art. 28 ust. 2"),),
    ),
    # Art. 28 ust. 1 ustawy wypadkowej (DU/2002/1673): płatnik do 9 ubezpieczonych ma 50 % najwyższej stopy grup.
    Regula(
        klucz=ZUS_UDZIAL_WYPADKOWEJ_DO_DZIEWIECIU,
        wartosc=Decimal("0.50"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 28 ust. 1 ustawy wypadkowej (t.j. Dz.U. 2025 poz. 1644): stopa płatnika do 9 ubezpieczonych wynosi 50 % najwyższej stopy procentowej dla grup działalności.",
        podstawy=(Podstawa("DU/2002/1673", "art. 28 ust. 1"),),
    ),
    # Art. 85 § 2 Kodeksu pracy: wynagrodzenie płatne raz w miesiącu wypłaca się niepóźniej niż w ciągu pierwszych 10 dni
    # następnego miesiąca kalendarzowego (§ 3 przesuwa wypłatę przypadającą w dzień wolny na dzień wcześniejszy).
    Regula(
        klucz=WYNAGRODZENIE_TERMIN_WYPLATY_DNIA,
        wartosc=Decimal("10"),
        obowiazuje_od=date(1999, 1, 1),
        obowiazuje_do=None,
        zakres=ZAKRES_PLACE,
        zrodlo="art. 85 § 2 Kodeksu pracy (t.j. Dz.U. 2026 poz. 1245): wynagrodzenie płatne raz w miesiącu wypłaca się niepóźniej niż w ciągu pierwszych 10 dni następnego miesiąca kalendarzowego.",
        podstawy=(Podstawa("DU/1974/141", "art. 85 § 2"),),
    ),
    # Dni terminów z przepisów (ZAKRES_TERMINY): zmiana dnia to nowe okno, a nie edycja kodu.
    Regula(
        klucz=DRA_DZIEN_POZOSTALI,
        wartosc=Decimal("20"),
        obowiazuje_od=date(2022, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 47 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych (DU/1998/887, tekst jednolity "
            "Dz.U. 2026 poz. 1474, sprawdzone w ELI): deklarację, raporty i składki za dany miesiąc płatnik "
            "przesyła i opłaca do 20 dnia następnego miesiąca dla pozostałych płatników składek. W tym brzmieniu "
            "od 1.01.2022: art. 8 ustawy z 29.10.2021 (Dz.U. 2021 poz. 2105), który nie należy do wyjątków z art. 89."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1998/887", "art. 47 ust. 1 pkt 4"),),
    ),
    Regula(
        klucz=PFRON_STAWKA_WPLATY,
        wartosc=Decimal("0.4065"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo=(
            "art. 21 ust. 1 ustawy o rehabilitacji (DU/1997/776, tekst jednolity DU/2026/884): wpłata "
            "40,65 % przeciętnego wynagrodzenia za każdego brakującego pracownika. Okno od 1.01.2026, "
            "bo tak stoi w tekście jednolitym, który program ma; wcześniejszych wartości nie ustalano."
        ),
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1997/776", "art. 21 ust. 1"),),
    ),
    Regula(
        klucz=PFRON_PROG_ZATRUDNIENIA,
        wartosc=Decimal("25"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 21 ust. 1 ustawy o rehabilitacji (DU/2026/884): obowiązek od 25 pracowników w przeliczeniu na pełny wymiar czasu pracy.",
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1997/776", "art. 21 ust. 1"),),
    ),
    Regula(
        klucz=PFRON_WSKAZNIK_ZATRUDNIENIA,
        wartosc=Decimal("0.06"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 21 ust. 1 i 2 ustawy o rehabilitacji (DU/2026/884): wskaźnik 6 %; przy wskaźniku co najmniej 6 % wpłaty nie ma.",
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1997/776", "art. 21 ust. 1"), Podstawa("DU/1997/776", "art. 21 ust. 2")),
    ),
    Regula(
        klucz=PFRON_DZIEN_WPLATY,
        wartosc=Decimal("20"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 49 ust. 2 ustawy o rehabilitacji (DU/2026/884): wpłata i deklaracja DEK-I-0 do dnia 20 następnego miesiąca.",
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1997/776", "art. 49 ust. 2"),),
    ),
    Regula(
        klucz=PRZECIETNE_KWARTALNE_PFRON,
        wartosc=Decimal("9197.79"),
        obowiazuje_od=date(2026, 3, 1),
        obowiazuje_do=date(2026, 5, 31),
        zrodlo="Komunikat Prezesa GUS z 9.02.2026 o przeciętnym wynagrodzeniu w czwartym kwartale 2025 r. (M.P. 2026 poz. 194, ogłoszony 10.02.2026): od 1.03.2026 (art. 2 pkt 4).",
        zakres=ZAKRES_OBWIESZCZENIA,
        podstawy=(Podstawa("DU/1997/776", "art. 2 pkt 4"), Podstawa("DU/1998/887", "art. 20 pkt 2"), Podstawa("MP/2026/194", "poz. 194")),
    ),
    Regula(
        klucz=PRZECIETNE_KWARTALNE_PFRON,
        wartosc=Decimal("9562.88"),
        obowiazuje_od=date(2026, 6, 1),
        obowiazuje_do=date(2026, 8, 31),
        zrodlo="Komunikat Prezesa GUS z 11.05.2026 o przeciętnym wynagrodzeniu w pierwszym kwartale 2026 r. (M.P. 2026 poz. 457): od 1.06.2026 (art. 2 pkt 4).",
        zakres=ZAKRES_OBWIESZCZENIA,
        podstawy=(Podstawa("DU/1997/776", "art. 2 pkt 4"), Podstawa("DU/1998/887", "art. 20 pkt 2"), Podstawa("MP/2026/457", "poz. 457")),
    ),
    Regula(
        klucz=PRZECIETNE_KWARTALNE_PFRON,
        wartosc=Decimal("9233.13"),
        obowiazuje_od=date(2026, 9, 1),
        obowiazuje_do=date(2026, 11, 30),
        zrodlo="Komunikat Prezesa GUS z 11.08.2026 o przeciętnym wynagrodzeniu w drugim kwartale 2026 r. (M.P. 2026 poz. 779): od 1.09.2026 (art. 2 pkt 4).",
        zakres=ZAKRES_OBWIESZCZENIA,
        podstawy=(Podstawa("DU/1997/776", "art. 2 pkt 4"), Podstawa("DU/1998/887", "art. 20 pkt 2"), Podstawa("MP/2026/779", "poz. 779")),
    ),
    Regula(
        klucz=PRZECIETNE_KWARTALNE_PFRON,
        wartosc=Decimal("9317.01"),
        obowiazuje_od=date(2026, 12, 1),
        obowiazuje_do=date(2027, 2, 28),
        zrodlo=(
            "Komunikat Prezesa GUS z 10.11.2026 o przeciętnym wynagrodzeniu w trzecim kwartale 2026 r. "
            "(M.P. 2026 poz. 1122): od 1.12.2026 (art. 2 pkt 4). Koniec okna: komunikat za IV kwartał 2026 r. "
            "wejdzie w lutym 2027 r.; do jego wpisania program odmawia."
        ),
        zakres=ZAKRES_OBWIESZCZENIA,
        podstawy=(Podstawa("DU/1997/776", "art. 2 pkt 4"), Podstawa("DU/1998/887", "art. 20 pkt 2"), Podstawa("MP/2026/1122", "poz. 1122")),
    ),
    Regula(
        klucz=ZFSS_PROG_ETATOW,
        wartosc=Decimal("50"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 3 ust. 1 ustawy o ZFŚS (DU/1994/163, tekst jednolity DU/2024/288, stan prawny na 17.12.2026): obowiązek utworzenia funduszu od 50 pracowników w przeliczeniu na pełne etaty.",
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/163", "art. 3 ust. 1"),),
    ),
    Regula(
        klucz=ZFSS_PROCENT_ODPISU,
        wartosc=Decimal("0.375"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 5 ust. 2 ustawy o ZFŚS (DU/1994/163, stan prawny na 17.12.2026): 37,5 % przeciętnego wynagrodzenia miesięcznego w gospodarce narodowej.",
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/163", "art. 5 ust. 2"),),
    ),
    Regula(
        klucz=ZFSS_PROCENT_PIERWSZEJ_RATY,
        wartosc=Decimal("0.75"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        zrodlo="art. 6 ust. 2 ustawy o ZFŚS (DU/1994/163, stan prawny na 17.12.2026): co najmniej 75 % odpisu do 31 maja, całość do 30 września.",
        zakres=ZAKRES_INFORMACYJNY,
        podstawy=(Podstawa("DU/1994/163", "art. 6 ust. 2"),),
    ),
    Regula(
        klucz=ZFSS_PRZECIETNE_ROK,
        wartosc=Decimal("7770.04"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "Obwieszczenie Prezesa GUS z 19.02.2026 (M.P. 2026 poz. 232): przeciętne wynagrodzenie miesięczne "
            "w gospodarce narodowej w 2025 r., pomniejszone o składki, 7770,04 zł. Podstawa odpisu w 2026 r. "
            "(art. 5 ust. 2 ustawy o ZFŚS). Wartość za 2026 r. wejdzie z obwieszczeniem GUS w 2027 r."
        ),
        zakres=ZAKRES_OBWIESZCZENIA,
        podstawy=(Podstawa("DU/1994/163", "art. 5 ust. 2"), Podstawa("DU/1994/163", "art. 5 ust. 7"), Podstawa("MP/2026/232", "poz. 232")),
    ),
    Regula(
        klucz=ZFSS_PRZECIETNE_II_POLROCZE,
        wartosc=Decimal("7848.60"),
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zrodlo=(
            "Obwieszczenie Prezesa GUS z 19.02.2026 (M.P. 2026 poz. 232): przeciętne wynagrodzenie miesięczne "
            "w gospodarce narodowej w drugim półroczu 2025 r., pomniejszone o składki, 7848,60 zł. Podstawa odpisu "
            "w 2026 r., gdy wyższa (art. 5 ust. 2 ustawy o ZFŚS)."
        ),
        zakres=ZAKRES_OBWIESZCZENIA,
        podstawy=(Podstawa("DU/1994/163", "art. 5 ust. 2"), Podstawa("DU/1994/163", "art. 5 ust. 7"), Podstawa("MP/2026/232", "poz. 232")),
    ),
    Regula(
        klucz=DRA_DZIEN_POZOSTALI,
        wartosc=Decimal("20"),
        obowiazuje_od=date.min,
        obowiazuje_do=date(2021, 12, 31),
        zrodlo=(
            "zachowanie sprzed 1.01.2022: program liczy ten termin na 20. dniu także dla okresów sprzed tej daty, "
            "jak liczył przed przeniesieniem do rejestru. Tekst jednolity Dz.U. 2021 poz. 423 (sprawdzone w ELI 16.12.2026), "
            "art. 47 ust. 1 pkt 1-3, daje dla pozostałych płatników składek 15. dzień (pkt 3), a 10. dla osób "
            "fizycznych opłacających składkę wyłącznie za siebie (pkt 1) i 5. dla jednostek budżetowych (pkt 2). "
            "Rozbieżność z dawnym tekstem jest do decyzji właściciela: zmiana wyniku dla dawnych okresów nie była zamówiona."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1998/887", "art. 47 ust. 1"),),
    ),
    Regula(
        klucz=DRA_DZIEN_OSOBY_PRAWNEJ,
        wartosc=Decimal("15"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 47 ust. 1 pkt 3 ustawy o systemie ubezpieczeń społecznych (DU/1998/887, tekst jednolity Dz.U. 2026 "
            "poz. 1474, sprawdzone w ELI): do 15 dnia następnego miesiąca dla płatników składek posiadających "
            "osobowość prawną. W tekście jednolitym Dz.U. 2021 poz. 423 (pkt 3) 15. dzień dotyczył wszystkich "
            "pozostałych płatników, więc obowiązywał również dla osób prawnych przed 2022. "
            "Wcześniejszych brzmień poza tym nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1998/887", "art. 47 ust. 1 pkt 3"),),
    ),
    Regula(
        klucz=ZALICZKA_PIT_DZIEN,
        wartosc=Decimal("20"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 44 ust. 6 ustawy o PIT (DU/1991/350, tekst jednolity Dz.U. 2026 poz. 592, sprawdzone w ELI): "
            "zaliczki miesięczne wpłaca się do 20 dnia każdego miesiąca za miesiąc poprzedni. Wcześniejszych "
            "brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1991/350", "art. 44 ust. 6"),),
    ),
    Regula(
        klucz=PIT4_DZIEN_ZALICZKI,
        wartosc=Decimal("20"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 38 ust. 1 ustawy o PIT (DU/1991/350, tekst jednolity Dz.U. 2026 poz. 592, sprawdzone w ELI): "
            "płatnik przekazuje pobrane zaliczki do 20 dnia miesiąca następującego po miesiącu pobrania. "
            "Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1991/350", "art. 38 ust. 1"),),
    ),
    Regula(
        klucz=ZALICZKA_CIT_DZIEN,
        wartosc=Decimal("20"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 25 ust. 1a ustawy o CIT (DU/1992/86, tekst jednolity Dz.U. 2026 poz. 554, sprawdzone w ELI): "
            "zaliczki miesięczne do 20 dnia każdego miesiąca za miesiąc poprzedni. Wcześniejszych brzmień nie "
            "sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/1992/86", "art. 25 ust. 1a"),),
    ),
    Regula(
        klucz=JPK_VAT_DZIEN,
        wartosc=Decimal("25"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 99 ust. 1 ustawy o VAT (DU/2004/535, tekst jednolity Dz.U. 2026 poz. 1263, sprawdzone w ELI): "
            "deklaracje za okresy miesięczne do 25 dnia miesiąca następującego po każdym kolejnym miesiącu. "
            "Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/2004/535", "art. 99 ust. 1"),),
    ),
    Regula(
        klucz=JPK_V7K_EWIDENCJA_DZIEN,
        wartosc=Decimal("25"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 109 ust. 3c pkt 1 ustawy o VAT (DU/2004/535, tekst jednolity Dz.U. 2026 poz. 1263, sprawdzone "
            "w ELI): ewidencja za pierwszy i drugi miesiąc kwartału do 25 dnia miesiąca następującego po każdym "
            "z nich. Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/2004/535", "art. 109 ust. 3c pkt 1"),),
    ),
    Regula(
        klucz=JPK_V7K_KWARTAL_DZIEN,
        wartosc=Decimal("25"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 99 ust. 2 ustawy o VAT (DU/2004/535, tekst jednolity Dz.U. 2026 poz. 1263, sprawdzone w ELI): "
            "deklaracja kwartalna do 25 dnia miesiąca następującego po kwartale; art. 109 ust. 3c pkt 2 składa "
            "ewidencję ostatniego miesiąca łącznie z deklaracją. Wcześniejszych brzmień nie sprawdzono: okno od "
            "najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2004/535", "art. 99 ust. 2"),
            Podstawa("DU/2004/535", "art. 109 ust. 3c pkt 2"),
        ),
    ),
    Regula(
        klucz=VAT_UE_DZIEN,
        wartosc=Decimal("25"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 100 ust. 3 ustawy o VAT (DU/2004/535, tekst jednolity Dz.U. 2026 poz. 1263, sprawdzone w ELI): "
            "informacje podsumowujące za okresy miesięczne do 25 dnia miesiąca następującego po miesiącu powstania "
            "obowiązku podatkowego. Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką "
            "program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/2004/535", "art. 100 ust. 3"),),
    ),
    Regula(
        klucz=ZAWIADOMIENIE_KWARTALNE_VAT_DZIEN,
        wartosc=Decimal("25"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 99 ust. 3 ustawy o VAT (DU/2004/535, tekst jednolity Dz.U. 2026 poz. 1263, sprawdzone w ELI): "
            "zawiadomienie o kwartalnych deklaracjach najpóźniej do 25. dnia drugiego miesiąca kwartału, za który "
            "złożona zostanie pierwsza kwartalna deklaracja. Wcześniejszych brzmień nie sprawdzono: okno od "
            "najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/2004/535", "art. 99 ust. 3"),),
    ),
    Regula(
        klucz=ZAPIS_PRZYCHODU_KPIR_DZIEN,
        wartosc=Decimal("20"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "§ 11 ust. 2 i § 14 rozporządzenia o prowadzeniu podatkowej księgi przychodów i rozchodów (DU/2025/1299, "
            "sprawdzone w ELI): zapis przychodu na podstawie dowodów do 20. dnia każdego miesiąca następującego po "
            "miesiącu uzyskania przychodu. Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, "
            "jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(
            Podstawa("DU/2025/1299", "§ 11 ust. 2"),
            Podstawa("DU/2025/1299", "§ 14"),
        ),
    ),
    Regula(
        klucz=WYCENA_SPISU_DNI,
        wartosc=Decimal("14"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "§ 22 ust. 7 rozporządzenia o prowadzeniu podatkowej księgi przychodów i rozchodów (DU/2025/1299, "
            "sprawdzone w ELI): wycena spisu z natury najpóźniej w terminie 14 dni od dnia zakończenia spisu. "
            "Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/2025/1299", "§ 22 ust. 7"),),
    ),
    # Art. 81b § 1a Ordynacji: korektę deklaracji składa się w 14 dni od doręczenia zawiadomienia z art. 200 § 3.
    Regula(
        klucz=KOREKTA_119G_TERMIN_DNI,
        wartosc=Decimal("14"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zakres=ZAKRES_TERMINY,
        zrodlo=(
            "art. 81b § 1a ustawy Ordynacja podatkowa (t.j. Dz.U. 2026 poz. 622): prawo do skorygowania deklaracji "
            "w terminie 14 dni od doręczenia zawiadomienia o wyznaczeniu terminu, o którym mowa w art. 200 § 3. "
            "Sprawdzone 17.12.2026. Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką "
            "program obsługuje."
        ),
        podstawy=(Podstawa("DU/1997/926", "art. 81b § 1a"),),
    ),
    Regula(
        klucz=PPK_WPLATY_DZIEN,
        wartosc=Decimal("15"),
        obowiazuje_od=date.min,
        obowiazuje_do=None,
        zrodlo=(
            "art. 28 ust. 4 ustawy o pracowniczych planach kapitałowych (DU/2018/2215, tekst jednolity Dz.U. 2026 "
            "poz. 192, sprawdzone w ELI): wpłaty do 15 dnia miesiąca następującego po miesiącu obliczenia i pobrania. "
            "Wcześniejszych brzmień nie sprawdzono: okno od najwcześniejszej daty, jaką program obsługuje."
        ),
        zakres=ZAKRES_TERMINY,
        podstawy=(Podstawa("DU/2018/2215", "art. 28 ust. 4"),),
   ),
)

#: Gdzie wziąć wartość klucza, gdy na pytany dzień jej brakuje. Jedno
#: miejsce na tę wiedzę: z niego korzysta komunikat odmowy (`obowiazujaca`),
#: wydruk gotowości i pozycja skrzynki pracy. Bez tego odmowa mówi „nie
#: wiem", a właściciel zostaje z pytaniem „to gdzie mam tego szukać".
#: Klucz bez wpisu tu nie może się pojawić — pilnuje tego test pokrycia.
GDZIE_SZUKAC: dict[str, str] = {
    PIT_LINIOWY_STAWKA: (
        "art. 30c ust. 1 ustawy o PIT (stawka podatku liniowego)"
    ),
    PCC_UMOWA_SPOLKI_STAWKA: (
        "art. 7 ust. 1 pkt 9 ustawy o PCC (stawka 0,5 % od umowy spółki)"
    ),
    PCC_RUCHOMOSCI_STAWKA: (
        "art. 7 ust. 1 pkt 1 lit. a ustawy o PCC (stawka 2 % od sprzedaży rzeczy ruchomych)"
    ),
    PCC_RUCHOMOSCI_PROG_ZWOLNIENIA: (
        "art. 9 pkt 6 ustawy o PCC (kwota zwolnienia sprzedaży rzeczy ruchomych; od 3.11.2026 3000 zł)"
    ),
    PCC_POZYCZKA_STAWKA: (
        "art. 7 ust. 1 pkt 4 ustawy o PCC (stawka 0,5 % od umowy pożyczki)"
    ),
    PCC_POZYCZKA_PROG_ZWOLNIENIA: (
        "art. 9 pkt 10 lit. d ustawy o PCC (kwota zwolnienia pożyczki od osoby spoza I grupy)"
    ),
    DYWIDENDA_PIT_STAWKA: (
        "art. 30a ust. 1 pkt 4 ustawy o PIT (stawka 19 % od dywidendy i zaliczki)"
    ),
    ODSETKI_POZYCZKA_PIT_STAWKA: (
        "art. 30a ust. 1 pkt 1 ustawy o PIT (stawka 19 % od odsetek od pożyczki)"
    ),
    ART29_RYCZALT_NIEREZYDENT_STAWKA: (
        "art. 29 ust. 1 pkt 1 ustawy o PIT (ryczałt 20 % od zlecenia i dzieła nierezydenta)"
    ),
    CIT_EST_STAWKA_MALY: "art. 28o ust. 1 pkt 1 ustawy o CIT (ryczałt 10 %)",
    CIT_EST_STAWKA_POZOSTALY: "art. 28o ust. 1 pkt 2 ustawy o CIT (ryczałt 20 %)",
    PIT_EST_POMNIEJSZENIE_MALY: "art. 30a ust. 19 pkt 1 ustawy o PIT (90 %)",
    PIT_EST_POMNIEJSZENIE_POZOSTALY: "art. 30a ust. 19 pkt 2 ustawy o PIT (70 %)",
    SKLADKA_ZDROWOTNA_STAWKA: (
        "art. 79a ust. 1 ustawy o świadczeniach opieki zdrowotnej "
        "finansowanych ze środków publicznych (stawka 4,9% przy podatku "
        "liniowym)"
    ),
    SKLADKA_ZDROWOTNA_STAWKA_OGOLNA: (
        "art. 79 ust. 1 ustawy o świadczeniach opieki zdrowotnej "
        "finansowanych ze środków publicznych (stawka 9%)"
    ),
    SKLADKA_ZDROWOTNA_MINIMUM: (
        "9% minimalnego wynagrodzenia z pierwszego dnia roku składkowego: "
        "rozporządzenie Rady Ministrów o minimalnym wynagrodzeniu (Dziennik "
        "Ustaw) i komunikat ZUS o podstawie wymiaru składki zdrowotnej; "
        "art. 79a ust. 1 pkt 1 ustawy o świadczeniach opieki zdrowotnej"
    ),
    PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ: (
        "minimalne wynagrodzenie z pierwszego dnia roku składkowego: "
        "rozporządzenie Rady Ministrów o minimalnym wynagrodzeniu (Dziennik "
        "Ustaw); art. 79a ust. 1 pkt 1 i art. 81 ust. 2 ustawy o "
        "świadczeniach opieki zdrowotnej"
    ),
    SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY: (
        "obwieszczenie Ministra Finansów o kwocie składki zdrowotnej "
        "odliczanej od dochodu na dany rok (Monitor Polski); art. 30c "
        "ust. 2c ustawy o PIT"
    ),
    RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL: (
        "art. 11 ust. 1a ustawy o zryczałtowanym podatku dochodowym (50 % składek zdrowotnych zapłaconych w roku)"
    ),
    RYCZALT_ZDROWOTNA_PROG_NISKI: (
        "art. 81 ust. 2e pkt 1 i 2 ustawy o świadczeniach opieki zdrowotnej: "
        "próg 60 000 zł przychodów narastająco od 1 stycznia"
    ),
    RYCZALT_ZDROWOTNA_PROG_WYSOKI: (
        "art. 81 ust. 2e pkt 2 i 3 ustawy o świadczeniach opieki zdrowotnej: "
        "próg 300 000 zł przychodów narastająco od 1 stycznia"
    ),
    RYCZALT_ZDROWOTNA_PROCENT_NISKI: (
        "art. 81 ust. 2e pkt 1 i ust. 2f pkt 1 ustawy o świadczeniach opieki "
        "zdrowotnej: 60 % przeciętnego wynagrodzenia"
    ),
    RYCZALT_ZDROWOTNA_PROCENT_SREDNI: (
        "art. 81 ust. 2e pkt 2 i ust. 2f pkt 2 ustawy o świadczeniach opieki "
        "zdrowotnej: 100 % przeciętnego wynagrodzenia"
    ),
    RYCZALT_ZDROWOTNA_PROCENT_WYSOKI: (
        "art. 81 ust. 2e pkt 3 i ust. 2f pkt 3 ustawy o świadczeniach opieki "
        "zdrowotnej: 180 % przeciętnego wynagrodzenia"
    ),
    RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW: (
        "obwieszczenie Prezesa Głównego Urzędu Statystycznego w M.P. o wysokości przeciętnego "
        "wynagrodzenia w sektorze przedsiębiorstw w IV kwartale roku poprzedniego (art. 5 pkt 31 ustawy o "
        "świadczeniach opieki zdrowotnej); ogłasza się w styczniu roku, za który liczy się składkę"
    ),
    ZDROWOTNA_WSPOLNIKA_PROCENT_PRZECIETNEGO: (
        "art. 81 ust. 2za ustawy o świadczeniach opieki zdrowotnej: 100 % "
        "przeciętnego wynagrodzenia dla wspólnika jednoosobowej spółki z o.o."
    ),
    ULGA_NA_START_LIMIT_MIESIECY: (
        "art. 18 ust. 1 ustawy Prawo przedsiębiorców"
    ),
    ZMIANA_DANYCH_CEIDG_TERMIN_DNI: (
        "art. 15 ust. 1 pkt 1 lit. a ustawy o CEIDG (DU/2018/647) oraz art. 9 ust. 1 i 6 pkt 2 "
        "ustawy o zasadach ewidencji i identyfikacji podatników i płatników (DU/1995/702)"
    ),
    ZAWIESZENIE_MINIMALNY_OKRES_DNI: (
        "art. 23 ust. 1 ustawy Prawo przedsiębiorców (DU/2018/646), najkrótszy okres zawieszenia w CEIDG"
    ),
    ZAWIESZENIE_KRS_MAKS_MIESIECY: (
        "art. 23 ust. 2 ustawy Prawo przedsiębiorców (DU/2018/646), okres zawieszenia spółki wpisanej do KRS: od 30 dni do 24 miesięcy"
    ),
    PCC_ZGLOSZENIE_TERMIN_DNI: (
        "art. 10 ust. 1 ustawy o podatku od czynności cywilnoprawnych (DU/2000/959), termin 14 dni od powstania obowiązku"
    ),
    ZUS_STUDENT_WIEK_DO_LAT: (
        "art. 6 ust. 4 ustawy o systemie ubezpieczeń społecznych (DU/1998/887), wiek ucznia albo studenta: 26 lat"
    ),
    CRBR_TERMIN_DNI_ROBOCZYCH: (
        "art. 60 ust. 1 pkt 1, ust. 1a pkt 1 i ust. 2 ustawy o przeciwdziałaniu praniu pieniędzy "
        "(DU/2018/723): dni roboczych, bez sobót i dni wolnych; 7 dni do 9.11.2022, 14 dni od 10.11.2022 "
        "(art. 40 ustawy DU/2022/2185)"
    ),
    PIT2021_STAWKA_I: "art. 27 ust. 1 ustawy o PIT w brzmieniu z 31.12.2021 (pierwszy przedział, 17 %)",
    PIT2021_STAWKA_II: "art. 27 ust. 1 ustawy o PIT w brzmieniu z 31.12.2021 (drugi przedział, 32 %)",
    PIT2021_PROG: "art. 27 ust. 1 ustawy o PIT w brzmieniu z 31.12.2021 (górna granica pierwszego przedziału)",
    PIT2021_KWOTA_ZMNIEJSZAJACA_ROCZNA: "art. 27 ust. 1b pkt 1 ustawy o PIT w brzmieniu z 31.12.2021 (525 zł 12 gr)",
    PIT_SKALA_STAWKA_I: "art. 27 ust. 1 ustawy o PIT (pierwszy przedział skali)",
    PIT_SKALA_STAWKA_II: "art. 27 ust. 1 ustawy o PIT (drugi przedział skali)",
    PIT_SKALA_PROG: "art. 27 ust. 1 ustawy o PIT (próg skali)",
    PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA: (
        "art. 27 ust. 1 ustawy o PIT (kwota zmniejszająca podatek)"
    ),
    KUP_PODSTAWOWE: (
        "art. 22 ust. 2 pkt 1 ustawy o PIT (kwota podstawowa; przez "
        "art. 22 ust. 9 pkt 5 też dla wynagrodzenia z art. 13 pkt 7 i 9)"
    ),
    KUP_PODWYZSZONE: "art. 22 ust. 2 pkt 3 ustawy o PIT (dojazd do zakładu pracy)",
    KUP_PROCENT_ZLECENIA: (
        "art. 22 ust. 9 pkt 4 ustawy o PIT (20% przychodu z umowy zlecenia "
        "pomniejszonego o składki społeczne)"
    ),
    RYCZALT_ZLECENIA_STAWKA: "art. 30 ust. 1 pkt 5a ustawy o PIT (12% przychodu)",
    RYCZALT_ZLECENIA_PROG: "art. 30 ust. 1 pkt 5a ustawy o PIT (należność do 200 zł)",
    PIT_ZRYCZALT_30A_STAWKA: "art. 30a ust. 1 pkt 1–4 ustawy o PIT (19% przychodu)",
    ZWOLNIENIE_MLODYCH_LIMIT: "art. 21 ust. 1 pkt 148 i ust. 44 ustawy o PIT (roczny limit 85 528 zł)",
    ZWOLNIENIE_MLODYCH_WIEK: "art. 21 ust. 1 pkt 148 ustawy o PIT (wiek 26 lat)",
    ZWOLNIENIE_POWROT_LAT: "art. 21 ust. 1 pkt 152 ustawy o PIT (cztery lata od powrotu)",
    ZWOLNIENIE_RODZINA_DZIECI: "art. 21 ust. 1 pkt 153 ustawy o PIT (co najmniej czworo dzieci)",
    ZWOLNIENIE_EMERYT_WIEK_KOBIETA: "art. 21 ust. 1 pkt 154 ustawy o PIT (wiek 60 lat, kobieta)",
    ZWOLNIENIE_EMERYT_WIEK_MEZCZYZNA: "art. 21 ust. 1 pkt 154 ustawy o PIT (wiek 65 lat, mężczyzna)",
    SAMOCHOD_PRYWATNY_DO_60KW: "art. 12 ust. 2a pkt 1 ustawy o PIT (250 zł miesięcznie)",
    SAMOCHOD_PRYWATNY_POZOSTALE: "art. 12 ust. 2a pkt 2 ustawy o PIT (400 zł miesięcznie)",
    KUP_PROCENT_TWORCA: "art. 22 ust. 9 pkt 3 ustawy o PIT (50% przychodu z praw autorskich)",
    WNIOSEK_31C_PROG_DOCHODU: "art. 31c ust. 2 i 3 ustawy o PIT (30 000 zł dochodu u płatnika)",
    PIT2_DZIELNIK_1: "art. 31b ust. 3 pkt 1 ustawy o PIT (1/12 kwoty zmniejszającej)",
    PIT2_DZIELNIK_2: "art. 31b ust. 3 pkt 2 ustawy o PIT (1/24 kwoty zmniejszającej)",
    PIT2_DZIELNIK_3: "art. 31b ust. 3 pkt 3 ustawy o PIT (1/36 kwoty zmniejszającej)",
    PIT_DANINA_SOLIDARNOSCIOWA_PROG: "art. 30h ust. 2 ustawy o PIT",
    PIT_DANINA_SOLIDARNOSCIOWA_STAWKA: "art. 30h ust. 1 ustawy o PIT",
    PIT_WYNAGRODZENIE_PLATNIKA_STAWKA: (
        "art. 28 § 1 Ordynacji podatkowej i rozporządzenie MF z 28.06.2022 (Dz.U. 2022 poz. 1377), § 1 pkt 1"
    ),
    PIT_STRATA_UDZIAL_ROCZNY: "art. 9 ust. 3 pkt 1 i 2 ustawy o PIT (udział 50% straty w roku)",
    PIT_STRATA_LIMIT_JEDNORAZOWY: "art. 9 ust. 3 pkt 2 ustawy o PIT (limit jednorazowego odliczenia)",
    PIT_STRATA_LATA: "art. 9 ust. 3 pkt 1 i 2 ustawy o PIT (liczba lat odliczenia straty)",
    CIT_STRATA_UDZIAL_ROCZNY: "art. 7 ust. 5 pkt 1 ustawy o CIT (udział 50% straty w roku)",
    CIT_STRATA_LIMIT_JEDNORAZOWY: "art. 7 ust. 5 pkt 2 ustawy o CIT (limit jednorazowego odliczenia)",
    CIT_STRATA_LATA: "art. 7 ust. 5 ustawy o CIT (liczba lat odliczenia straty)",
    PIT_IKZE_LIMIT_JDG: (
        "obwieszczenie MRPiPS o kwocie wpłat na IKZE w roku (M.P.); art. 13a ust. 1a "
        "ustawy o IKE i IKZE (kwota z obwieszczenia MRPiPS)"
    ),
    PIT_ULGA_DZIECKO_KWOTA_1_2: "art. 27f ust. 2 pkt 1 i 3 lit. a ustawy o PIT",
    PIT_ULGA_DZIECKO_KWOTA_3: "art. 27f ust. 2 pkt 3 lit. b ustawy o PIT",
    PIT_ULGA_DZIECKO_KWOTA_4: "art. 27f ust. 2 pkt 3 lit. c ustawy o PIT",
    PIT_ULGA_DZIECKO_PROG_MALZENSKI: "art. 27f ust. 2 pkt 1 lit. a ustawy o PIT",
    PIT_ULGA_DZIECKO_PROG_SAMOTNY: "art. 27f ust. 2 pkt 1 lit. b ustawy o PIT",
    PIT_INTERNET_LIMIT: "art. 26 ust. 1 pkt 6a i ust. 6h ustawy o PIT",
    PIT_DAROWIZNA_PROCENT: "art. 26 ust. 1 pkt 9 i ust. 5 ustawy o PIT",
    CIT_STAWKA_PODSTAWOWA: "art. 19 ust. 1 ustawy o CIT",
    CHOROBOWE_LIMIT_DNI: "art. 92 § 1 pkt 1 Kodeksu pracy (33 dni w roku kalendarzowym)",
    CHOROBOWE_LIMIT_DNI_PO_50: (
        "art. 92 § 1 pkt 1 i § 5 Kodeksu pracy (14 dni w roku kalendarzowym dla pracownika, "
        "który ukończył 50 lat, w latach po roku ukończenia 50 lat)"
    ),
    MINIMALNE_WYNAGRODZENIE: (
        "obwieszczenie Prezesa Rady Ministrów (Monitor Polski, art. 2 ust. 4 ustawy "
        "o minimalnym wynagrodzeniu) albo rozporządzenie Rady Ministrów (art. 2 ust. 5) "
        "na dany rok kalendarzowy"
    ),
    MINIMALNA_STAWKA_GODZINOWA: (
        "rozporządzenie Rady Ministrów o minimalnym wynagrodzeniu na dany "
        "rok kalendarzowy, § 2 (Dziennik Ustaw); art. 2 ust. 5 ustawy o "
        "minimalnym wynagrodzeniu za pracę"
    ),
    ZUS_PROGNOZOWANE_WYNAGRODZENIE: (
        "obwieszczenie Ministra Rodziny, Pracy i Polityki Społecznej o "
        "kwocie ograniczenia rocznej podstawy wymiaru składek emerytalnych "
        "i rentowych oraz przyjętej do jej ustalenia kwoty prognozowanego "
        "przeciętnego wynagrodzenia (Monitor Polski); art. 19 ust. 10 "
        "ustawy o systemie ubezpieczeń społecznych"
    ),
    ZUS_KWOTA_OGRANICZENIA_ROCZNEJ: (
        "obwieszczenie MRiPS o kwocie ograniczenia rocznej podstawy "
        "wymiaru składek na dany rok (Monitor Polski); art. 19 ust. 1 i 10 "
        "ustawy o systemie ubezpieczeń społecznych"
    ),
    ZUS_STAWKA_EMERYTALNA: (
        "art. 22 ust. 1 pkt 1 ustawy o systemie ubezpieczeń społecznych "
        "(stawka emerytalna 19,52%)"
    ),
    ZUS_STAWKA_RENTOWA: (
        "art. 22 ust. 1 pkt 2 ustawy o systemie ubezpieczeń społecznych "
        "(stawka rentowa 8%)"
    ),
    ZASILEK_CHOROBOWY_STOPA: "art. 11 ust. 1 ustawy zasiłkowej (80 % podstawy wymiaru zasiłku chorobowego)",
    ZASILEK_CHOROBOWY_STOPA_100: "art. 11 ust. 2 ustawy zasiłkowej (100 % podstawy w przypadkach z tego ustępu)",
    ZASILEK_DNI_MIESIACA_ZASILKOWEGO: "art. 11 ust. 5 ustawy zasiłkowej (miesiąc zasiłkowy to 30 dni)",
    ZASILEK_MIESIECY_PODSTAWY: "art. 36 ust. 1 ustawy zasiłkowej (12 miesięcy przed miesiącem niezdolności)",
    ZASILEK_ODLICZENIE_OD_PRZYCHODU: "art. 3 pkt 4 ustawy zasiłkowej (13,71 % przychodu niepracownika)",
    ZASILEK_PROG_LICZBY_UBEZPIECZONYCH: "art. 61 ust. 1 pkt 1 ustawy zasiłkowej (płatnik zgłaszający powyżej 20 ubezpieczonych wypłaca zasiłki)",
    ZASILEK_WYPADKOWY_STOPA: "art. 9 ust. 1 ustawy wypadkowej (100 % podstawy wymiaru zasiłku wypadkowego)",
    ZASILEK_WYNAGRODZENIE_PLATNIKA_STOPA: "§ 1 rozporządzenia o wypłacie wynagrodzenia płatnikom składek (0,1 % wypłaconych świadczeń, DU/1998/1005)",
    ZASILEK_MACIERZYNSKI_STOPA_100: "art. 31 ust. 1 ustawy zasiłkowej (100 % za urlop macierzyński i ojcowski)",
    ZASILEK_MACIERZYNSKI_STOPA_RODZICIELSKI: "art. 31 ust. 2 ustawy zasiłkowej (70 % za urlop rodzicielski)",
    ZASILEK_MACIERZYNSKI_STOPA_ART_30A: "art. 31 ust. 3 ustawy zasiłkowej (81,5 % przy wniosku z art. 30a)",
    ZASILEK_OPIEKUNCZY_STOPA: "art. 35 ust. 1 ustawy zasiłkowej (80 % podstawy zasiłku opiekuńczego)",
    ZASILEK_TERMIN_WNIOSKU_30A_DNI: "art. 30a ust. 1 ustawy zasiłkowej (wniosek niepóźniej niż 21 dni po porodzie)",
    ZASILEK_OPIEKA_LIMIT_GRUPA_A: "art. 33 ust. 1 pkt 1 ustawy zasiłkowej (60 dni w roku, dzieci z art. 32 ust. 1 pkt 1 i 2)",
    ZASILEK_OPIEKA_LIMIT_GRUPA_B: "art. 33 ust. 1 pkt 1a ustawy zasiłkowej (30 dni w roku, dzieci z art. 32 ust. 1 pkt 2a i 2b)",
    ZASILEK_OPIEKA_LIMIT_GRUPA_C: "art. 33 ust. 1 pkt 2 ustawy zasiłkowej (14 dni w roku, inni członkowie rodziny)",
    ZASILEK_OPIEKA_LIMIT_LACZNY: "art. 33 ust. 2 ustawy zasiłkowej (łącznie 60 dni w roku)",
    ZASILEK_OPIEKA_LIMIT_BEZ_GRUPY_A: "art. 33 ust. 2 ustawy zasiłkowej (30 dni w roku, bez grupy A)",
    ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT: "art. 34 zdanie drugie ustawy zasiłkowej (chore dziecko do 2 lat)",
    EKWIWALENT_DZIELNIK_WSPOLCZYNNIKA: "§ 19 ust. 2 rozporządzenia o urlopach wypoczynkowych i ekwiwalencie (DU/1997/14, dzielnik 12)",
    PPK_CYKL_REZYGNACJI_LAT: "art. 23 ust. 5 ustawy o pracowniczych planach kapitałowych (co 4 lata)",
    PPK_ROK_POCZATKU_CYKLU: "art. 144 pkt 4 ustawy o pracowniczych planach kapitałowych (1 stycznia 2023 r.)",
    STUDENT_WIEK_DO_UKONCZENIA: "art. 6 ust. 4 ustawy o systemie ubezpieczeń społecznych (student do 26 lat)",
    WYPADKOWA_PROG_IWA_UBEZPIECZONYCH: "art. 28 ust. 2 ustawy wypadkowej (co najmniej 10 ubezpieczonych, stopę ustala ZUS)",
    ZUS_UDZIAL_WYPADKOWEJ_DO_DZIEWIECIU: "art. 28 ust. 1 ustawy wypadkowej (50 % najwyższej stopy, do 9 ubezpieczonych)",
    WYNAGRODZENIE_TERMIN_WYPLATY_DNIA: "art. 85 § 2 Kodeksu pracy (do 10. dnia następnego miesiąca)",
    ZUS_STAWKA_CHOROBOWA: (
        "art. 22 ust. 1 pkt 3 ustawy o systemie ubezpieczeń społecznych "
        "(stawka chorobowa 2,45%)"
    ),
    ZUS_NAJWYZSZA_STOPA_WYPADKOWA: (
        "art. 28 ust. 1 ustawy wypadkowej (50% najwyższej stopy grup) i "
        "załącznik nr 2 rozporządzenia o różnicowaniu stopy wypadkowej"
    ),
    ZUS_STOPA_WYPADKOWA_MIN: "art. 22 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych (od 0,40 %)",
    ZUS_STOPA_WYPADKOWA_MAX: "art. 22 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych (do 8,12 %)",
    ZUS_PREFERENCYJNE_MINIMUM_UDZIAL: (
        "art. 18a ust. 1 ustawy o systemie ubezpieczeń społecznych "
        "(dolna granica podstawy preferencyjnej)"
    ),
    PFRON_STAWKA_WPLATY: (
        "art. 21 ust. 1 ustawy o rehabilitacji (tekst jednolity DU/2026/884, sprawdzony w ELI)"
    ),
    PFRON_PROG_ZATRUDNIENIA: (
        "art. 21 ust. 1 ustawy o rehabilitacji (tekst jednolity DU/2026/884)"
    ),
    PFRON_WSKAZNIK_ZATRUDNIENIA: (
        "art. 21 ust. 1 i 2 ustawy o rehabilitacji (tekst jednolity DU/2026/884)"
    ),
    PFRON_DZIEN_WPLATY: (
        "art. 49 ust. 2 ustawy o rehabilitacji (tekst jednolity DU/2026/884)"
    ),
    PRZECIETNE_KWARTALNE_PFRON: (
        "komunikat Prezesa GUS o przeciętnym wynagrodzeniu w kwartale (M.P.), art. 20 pkt 2 ustawy "
        "o emeryturach i rentach z FUS; nowy komunikat co kwartał, wejście od pierwszego dnia miesiąca po ogłoszeniu"
    ),
    ZFSS_PROG_ETATOW: (
        "art. 3 ust. 1 ustawy o ZFŚS (tekst jednolity DU/2024/288)"
    ),
    ZFSS_PROCENT_ODPISU: (
        "art. 5 ust. 2 ustawy o ZFŚS (tekst jednolity DU/2024/288)"
    ),
    ZFSS_PROCENT_PIERWSZEJ_RATY: (
        "art. 6 ust. 2 ustawy o ZFŚS (tekst jednolity DU/2024/288)"
    ),
    ZFSS_PRZECIETNE_ROK: (
        "obwieszczenie Prezesa GUS o przeciętnym wynagrodzeniu w gospodarce narodowej w roku poprzednim "
        "(M.P., art. 5 ust. 7 ustawy o ZFŚS); za 2026 r. dopiero w obwieszczeniu z 2027 r."
    ),
    ZFSS_PRZECIETNE_II_POLROCZE: (
        "obwieszczenie Prezesa GUS o przeciętnym wynagrodzeniu w gospodarce narodowej w drugim półroczu "
        "roku poprzedniego (M.P., art. 5 ust. 7 ustawy o ZFŚS)"
    ),
    FP_STAWKA: (
        "art. 25 ustawy budżetowej na dany rok (Fundusz Pracy; art. 260 "
        "ustawy o rynku pracy i służbach zatrudnienia). Na 2027 r. ustawy "
        "budżetowej w Dz.U. jeszcze nie ma (projekt budżetu to druk sejmowy "
        "3150, a druk nie jest aktem), więc stawka pozostaje nieznana i "
        "program odmawia do ogłoszenia ustawy. Termin ogłoszenia nie wynika "
        "z przepisów; art. 219 ust. 4 Konstytucji RP mówi tylko, co dzieje się, "
        "gdy ustawa nie wejdzie w życie na początku roku budżetowego."
    ),
    FS_STAWKA: (
        "art. 26 ustawy budżetowej na dany rok (Fundusz Solidarnościowy; "
        "art. 4 ust. 2 ustawy o Funduszu Solidarnościowym). Na 2027 r. — "
        "jak przy fp_stawka: program odmawia do ogłoszenia ustawy budżetowej"
    ),
    FEP_STAWKA: (
        "art. 36 ust. 1 ustawy o emeryturach pomostowych (t.j. Dz.U. 2024 poz. 1696): 1,5 % podstawy wymiaru "
        "składki na FEP; podstawa z art. 36 ust. 2-3 to podstawa emerytalna i rentowa po limicie z art. 19 ust. 1 "
        "ustawy o systemie ubezpieczeń społecznych. Płatnik finansuje składkę w całości (art. 36 ust. 4)."
    ),
    FGSP_STAWKA: (
        "art. 27 ustawy budżetowej na dany rok na podstawie art. 29 ust. 2 "
        "ustawy o ochronie roszczeń pracowniczych w razie niewypłacalności "
        "pracodawcy (t.j. Dz.U. 2026 poz. 186; zleceniobiorca z obowiązkowym "
        "E/R jest „pracownikiem” tej ustawy — art. 10). Na 2027 r. — jak "
        "przy fp_stawka: program odmawia do ogłoszenia ustawy budżetowej"
    ),
    ZUS_UDZIAL_EMERYTALNY_UBEZPIECZONEGO: (
        "art. 16 ust. 1 (część wspólna po pkt 12) ustawy o systemie ubezpieczeń społecznych "
        "(równe części, 9,76%)"
    ),
    ZUS_UDZIAL_EMERYTALNY_PLATNIKA: (
        "art. 16 ust. 1 (część wspólna po pkt 12) ustawy o systemie ubezpieczeń społecznych "
        "(równe części, 9,76%)"
    ),
    ZUS_UDZIAL_RENTOWY_UBEZPIECZONEGO: (
        "art. 16 ust. 1b ustawy o systemie ubezpieczeń społecznych (1,5%)"
    ),
    ZUS_UDZIAL_RENTOWY_PLATNIKA: (
        "art. 16 ust. 1b ustawy o systemie ubezpieczeń społecznych (6,5%)"
    ),
    ZUS_MZP_LIMIT_ROCZNEJ_BAZY: (
        "art. 18c ust. 1 ustawy o systemie ubezpieczeń społecznych "
        "(roczny limit przychodu dla Małego ZUS Plus, "
        "proporcjonalny do dni — ust. 7); stała ustawowa, nie ogłaszana "
        "co roku"
    ),
    SWIADCZENIE_RODZICIELSKIE_MIESIECZNE: (
        "art. 17c ust. 5 ustawy o świadczeniach rodzinnych (t.j. Dz.U. 2026 poz. 1240): "
        "1000,00 zł miesięcznie; próg podwyższenia zasiłku macierzyńskiego z art. 31 ust. 3a "
        "ustawy zasiłkowej"
    ),
    CIT_STAWKA_OBNIZONA: "art. 19 ust. 1 ustawy o CIT",
    CIT_LIMIT_PRZYCHODOW_EURO: "art. 19 ust. 1 pkt 2 lit. a ustawy o CIT",
    CIT_ART38AE_PROG_PRZYCHODOW_EURO: "art. 38ae ust. 4 pkt 3 ustawy o CIT (DU/2026/1584 art. 24)",
    CIT_ART38AE_PROG_GRUPY_EURO: "art. 38ae ust. 5 ustawy o CIT (DU/2026/1584 art. 24)",
    UOR_MIKRO_AKTYWA_ZL: "art. 3 ust. 1 pkt 1a lit. a ustawy o rachunkowości (suma aktywów mikro)",
    UOR_MIKRO_PRZYCHODY_ZL: "art. 3 ust. 1 pkt 1a lit. b ustawy o rachunkowości (przychody mikro)",
    UOR_MIKRO_ZATRUDNIENIE: "art. 3 ust. 1 pkt 1a lit. c ustawy o rachunkowości (zatrudnienie mikro)",
    UOR_MALA_AKTYWA_ZL: "art. 3 ust. 1 pkt 1b lit. a ustawy o rachunkowości (suma aktywów małej)",
    UOR_MALA_PRZYCHODY_ZL: "art. 3 ust. 1 pkt 1b lit. b ustawy o rachunkowości (przychody małej)",
    UOR_MALA_ZATRUDNIENIE: "art. 3 ust. 1 pkt 1b lit. c ustawy o rachunkowości (zatrudnienie małej)",
    UOR_BADANIE_AKTYWA_EURO: "art. 64 ust. 1 pkt 4 lit. b ustawy o rachunkowości (aktywa do badania)",
    UOR_BADANIE_PRZYCHODY_EURO: "art. 64 ust. 1 pkt 4 lit. c ustawy o rachunkowości (przychody do badania)",
    UOR_BADANIE_ZATRUDNIENIE: "art. 64 ust. 1 pkt 4 lit. a ustawy o rachunkowości (zatrudnienie do badania)",
    CIT_PROG_NIE_WPLACANIA_ZALICZKI: "art. 25 ust. 18 ustawy o CIT",
    MALY_PODATNIK_PIT_EURO: "art. 5a pkt 20 ustawy o PIT (2 000 000 euro)",
    MALY_PODATNIK_VAT_EURO: "art. 2 pkt 25 lit. a ustawy o VAT (2 000 000 euro)",
    MALY_PODATNIK_VAT_POSREDNIK_EURO: "art. 2 pkt 25 lit. b ustawy o VAT (45 000 euro)",
    VAT_KWARTALNY_RYCZALT_SPOLKI_EURO: "art. 99 ust. 3 pkt 2 ustawy o VAT (4 000 000 euro)",
    VAT_PREZENT_LIMIT_ROCZNY_EWIDENCJA: "art. 7 ust. 4 pkt 1 ustawy o VAT (100 zł bez podatku w roku)",
    VAT_PREZENT_LIMIT_JEDNOSTKOWY: "art. 7 ust. 4 pkt 2 ustawy o VAT (20 zł jednostkowej ceny nabycia)",
    KASY_LIMIT_SPRZEDAZY_KONSUMENTOM: "§ 3 ust. 1 pkt 1 rozporządzenia DU/2024/1902 (20 000 zł sprzedaży konsumentom w roku)",
    OSS_PROG_SPRZEDAZY_EUR: "art. 22a ust. 1 pkt 3 i art. 28k ust. 2 pkt 3 ustawy o VAT (10 000 euro)",
    OSS_PROG_SPRZEDAZY_PLN: "art. 22a ust. 1 pkt 3 i art. 28k ust. 2 pkt 3 ustawy o VAT (42 000 zł dla podatnika z siedzibą w kraju)",
    LIMIT_ZWOLNIENIA_VAT_ART113: (
        "art. 113 ust. 1 ustawy o VAT (limit zwolnienia podmiotowego; "
        "tekst jednolity Dz.U. 2026 poz. 1263)"
    ),
    SME_LIMIT_OBROTU_UE: (
        "art. 113a ust. 1 pkt 1 ustawy o VAT, na który odsyła art. 113b ust. 1 (tekst jednolity "
        "Dz.U. 2026 poz. 1263; od 1.01.2027 zmienia się tylko pkt 2, DU/2026/1270)"
    ),
    SME_DNI_INFORMACJI_PO_PRZEKROCZENIU: (
        "art. 113b ust. 17 ustawy o VAT (tekst jednolity Dz.U. 2026 poz. 1263)"
    ),
    VAT_STAWKA_PODSTAWOWA: (
        "obwieszczenie Ministra Finansów w Monitorze Polskim o końcu okresu "
        "stawek z art. 146ef ust. 2 ustawy o VAT (stawka 23 %, art. 146ef ust. 1 pkt 1)"
    ),
    VAT_STAWKA_OBNIZONA_8: (
        "obwieszczenie Ministra Finansów w Monitorze Polskim o końcu okresu "
        "stawek z art. 146ef ust. 2 ustawy o VAT (stawka 8 %, art. 146ef ust. 1 pkt 2)"
    ),
    VAT_STAWKA_OBNIZONA_5: "art. 41 ust. 2a ustawy o VAT (stawka 5 % dla załącznika nr 10, stała)",
    VAT_ZWROT_ROLNIK_STAWKA: (
        "obwieszczenie Ministra Finansów w Monitorze Polskim o końcu okresu "
        "stawek z art. 146ef ust. 2 ustawy o VAT (zwrot 7 %, art. 146ef ust. 1 pkt 3; "
        "po okresie 6,5 % z art. 115 ust. 2)"
    ),
    VAT_LATA_KOREKTY_SRODKA: "art. 91 ust. 2 zdanie pierwsze ustawy o VAT (5 lat od roku oddania)",
    VAT_LATA_KOREKTY_NIERUCHOMOSCI: (
        "art. 91 ust. 2 zdanie pierwsze ustawy o VAT (10 lat od roku oddania dla nieruchomości "
        "i prawa wieczystego użytkowania gruntu)"
    ),
    VAT_MIESIECY_KOREKTY_7C: "art. 91 ust. 7c ustawy o VAT (12 miesięcy od końca okresu oddania)",
    VAT_PROG_PROPORCJI_100: "art. 90 ust. 10 pkt 1 ustawy o VAT (proporcja powyżej 98 %)",
    VAT_PROG_PROPORCJI_0: "art. 90 ust. 10 pkt 2 ustawy o VAT (proporcja nie większa niż 2 %)",
    VAT_PROG_NIEODLICZONEGO_UST10: "art. 90 ust. 10 pkt 1 ustawy o VAT (nieodliczony VAT w roku poniżej 10 000 zł)",
    VAT_PROG_OBROTU_UST8: "art. 90 ust. 8 ustawy o VAT (obrót poprzedniego roku poniżej 30 000 zł)",
    VAT_UDZIAL_POJAZDU_MIESZANEGO: "art. 86a ust. 1 ustawy o VAT (50 % VAT z pojazdu używanego poza działalnością)",
    VAT_PROG_KORYGOWANIA_SRODKA: "art. 91 ust. 2 i 7a ustawy o VAT (wartość początkowa powyżej 15 000 zł)",
    VAT_MIESIECY_KOREKTY_POJAZDU: "art. 90b ust. 1 i 4 ustawy o VAT (60 miesięcy korekty pojazdu)",
    VAT_PROG_POJAZDU_UST6: "art. 90b ust. 6 ustawy o VAT (pojazd do 15 000 zł: korekta tylko przy zmianie w 12 miesiącach)",
    VAT_MIESIECY_POJAZDU_UST6: "art. 90b ust. 6 ustawy o VAT (12 miesięcy dla pojazdu do 15 000 zł)",
    VAT_DNI_ULGI_ZLE_DLUGI: "art. 89a ust. 1a ustawy o VAT (90 dni od terminu płatności)",
    VAT_DZIEN_DEKLARACJI: "art. 103 ust. 1 i 2 ustawy o VAT (25. dzień miesiąca następującego po okresie)",
    VAT_DNI_FAKTURY_BUDOWLANEJ: "art. 106i ust. 3 pkt 1 ustawy o VAT (30 dni od wykonania usługi budowlanej)",
    VAT_DNI_KASOWA_NABYWCA_NIECZYNNY: "art. 21 ust. 1 pkt 2 ustawy o VAT (180 dni dla nabywcy niebędącego czynnym podatnikiem)",
    VAT_PROG_MPP_BRUTTO: "art. 108a ust. 1a ustawy o VAT i załącznik nr 15 (kwota należności ogółem powyżej 15 000 zł)",
    VAT_MPP_NUMER_KSEF_W_KOMUNIKACIE: "art. 108a ust. 3 pkt 3 ustawy o VAT (numer KSeF w komunikacie MPP od 1.01.2027)",
    PRAWO_PRZEDS_PROG_TRANSAKCJI: "art. 19 pkt 2 ustawy Prawo przedsiębiorców (jednorazowa wartość transakcji powyżej 15 000 zł)",
    BIALA_LISTA_DNI_ZAW_NR: "art. 117ba § 3 pkt 2 Ordynacji podatkowej (ZAW-NR w terminie 7 dni od zlecenia przelewu)",
    BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT: "art. 22p ust. 1 pkt 2 ustawy o PIT i art. 15d ust. 1 pkt 2 ustawy o CIT (płatność spoza wykazu wyłącza koszt, faktury sprzed 1.01.2027)",
    VAT_ZAPLATA_POZA_MPP_STAWKA: "art. 108a ust. 7 ustawy o VAT (30 % podatku od pozycji z załącznika nr 15 za zapłatę poza MPP, płatności od 1.11.2019)",
    MPP_ZAPLATA_POZA_MPP_WYKLUCZA_KOSZT: "art. 22p ust. 1 pkt 3 ustawy o PIT i art. 15d ust. 1 pkt 3 ustawy o CIT (zapłata z pominięciem MPP wyłącza koszt, faktury sprzed 1.01.2027)",
    VAT_RACHUNEK_TERMIN_POSTANOWIENIA_DNI: "art. 108b ust. 3 ustawy o VAT (60 dni na postanowienie o przekazaniu środków z rachunku VAT)",
    VAT_RACHUNEK_PROG_UDZIALU_MPP: "art. 108c ust. 2 ustawy o VAT (95 % podatku naliczonego z faktur zapłaconych w MPP)",
    VAT_RACHUNEK_DZIELNIK_OBNIZENIA: "art. 108d ust. 1 ustawy o VAT (dzielnik 360 we wzorze obniżenia zobowiązania)",
    RYCZALT_STAWKA_PKT_1: "art. 12 ust. 1 pkt 1 ustawy o zryczałtowanym podatku dochodowym (stawka 17%)",
    RYCZALT_STAWKA_PKT_2: "art. 12 ust. 1 pkt 2 ustawy o zryczałtowanym podatku dochodowym (stawka 15%)",
    RYCZALT_STAWKA_PKT_2A: "art. 12 ust. 1 pkt 2a ustawy o zryczałtowanym podatku dochodowym (stawka 14%)",
    RYCZALT_STAWKA_PKT_2B: "art. 12 ust. 1 pkt 2b ustawy o zryczałtowanym podatku dochodowym (stawka 12%)",
    RYCZALT_STAWKA_PKT_3: "art. 12 ust. 1 pkt 3 ustawy o zryczałtowanym podatku dochodowym (stawka 10%)",
    RYCZALT_STAWKA_PKT_5: "art. 12 ust. 1 pkt 5 ustawy o zryczałtowanym podatku dochodowym (stawka 8,5%)",
    RYCZALT_STAWKA_PKT_6: "art. 12 ust. 1 pkt 6 ustawy o zryczałtowanym podatku dochodowym (stawka 5,5%)",
    RYCZALT_STAWKA_PKT_7: "art. 12 ust. 1 pkt 7 ustawy o zryczałtowanym podatku dochodowym (stawka 3%)",
    PPK_WPLATA_PRACODAWCY_STAWKA: (
        "art. 26 ust. 1 ustawy o pracowniczych planach kapitałowych (wpłata podstawowa "
        "podmiotu zatrudniającego, 1,5%)"
    ),
    PPK_WPLATA_UCZESTNIKA_STAWKA: (
        "art. 27 ust. 1 ustawy o pracowniczych planach kapitałowych (wpłata podstawowa "
        "uczestnika, 2%)"
    ),
    RYCZALT_STAWKA_PKT_1B: "art. 12 ust. 1 pkt 1 lit. b ustawy o zryczałtowanym podatku dochodowym (stawka 17%, od 2027)",
    RYCZALT_STAWKA_PKT_4_NISKA: "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym (stawka 8,5% do progu)",
    RYCZALT_STAWKA_PKT_4_WYSOKA: "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym (stawka 12,5% od nadwyżki)",
    RYCZALT_STAWKA_PKT_4_POWIAZANY: "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym (stawka 15% od nadwyżki, podmiot powiązany, od 2027)",
    RYCZALT_PROG_PKT_4: "art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku dochodowym (próg 100 000 zł)",
    ODSETEKI_HANDLOWE_STOPA: (
        "obwieszczenie w sprawie wysokości odsetek ustawowych za "
        "opóźnienie w transakcjach handlowych (Monitor Polski, na "
        "podstawie art. 11c ustawy o przeciwdziałaniu nadmiernym "
        "opóźnieniom w transakcjach handlowych); stawka dla transakcji, "
        "w których dłużnikiem nie jest podmiot publiczny będący podmiotem "
        "leczniczym — pkt 2 obwieszczenia"
    ),
    AMORT_DEGRESYWNA_WSPOLCZYNNIK: (
        "art. 22k ust. 1 ustawy o PIT (współczynnik degresywny, najwyżej 2,0)"
    ),
    AMORT_DEGRESYWNA_WSPOLCZYNNIK_CIT: (
        "art. 16k ust. 1 ustawy o CIT (współczynnik degresywny, najwyżej 2,0)"
    ),
    AMORT_JEDNORAZOWY_LIMIT_EURO: (
        "art. 22k ust. 7 ustawy o PIT (limit jednorazowych odpisów w euro)"
    ),
    AMORT_JEDNORAZOWY_PROG_ZL: (
        "art. 22k ust. 9 ustawy o PIT (próg wyłączenia z limitu jednorazowych odpisów)"
    ),
    AMORT_ZMIANA_STAWKI_OD_ROKU: "art. 22i ust. 9 ustawy o PIT (DU/2026/1585 art. 1 pkt 9): zmiana stawki na rok od 2027",
    AMORT_PODWYZSZENIE_BUDYNKI_POGORSZONE: "art. 22i ust. 2 pkt 1 lit. a ustawy o PIT (współczynnik 1,2)",
    AMORT_PODWYZSZENIE_BUDYNKI_ZLE: "art. 22i ust. 2 pkt 1 lit. b ustawy o PIT (współczynnik 1,4)",
    AMORT_PODWYZSZENIE_INTENSYWNE: "art. 22i ust. 2 pkt 2 ustawy o PIT (współczynnik 1,4)",
    AMORT_PODWYZSZENIE_SZYBKI_POSTEP: "art. 22i ust. 2 pkt 3 ustawy o PIT (współczynnik 2,0)",
    WNIP_OKRES_LICENCJA_PROGRAM: "art. 22m ust. 1 pkt 1 ustawy o PIT (licencja na programy komputerowe, prawa autorskie)",
    WNIP_OKRES_LICENCJA_FILM_EMISJA: "art. 22m ust. 1 pkt 2 ustawy o PIT (licencja na wyświetlanie filmów, emisję programów)",
    WNIP_OKRES_PRACE_ROZWOJOWE: "art. 22m ust. 1 pkt 3 ustawy o PIT (zakończone prace rozwojowe)",
    WNIP_OKRES_POZOSTALE: "art. 22m ust. 1 pkt 4 ustawy o PIT (pozostałe wartości niematerialne i prawne)",
    SAMOCHOD_LIMIT_KAT_A: "art. 23 ust. 1 pkt 4 lit. a ustawy o PIT (samochód elektryczny lub wodorowy)",
    SAMOCHOD_LIMIT_KAT_B: "art. 23 ust. 1 pkt 4 lit. b ustawy o PIT (samochód o emisji CO2 poniżej 50 g/km z dowodem z tej litery, Dz.U. 2026 poz. 1585)",
    SAMOCHOD_LIMIT_KAT_C: "art. 23 ust. 1 pkt 4 lit. c ustawy o PIT (samochód osobowy inny niż z lit. a i b, Dz.U. 2026 poz. 1585)",
    SAMOCHOD_LIMIT_KAT_C_PRZED_2026: "art. 23 ust. 1 pkt 4 lit. c ustawy o PIT w brzmieniu sprzed Dz.U. 2021 poz. 2269, art. 30 tej ustawy (samochód wprowadzony do ewidencji przed 1.01.2026)",
    JPK_ST_PIT_ZWOLNIENIE: "rozporządzenie MFiG z 10.12.2026 (Dz.U. 2026 poz. 1695) § 1 pkt 2 dla ksiąg i Dz.U. 2026 poz. 1697 § 1 dla ryczałtu (zwolnienie za lata 2026–2028), art. 24a ust. 1e ustawy o PIT",
    KSIEGI_ST_CIT_ZWOLNIENIE: "rozporządzenie MFiG z 29.10.2026 (Dz.U. 2026 poz. 1444) § 1 pkt 1 i 2 (zwolnienie za lata 2026–2028), art. 9 ust. 1c ustawy o CIT",
    ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R: "art. 81 ust. 2n ustawy o świadczeniach opieki zdrowotnej (wniosek RZS-R do 16.09.2027); od 17.09.2027 art. 1 pkt 25 lit. c ustawy z 19.11.2026 (Dz.U. 2026 poz. 1713)",
    SAMOCHOD_LIMIT_UBEZPIECZENIE: "art. 23 ust. 1 pkt 47 ustawy o PIT (limit składek na ubezpieczenie samochodu)",
    SAMOCHOD_UDZIAL_WYLACZONY_46A: "art. 23 ust. 1 pkt 46a ustawy o PIT (udział wyłączony z kosztu w użytku mieszanym)",
    SAMOCHOD_UDZIAL_POZA_MAJATKIEM: "art. 23 ust. 1 pkt 46 ustawy o PIT (samochód spoza majątku firmy, koszty w 20 %)",
    CIT_SAMOCHOD_LIMIT_KAT_A: "art. 16 ust. 1 pkt 4 lit. a ustawy o CIT (samochód elektryczny lub wodorowy)",
    CIT_SAMOCHOD_LIMIT_KAT_B: "art. 16 ust. 1 pkt 4 lit. b ustawy o CIT (samochód o emisji CO2 poniżej 50 g/km)",
    CIT_SAMOCHOD_LIMIT_KAT_C: "art. 16 ust. 1 pkt 4 lit. c ustawy o CIT (samochód o emisji CO2 od 50 g/km)",
    CIT_SAMOCHOD_LIMIT_KAT_C_PRZED_2026: "art. 16 ust. 1 pkt 4 lit. c ustawy o CIT w brzmieniu sprzed Dz.U. 2021 poz. 2269, art. 30 tej ustawy (samochód wprowadzony do ewidencji przed 1.01.2026)",
    CIT_SAMOCHOD_UDZIAL_WYLACZONY_51: "art. 16 ust. 1 pkt 51 ustawy o CIT (udział wyłączony z kosztu w użytku mieszanym)",
    CIT_ZLE_DLUGI_DNI: "art. 18f ust. 1 pkt 1 i 2 ustawy o CIT (90 dni od terminu płatności)",
    CIT_ZLE_DLUGI_LAT_OD_FAKTURY: "art. 18f ust. 10 pkt 2 ustawy o CIT (2 lata od końca roku wystawienia faktury)",
    KOREKTA_PROG_UZASADNIENIA: (
        "art. 81 § 2b ustawy Ordynacja podatkowa (ustawa z 29.05.2026, Dz.U. 2026 poz. 846, art. 1 pkt 22 lit. c; "
        "wchodzi w życie 1.10.2026, art. 35): korekta z nadpłatą powyżej progu wymaga pisemnego uzasadnienia"
    ),
    PRZEDAWNIENIE_ZOBOWIAZANIA_LAT: (
        "art. 70 § 1 ustawy Ordynacja podatkowa (tekst jednolity Dz.U. 2026 poz. 622): "
        "zobowiązanie przedawnia się po 5 latach od końca roku, w którym upłynął termin płatności"
    ),
    PRZEDAWNIENIE_SKLADEK_LAT: (
        "art. 24 ust. 4 ustawy o systemie ubezpieczeń społecznych (tekst jednolity Dz.U. 2026 poz. 1474): "
        "należności z tytułu składek przedawniają się po 5 latach od dnia, w którym stały się wymagalne"
    ),
    ZWROT_NADPLATY_MIESIECY_KOREKTA: (
        "art. 77 § 1 pkt 6 lit. a ustawy Ordynacja podatkowa (ustawa z 29.05.2026, Dz.U. 2026 poz. 846, art. 1 pkt 18 lit. a; "
        "wchodzi w życie 1.10.2026, art. 35): nadpłata z korekty po terminie na deklarację podlega zwrotowi w "
        "2 miesiące od złożenia korekty; dolnej granicy 3 miesięcy od złożenia deklaracji dla VAT nie ma (art. 73 § 2 OP)"
    ),
    ZWROT_NADPLATY_MIESIECY_ZLOZENIA: (
        "art. 77 § 2 pkt 3 ustawy Ordynacja podatkowa (tekst jednolity Dz.U. 2026 poz. 622): 3 miesiące od dnia "
        "skorygowania w innych przypadkach (wprowadzenie § 2 zmienione przez Dz.U. 2026 poz. 846, art. 1 pkt 18 lit. b); "
        "dolnej granicy od deklaracji dla VAT nie ma: art. 77 § 1 pkt 6 w brzmieniu z Dz.U. 2026 poz. 846 odnosi ją do art. 73 § 2"
    ),
    ZAPLATA_DNI_OD_DORECZENIA: (
        "art. 47 § 1 ustawy Ordynacja podatkowa (tekst jednolity Dz.U. 2026 poz. 622): "
        "termin płatności wynosi 14 dni od dnia doręczenia decyzji ustalającej wysokość zobowiązania. "
        "Podatku obliczanego przez podatnika (VAT, zaliczka PIT, dopłata z zeznania) ta reguła nie dotyczy: "
        "po niezapłaceniu raty wraca termin z art. 47 § 3 OP (art. 49 § 2 OP)"
    ),
    ODSETKI_ZA_ZWLOKE_STAWKA: (
        "obwieszczenie MF obowiązujące do 7.05.2025 (wydane przed M.P. 2025 poz. 457, którego nie ma "
        "w rejestrze) oraz stopa lombardowa NBP sprzed 8.05.2025 (art. 56c OP). Pierwsze okno programu "
        "zaczyna się 8.05.2025 (M.P. 2025 poz. 457), więc dni wcześniej to odmowa, a nie zero"
    ),
    ODSETKI_OBNIZONE_ULAMEK: (
        "ustawa Ordynacja podatkowa, art. 56a § 1 (DU/1997/926): obniżona stawka 50 % przy korekcie w 6 miesięcy i zapłacie w 7 dni; opłata prolongacyjna według art. 57 § 2 i 3"
    ),
    ODSETKI_PODWYZSZONE_ULAMEK: (
        "ustawa Ordynacja podatkowa, art. 56b (DU/1997/926): podwyższona stawka 150 % dla VAT i akcyzy w przypadkach z tego artykułu"
    ),
    SANKCJA_VAT_PELNA: (
        "art. 112b ust. 1 ustawy o VAT (DU/2004/535, tekst jednolity DU/2026/1263): 30 % kwoty zaniżenia"
    ),
    SANKCJA_VAT_PO_KONTROLI: (
        "art. 112b ust. 2 pkt 1 ustawy o VAT (DU/2004/535, tekst jednolity DU/2026/1263): 20 % kwoty zaniżenia"
    ),
    SANKCJA_VAT_CELNO_SKARBOWA: (
        "art. 112b ust. 2a ustawy o VAT (DU/2004/535, tekst jednolity DU/2026/1263): 15 % kwoty zaniżenia"
    ),
    EGZEKUCJA_OPLATA_MANIPULACYJNA: (
        "art. 64 § 1 ustawy o postępowaniu egzekucyjnym w administracji (DU/1966/151, tekst jednolity DU/2026/1311): 100 zł przy egzekucji administracyjnej"
    ),
    EGZEKUCJA_OPLATA_DOBROWOLNA: (
        "art. 64 § 5 ustawy o postępowaniu egzekucyjnym w administracji (DU/1966/151, tekst jednolity DU/2026/1311): 5 %"
    ),
    EGZEKUCJA_OPLATA_DOBROWOLNA_MAKS: (
        "art. 64 § 5 ustawy o postępowaniu egzekucyjnym w administracji (DU/1966/151, tekst jednolity DU/2026/1311): 20 000 zł na tytuł"
    ),
    EGZEKUCJA_OPLATA_PRZYMUSOWA: (
        "art. 64 § 4 ustawy o postępowaniu egzekucyjnym w administracji (DU/1966/151, tekst jednolity DU/2026/1311): 10 %"
    ),
    EGZEKUCJA_OPLATA_PRZYMUSOWA_MAKS: (
        "art. 64 § 4 ustawy o postępowaniu egzekucyjnym w administracji (DU/1966/151, tekst jednolity DU/2026/1311): 40 000 zł na tytuł"
    ),
    OPLATA_ZA_POLECENIE: (
        "cennik usług powszechnych operatora wyznaczonego (Poczta Polska), przypis do "
        "poz. 3: opłata za traktowanie przesyłki listowej jako poleconej"
    ),
    DRA_DZIEN_POZOSTALI: (
        "art. 47 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych (DU/1998/887)"
    ),
    DRA_DZIEN_OSOBY_PRAWNEJ: (
        "art. 47 ust. 1 pkt 3 ustawy o systemie ubezpieczeń społecznych (DU/1998/887)"
    ),
    ZALICZKA_PIT_DZIEN: (
        "art. 44 ust. 6 ustawy o PIT (DU/1991/350)"
    ),
    PIT4_DZIEN_ZALICZKI: (
        "art. 38 ust. 1 ustawy o PIT (DU/1991/350), wpłata zaliczek płatnika"
    ),
    ZALICZKA_CIT_DZIEN: (
        "art. 25 ust. 1a ustawy o CIT (DU/1992/86)"
    ),
    JPK_VAT_DZIEN: (
        "art. 99 ust. 1 ustawy o VAT (DU/2004/535)"
    ),
    JPK_V7K_EWIDENCJA_DZIEN: (
        "art. 109 ust. 3c pkt 1 ustawy o VAT (DU/2004/535)"
    ),
    JPK_V7K_KWARTAL_DZIEN: (
        "art. 99 ust. 2 i art. 109 ust. 3c pkt 2 ustawy o VAT (DU/2004/535)"
    ),
    VAT_UE_DZIEN: (
        "art. 100 ust. 3 ustawy o VAT (DU/2004/535)"
    ),
    ZAWIADOMIENIE_KWARTALNE_VAT_DZIEN: (
        "art. 99 ust. 3 ustawy o VAT (DU/2004/535)"
    ),
    ZAPIS_PRZYCHODU_KPIR_DZIEN: (
        "§ 11 ust. 2 i § 14 rozporządzenia o prowadzeniu podatkowej księgi przychodów i rozchodów (DU/2025/1299)"
    ),
    WYCENA_SPISU_DNI: (
        "§ 22 ust. 7 rozporządzenia o prowadzeniu podatkowej księgi przychodów i rozchodów (DU/2025/1299)"
    ),
    KOREKTA_119G_TERMIN_DNI: (
        "art. 81b § 1a Ordynacji podatkowej (14 dni od doręczenia zawiadomienia z art. 200 § 3)"
    ),
    PPK_WPLATY_DZIEN: (
        "art. 28 ust. 4 ustawy o pracowniczych planach kapitałowych (DU/2018/2215)"
    ),
}


def gdzie_szukac(klucz: str) -> str:
    """Źródło, z którego wziąć wartość klucza; dla klucza spoza rejestru
    zdanie o tym wprost, żeby komunikat nie udawał, że wie."""
    try:
        return GDZIE_SZUKAC[klucz]
    except KeyError:
        return "przepis nie jest w rejestrze, klucz nieznany"


def opis_brakow(klucze: tuple[str, ...]) -> str:
    """„klucz (gdzie szukać)" dla listy brakujących kluczy, po przecinku."""
    return "; ".join(f"{klucz} ({gdzie_szukac(klucz)})" for klucz in klucze)


def obowiazujaca(klucz: str, na_dzien: date) -> Regula:
    """Reguła obowiązująca danego dnia.

    Gdyby okna dat kiedykolwiek na siebie zachodziły, wygrywa ta o
    późniejszym początku — nowsza zmiana przepisu wypiera starszą. Nie
    jest to jednak sposób na poprawianie rejestru: zachodzące okna
    znaczą, że ktoś nie domknął poprzedniej reguły datą końca."""
    pasujace = [r for r in REGULY if r.klucz == klucz and r.obowiazuje(na_dzien)]
    if not pasujace:
        znane = sorted({r.klucz for r in REGULY})
        if klucz not in znane:
            raise PodatkiError(
                f"Nie ma reguły o kluczu {klucz!r}. Znane klucze: "
                f"{', '.join(znane)}.", kod="podatki.brak_reguly"
            )
        raise PodatkiError(
            f"Reguła {klucz!r} nie ma zakodowanej wartości na dzień "
            f"{na_dzien.isoformat()}. Przepisy na ten okres nie zostały "
            "jeszcze wprowadzone do programu — wyliczenie byłoby liczeniem "
            f"stawką, o której nie wiadomo, czy obowiązuje. Skąd wziąć "
            f"wartość: {gdzie_szukac(klucz)}.", kod="podatki.brak_reguly"
        )
    return max(pasujace, key=lambda r: r.obowiazuje_od)


def wartosc(klucz: str, na_dzien: date) -> Decimal:
    return obowiazujaca(klucz, na_dzien).wartosc


def obowiazuje_klucz(klucz: str, na_dzien: date) -> bool:
    """Czy reguła o tym kluczu ma wartość na dzień. Bez wyjątku: wołający, dla którego
    brak reguły jest zwykłym wynikiem (np. przepis wchodzi od roku późniejszego), pyta tu."""
    return any(r.klucz == klucz and r.obowiazuje(na_dzien) for r in REGULY)


def liczba_tekst(klucz: str, na_dzien: date) -> str:
    """Liczba całkowita z rejestru tak, jak pisze się ją w tekście: 120000 daje „120 000”."""
    return f"{int(wartosc(klucz, na_dzien)):,}".replace(",", " ")


def procent_tekst(klucz: str, na_dzien: date) -> str:
    """Stawka ułamkiem z rejestru tak, jak pisze się procent: 0,09 daje „9”, 0,049 daje „4,9”."""
    return format((wartosc(klucz, na_dzien) * 100).normalize(), "f").replace(".", ",")


def zwolnienie_na_dzien(klucz: str, na_dzien: date) -> bool:
    """Czy klucz zwolnienia (wartość 1 = zwolnienie, 0 = brak) obowiązuje na dzień.

    Bez reguły na ten dzień odmawia tak samo jak `wartosc`: brak wpisu nie jest
    cichym brakiem zwolnienia."""
    return wartosc(klucz, na_dzien) == 1


def poczatek(klucz: str) -> date:
    """Pierwszy dzień, od którego reguła klucza ma wartość. Odróżnia zdarzenie sprzed przepisu, które
    nie rodzi obowiązku, od zdarzenia, na które przepis działa, bez odmowy `podatki.brak_reguly`."""
    return min(regula.obowiazuje_od for regula in REGULY if regula.klucz == klucz)


#: Art. 23 ust. 1a ustawy o systemie ubezpieczeń społecznych: odsetek za
#: zwłokę nie nalicza się, jeżeli ich wysokość nie przekracza 1% minimalnego
#: wynagrodzenia. Ten jeden procent jest w ustawie od 18.09.2021 r. bez
#: zmian, więc jest stałą, a nie regułą z oknem dat; kwota, od której
#: liczy się procent, ma swoje okna (`MINIMALNE_WYNAGRODZENIE`).
STAWKA_PROGU_ODSETEK_ZUS = Decimal("0.01")


def prog_odsetek_zus(na_dzien: date) -> Decimal:
    """Próg odsetek za zwłokę w ZUS na dany dzień: 1% minimalnego
    wynagrodzenia z rejestru. Odmawia (`podatki.brak_reguly`), gdy minimalnego
    wynagrodzenia na ten rok program jeszcze nie zna."""
    return wartosc(MINIMALNE_WYNAGRODZENIE, na_dzien) * STAWKA_PROGU_ODSETEK_ZUS


def obowiazujace(na_dzien: date) -> tuple[Regula, ...]:
    """Wszystkie reguły obowiązujące danego dnia, po jednej na klucz.

    UWAGA — ta funkcja MILCZY o brakach z rozmysłem, i to jest jej
    jedyna niebezpieczna właściwość. Klucz bez reguły na ten dzień
    zwyczajnie w wyniku nie występuje; 15.02.2028 zwraca reguły bezterminowe
    i niczym tego nie sygnalizuje. Wolno tak, bo to jest
    funkcja WIDOKU (wypisanie listy, skrót zestawu) — nigdy nie stoi na
    ścieżce liczenia kwoty. Kwotę pobiera się przez `wartosc`, które
    na braku podnosi `podatki.brak_reguly` zamiast zwrócić cokolwiek.

    „Tylko widok" broniło się jednak gorzej, niż tu napisano, i warto
    wiedzieć czym: `wersja_regul` też jest widokiem, ale jej wynik szedł
    do bazy jako stempel zamknięcia miesiąca. Milczenie tej funkcji
    zamieniało się tam w twierdzenie o kompletności, którego nikt nie
    wypowiedział. Widok wolno budować na przemilczeniu tylko dopóki
    nikt go nie utrwala — i to jest cena, którą płaci teraz
    `wersja_regul`, nie ta funkcja.

    Kto pyta „czego brakuje", ma do tego `brakujace` i `inwentarz`, a
    kto pyta „czy to brak z niewiedzy" — `nieznane_przepisy`; czytanie
    tego z długości wyniku byłoby zgadywaniem."""
    klucze = sorted({r.klucz for r in REGULY})
    wynik: list[Regula] = []
    for klucz in klucze:
        try:
            wynik.append(obowiazujaca(klucz, na_dzien))
        except PodatkiError:
            continue
    return tuple(wynik)


def klucze_regul() -> tuple[str, ...]:
    """Wszystkie klucze występujące w rejestrze, alfabetycznie."""
    return tuple(sorted({r.klucz for r in REGULY}))


@dataclass(frozen=True)
class StanKlucza:
    """Co program wie o JEDNYM kluczu reguły na zadany dzień.

    Odpowiada na dwa pytania naraz, bo osobno żadne z nich nie wystarcza:
    „czy umiem policzyć TEN dzień" (`znana`) oraz „dokąd w ogóle sięgają
    zakodowane przepisy dla tego klucza" (`koniec_zakodowanego_okresu`).
    Drugie pytanie jest tym, które zadaje się w sierpniu, żeby wiedzieć,
    co zdobyć przed styczniem."""

    klucz: str
    #: Reguła obowiązująca pytanego dnia albo `None`, gdy jej nie ma.
    obowiazujaca_na_dzien: Regula | None
    #: Reguła o NAJPÓŹNIEJSZYM początku dla tego klucza. Zawsze istnieje —
    #: klucz bierze się z rejestru, więc ma co najmniej jedną regułę.
    #: To ona wyznacza koniec zakodowanej wiedzy programu.
    ostatnia_zakodowana: Regula
    #: Reguła o NAJWCZEŚNIEJSZYM początku. Wyznacza dolny brzeg rejestru —
    #: dzień wcześniejszy leży poza tym, po co ten klucz w ogóle powstał.
    pierwsza_zakodowana: Regula
    #: Wszystkie reguły klucza są historyczne. Brak wartości na późniejszy dzień nie jest wtedy brakiem:
    #: przepis już nie obowiązuje, więc nie ma czego zdobywać.
    historyczna: bool

    @property
    def znana(self) -> bool:
        return self.obowiazujaca_na_dzien is not None

    @property
    def bezterminowa(self) -> bool:
        """Reguła bez daty końca — nie wymaga następczyni na nowy rok.

        Nie znaczy „na pewno nigdy się nie zmieni", tylko „przepis nie
        ma wpisanego terminu wygaśnięcia": stawka 19% PIT liniowego stoi
        tak od 2004 r. Zmiana ustawy i tak wymaga ręcznego domknięcia
        reguły datą — bezterminowość nie zwalnia z czytania Dziennika
        Ustaw, zdejmuje tylko coroczny obowiązek."""
        return self.ostatnia_zakodowana.obowiazuje_do is None

    @property
    def koniec_zakodowanego_okresu(self) -> date | None:
        """Ostatni dzień, na który program zna wartość. `None` = bezterminowa."""
        return self.ostatnia_zakodowana.obowiazuje_do

    def przed_poczatkiem(self, na_dzien: date) -> bool:
        """Dzień sprzed pierwszej zakodowanej reguły klucza: przepis jeszcze nie obowiązuje."""
        return na_dzien < self.pierwsza_zakodowana.obowiazuje_od

    def przepisow_jeszcze_nie_znamy(self, na_dzien: date) -> bool:
        """Czy brak reguły znaczy NIEWIEDZĘ, a nie decyzję.

        To rozróżnienie jest sednem, bo w rejestrze są legalne stany
        częściowe i mylenie ich z niewiedzą wszczyna fałszywy alarm.

        Dzień WCZEŚNIEJSZY niż pierwsza zakodowana reguła klucza —
        „reguła nie dotyczy tego okresu". Rejestr zaczyna się tam, gdzie
        zaczyna, i to jest decyzja: `podstawa_minimalna_skladki_zdrowotnej`
        rusza dopiero 01.02.2026, bo rok składkowy 2025/2026 program bierze
        gotową kwotą minimum (314,96 zł) prosto z komunikatu ZUS i podstawy
        do niczego nie potrzebuje. Przeszłość jest przy tym zamknięta:
        żaden nowy Dziennik Ustaw już tych miesięcy nie zmieni, więc brak
        nie jest luką, którą trzeba domknąć przed terminem.

        Dzień PÓŹNIEJSZY niż koniec ostatniej zakodowanej reguły —
        „przepisów na ten okres jeszcze nie znamy". Kwot ZUS na rok
        składkowy 2028/2029 nikt nie ogłosił; program nie tyle nie chce,
        co nie może ich mieć. Tylko ten brak jest ruchomy — zniknie w dniu,
        w którym ktoś dopisze regułę — i tylko on może po cichu zmienić
        wynik już policzony.

        Dzień w DZIURZE między regułami traktowany jest jak niewiedza,
        i to celowo surowo: rejestr twierdzi, że sięga po obu stronach, a
        środka nie zna. Nikt takiej dziury nie planuje."""
        if self.znana or self.historyczna:
            return False
        return na_dzien >= self.pierwsza_zakodowana.obowiazuje_od


def _klucze_gotowosci() -> tuple[str, ...]:
    """Klucze, do których gotowość ROKU się stosuje: wszystkie poza tymi,
    których każda reguła ma zakres `ZAKRES_WEZWANIA`. Odsetki mają okna
    półroczne, więc rok kalendarzowy nie da się mieć kompletnego
    w grudniu poprzedzającym; ich kompletności pilnuje `obowiazujaca`.
    Obwieszczenia GUS wchodzą do inwentarza, ale nie do `brakujace`
    (patrz `_obwieszczenie`)."""
    return tuple(
        k
        for k in klucze_regul()
        if any(r.zakres != ZAKRES_WEZWANIA for r in REGULY if r.klucz == k)
    )


def _obwieszczenie(klucz: str) -> bool:
    """Czy klucz to wyłącznie obwieszczenia GUS (`ZAKRES_OBWIESZCZENIA`).

    Kwota z obwieszczenia pojawia się w Monitorze Polskim po zakończeniu okresu, więc
    brak jej na nowy rok nie jest brakiem gotowości roku. Program odmawia dopiero przy
    wyliczeniu tej kwoty (`wartosc`), a nie przy przygotowaniu roku."""
    return all(r.zakres == ZAKRES_OBWIESZCZENIA for r in REGULY if r.klucz == klucz)


def inwentarz(na_dzien: date) -> tuple[StanKlucza, ...]:
    """Stan kluczy podlegających gotowości roku na zadany dzień, klucz po kluczu.

    Istnieje po to, żeby pytanie „czego programowi brakuje na następny rok”
    dało się zadać MASZYNIE, a nie czytelnikowi pliku. Akapit w
    dokumencie starzeje się po cichu w dniu, w którym ktoś dopisze
    regułę; ta funkcja czyta ten sam `REGULY`, którym program liczy, więc
    zestarzeć się nie może. Klucze z wyłącznie `ZAKRES_WEZWANIA` są poza
    inwentarzem (patrz `_klucze_gotowosci`)."""
    wynik: list[StanKlucza] = []
    for klucz in _klucze_gotowosci():
        wszystkie = [r for r in REGULY if r.klucz == klucz]
        try:
            biezaca: Regula | None = obowiazujaca(klucz, na_dzien)
        except PodatkiError:
            biezaca = None
        wynik.append(
            StanKlucza(
                klucz=klucz,
                obowiazujaca_na_dzien=biezaca,
                ostatnia_zakodowana=max(wszystkie, key=lambda r: r.obowiazuje_od),
                pierwsza_zakodowana=min(wszystkie, key=lambda r: r.obowiazuje_od),
                historyczna=all(r.zakres == ZAKRES_HISTORYCZNY for r in wszystkie),
            )
        )
    return tuple(wynik)


def brakujace(na_dzien: date) -> tuple[str, ...]:
    """Klucze, dla których program NIE zna wartości na ten dzień i których przepis już obowiązuje.

    Pusta krotka znaczy „na ten dzień program policzy"; niepusta znaczy
    „odmówi, i to są brakujące przepisy". Klucz, którego pierwsza reguła zaczyna się później, nie
    jest brakiem na wcześniejszy dzień: rok bez jego wartości nie staje się przez to nieliczalny. Wyliczenie
    dla takiego klucza i tak odmawia (`wartosc`), a wydruk gotowości pokazuje go osobno.
    Obwieszczenia GUS (`_obwieszczenie`) nie wchodzą tu wcale: ich brak odmawia przy wyliczeniu
    tej kwoty, a nie przy gotowości roku."""
    return tuple(
        s.klucz
        for s in inwentarz(na_dzien)
        if not s.znana
        and not s.przed_poczatkiem(na_dzien)
        and not s.historyczna
        and not _obwieszczenie(s.klucz)
    )


def nieznane_przepisy(na_dzien: date) -> tuple[str, ...]:
    """Klucze, których brak bierze się z NIEWIEDZY, nie z decyzji.

    Podzbiór `brakujace` — węższy o te braki, które są zamierzone
    (patrz `StanKlucza.przepisow_jeszcze_nie_znamy`). Rozdział wygląda na
    włos dzielony, a nie jest: `brakujace` odpowiada na pytanie „czy
    program policzy TEN dzień" i słusznie liczy oba rodzaje braku, bo
    jedno i drugie kończy się odmową. To pytanie zadaje się PRZED
    liczeniem.

    Tu pytanie jest inne i zadaje się je PO: „czy wynik, który już mam,
    może się jeszcze zmienić od cudzej decyzji". Brak sprzed rejestru nie
    może — przeszłość jest domknięta. Brak zza horyzontu może, bo czeka na
    Dziennik Ustaw. Tylko ten drugi ma prawo podważać stempel."""
    return tuple(
        s.klucz
        for s in inwentarz(na_dzien)
        if s.przepisow_jeszcze_nie_znamy(na_dzien) and not _obwieszczenie(s.klucz)
    )


def raport_gotowosci(na_dzien: date) -> tuple[str, ...]:
    """Inwentarz jako gotowe wiersze do wypisania — dla CLI i dla okna.

    Rendering trzymany tutaj, a nie w `__main__`, świadomie: wiersz o
    braku reguły to komunikat pod odbiorcę, który ma czas jeszcze coś z
    tym brakiem zrobić, i chce się go dać przetestować bez odpalania
    całego CLI."""
    stany = inwentarz(na_dzien)
    braki = [s for s in stany if not s.znana and not s.historyczna]
    historyczne = [s for s in stany if not s.znana and s.historyczna]
    # Klucz, którego pierwsza reguła zaczyna się później (np. punkt 1 lit. b od 2027 r.), nie jest
    # brakiem na dzień wcześniejszy: program go wtedy nie potrzebuje. Odmowa wyliczenia dotyczy tylko
    # kluczy, dla których przepis na ten okres jeszcze nie jest zakodowany.
    do_zdobycia = [s for s in braki if s.przepisow_jeszcze_nie_znamy(na_dzien)]

    wiersze: list[str] = [
        f"Gotowość reguł przepisowych na dzień {na_dzien.isoformat()}",
    ]
    if do_zdobycia:
        wiersze.append(
            f"BRAKUJE {len(do_zdobycia)} z {len(stany)} kluczy — na ten dzień program "
            "ODMÓWI wyliczenia zamiast policzyć starą stawką."
        )
    elif braki or historyczne:
        wiersze.append(
            "Wszystkie kluczy obowiązujące na ten dzień mają wartość; "
            f"{len(braki) + len(historyczne)} z {len(stany)} nie jest na ten dzień potrzebne "
            "(zaczyna się później albo jest historyczne)."
        )
    else:
        wiersze.append(
            f"Wszystkie {len(stany)} kluczy mają zakodowaną wartość na ten dzień."
        )

    for stan in stany:
        biezaca = stan.obowiazujaca_na_dzien
        if biezaca is not None:
            wiersze.append(f"\n  ZNANA  {stan.klucz} = {biezaca.wartosc}")
            wiersze.append(f"         okres: {biezaca.opis_okresu}")
        elif stan.historyczna:
            # Reguła sprzed lat nie wchodzi w życie ponownie: brak wartości na późniejszy dzień jest zamierzony.
            wiersze.append(f"\n  HISTORYCZNA {stan.klucz}")
            wiersze.append(
                "         przyczyna: przepis sprzed lat, czytany tylko przez art. 83 ust. 2b; na ten dzień nie dotyczy"
            )
            wiersze.append(
                "         ostatnia znana wartość: "
                f"{stan.ostatnia_zakodowana.wartosc} "
                f"({stan.ostatnia_zakodowana.opis_okresu})"
            )
        elif stan.przed_poczatkiem(na_dzien):
            # Przepis jeszcze nie obowiązuje, więc brak wartości nie jest brakiem ani zadaniem.
            wiersze.append(f"\n  PRZED  {stan.klucz}")
            wiersze.append(
                "         przyczyna: przepis obowiązuje od "
                f"{stan.pierwsza_zakodowana.obowiazuje_od.isoformat()} — na ten dzień nie dotyczy"
            )
        else:
            wiersze.append(f"\n  BRAK   {stan.klucz}")
            # Bez tej linijki oba rodzaje braku wyglądają identycznie, a
            # tylko jeden z nich jest zadaniem do wykonania. Właściciel ma
            # z wydruku wiedzieć, czy ma czegoś szukać, czy nie.
            if stan.przepisow_jeszcze_nie_znamy(na_dzien):
                wiersze.append(
                    "         przyczyna: przepisów na ten okres jeszcze nie "
                    "ogłoszono albo nikt ich nie wprowadził — DO ZDOBYCIA"
                )
                wiersze.append(
                    f"         gdzie szukać: {gdzie_szukac(stan.klucz)}"
                )
            else:
                wiersze.append(
                    "         przyczyna: ta reguła nie sięga tak wstecz i nie "
                    "miała sięgać — nie ma czego szukać"
                )
            wiersze.append(
                "         ostatnia znana wartość: "
                f"{stan.ostatnia_zakodowana.wartosc} "
                f"({stan.ostatnia_zakodowana.opis_okresu})"
            )
        koniec = stan.koniec_zakodowanego_okresu
        wiersze.append(
            "         zakodowane do: "
            + (koniec.isoformat() if koniec else "bez terminu (nie wymaga następczyni)")
        )
        wiersze.append(f"         źródło ostatniej reguły: {stan.ostatnia_zakodowana.zrodlo}")

    return tuple(wiersze)


#: Przedrostek stempla policzonego przy NIEPEŁNEJ wiedzy o przepisach.
#: Napis, nie flaga w osobnej kolumnie, bo stempel wędruje do bazy, na
#: wydruk i do dziennika zdarzeń jako jeden ciąg — a czyta go po latach
#: kontrola, która nie ma pod ręką ani schematu bazy, ani tego pliku.
#: Ma mówić sam za siebie w miejscu, w którym się go zobaczy.
ZNACZNIK_NIEPELNEGO_STEMPLA = "niepelne-"


def czy_stempel_niepelny(stempel: str) -> bool:
    """Czy ten stempel powstał przy niepełnej znajomości przepisów.

    Działa też na stemplach zapisanych w bazie WCZEŚNIEJ, przed
    wprowadzeniem znacznika: tamte są gołym skrótem, więc wychodzi
    „pełny". To nie jest przeoczenie, tylko jedyna prawda, jaką da się o
    nich orzec — dopisywanie im wątpliwości po fakcie byłoby zmyślaniem
    równie mocnym jak dawne przemilczenie."""
    return stempel.startswith(ZNACZNIK_NIEPELNEGO_STEMPLA)


def wersja_regul(na_dzien: date) -> str:
    """Skrót zestawu reguł obowiązujących danego dnia.

    Zapisywany przy WYNIKU (zamknięcie miesiąca), żeby dało się
    odpowiedzieć na pytanie, które przy kontroli po latach pada zawsze:
    „czym to było policzone". Sama data nie wystarcza — poprawka kwoty
    wprowadzona do programu później zmienia wynik dla tego samego dnia, a
    skrót się wtedy rozjedzie i to widać.

    Krótki (16 znaków) świadomie: ma się mieścić w komunikacie i w
    kolumnie, a nie służyć kryptografii — przed podmianą treści chroni
    pieczęć roku (`kpir/zamkniecie_roku.py`), nie ten skrót.

    NIEPEŁNA WIEDZA JEST CZĘŚCIĄ ODPOWIEDZI. Wcześniej nie była:
    funkcja liczyła skrót z tego, co akurat znalazła, więc dzień z trzema
    nieznanymi przepisami stemplowała tak samo porządnie jak dzień w pełni
    znany — a stempel dla 15.02.2027 wychodził identyczny jak dla 2099 r.,
    o którym program nie wie kompletnie nic. To było kłamstwo zapisywane
    do bazy na pięć lat: „policzone wedle przepisów", bez wzmianki, że
    trzech z nich nie znano. Dlatego brak wchodzi teraz do skrótu (żeby
    zmiana zestawu braków zmieniała stempel) i na jego przód (żeby brak
    było widać bez liczenia czegokolwiek).

    Liczy się przy tym wyłącznie brak z NIEWIEDZY (`nieznane_przepisy`),
    nie każdy brak. Brak zamierzony (`przepisow_jeszcze_nie_znamy` == False) stempluje się
    gołym skrótem, tak jak przed tą zmianą, żeby stemple już leżące w bazie dały się
    nadal odtworzyć i porównać. Styczeń 2026 nie jest już takim brakiem: podstawa 3499,50 zł
    na sezon 2025/2026 jest w rejestrze (art. 4 ustawy z 6.12.2024), więc stempel tego dnia
    zmienił skład, a nie tylko znacznik.

    TYLKO ZAKRES MIESIĘCZNY WCHODZI DO TREŚCI. Reguła o
    `zakres=ZAKRES_ROCZNY` (dziś: danina solidarnościowa,) realnie
    „obowiązuje" tego dnia — `obowiazujace` ją zwróci, `wartosc` ją
    poda — ale żaden miesięczny moduł jej nie używa, więc jej wejście do
    TEGO skrótu byłoby fałszywym twierdzeniem „tym policzono ten
    miesiąc". Filtr działa identycznie na treść skrótu i na listę
    nieznanych: reguła roczna, której jeszcze nie znamy, nie ma prawa
    oznaczać miesięcznego stempla jako niepełny — bo miesiąc i tak by jej
    nie potrzebował. Uwaga: to NIE jest ochrona przed każdą przyszłą
    zmianą rejestru — reguła NAPRAWDĘ miesięczna (nowa stawka, nowy próg
    używany w `obliczenia.py`/`deklaracja.py`) ma pełne prawo zmienić ten
    skrót, także dla dni już zamkniętych, dokładnie tak jak dziś (patrz
    `test_stemple_juz_lezace_w_bazie_daja_sie_nadal_odtworzyc` w
    `tests/test_stempel_regul_niepelna_wiedza.py`, akapit o) —
    zakres chroni tylko przed regułą, która w miesięcznym wyliczeniu
    nigdy nie brała udziału."""
    return _stempel(na_dzien, ZAKRES_MIESIECZNY)


def wersja_regul_cit(na_dzien: date) -> str:
    """Skrót zestawu reguł CIT obowiązujących danego dnia.

    Ta sama odpowiedź na to samo pytanie („czym to policzono"), tylko o
    innym torze: wchodzą wyłącznie reguły o `zakres=ZAKRES_CIT`.
    Osobna funkcja, a nie parametr `wersja_regul`, bo wołający nie ma
    tu nic do wyboru — zestawienie CIT stempluje się regułami CIT, a
    zamknięcie okresu regułami miesięcznymi, i możliwość pomylenia
    jednego z drugim nie ma żadnego zastosowania, dla którego warto by
    ją zostawić.

    Znacznik niepełnej wiedzy działa identycznie: gdy któraś reguła CIT
    zostanie kiedyś domknięta datą i nie dostanie następczyni, stempel
    dostanie przedrostek `niepelne-` zamiast udawać, że przepisy tego
    dnia są znane."""
    return _stempel(na_dzien, ZAKRES_CIT)


def _stempel(na_dzien: date, zakres: str) -> str:
    """Wspólny mechanizm stempla dla jednego zakresu reguł.

    Wydzielone z `wersja_regul` przy dołożeniu toru CIT, BEZ zmiany
    treści skrótu: dla `ZAKRES_MIESIECZNY` liczy dokładnie ten sam
    napis, co przed wydzieleniem, więc stemple leżące w bazie od
    zamknięć sprzed tej zmiany dają się nadal odtworzyć i porównać —
    tego pilnuje `tests/test_stempel_regul_niepelna_wiedza.py`."""
    reguly = [r for r in obowiazujace(na_dzien) if r.zakres == zakres]
    tresc = "|".join(
        f"{r.klucz}={r.wartosc}@{r.obowiazuje_od.isoformat()}" for r in reguly
    )
    klucze_zakresu = {r.klucz for r in REGULY if r.zakres == zakres}
    nieznane = tuple(k for k in nieznane_przepisy(na_dzien) if k in klucze_zakresu)
    if not nieznane:
        return sha256(tresc.encode("utf-8")).hexdigest()[:16]
    tresc += "|nieznane:" + ",".join(nieznane)
    skrot = sha256(tresc.encode("utf-8")).hexdigest()[:16]
    return ZNACZNIK_NIEPELNEGO_STEMPLA + skrot
