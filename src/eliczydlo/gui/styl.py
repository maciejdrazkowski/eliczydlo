"""Jedyne miejsce w programie, w którym wolno napisać hex koloru.

Przed tym modułem program NIE MIAŁ żadnego systemu wizualnego: zero
plików `.qss`, zero palety, dwa przypadkowe `setStyleSheet` naraz i
dziewięć kolorów zaszytych osobno w kodzie modeli tabel (bootstrapowe
`#fff3cd`/`#f8d7da`/`#d4edda`) — każdy wynaleziony w innym miejscu, przy
innej okazji.

## Podział między `styl.py` a `styl.qss`

Obok tego modułu leży `styl.qss` — plik z regułami Qt Style Sheets, w
którym KAŻDA wartość koloru i odstępu jest placeholderem `{NAZWA_TOKENU}`,
nigdy literałem. `styl.qss` niesie STRUKTURĘ arkusza (jakie reguły, na
jakich selektorach), ten moduł niesie WARTOŚCI (jaki kolor, jaki odstęp).
To wciąż jedno źródło prawdy o wartościach, nie dwa: `.qss` fizycznie nie
ma prawa zawierać wartości, którą dałoby się rozjechać z tokenem tutaj —
pilnuje tego test w `test_gui_styl_arkusz.py`, który skanuje plik pod
kątem literałów. Podział na dwa pliki istnieje wyłącznie po to, żeby QSS
nie musiał żyć jako f-string pełen podwojonych nawiasów klamrowych.

## Skąd wzięła się paleta

Wartości niżej są przepisane z arkusza makiet, a nie zmierzone na
renderach (pomiar centroidów robi `src/scripts/palety_makiet.py`; render
generatywny rysuje ten sam token dziesiątkami odcieni naraz i nie da się z
niego niczego PRZEPISAĆ). Makiety są składane z JEDNEGO arkusza
(`materialy-implementacyjne/styl-makiet.css`), a wartości podaje wprost
`materialy-implementacyjne/TOKENS.json`. Nie ma więc czego uśredniać —
paleta jest przepisana z pliku, który te makiety realnie namalował, i to
jest źródło mocniejsze od najlepszego pomiaru rastra.

Podział na dwie rodziny per kolor semantyczny pochodzi z tego samego
arkusza i jest w nim konsekwentny: odcień `-600` bywa WYPEŁNIENIEM
(przycisk, pasek postępu, kropka kroku), odcień `-700` jest TEKSTEM na
jasnym tle. Dlatego niżej stoją obok siebie np. `BLAD`
i `BLAD_WYPELNIENIE` (#DC2626, przycisk nieodwracalnej operacji) — to nie
jest duplikat, to dwie różne role tego samego czerwonego.

## Korekta pod kontrast WCAG

Arkusz makiet dobiera tła pod każdy napis z osobna, więc pary, których
sam nigdy nie zestawia, mogą w nim leżeć poniżej progu AA. Ten program
takiego luksusu nie ma: `POWIERZCHNIA` jest u niego wypełnieniem
neutralnym, na którym tekst SIADA (pigułka, przycisk drugorzędny), a
zapadka `test_gui_styl.py` liczy kontrast każdego tokenu tekstowego
wobec `TLO` i `POWIERZCHNIA`. Dwie wartości przepisane z arkusza tego
progu nie przechodziły i zostały PRZYCIEMNIONE:

    TEKST_DRUGORZEDNY:  #60708A -> #5F6F89  (4,47:1 -> 4,53:1 na POWIERZCHNIA)
    OSTRZEZENIE:        #A95D00 -> #A65B00  (4,39:1 -> 4,54:1 na POWIERZCHNIA)

Korekta jest w obu przypadkach MINIMALNA i zachowuje odcień: obniżana
jest wyłącznie jasność (HSV `V`), krok po kroku, aż kontrast przekroczy
próg — nie dobierano nowego koloru. Różnica wobec arkusza wynosi
odpowiednio jeden i trzy kroki na kanale `V`, czyli mniej niż widać.
Próg liczony wobec CIEMNIEJSZEGO z dwóch teł (`POWIERZCHNIA`), bo ten sam
tekst siada raz na płótnie, raz na wypełnieniu neutralnym; liczenie tylko
wobec `TLO` przepuściłoby kolor nieczytelny na pigułce.

Poprzednia wersja tej sekcji wymieniała cztery inne korekty (na palecie
z pomiaru renderów) — zostały wraz z tamtą paletą zastąpione i nie
wracają.

Wzór WCAG użyty do przeliczenia: relatywna luminancja kanału
`L = 0,2126*R + 0,7152*G + 0,0722*B` (kanały zlinearyzowane wg definicji
sRGB), kontrast pary `(L1+0,05)/(L2+0,05)` dla jaśniejszej z dwóch barw
w liczniku. Dokładnie ten wzór liczy test `src/tests/test_gui_styl.py`
dla KAŻDEGO tokenu tekstowego z osobna — nie tylko tych trzech
przyciemnionych — żeby przyszła zmiana palety nie zepsuła czytelności
po cichu.

Czwarta pozycja tej tabeli — `OSTRZEZENIE` — trafiła tu o turę później
niż trzy pozostałe: pierwsza wersja palety podawała centroid #C07C41
jako kolor tekstu, a zmierzony kontrast (3,33:1 na `TLO`, 2,91:1 na
`POWIERZCHNIA`) wykluczył to zastosowanie. Wyłapał to test kontrastu,
zanim ktokolwiek zobaczył nieczytelne ostrzeżenie na ekranie — i po to
ten test istnieje."""

from __future__ import annotations

import re
from pathlib import Path

# ---------------------------------------------------------------------------
# Tokeny — neutralne (przepisane z `TOKENS.json`)
#
# Cztery powierzchnie zamiast dwóch. To NIE jest rozrost palety, tylko
# zapis ustalenia, którego poprzednia wersja nie umiała zapisać: makiety
# były renderami i miały wszystkie warstwy w tym samym kolorze
# (różnica 5/255 na kanał), więc struktura mogła iść wyłącznie
# obramowaniem. Arkusz makiet rozdziela je JAWNIE — płótno
# treści jest ciepłe, karta i paski powłoki czysto białe, a nagłówek
# tabeli i pasek akcji modala siadają na chłodnym błękitnawym odcieniu.
# Jeden token `TLO` nie potrafi opisać trzech różnych rzeczy naraz.
# ---------------------------------------------------------------------------

#: Płótno pod treścią ekranu (`surface_warm`) — jedyne tło, które NIE
#: jest białe. Pełni też rolę koloru napisu NA wypełnieniu akcentowym
#: (przycisk główny, zaznaczona pozycja nawigacji, pasek środowiska).
TLO = "#FDFDFC"
#: Karta, pasek górny, pasek boczny, stopka, modal (`surface`). Biel
#: czysta — na płótnie `TLO` odcina się o tyle, o ile ma się odcinać:
#: prawie wcale, bo strukturę i tak niesie obramowanie.
POWIERZCHNIA_BIALA = "#FFFFFF"
#: Nagłówek tabeli, pasek akcji modala, pole tylko-do-odczytu
#: (`surface_subtle`). Chłodniejszy od płótna, jaśniejszy od
#: `POWIERZCHNIA` — powierzchnia, na której tekst SIADA, ale która nie
#: udaje kontrolki.
POWIERZCHNIA_SUBTELNA = "#F7F9FC"
#: Wypełnienie neutralne: przycisk drugorzędny, pigułka bez znaczenia
#: semantycznego, awatar, licznik przy pozycji nawigacji.
POWIERZCHNIA = "#EEF2F7"
OBRAMOWANIE = "#DDE3EC"
OBRAMOWANIE_MOCNE = "#CBD3DF"
TEKST = "#0B1F45"
#: Treść wiersza tabeli i etykieta pozycji nawigacji — o pół stopnia
#: lżejszy od `TEKST`. Rozróżnienie jest w arkuszu makiet konsekwentne i
#: ma powód: tabela na 44-pikselowych wierszach czyta się spokojniej,
#: gdy dwadzieścia wierszy nie krzyczy tak samo mocno jak nagłówek nad
#: nimi. Kontrast 11,27:1 na `POWIERZCHNIA`, czyli daleko nad progiem.
TEKST_TRESCI = "#17325F"
#: Podpisy, etykiety, tekst drugorzędny. Arkusz makiet podaje #60708A;
#: tutaj o jeden krok `V` ciemniej, bo #60708A ma na `POWIERZCHNIA`
#: 4,47:1 — patrz "Korekta pod kontrast WCAG" w docstringu modułu.
TEKST_DRUGORZEDNY = "#5F6F89"
#: Wyłącznie dla wyłączonych kontrolek (`:disabled`), nigdy dla treści —
#: 2,9:1 na `POWIERZCHNIA`, nie spełnia WCAG AA i spełniać nie musi
#: (kontrolka wyłączona nie musi być równie czytelna co aktywna treść).
TEKST_WYGASZONY = "#8190A8"

# ---------------------------------------------------------------------------
# Tokeny — semantyczne
#
# Każdy kolor semantyczny ma do trzech ról i tyle samo tokenów: TEKST
# (odcień -700 arkusza, mierzony pod kontrast), WYPEŁNIENIE (odcień -600,
# nosi biały napis albo maluje pasek) i TŁO (odcień -100, pod tekstem w
# roli pierwszej). Mieszanie tych ról jest dokładnie tym błędem, który w
# poprzedniej wersji palety wymagał komentarza przy każdej stałej.
# ---------------------------------------------------------------------------

AKCENT = "#0D5DE7"
#: Stan wciśnięty/najechany akcentu — CIEMNIEJSZY od `AKCENT`, nie
#: jaśniejszy (arkusz makiet prowadzi hover w drugą stronę niż „jasny
#: akcent”; nazwa kłamiąca o kierunku jest gorsza niż jej brak).
AKCENT_MOCNY = "#064FC9"
AKCENT_TLO = "#EAF2FF"
#: Obramowanie zaznaczonego wiersza tabeli i tło wciśniętego przycisku —
#: jedyny błękit między `AKCENT_TLO` a `AKCENT`.
AKCENT_TLO_MOCNE = "#C9DDFF"

SUKCES = "#08783C"
#: Wypełnienie: pasek środowiska TEST, pasek postępu kroku zakończonego.
#: Biały napis ma na nim 5,58:1.
SUKCES_WYPELNIENIE = "#0D934D"
SUKCES_TLO = "#E8F7EE"

#: Tekst ostrzeżenia — #A95D00 z arkusza przyciemniony o trzy kroki `V`
#: do progu AA (4,54:1 na `POWIERZCHNIA`, 5,01:1 na `TLO`); patrz
#: "Korekta pod kontrast WCAG" w docstringu modułu.
OSTRZEZENIE = "#A65B00"
#: Wypełnienie (pasek postępu, kropka kroku wymagającego uwagi), nigdy
#: tekst — sam ten bursztyn ma 3,19:1 i tekstem być nie może.
OSTRZEZENIE_WYPELNIENIE = "#D97706"
OSTRZEZENIE_TLO = "#FFF4DF"

BLAD = "#B91C1C"
#: Wypełnienie przycisku operacji NIEODWRACALNEJ i paska środowiska
#: PRODUKCJA — jedyne dwa miejsca w programie, w których wolno postawić
#: pełną czerwień. Biały napis ma na nim 4,83:1.
BLAD_WYPELNIENIE = "#DC2626"
BLAD_TLO = "#FFEBEB"

# ---------------------------------------------------------------------------
# Skala odstępów — odczyt z makiety, nie decyzja.
#
# Poprzednia wersja tej sekcji tłumaczyła, dlaczego skali nie dało się
# zmierzyć: profil kolumny środkowej łapał krawędzie liter, nie granice
# sekcji, i dawał dominantę 1 px powtórzoną ~1152 razy. Skala 4/8/12/16/24
# była więc świadomym wyborem, nie odczytem.
#
# `TOKENS.json` podaje ją wprost (`spacing_px`) i
# wybór okazał się trafiony: baza 8, karta 16, poziomy margines strony 24
# — wszystkie trzy zgadzają się z tym, co tu stało. Dochodzą dwie
# wartości, których wybrana skala nie miała, bo nie były jej potrzebne,
# dopóki program nie stawiał kart obok siebie w siatce.
# ---------------------------------------------------------------------------

ODSTEP_XS = 4
ODSTEP_S = 8
ODSTEP_M = 12
#: `spacing_px.gap` — odstęp MIĘDZY kartami w siatce ekranu. Celowo nie
#: równy `ODSTEP_L`: granica między dwiema kartami i margines wewnątrz
#: jednej to dwie różne rzeczy i arkusz makiet rozróżnia je o 2 px.
ODSTEP_SIATKI = 14
ODSTEP_L = 16
#: `spacing_px.page_vertical` — górny i dolny margines płótna treści.
ODSTEP_STRONY_PION = 20
#: `spacing_px.page_horizontal` — lewy i prawy margines płótna treści.
ODSTEP_XL = 24

# ---------------------------------------------------------------------------
# Skala typografii — DECYZJA, nie pomiar.
#
# Ten sam pomiar co przy skali odstępów (`palety_makiet.py`, profil kolumny
# środkowej) nie dał tu nic użytecznego z innego powodu: profil łapał
# krawędzie liter (antyaliasing tekstu), nie odstępy między sekcjami, więc
# nie mówi nic o rozmiarze czcionki w ogóle — a z rastra renderu
# generatywnego rozmiaru czcionki i tak nie da się odczytać, bo w obrazie
# nie ma metadanych tekstu, jest tylko piksele; nie ma jak stwierdzić, jaki
# rozmiar "miał na myśli" projektant, który wygenerował makietę.
#
# Dlatego skala niżej jest wybrana, nie zmierzona. Kryterium wyboru:
# `ROZMIAR_BAZOWY` ustawiony blisko domyślnego rozmiaru Segoe UI (9 pt przy
# 96 DPI, czyli ok. 12-13 px) — świadomie, żeby wprowadzenie jawnego
# `font-size` nie przeskalowało nagle układu dziewięciu już istniejących
# ekranów GUI, które dziś polegają na domyślnym rozmiarze systemowym.
# Pozostałe trzy stopnie to skromna skala geometryczna, ok. 1,25 w górę i w
# dół od bazy — na tyle, żeby nagłówek i tytuł ekranu dawały się odróżnić
# od treści, a drobny tekst (etykiety drugorzędne, status) zostawał wciąż
# czytelny, bez skoku, który krzyczy.
# ---------------------------------------------------------------------------

#: `typography.family` — „Segoe UI Variable" jest wariantem Windows 11 i
#: na starszym systemie po prostu nie istnieje, dlatego stoi PRZED
#: „Segoe UI", a nie zamiast niego. Qt schodzi po tej liście sam.
KROJ = '"Segoe UI Variable", "Segoe UI", Arial, sans-serif'
#: `typography.label_px` — etykieta pola, podpis pod kwotą, tekst
#: pigułki. Arkusz makiet stawia 12 i ma rację o
#: tyle, że 11 px w Segoe UI zaczyna gubić polskie znaki diakrytyczne
#: przy typowym skalowaniu 100%.
ROZMIAR_DROBNY = 12
ROZMIAR_BAZOWY = 13
ROZMIAR_NAGLOWEK = 16
#: `typography.page_title_px` — tytuł EKRANU. Podniesiony z 20 na 27:
#: makieta buduje hierarchię strony właśnie tym skokiem, a przy 20 px
#: tytuł ekranu ledwie odróżniał się od nagłówka karty (16 px).
ROZMIAR_TYTUL = 27
#: Nazwa firmy w pasku górnym. Osobny stopień od `ROZMIAR_TYTUL`, bo to
#: dwie różne rzeczy w dwóch różnych powierzchniach — marka stoi w pasku
#: wysokim na 70 px i tytuł ekranu nie ma prawa jej przekrzykiwać.
ROZMIAR_MARKI = 21
#: Kwota na kafelku KPI. Uzasadnienie jest treściowe, nie estetyczne:
#: kafelek istnieje po to, żeby liczbę dało się odczytać z odległości,
#: jednym spojrzeniem, bez czytania etykiety nad nią.
ROZMIAR_KWOTA = 23

# ---------------------------------------------------------------------------
# Skala struktury — w większości ODCZYTANA z `TOKENS.json` (`layout_px`),
# resztę stanowią wcześniejsze pomiary na `01-pulpit.png`.
#
# Poprzednia wersja tej sekcji nosiła ustalenie, które ustawiało cały
# ówczesny system: render nie oddzielał powierzchni
# WYPEŁNIENIEM (płótno, karta, oba paski i stopka różniły się o 5/255 na
# kanał), więc strukturę trzeba było rysować wyłącznie obramowaniem.
#
# Poprzednia propozycja jest tym UNIEWAŻNIONA, i to jest najważniejsza
# zmiana w tej sekcji: `styl-makiet.css` daje płótnu `--surface-warm`, a
# karcie, paskowi górnemu, bocznemu i stopce `--surface`, czyli jawnie
# różne wypełnienia — plus cień pod kartą. Obramowanie ZOSTAJE (arkusz
# rysuje je przy każdej z tych powierzchni), ale nie jest już jedynym
# nośnikiem struktury. Stąd `POWIERZCHNIA_BIALA` wyżej: token, którego
# poprzedni system celowo nie miał, bo nie miał czego nim opisać.
#
# Wymiary poniżej pochodzą z `layout_px` wprost. Tam, gdzie `TOKENS.json`
# milczy, zostaje poprzednia decyzja albo pomiar — zaznaczone przy stałej.
# ---------------------------------------------------------------------------

#: `layout_px.sidebar_width`. Arkusz stawia pasek na 252 px
#: (`grid-template-columns: 252px 1fr`), czyli szerzej niż 238 z pomiaru; przy
#: 23 ekranach w 8 grupach ta różnica jest realna, bo najdłuższe etykiety
#: („Profile ubezpieczeniowe") w 238 px ledwie się mieściły.
SZEROKOSC_NAWIGACJI = 252
#: Grubość paska przewijania i promień jego uchwytu.
#:
#: Bez stylu paski przewijania byłyby jedynym elementem interfejsu
#: rysowanym SUROWYM stylem systemu — szare, kanciaste, o innej barwie niż
#: cokolwiek obok (widoczne na zrzucie `spolka-12`). Nie rzucało się to w
#: oczy, dopóki przewijalny był jeden ekran; `QScrollArea` stoi teraz na
#: wielu, więc niezestrojony pasek zaczął być regułą, a nie wyjątkiem.
#:
#: 12 px to grubość ścieżki, 8 px sam uchwyt (po 2 px marginesu z każdej
#: strony) — węższy niż domyślny systemowy, bo pasek ma być widoczny, gdy
#: się go szuka, a nie rywalizować z treścią tabeli.
SZEROKOSC_PASKA_PRZEWIJANIA = 12
#: Połowa grubości UCHWYTU (8 px), więc uchwyt jest kapsułą, a nie
#: prostokątem z zaokrąglonymi rogami — ten sam zabieg co
#: `PROMIEN_PIGULKI` wobec `WYSOKOSC_PIGULKI`.
PROMIEN_UCHWYTU_PRZEWIJANIA = 4
#: `layout_px.topbar_height`. Ta sama liczba, co zmierzona na renderze
#: 26.08 — dwa niezależne źródła zgodne co do piksela.
WYSOKOSC_NAGLOWKA = 70
#: `layout_px.environment_bar_height`. Pasek środowiska nie miał dotąd
#: własnej wysokości: `PasekSrodowiska` brał `sizeHint` z tekstu i
#: paddingu, więc jego wysokość zależała od kroju czcionki systemu.
#: Element, który jest GWARANCJĄ (patrz docstring `pasek_srodowiska.py`),
#: nie ma prawa mieć wysokości zależnej od ustawień pulpitu.
WYSOKOSC_PASKA_SRODOWISKA = 30
#: `layout_px.nav_row_height`. Trzecia liczba zgodna między pomiarem
#: renderu 26.08 (aktywna pozycja zajmowała wiersze y=86..134) a arkuszem
#: 30.08 (`.nav-item { min-height: 48px }`).
WYSOKOSC_POZYCJI_NAWIGACJI = 48
#: DECYZJA. Pozycja PODRZĘDNA (ekran wewnątrz grupy) jest niższa od
#: pozycji grupy. Powód jest pojemnościowy, nie estetyczny: program ma 23
#: ekrany w 8 grupach, więc rozwinięta nawigacja to nawet 14 wierszy, a
#: przy 48 px każdy nie mieści się w oknie o wysokości 820 px razem z
#: paskiem górnym i paskiem środowiska. Makieta tego problemu nie ma, bo
#: rysuje wyłącznie stan zwinięty.
WYSOKOSC_POZYCJI_PODRZEDNEJ = 34
#: `layout_px.footer_height`. Wcześniej było 26 — wyliczone „tyle,
#: żeby ikona 14 px miała po 6 px oddechu". Arkusz stawia 34 i zyskuje na
#: tym rytm: stopka przestaje być wyjątkiem od siatki 8 px.
WYSOKOSC_STOPKI = 34

# --- tabela -----------------------------------------------------------------

#: `layout_px.table_row_height`. Wiersz tabeli jest w tym programie
#: elementem, którego jest najwięcej — księga ma ich tyle, ile miesiąc ma
#: zapisów. 44 px to nie ozdoba: przy 19 kolumnach KPiR wiersz niższy
#: zaczyna się zlewać z sąsiednim, a to jest tabela, w której pomyłka o
#: jeden wiersz oznacza pomyłkę w kwocie.
WYSOKOSC_WIERSZA_TABELI = 44
#: Nagłówek tabeli jest NIŻSZY od wiersza danych (arkusz: `th` 40 px,
#: `td` 44 px). Odwrotnie, niż podpowiada odruch — i celowo: nagłówek
#: niesie krótką etykietę, dane niosą liczbę do przeczytania.
WYSOKOSC_NAGLOWKA_TABELI = 40

# --- wysokości kontrolek ----------------------------------------------------

#: `.btn { min-height: 40px }`.
WYSOKOSC_PRZYCISKU = 40
#: `.input { min-height: 38px }` — pole jest o 2 px niższe od przycisku.
#: Ta różnica jest w arkuszu konsekwentna i idzie w parze z różnicą
#: promieni (`PROMIEN_KONTROLKI` 8 vs `PROMIEN_PRZYCISKU` 9).
WYSOKOSC_KONTROLKI = 38

# --- promienie (`radius_px`) ------------------------------------------------
#
# Cztery stopnie, nie jeden: im większa powierzchnia, tym większy promień.
# Poprzednia wersja miała jeden promień karty (8) i jeden pigułki (10), bo
# z rastra renderu nie dawało się odczytać łuku dokładniej niż na kilka
# pikseli. `radius_px` podaje wszystkie cztery wprost i nie ma tu już nic
# do zgadywania.

#: `radius_px.control` — pole tekstowe, lista rozwijana, selektor,
#: obramowanie tabeli, pozycja nawigacji.
PROMIEN_KONTROLKI = 8
#: `radius_px.button` — o 1 px więcej od kontrolki. Różnica jest w
#: arkuszu konsekwentna i celowa: przycisk ma wyglądać na coś, co się
#: naciska, a pole na coś, co się wypełnia.
PROMIEN_PRZYCISKU = 9
#: `radius_px.card`.
PROMIEN_KARTY = 12
#: `radius_px.modal` — największy promień w programie. Modal jest jedyną
#: powierzchnią, która leży NAD wszystkim innym, i to jest ta różnica.
PROMIEN_MODALA = 16
#: Pigułka (plakietka środowiska, status kroku) — arkusz makiet rysuje ją
#: jako `border-radius: 999px`, czyli kształt „stadionu". QSS nie zna
#: takiego skrótu, więc promień musi być POŁOWĄ wysokości pigułki i
#: dlatego te dwie stałe stoją obok siebie (ta sama zasada, co przy
#: `PROMIEN_WEZLA` niżej; pilnuje jej zapadka w `test_gui_styl_arkusz.py`).
#: Poprzednia wersja dawała tu 10 px na prostokąt o nieustalonej
#: wysokości — kształt zależał wtedy od długości napisu w pigułce.
WYSOKOSC_PIGULKI = 30
PROMIEN_PIGULKI = 15
#: DECYZJA. Średnica okrągłego węzła z NUMEREM kroku w pasku procesu.
#: Musi pomieścić cyfrę przy `ROZMIAR_BAZOWY` z zapasem na obramowanie
#: 2 px, i musi być parzysta, żeby promień (połowa) był całkowity —
#: nieparzysta średnica daje w Qt koło o jednym boku spłaszczonym.
SREDNICA_WEZLA = 32
#: Połowa `SREDNICA_WEZLA`. Osobny token, a nie wyrażenie w arkuszu, bo
#: QSS nie umie liczyć: `border-radius` musi dostać gotową liczbę, żeby
#: kwadrat stał się kołem. Zapadka w `test_gui_styl_arkusz.py` pilnuje,
#: że te dwie liczby zostają zgodne.
PROMIEN_WEZLA = 16
#: DECYZJA. Średnica większego węzła z IKONĄ kroku — makieta rysuje przy
#: każdym kroku dwa koła (numer nad ikoną), nie jedno.
SREDNICA_WEZLA_IKONY = 56
#: Połowa `SREDNICA_WEZLA_IKONY` — patrz uzasadnienie przy `PROMIEN_WEZLA`.
PROMIEN_WEZLA_IKONY = 28
#: DECYZJA. Grubość paska postępu pod kwotą na kafelku KPI.
WYSOKOSC_PASKA_POSTEPU = 6
#: DECYZJA. Bok kwadratu ikony w nawigacji i przy wierszu listy.
ROZMIAR_IKONY = 18
#: Ikona wewnątrz PLAKIETKI (`powloka.PigulkaStanu`). Mniejsza od
#: `ROZMIAR_IKONY`, bo plakietka ma tylko `WYSOKOSC_PIGULKI` wysokości i
#: ikona w rozmiarze nawigacyjnym rozpychała ją ponad ten token.
#:
#: Wcześniej ta liczba stała wpisana wprost — `piktogram(..., 14)` — w
#: dwóch miejscach `powloka.py`, więc nie było jak zmienić jej raz.
ROZMIAR_IKONY_MALEJ = 14
#: Ikona na KAFELKU liczby (`powloka.KafelekLiczby`). Największa z trzech,
#: bo kafelek jest elementem, na który patrzy się z odległości całego
#: ekranu, a nie z odległości wiersza.
#:
#: Wcześniej kafelek brał tu `ODSTEP_XL` — token ODSTĘPU użyty jako
#: rozmiar ikony. Liczba się zgadzała (24), ale znaczenie nie: zmiana
#: rytmu odstępów zmieniłaby wtedy wielkość ikon, co jest skutkiem, na
#: który nikt się nie umawiał.
ROZMIAR_IKONY_KAFLA = 24
#: Selektor roku w pasku górnym — MINIMUM, nie rozmiar docelowy.
#:
#: Arkusz makiet daje `.context.period { min-width: 170px }` i tyle tu
#: stało wcześniej wieczorem. Pomiar `minimumSizeHint` całego okna
#: z tego dnia pokazał, ile to naprawdę kosztuje: `QSpinBox` z tą
#: minimalną szerokością wnosił do paska
#: **264 px** (170 + padding na strzałki + ramka), a cały pasek 1501 px
#: przy twardym celu 1180. „Rok 2031" pogrubione przy `ROZMIAR_BAZOWY`
#: mierzy ok. 64 px, więc 96 + miejsce na strzałki mieści rok z zapasem
#: i nie ucina niczego. Szerokość DOCELOWĄ dokłada układ, gdy okno jest
#: szerokie — minimum ma tylko nie kłamać, że potrzeba więcej.
SZEROKOSC_SELEKTORA_OKRESU = 96
#: Lista podmiotów — również MINIMUM. Ta liczba ma burzliwą historię i
#: warto ją znać, bo obie zmiany były poprawne wobec tego, co wtedy
#: mierzono:
#:
#: - wcześniej było 220 px, wpisane wprost w `styl.qss`;
#: - rano podniesione do 368 px, bo pozycja „NIP 1122003017 —
#:   kowalski.example Jan Kowalski" potrzebowała 343 px i pasek ucinał
#:   NIP, gdy tylko pojawił się komunikat statusu;
#: - wieczorem obniżone do 220 px, bo pomiar całego okna pokazał, że sam
#:   `WyborPodmiotu` wnosił 462 px do paska nie mieszczącego się w 1180.
#:
#: Sprzeczności nie ma, bo zmienił się MECHANIZM, a nie ocena. Ucinany
#: NIP brał się z tego, że kontrolka miała jedną szerokość na wszystkie
#: sytuacje. Dziś combo dostaje w układzie WSPÓŁCZYNNIK ROZCIĄGANIA
#: (`NaglowekAplikacji`), więc przy szerokim oknie rozpycha się do pełnej
#: pozycji, a przy 1180 px chudnie do tego minimum i skraca się SAMO.
#:
#: Skrócenie jest tu bezpieczne wyłącznie dlatego, że NIP stoi na
#: POCZĄTKU etykiety („NIP … — nazwa"), a Qt ucina listę rozwijaną od
#: końca: to, co znika pierwsze, to ogon nazwy firmy, nigdy identyfikator.
#: Gdyby kiedyś zmienić kolejność w etykiecie, ta liczba musi wrócić w
#: górę — i dlatego stoi to tutaj, a nie w commit message.
SZEROKOSC_SELEKTORA_PODMIOTU = 220
#: Nazwa firmy w pasku górnym — minimum, poniżej którego marka nie schodzi
#: nawet przy najwęższym oknie. Pełna nazwa („kowalski.example Jan
#: Kowalski") mierzy 341 px przy `ROZMIAR_MARKI`; sama jedna zjadała
#: więc jedną czwartą budżetu paska. `powloka.EtykietaElidowana` skraca ją
#: wielokropkiem do dostępnego miejsca, a całość zostaje w podpowiedzi i
#: w nazwie dostępnościowej — informacja nie znika, przestaje tylko
#: dyktować minimalną szerokość okna.
#:
#: Wartość 56 (nie 132) to wybór, KTÓRY ELEMENT
#: paska ma ustąpić przy najwęższym oknie. Zmierzone: sama domena
#: („kowalski.example", bez nazwiska) potrzebuje 273 px, więc 132 px i tak
#: nie pokazywało domeny — pokazywało jej kikut. Marka jest przy tym
#: jedynym elementem paska, którego treść stoi obok POWTÓRZONA: kafelek
#: znaku (`SREDNICA_ZNAKU`) niesie tożsamość programu, a lista podmiotów
#: tuż obok nazywa firmę wprost i jej minimum jest nietykalne, bo trzyma
#: pełny NIP (patrz `SZEROKOSC_SELEKTORA_PODMIOTU`). Kikut brandu kosztem
#: ucinanego NIP-u byłby złym handlem, więc to brand ustępuje. Przy
#: szerszym oknie marka rozwija się z powrotem do pełnej nazwy.
SZEROKOSC_MARKI_MIN = 56
#: Plakietka statusu synchronizacji — minimum, poniżej którego nie schodzi.
#:
#: Ta plakietka jest jedynym elementem paska, którego treść przychodzi z
#: BIEGU programu, a nie z konfiguracji: „Przełączanie na podmiot
#: 1122003017…" jest o połowę szersze niż spoczynkowe
#: `powloka.STATUS_BEZCZYNNY`. Bez własnego minimum plakietka podawała
#: minimum równe najdłuższemu komunikatowi, jaki akurat w niej stał, więc
#: minimalna szerokość okna zmieniała się w trakcie pracy — okno dawało
#: się zwęzić przed przełączeniem podmiotu i nie dawało w jego trakcie.
#:
#: Wartość mieści napis spoczynkowy w całości (mierzone: 204 px z
#: dopełnieniem plakietki z arkusza), bo to on stoi tam przez większość
#: czasu. Skracane wielokropkiem są wyłącznie dłuższe komunikaty biegu —
#: pełna treść zostaje w podpowiedzi i w nazwie dostępnościowej.
SZEROKOSC_STATUSU_MIN = 208
#: Bok kwadratowego kafelka ze znakiem aplikacji w pasku górnym
#: (`.brand-mark { width: 34px }`).
SREDNICA_ZNAKU = 34
#: `.brand-mark { border-radius: 10px }` — kafelek znaku jest jedynym
#: elementem o tym promieniu i dlatego ma własny token zamiast brać
#: `PROMIEN_KONTROLKI`: to nie jest kontrolka, tylko znak.
PROMIEN_ZNAKU = 10
#: `.avatar { width: 42px }`. Wcześniej było 36 — wyliczone z
#: przeskalowania pomiaru renderu 26.08 (38 × 70/73). Arkusz podaje 42
#: wprost. Parzysta, żeby `PROMIEN_AWATARA` był całkowity — patrz
#: uzasadnienie przy `PROMIEN_WEZLA`.
SREDNICA_AWATARA = 42
#: Połowa `SREDNICA_AWATARA` — arkusz nie umie liczyć, patrz `PROMIEN_WEZLA`.
PROMIEN_AWATARA = 21
#: `.detail-row { grid-template-columns: 145px 1fr }` — kolumna etykiet w
#: panelu szczegółów. STAŁA, nie dopasowana do najdłuższej etykiety:
#: kolumna dopasowywana do treści przesuwałaby wszystkie wartości w bok
#: przy każdej zmianie zaznaczenia na liście obok (patrz docstring
#: `powloka.PanelSzczegolow`).
SZEROKOSC_ETYKIETY_SZCZEGOLU = 145
#: `.empty-art img { width: 390px }` — szerokość ilustracji stanu
#: (pusto / usługa niedostępna / awaria / rozliczenie zamknięte).
#: Ilustracja jest bitmapą i skaluje się PROPORCJONALNIE do tej
#: szerokości; `.empty-art img` ma w arkuszu `object-fit: contain`, czyli
#: dokładnie to, co w Qt daje `KeepAspectRatio` — rozciąganie do
#: wypełnienia karty jest zabronione (patrz `gui/zasoby/README.md`).
SZEROKOSC_ILUSTRACJI_STANU = 390
#: `.empty-art img { max-height: 330px }` — drugie ograniczenie tej samej
#: bitmapy. Ilustracja mieści się w prostokącie 390 × 330 i nigdy go nie
#: przekracza, niezależnie od tego, która z sześciu bitmap stoi w karcie.
WYSOKOSC_ILUSTRACJI_STANU = 330

#: Wzorzec placeholdera tokenu w `styl.qss`: `{NAZWA_TOKENU}` z samych
#: wielkich liter i podkreślników — dokładnie taki, jaki mają nazwy stałych
#: w tym module.
_WZORZEC_TOKENU = re.compile(r"\{([A-Z_]+)\}")


def tokeny() -> dict[str, str]:
    """Mapa nazwa_tokenu -> wartość, zbudowana AUTOMATYCZNIE z globalsów
    tego modułu (każda stała `UPPER_CASE` typu `str` albo `int`, która nie
    zaczyna się od podkreślnika) — nie ręcznie przepisaną listą, bo ręczna
    lista jest drugim źródłem prawdy i prędzej czy później rozjedzie się z
    tym, co faktycznie jest w module. Kolory wracają jako string tak, jak
    są zapisane (`"#0454DC"`), odstępy i rozmiary czcionki jako `str(int)`,
    żeby jedno i drugie dało się bezpośrednio wstawić w miejsce placeholdera
    w `.qss`."""
    wynik: dict[str, str] = {}
    for nazwa, wartosc in globals().items():
        if nazwa.startswith("_") or not nazwa.isupper():
            continue
        if isinstance(wartosc, bool) or not isinstance(wartosc, (str, int)):
            continue
        wynik[nazwa] = str(wartosc)
    return wynik


def arkusz() -> str:
    """Składa arkusz stylów Qt (QSS), wczytując STRUKTURĘ z `styl.qss` i
    podstawiając w niej WARTOŚCI tokenów zdefiniowanych w tym module.

    To nadal jedno źródło prawdy o wartościach — nie dwa: w `styl.qss` nie
    ma prawa znaleźć się ani jeden literał hex koloru ani liczba pikseli ze
    skali odstępów/typografii, każda taka wartość musi być placeholderem
    `{NAZWA_TOKENU}`, a pilnuje tego test w `test_gui_styl_arkusz.py`. Plik
    `.qss` odpowiada więc wyłącznie za to, JAKIE reguły CSS istnieją i na
    jakich selektorach, `styl.py` — za to, JAKĄ wartość ma każdy token.

    Podstawienie robione jest ręcznym `re.sub`, nie `str.format`: QSS jest
    pełen nawiasów klamrowych (każdy blok reguł), więc `str.format`
    próbowałby interpretować je jako pola formatowania i wywalał się na
    każdym pojedynczym `{`. `re.sub` z wzorcem `\\{([A-Z_]+)\\}` podmienia wyłącznie
    fragmenty wyglądające jak nasze placeholdery, a nieznany token (literówka
    w nazwie) rzuca czytelny `ValueError` zamiast po cichu zostawić
    `{TLO}` w wynikowym arkuszu."""
    sciezka = Path(__file__).with_name("styl.qss")
    try:
        szablon = sciezka.read_text(encoding="utf-8")
    except FileNotFoundError as e:
        # Zmierzone: `pip wheel.` na tym `pyproject.toml`
        # buduje koło BEZ ani jednego pliku nie-`.py` w `gui/` —
        # `[tool.setuptools.packages.find]` zbiera pakiety, ale nie
        # zasoby, a `package-data` nie jest zadeklarowane. Dziś to nie
        # boli, bo pakiet jest zainstalowany edytowalnie i `.qss` leży w
        # repozytorium; zaboli przy instalacji, gdzie program
        # pojechałby z koła i wywrócił się na starcie. Goły
        # `FileNotFoundError` nie powiedziałby wtedy nic — ten komunikat
        # mówi, co dopisać i gdzie.
        raise FileNotFoundError(
            f"Brak arkusza stylów {sciezka}. Jeśli program działa z koła "
            "(wheel) albo z instalatora, to znaczy, że zasób nie został "
            "spakowany — dopisz do pyproject.toml:\n"
            "    [tool.setuptools.package-data]\n"
            '    eliczydlo = ["gui/*.qss"]'
        ) from e
    mapa = tokeny()

    def _podstaw(dopasowanie: re.Match[str]) -> str:
        nazwa = dopasowanie.group(1)
        if nazwa not in mapa:
            raise ValueError(
                f"Nieznany token {{{nazwa}}} w styl.qss — brak stałej {nazwa} w styl.py"
            )
        return mapa[nazwa]

    return _WZORZEC_TOKENU.sub(_podstaw, szablon)
