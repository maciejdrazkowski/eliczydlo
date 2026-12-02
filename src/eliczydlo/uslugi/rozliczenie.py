"""Stan procesu rozliczenia miesiąca — jedno źródło prawdy o tym, na
czym miesiąc stoi, i trzy bramy, które robią z tego stanu regułę.

## Dlaczego ten moduł w ogóle powstaje

rozdział 7: *„stan procesu nie jest
nigdzie zapisany"*. Przejrzane wszystkie `CREATE TABLE` migracji
`0001`–`0024`: jedyny trwały ślad procesu miesięcznego to
`zamkniecie_miesiaca`, czyli krok 7, i tylko binarnie. **Statusy kroków
1–6 muszą być wyliczane z danych przy każdym otwarciu ekranu** — i to
nie jest wada, bo dopóki status jest funkcją danych, nie da się go
rozjechać z rzeczywistością.

Ma to jednak konsekwencję, którą ten plik realizuje: reguła wyliczania
mieszka TUTAJ, nie w widgecie. Pięć makiet (`28`–`32`) rysuje ten sam
pasek siedmiu kroków; gdyby każdy ekran liczył status sam, byłoby pięć
niezależnych implementacji tej samej reguły księgowej w interfejsie —
dokładnie to, czego zabrania punkt f briefu kontraktów.

## Dlaczego trzy bramy, a nie tylko odczyt

rozdział 6.3b, zmierzone w kodzie:
`kpir.zamkniecie.zamknij_miesiac` sprawdza **wyłącznie jeden warunek** —
czy miesiąc nie jest już zamknięty. Zamknie miesiąc z fakturą wysłaną do
KSeF i niezaksięgowaną, z dokumentem leżącym bez wpisu i z otwartą,
nierozstrzygniętą próbą wysyłki. `uslugi.jpk.wyslij_v7m_i_zapisz` też o
nic z tego nie pyta.

Gdyby bramkę z makiet („3 warunki niespełnione", przycisk wyszarzony z
powodem) zbudować w interfejsie, byłaby regułą księgową w widgecie.
Dlatego `waliduj_gotowosc_miesiaca`, `waliduj_gotowosc_wysylki` i
`waliduj_gotowosc_roku` są funkcjami warstwy usług, wołanymi WEWNĄTRZ
operacji mutujących — ekran może dodatkowo je wołać, żeby wyszarzyć
przycisk, ale nie jest jedynym miejscem, gdzie warunek obowiązuje.

Bramy są trzy, ale każdy warunek ma JEDNO miejsce: wszystkie trzy czytają
`stan_miesiaca` i różnią się wyłącznie tym, które problemy je obchodzą.
Druga, konkurencyjna bramka zamknięcia miesiąca
(`uslugi.kpir.odmow_gdy_niepewny`) została tu scalona — uzasadnienie przy
`waliduj_gotowosc_miesiaca`.

## Czego tu NIE ma i dlaczego

Ten moduł jest ODCZYTEM plus trzema walidacjami, a mutacje ma dokładnie
dwie i obie nazwane: `oznacz_kontrole_zakonczona` (krok 3) i
`domknij_miesiac` (krok 7 spółki). Poza nimi nie otwiera
`core.transakcja.transakcja`, nie przyjmuje `Kontekst`, nie pisze do
dziennika zdarzeń i nie tworzy plików. Kryterium z tej sesji: przez
`uslugi/` zostawia ślad w dzienniku operacja zmieniająca to, za co
program odpowiada **na zewnątrz siebie** — wiersz w księdze albo
dokument z zewnętrznym adresatem. Policzenie, na czym miesiąc stoi, nie
zmienia niczego; wpis „obejrzano stan sierpnia" zaśmiecałby dziennik,
który ma świadczyć o czynnościach księgowych przez pięć lat.

Te dwie mutacje nie są wyłomem w tej zasadzie, tylko jej zastosowaniem:
obie zapisują DECYZJĘ właściciela, której program nie ma gdzie indziej
zapisać (kontrola obejrzana; miesiąc uznany za domknięty), a decyzja bez
śladu jest nieodtwarzalna — reguła twarda 3. Żadna z nich nie stawia
pieczęci i żadna nie pisze do księgi.

Ślad w dzienniku zostawiają poza tym operacje, które te walidacje
bramkują — `uslugi.kpir.zamknij_miesiac_i_eksportuj` i
`uslugi.jpk.wyslij_v7m_i_zapisz` — i zostawiają go u siebie.

## Dwie formy prawne, jedno wejście

Od `stan_miesiaca` i cztery modele widoku nad nim odpowiadają
OBU torom księgowym: podatkowej księdze przychodów i rozchodów oraz
księgom rachunkowym. Wybór gałęzi robi `_prowadzi_ksiegi(cfg)` WEWNĄTRZ
tych funkcji (wzorzec `jpk/v7m.py:399-424`), nigdy wołający — dwie
funkcje `stan_miesiaca_*` zmusiłyby okno do wyboru między nimi, czyli do
liczenia samemu, wbrew regule twardej 4.

## Kolejność sięgania po dane

Import `uslugi.kpir` jest tu świadomie NIEOBECNY, mimo że kusi
(`zamknij_miesiac_i_eksportuj` jest naturalnym wołającym
`waliduj_gotowosc_miesiaca`). To ten moduł ma być wołany przez
`uslugi.kpir`, nie odwrotnie — import w drugą stronę zamknąłby cykl."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja, KonfiguracjaError
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import widok as kpir_widok
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import rejestr_regul, stawki, wplaty
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi.wejscie import operacja


# Uwaga nazewnicza z, rozdział 7: `DanePulpitu.blokady`
# brzmi jak blokady procesu, ale NIE JEST nimi — to nieuzupełnione pola
# konfiguracji. Dlatego wchodzi tu do pola `braki_konfiguracji` (stan 9
# ekranów), nigdy do `problemy` (stan 7, blokada regulaminowa).
# Lista pól ma JEDNO miejsce — tutaj; `uslugi.pulpit` importuje ją stąd
# (zmiany zaległości stała w Pulpicie, a import w drugą stronę robił cykl).
#: (nazwa właściwości Konfiguracja, opis dla użytkownika) — pola
#: "DO UZUPEŁNIENIA" z config.toml, których pusty stan blokuje kolejne
#: etapy (JPK_V7M, deklaracje) — patrz `core.config.Konfiguracja`.
_POLA_DO_SPRAWDZENIA: tuple[tuple[str, str], ...] = (
    ("podatnik_data_urodzenia", "Data urodzenia podatnika (wymagana w JPK_V7M)"),
    ("podatnik_email", "E-mail podatnika (wymagany w JPK_V7M)"),
    ("kod_urzedu_skarbowego", "Kod właściwego urzędu skarbowego (wymagany w JPK_V7M)"),
    (
        "kwota_przychodu_2024",
        "Kwota przychodu z zeznania PIT za 2024 r. (dane autoryzujące do bramki JPK)",
    ),
)


def _blokady_uzytkownika(cfg: Konfiguracja) -> tuple[str, ...]:
    blokady: list[str] = []
    for nazwa_pola, opis in _POLA_DO_SPRAWDZENIA:
        try:
            getattr(cfg, nazwa_pola)
        except KonfiguracjaError:
            blokady.append(f"{opis} — nieuzupełniona w config.toml")
    if not cfg.nip_pracodawcow:
        blokady.append(
            "NIP obecnego/byłego pracodawcy nieustawiony w config.toml "
            "[podatki] nip_pracodawcow — stop art. 9a ust. 3 nie rozpozna "
            "żadnego kontrahenta jako pracodawcy"
        )
    return tuple(blokady)

#: Siedem kroków procesu miesięcznego w kolejności z makiet `28`–`32`.
#: Kolejność jest częścią kontraktu — `kroki[2]` to Kontrola, `kroki[4]`
#: to Wysyłki, i ekrany odwołują się do nich indeksem.
NAZWY_KROKOW: tuple[str, ...] = (
    "Dokumenty",
    "Bank",
    "Kontrola",
    "Wyliczenia",
    "Wysyłki",
    "Płatności",
    "Zamknięcie",
)

#: Statusy kroku. Cztery pierwsze rysują makiety. Piąty, „Nieznane",
#: dopisuje kontrakt ekranu `32` w stanie 6: *„status pokazuje »Nieznany
#: — e-bramka nie odpowiada«, a przycisk pozostaje wyłączony, bo warunek
#: jest NIEPOTWIERDZONY (nie: niespełniony). Zdanie musi rozróżniać te
#: dwie rzeczy."* Bez osobnej wartości ekran musiałby pokazać
#: „Zakończone" przy sprawdzeniu, które nie doszło do skutku — a to jest
#: gorsze niż brak statusu.
Status = Literal["Zakończone", "Wymaga uwagi", "Zablokowane", "Oczekuje", "Nieznane"]

# Priorytet problemu., „Poza zakresem":
#: *„Kolumna Priorytet jest regułą priorytetyzacji, której w programie
#: nie ma w żadnej postaci — przypisanie priorytetów musi powstać w
#: `uslugi.rozliczenie` i jest decyzją merytoryczną, nie techniczną."*
#: Rozstrzygnięcie jest w `Problem.priorytet` niżej.
Priorytet = Literal["Wysoki", "Średni", "Niski"]


@dataclass(frozen=True)
class Problem:
    """Jedna nieprawidłowość miesiąca, gotowa do wstawienia w wiersz
    tabeli „Wykryte problemy" (makieta `28`).

    ## Priorytet a blokada — to są DWIE różne rzeczy

    Rozdzielenie jest celowe i jest najważniejszą decyzją tego pliku.
    `priorytet` mówi, na co patrzeć najpierw — to porządek prezentacji.
    `blokuje_zamkniecie` i `blokuje_wysylke` mówią, czy program ma
    ODMÓWIĆ operacji — to reguła księgowa.

    Gdyby były jednym polem, kolor z makiety stałby się przepisem: każda
    nieuzgodniona pozycja wyciągu (na makiecie „Wysoki") blokowałaby
    zamknięcie miesiąca. A wyciąg bankowy nie jest dowodem księgowym i
    `bank` nigdy nie pisze do KPiR (docstring pakietu `uslugi`) — więc
    nieuzgodniona wpłata nie czyni księgi niekompletną i nie ma prawa
    zapieczętowania księgi wstrzymać. Wysoki priorytet ma, blokady nie.

    Blokują wyłącznie te problemy, które sprawiają, że zapieczętowana
    księga byłaby NIEPRAWDZIWA albo NIEDOKOŃCZONA — brakujący wpis,
    niezaksięgowany dowód, próba wysyłki bez rozstrzygnięcia.

    ## Trzecia oś: `obchodzalna` — i dlaczego nie jest stopniem blokady

    `obchodzalna` odpowiada na inne pytanie niż `blokuje_*`: nie „czy
    odmówić", tylko „czy właściciel ma jak tę odmowę zdjąć, kiedy wie
    więcej niż program". Blokada NIEOBCHODZALNA to stan, o którym program
    wie, że czegoś NIE WIE, i ma polecenie rozstrzygające (otwarta próba
    wysyłki, dokument bez wpisu). Blokada OBCHODZALNA to sygnał, że
    program coś PODEJRZEWA i **nie ma gdzie zapisać „obejrzałem, w
    porządku"** — miękki duplikat dokumentu. Bez furtki taki miesiąc
    byłby nie do zamknięcia na zawsze.

    Trzy pola są ortogonalne i to jest sprawdzalne: miękki duplikat
    blokuje zamknięcie (`blokuje_zamkniecie=True`), NIE blokuje wysyłki
    (`blokuje_wysylke=False`, bo `waliduj_gotowosc_wysylki` furtki nie ma
    i sygnał nierozstrzygalny zamknąłby drogę do urzędu na zawsze) i jest
    obchodzalny. Przy problemie, który nie blokuje zamknięcia,
    `obchodzalna` nie znaczy nic — nie ma czego obchodzić."""

    #: Stabilny kod maszynowy rodzaju problemu. Po nim ślad w dzienniku
    #: („wbrew czemu zamknięto") i ekran rozpoznają blokadę wtedy, gdy
    #: zdanie `opis` zostanie przeredagowane — a wpis w dzienniku ma
    #: świadczyć przez pięć lat.
    kod: str
    #: Numer kroku 1–7, w którym problem się pokazuje.
    krok: int
    priorytet: Priorytet
    #: Numer dokumentu, faktury albo pozycji wyciągu — pusty, gdy problem
    #: nie dotyczy pojedynczego dokumentu.
    numer_dokumentu: str
    opis: str
    #: Napis na odsyłaczu w kolumnie „Działanie" („Porównaj", „Uzupełnij").
    etykieta_akcji: str
    #: Nazwa ekranu, do którego odsyła „Przejdź do: …" (makieta `30`).
    cel_nawigacji: str
    #: Czy ten problem odmawia zamknięcia miesiąca.
    blokuje_zamkniecie: bool
    #: Czy ten problem odmawia wysyłki deklaracji do urzędu.
    blokuje_wysylke: bool
    #: Czy właściciel może zamknąć miesiąc mimo tego problemu — patrz
    #: rozdział „Trzecia oś" wyżej.
    obchodzalna: bool
    #: Czym to rozstrzygnąć. Polecenie albo czynność, nie zachęta —
    #: komunikat odmowy ma mówić, CO blokuje i CZYM to zdjąć. Odróżnia
    #: się od `etykieta_akcji`/`cel_nawigacji`, które mówią, GDZIE w oknie
    #: kliknąć; `rozwiazanie` działa też w wierszu poleceń.
    rozwiazanie: str


@dataclass(frozen=True)
class StanKroku:
    numer: int
    nazwa: str
    status: Status
    #: Zdanie pod wyszarzony przycisk. Puste, gdy krok nie blokuje.
    powod_blokady: str
    problemy: tuple[Problem, ...]


@dataclass(frozen=True)
class StanRozliczenia:
    """Model widoku paska siedmiu kroków — ten sam dla makiet `28`–`32`."""

    okres: str
    kroki: tuple[StanKroku, ...]
    #: Wszystkie problemy wszystkich kroków, spłaszczone — makieta `30`
    #: buduje z tego zbiór odsyłaczy „Przejdź do: …" (`cel_nawigacji`).
    problemy: tuple[Problem, ...]
    #: Nieuzupełnione pola `config.toml` (stan 9 ekranów), NIE blokady
    #: procesu — patrz komentarz przy imporcie `_blokady_uzytkownika`.
    braki_konfiguracji: tuple[str, ...]
    #: Sprawdzenia, których program dziś nie umie wykonać. Krok, któremu
    #: brakuje sprawdzenia, dostaje status „Nieznane", NIGDY „Zakończone"
    #: — kontrakt ekranu `18`, stan 5: *„pozycja pokazana jako Gotowe,
    #: gdy jej sprawdzenie padło, jest gorsza niż brak listy"*.
    niedostepne_sprawdzenia: tuple[str, ...]
    zamkniety: bool
    #: Miesiąc wcześniejszy niż `cfg.data_rozpoczecia` — stan 4 („pusty
    #: po filtrze") wszystkich pięciu ekranów procesu.
    poza_zakresem_ksiegi: bool
    mozna_zamknac: bool
    #: Puste dokładnie wtedy, gdy `mozna_zamknac`.
    powod_odmowy_zamkniecia: str


class MiesiacNiegotowyError(RuntimeError):
    """Miesiąc ma nierozwiązane warunki i nie wolno go zamknąć.

    Wzór: `kpir.zamkniecie_roku.RokNiekompletnyError`, rzucany przez
    `waliduj_kompletnosc_roku`. Świadomie NIE pokrywa dwóch przypadków,
    które mają już własne wyjątki i własne miejsce:

    - miesiąc JUŻ zamknięty → `kpir.zamkniecie.MiesiacJuzZamknietyError`
      (podnosi je `zamknij_miesiac`, niżej w stosie),
    - miesiąc poza zakresem księgi → to nie jest warunek do spełnienia,
      tylko pomyłka w wyborze okresu; ekran zna go z
      `StanRozliczenia.poza_zakresem_ksiegi` i nie oferuje przycisku.

    Dublowanie ich tutaj dałoby dwa wyjątki na jeden stan i dwa różne
    komunikaty dla użytkownika."""

    #: Zdanie zamykające komunikat, gdy wołający nie poda innego.
    OGON_DOMYSLNY = (
        "Zamknięcie pieczętuje treść księgi; miesiąc zamknięty z brakiem "
        "wymagałby storna, nie poprawki."
    )

    def __init__(
        self, okres: str, problemy: tuple[Problem, ...], ogon: str = OGON_DOMYSLNY
    ) -> None:
        self.okres = okres
        self.problemy = problemy
        super().__init__(
            f"Nie można zamknąć miesiąca {okres} — "
            f"{_liczebnik(len(problemy), 'warunek', 'warunki', 'warunków')} "
            f"niespełnion{'y' if len(problemy) == 1 else 'e'}:\n"
            f"{_wypunktowanie(problemy)}\n"
            f"{ogon}"
        )


class WysylkaZablokowanaError(RuntimeError):
    """Deklaracji za ten okres nie wolno wysłać, bo księga miesiąca jest
    niekompletna.

    To jest inny warunek niż `uslugi.jpk.NierozstrzygnietaWysylkaJPKError`
    (poprzednia próba bez wyniku) i inny niż
    `jpk.bramka.WysylkaProdukcyjnaNiedostepnaError` (środowisko) — tamte
    dwa zostają tam, gdzie są. Ten mówi o TREŚCI: deklaracja złożona z
    księgi, do której nie wszedł jeszcze dowód tego miesiąca, byłaby
    nieprawdziwa wobec urzędu."""

    def __init__(self, okres: str, problemy: tuple[Problem, ...]) -> None:
        self.okres = okres
        self.problemy = problemy
        wypunktowanie = _wypunktowanie(problemy)
        super().__init__(
            f"Wysyłka za {okres} zablokowana przez "
            f"{_liczebnik(len(problemy), 'problem', 'problemy', 'problemów')} "
            "wcześniejszych kroków:\n"
            f"{wypunktowanie}\n"
            "Deklaracja idzie do urzędu i nie da się jej cofnąć — musi opisywać "
            "księgę kompletną."
        )


class RokNiegotowyError(RuntimeError):
    """Roku nie wolno zamknąć, bo w którymś z jego miesięcy program ma
    nierozstrzygnięte pytanie.

    Osobny wyjątek od `MiesiacNiegotowyError`, mimo bliźniaczej treści:
    komunikat „Nie można zamknąć miesiąca 2026-09" pokazany komuś, kto
    prosił o zamknięcie ROKU, wygląda jak pomyłka programu. Osobny od
    `kpir.zamkniecie_roku.RokNiekompletnyError`, bo tamten mówi o BRAKU
    (nie ma remanentu, miesiąc niezamknięty), a ten o NIEWIEDZY: wszystko
    jest na miejscu, tylko program nie wie, czy jest prawdziwe.

    Powód istnienia: `waliduj_kompletnosc_roku`
    wymaga wszystkich miesięcy zamkniętych, więc bramkę miesięczną
    dziedziczy tranzytywnie — ale próba wysyłki otwarta PO zamknięciu
    miesiąca nie była już sprawdzana nigdy. Log: *„wszystkie miesiące
    zamknięte […] otwarte próby KSeF: 1 […] WOŁAM zamknij_rok… PRZESZŁO
    BEZ ODMOWY […] otwarte próby KSeF NADAL: 1"*."""

    def __init__(self, rok: int, wg_miesiaca: dict[str, tuple[Problem, ...]]) -> None:
        self.rok = rok
        self.problemy_wg_miesiaca = wg_miesiaca
        ile = sum(len(p) for p in wg_miesiaca.values())
        czesci = [
            f"Nie można zamknąć roku {rok} — "
            f"{_liczebnik(ile, 'warunek', 'warunki', 'warunków')} "
            f"niespełnion{'y' if ile == 1 else 'e'} w zamkniętych już "
            "miesiącach:"
        ]
        for okres, problemy in wg_miesiaca.items():
            czesci.append(f"  {okres}:")
            czesci.append(_wypunktowanie(problemy))
        czesci.append(
            "Zamknięcia roku NIE DA SIĘ COFNĄĆ. Zamknięty miesiąc nie znaczy "
            "„sprawdzony na zawsze” — próba wysyłki mogła się otworzyć po "
            "zapieczętowaniu miesiąca i wtedy nikt jej już nie pyta."
        )
        super().__init__("\n".join(czesci))


def _wypunktowanie(problemy: tuple[Problem, ...]) -> str:
    """Lista problemów pod komunikat odmowy — z `rozwiazaniem` przy
    każdym.

    Komunikat, który mówi wyłącznie CO jest nie tak, zostawia człowieka
    przed zamkniętą księgą bez informacji, czym ją odemknąć. Dlatego
    zdanie „CO ZROBIĆ" jedzie razem z opisem, a nie w osobnym miejscu
    dokumentacji."""
    wiersze: list[str] = []
    for problem in problemy:
        numer = f" ({problem.numer_dokumentu})" if problem.numer_dokumentu else ""
        wiersze.append(f"  - {problem.opis}{numer}")
        if problem.rozwiazanie:
            wiersze.append(f"    CO ZROBIĆ: {problem.rozwiazanie}")
    return "\n".join(wiersze)


def _liczebnik(ile: int, jeden: str, kilka: str, wiele: str) -> str:
    """Polska odmiana po liczbie: 1 warunek, 2–4 warunki, 5+ warunków.

    Komunikat wyjątku czyta człowiek, a „3 warunek niespełniony" wygląda
    jak usterka programu i podważa zaufanie do reszty zdania."""
    if ile == 1:
        return f"{ile} {jeden}"
    ostatnie_dwie = ile % 100
    ostatnia = ile % 10
    if 2 <= ostatnia <= 4 and not 12 <= ostatnie_dwie <= 14:
        return f"{ile} {kilka}"
    return f"{ile} {wiele}"


def _nalezy_do_okresu(data_tekst: str | None, okres: str) -> bool:
    """Czy zdarzenie datowane `data_tekst` ('RRRR-MM-DD') należy do
    miesiąca `okres` ('RRRR-MM'). **Brak daty odpowiada TAK.**

    To nie jest wygoda implementacji, tylko ta sama zasada, co status
    „Nieznane": warunku NIEPOTWIERDZONEGO nie wolno policzyć jako
    spełniony. Dokument bez daty i faktura bez `data_wystawienia` mogą
    należeć do zamykanego miesiąca — program nie umie dowieść, że nie
    należą, więc nie umie dowieść, że wolno miesiąc zapieczętować.

    Odwrotne domyślenie (brak daty = „nie ten miesiąc") jest gorsze i
    błędem: dla `data_wystawienia = NULL` porównanie
    `str(None)[:7] != okres` wychodziłoby prawdą, więc otwarta,
    nierozstrzygnięta próba wysyłki przechodziłaby **niezauważona przez
    wszystkie miesiące naraz** — czyli dokładnie ten stan „wysłane,
    nieujęte", przed którym cała ta bramka ma bronić.

    Cena tego domyślenia — jeden dokument bez daty blokuje każdy miesiąc
    — jest przyjęta świadomie, bo **istnieje droga wyjścia**: uzupełnić
    datę albo zaksięgować dokument. Tym różni się od miękkiego duplikatu,
    którego program nie umie rozstrzygnąć żadnym działaniem użytkownika i
    który dlatego jest blokadą OBCHODZALNĄ (`Problem.obchodzalna`) —
    inaczej byłby blokadą wieczną."""
    if not data_tekst:
        return True
    return data_tekst[:7] == okres


#: `rodzaj` dokumentu (`dokumenty.model.RodzajDokumentu`), dla których
#: „zaksięgowanie" (powiązanie z encją) w ogóle ma dokąd trafić.
#:
#: `encja_typ` (CHECK migracji 0019/0026) dopuszcza cztery wartości —
#: `faktura_sprzedazy`, `faktura_zakupu`, `wyciag_bankowy`, `srodek_
#: trwaly` — a `rodzaj` ma ich pięć, bo dochodzą `upo` i `inny`. Dla tych
#: dwóch blokada „zaksięguj ten dokument" byłaby warunkiem, którego żaden
#: kod NIGDY nie spełni — to nie brakująca funkcja, to sprzeczność ze
#: schematem, dowiedziona przez `CHECK`, nie przez „tak zdecydowaliśmy".
#: `wyciag_bankowy` ma gdzie się powiązać (encja_typ go dopuszcza), ale
#: nie blokuje z INNEGO powodu: `_problemy_bank` niżej już rozstrzygnął
#: ten sam obiekt — „wyciąg bankowy nie jest dowodem księgowym" — a dwie
#: sprzeczne odpowiedzi w tym samym pliku na to samo pytanie byłyby
#: usterką, nie rozstrzygnięciem.
# ---------------------------------------------------------------------
# Który tor liczy ten miesiąc
#
# Rozgałęzienie stoi TUTAJ, a nie w wołających: `stan_miesiaca` zostaje
# jedynym wejściem obu form prawnych (wzorzec
# `jpk/v7m.py:399-424`). Gdyby wyboru dokonywał wołający, robiłoby go
# okno — czyli dokładnie to, czego zabrania reguła twarda 4.
# ---------------------------------------------------------------------


def _prowadzi_ksiegi(cfg: Konfiguracja) -> bool:
    """Czy ten podmiot prowadzi księgi rachunkowe — jedno pytanie o tor.

    Odpowiada `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe` —
    a nie własny odczyt `cfg.forma_prawna`: tamta funkcja czyta surowy
    słownik konfiguracji i na configu SPRZED pola `forma_prawna` zwraca
    `False` zamiast odmówić — a `stan_miesiaca` woła się przy każdym
    otwarciu pięciu ekranów i odmowa z tego miejsca zabrałaby właścicielowi
    cały pasek kroków."""
    return uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)


def _granice_miesiaca(okres: str) -> tuple[date, date]:
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    return (
        date(rok, miesiac, 1),
        date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]),
    )


def _okres_obrotowy_miesiaca(
    conn: sqlite3.Connection, okres: str
) -> ksiegi_model.OkresObrotowy | None:
    """Okres obrotowy, do którego należy miesiąc `okres` — albo `None`.

    Pytany jest OSTATNI dzień miesiąca, a dopiero gdy ten wypadnie poza
    okresami — pierwszy. Kolejność nie jest obojętna: pierwszy okres
    obrotowy spółki wolno połączyć z rokiem następnym (`ksiegi.model
    .otworz_okres`, decyzja), więc miesiąc przecięty granicą okresów
    należy do tego, w którym się KOŃCZY — tam trafiają dekrety z jego
    końcówki i tam liczy się zaliczka narastająco.

    `None` znaczy „miesiąc poza wszystkimi okresami" i jest odpowiedzią
    PRAWDZIWĄ, nie brakiem: spółka bez otwartego okresu obrotowego nie ma
    czego domykać. Wołający ma to pokazać zdaniem, nie podstawić okresu
    najbliższego — patrz `_problemy_ksiag` niżej."""
    pierwszy, ostatni = _granice_miesiaca(okres)
    znaleziony = ksiegi_model.okres_dla_daty(conn, ostatni)
    if znaleziony is not None:
        return znaleziony
    return ksiegi_model.okres_dla_daty(conn, pierwszy)


def _miesiace_okresu_obrotowego(okres: ksiegi_model.OkresObrotowy) -> list[str]:
    """Miesiące ('RRRR-MM') okresu obrotowego, od pierwszego do ostatniego.

    Wymaganie: rok spółki to okres obrotowy, nie kalendarz. Okres
    dłuższy niż dwanaście miesięcy (pierwszy rok spółki założonej w drugiej
    połowie roku) daje tu więcej niż dwanaście pozycji — i tak ma być."""
    wynik: list[str] = []
    rok, miesiac = okres.data_od.year, okres.data_od.month
    while (rok, miesiac) <= (okres.data_do.year, okres.data_do.month):
        wynik.append(f"{rok}-{miesiac:02d}")
        rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    return wynik


#: Operacja miękkiego domknięcia miesiąca w `dziennik_zdarzen`
# Nazwa jest częścią kontraktu — to po niej właściciel
#: i test odbiorczy szukają śladu; zmiana napisu unieważnia oba.
ZDARZENIE_DOMKNIECIE_MIESIACA = "rozliczenie_miesiac_domkniety"


def _domkniecie_miekkie_ts(conn: sqlite3.Connection, okres: str) -> str:
    """Znacznik czasu ostatniego miękkiego domknięcia `okres` albo pusty
    napis — czysty odczyt `dziennik_zdarzen`.

    Miękkie domknięcie NIE MA własnej tabeli i mieć jej nie ma:
    pieczęć jest jedna, roczna (`uslugi.ksiegi.zamknij_okres`, migracja
    0036), a miesiąc zostawia wyłącznie ślad. Kolumna `dane_po` jest
    tekstem JSON-a, więc filtr idzie `LIKE` po zapisanym okresie — pole
    `okres` zapisuje `domknij_miesiac` niżej i nikt inny."""
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT ts FROM dziennik_zdarzen WHERE operacja = ? "
            "AND dane_po LIKE ? ORDER BY id DESC LIMIT 1",
            (ZDARZENIE_DOMKNIECIE_MIESIACA, f'%"okres": "{okres}"%'),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie_row_factory
    return "" if wiersz is None else str(wiersz["ts"] or "")


def _dekrety_miesiaca(
    conn: sqlite3.Connection, okres: str, okres_obrotowy: ksiegi_model.OkresObrotowy
) -> list[sqlite3.Row]:
    """Dekrety, których dzień OPERACJI wypada w `okres`.

    Data operacji, nie data zaksięgowania — to ona wyznacza okres
    obrotowy dekretu (`__main__` przy `ksiegi dekret ksieguj`) i to ona
    mówi, do którego miesiąca zdarzenie gospodarcze należy. Dekret
    zaksięgowany z opóźnieniem nadal jest zdarzeniem swojego miesiąca."""
    pierwszy, ostatni = _granice_miesiaca(okres)
    return [
        w
        for w in uslugi_ksiegi.dekrety_okresu(conn, okres_obrotowy.id)
        if pierwszy.isoformat() <= str(w["data_operacji"]) <= ostatni.isoformat()
    ]


_RODZAJE_WYMAGAJACE_KSIEGOWANIA = frozenset({"faktura_sprzedazy", "faktura_zakupu"})


def _problemy_dokumenty(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, rok: int
) -> list[Problem]:
    """Krok 1 — dowody, które przyszły, a nie stały się wpisem, oraz
    dowody, które mogły stać się wpisem dwa razy.

    Dwa pierwsze źródła blokują i zamknięcie, i wysyłkę: dowód kosztowy
    poza księgą zaniża koszty miesiąca, więc zapieczętowana księga byłaby
    nieprawdziwa, a deklaracja z niej — nieprawdziwa wobec urzędu.

    Trzecie, miękkie duplikaty, blokuje wyłącznie zamknięcie i jest
    obchodzalne — uzasadnienie przy `Problem` i przy
    `uslugi.dokumenty.nierozstrzygniete_duplikaty_okresu` (NIE
    `mozliwe_duplikaty_okresu` — ta druga nie wie nic o rozstrzygnięciach
    i zwraca każdą parę zawsze, więc żadne „To różne dokumenty" nigdy
    by tu blokady nie zdjęło).

    ## Dwa kody, nie jeden 

    „Brak daty" i „brak powiązania" nie mogą dzielić jednego kodu i jednego
    `rozwiazanie`, które podpowiadałoby `ustaw-date` również dokumentowi z
    datą już poprawną. Dla dokumentu
    BEZ daty `ustaw-date` faktycznie coś zdejmuje — zawęża, do którego
    JEDNEGO miesiąca dokument w ogóle należy (`_nalezy_do_okresu` niżej:
    brak daty = należy do KAŻDEGO). Ale `dokumenty.model.niezaksiegowane`
    filtruje wyłącznie po `encja_typ IS NULL` — ustawienie daty NIGDY nie
    zdejmuje blokady TEGO miesiąca, tylko przenosi ją do innego. Użytkownik
    klikający „Ustaw datę" na cudzy komunikat kończyłby z datą ustawioną i
    blokadą wciąż na miejscu, bez śladu dlaczego. `dokument_bez_daty` i
    `dokument_niepowiazany` niżej niosą osobne, uczciwe `rozwiazanie` —
    pierwsze wskazuje `ustaw-date` (i mówi wprost, że to nie koniec),
    drugie wskazuje `dokumenty powiaz`.

    ## Jedna gałąź, nie dwie funkcje

    Rozgałęzienie po torze księgowym dotyczy tu WYŁĄCZNIE podpowiedzi
    naprawy: `kpir zaksieguj zakup` odmówi spółce (brama `uslugi.kpir
    .wymagaj_kpir`), więc ekran spółki odsyłałby do polecenia,
    które kończy się odmową. Sam WARUNEK — dowód leżący bez księgowania —
    jest dla obu form ten sam i drugiej implementacji nie dostaje."""
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    problemy: list[Problem] = []

    for dokument in uslugi_dokumenty.lezace_bez_ksiegowania(conn):
        if dokument.rodzaj not in _RODZAJE_WYMAGAJACE_KSIEGOWANIA:
            continue
        if not _nalezy_do_okresu(dokument.data_dokumentu, okres):
            continue
        if not dokument.data_dokumentu:
            problemy.append(
                Problem(
                    kod="dokument_bez_daty",
                    krok=1,
                    priorytet="Wysoki",
                    numer_dokumentu=dokument.numer_dokumentu or f"dokument #{dokument.id}",
                    opis=(
                        "Dokument zarejestrowany, BEZ DATY — nie wiadomo, do którego "
                        "miesiąca należy, więc blokuje KAŻDY miesiąc, dopóki jej nie ma"
                    ),
                    etykieta_akcji="Uzupełnij datę",
                    cel_nawigacji="Dokumenty",
                    blokuje_zamkniecie=True,
                    blokuje_wysylke=True,
                    obchodzalna=False,
                    rozwiazanie=(
                        f"uzupełnij datę dokumentu #{dokument.id}:\n"
                        f"        python -m eliczydlo dokumenty ustaw-date --id {dokument.id} "
                        "--data RRRR-MM-DD\n"
                        "    (nie zadziała na dokumencie już zaksięgowanym ani gdy stara/"
                        "nowa data wypada w miesiącu już zamkniętym); SAMO USTAWIENIE DATY "
                        "NIE ZDEJMUJE blokady tego miesiąca — dokument z poprawną datą nadal "
                        "wymaga powiązania, patrz problem `dokument_niepowiazany`, który "
                        "wtedy się pojawi"
                    ),
                )
            )
        else:
            problemy.append(
                Problem(
                    kod="dokument_niepowiazany",
                    krok=1,
                    priorytet="Wysoki",
                    numer_dokumentu=dokument.numer_dokumentu or f"dokument #{dokument.id}",
                    opis="Dokument zarejestrowany, nigdzie niezaksięgowany",
                    etykieta_akcji="Zaksięguj",
                    cel_nawigacji="Dokumenty",
                    blokuje_zamkniecie=True,
                    blokuje_wysylke=True,
                    obchodzalna=False,
                    rozwiazanie=(
                        f"powiąż dokument #{dokument.id} z wpisem w księdze, na który "
                        "został zaksięgowany:\n"
                        f"        python -m eliczydlo dokumenty powiaz --id {dokument.id} "
                        "--encja-typ faktura_zakupu --encja-id N\n"
                        "    (--encja-typ: faktura_sprzedazy / faktura_zakupu / "
                        "wyciag_bankowy / srodek_trwaly — czym ten dokument faktycznie "
                        "jest w księdze; --encja-id: id tej encji w jej własnej tabeli); "
                        "wszystkie leżące wypisuje `python -m eliczydlo dokumenty lezace`"
                    ),
                )
            )

    for faktura in ksef_widok.faktury_zakupu_roku(conn, rok):
        if faktura.data_wystawienia[:7] != okres or not faktura.mozna_zaksiegowac:
            continue
        problemy.append(
            Problem(
                kod="zakup_niezaksiegowany",
                krok=1,
                priorytet="Wysoki",
                numer_dokumentu=faktura.numer_faktury,
                # Zdanie JEDNOLINIJKOWE. Cztery ekrany wkładają `opis`
                # wprost do `QTableWidgetItem` (`kontrola_miesiaca.py`,
                # `dokumenty.py`, `wysylki_miesiaca.py`, `bank.py`), a ten
                # pokazuje wyłącznie pierwszą linię — polecenie z drugiej
                # nie dochodziło do nikogo, kto patrzy na ekran, a wcięcie
                # ośmiu spacji robiło dziurę w komórce. Polecenie mieszka
                # w `rozwiazanie` (`QLabel`, `wysylki_miesiaca.py:585`),
                # tak samo jak w `_pominiete_faktury_zakupu` niżej — to
                # jest konwencja tego modułu.
                opis=(
                    f"Faktura zakupu {faktura.numer_faktury!r} pobrana z KSeF, "
                    f"jeszcze niezaksięgowana — sprzedawca: "
                    f"{faktura.sprzedawca_nazwa or '(brak)'} "
                    f"(NIP {faktura.sprzedawca_nip or '(brak)'}), brutto "
                    f"{formatuj_kwote(faktura.brutto)} zł, wystawiona "
                    f"{faktura.data_wystawienia}."
                ),
                etykieta_akcji="Zaksięguj",
                cel_nawigacji="Faktury zakupu",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    (
                        "zadekretuj tę fakturę w dzienniku — dopóki nie wejdzie "
                        "do ksiąg, blokuje domknięcie miesiąca i wysyłkę:\n"
                        "        python -m eliczydlo ksiegi dekret zakup "
                        f"--faktura-id {faktura.id} --konto-kosztu KONTO "
                        "--termin RRRR-MM-DD --odliczenie pelne|czesciowe|brak "
                        "--srodek-trwaly tak|nie\n"
                        "    (--odliczenie i --srodek-trwaly są OBOWIĄZKOWE i "
                        "nie mają wartości domyślnej: faktura nie mówi, czy "
                        "prawo do odliczenia jest pełne ani czy zakup dotyczy "
                        "środka trwałego, a to drugie rozstrzyga o kolumnach "
                        "K_40/K_41 zamiast K_42/K_43 w JPK_V7M)"
                    )
                    if ksiegi_handlowe
                    else (
                        "zaksięguj tę fakturę w KPiR — dopóki nie wejdzie do "
                        "księgi, blokuje zamknięcie miesiąca i wysyłkę:\n"
                        "        python -m eliczydlo kpir zaksieguj zakup "
                        f"--faktura-id {faktura.id} --miesiac {okres}"
                    )
                ),
            )
        )

    problemy.extend(_pominiete_faktury_zakupu(conn, okres))
    problemy.extend(_problemy_duplikatow(conn, okres))
    return problemy


def _pominiete_faktury_zakupu(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Faktury zakupu, o których właściciel powiedział „nie księguję"
    (migracja 0039) — pozycja INFORMACYJNA, nieblokująca.

    Blokady te faktury już nie stanowią: pętla wyżej odsiewa je na
    `not faktura.mozna_zaksiegowac`, bo `ksef.widok` liczy to pole
    z uwzględnieniem pominięcia. Ale zniknięcie ich z wyniku bez śladu
    byłoby ukryciem decyzji: właściciel patrzący na `rozliczenie status`
    zobaczyłby czysty miesiąc i nie miałby skąd wiedzieć, że czystość
    bierze się z decyzji, a nie z zaksięgowania.

    Osobna funkcja, nie gałąź w pętli wyżej, z dwóch powodów. Pierwszy:
    tamta pętla odrzuca fakturę pominiętą PRZED konstruktorem `Problem`,
    więc gałąź musiałaby odwrócić własny filtr. Drugi: `Problem` nie
    dostaje ani jednego nowego pola — „informacyjna" to trzy istniejące
    pola ustawione razem (`blokuje_zamkniecie=False`,
    `blokuje_wysylke=False`, `priorytet="Niski"`), a tę kombinację ma już
    w programie `_problemy_bank`."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT f.id, f.numer_faktury, p.powod
          FROM pominiecie_faktury_zakupu AS p
          JOIN faktura_zakupu AS f ON f.id = p.faktura_zakupu_id
         WHERE substr(f.data_wystawienia, 1, 7) = ?
         ORDER BY f.id
        """,
        (okres,),
    ).fetchall()
    if not wiersze:
        return []

    return [
        Problem(
            kod="zakup_pominiety",
            krok=1,
            priorytet="Niski",
            numer_dokumentu=str(w["numer_faktury"]),
            # Zdanie SAMODZIELNE, komplet w jednym polu: ekran czyta
            # `problem.opis` wprost i nie skleja go z niczym. Licznik
            # („Pominięte (nieblokujące): N") jest NAGLÓWKIEM listy, nie
            # częścią zdania o pojedynczej fakturze — powtórzony przy każdym
            # wierszu mówiłby „3" trzy razy z rzędu.
            opis=(
                f"Faktura zakupu {w['numer_faktury']} (id {w['id']}) NIE zostanie "
                f"zaksięgowana na wyraźną decyzję: {w['powod']}. Faktura zostaje "
                "w bazie i istnieje w KSeF; nie blokuje zamknięcia ani wysyłki."
            ),
            etykieta_akcji="Pokaż",
            cel_nawigacji="Faktury zakupu",
            blokuje_zamkniecie=False,
            blokuje_wysylke=False,
            obchodzalna=False,
            rozwiazanie=(
                "nic do zrobienia — to zapisana decyzja, nie usterka. Żeby "
                "ją odwrócić i przywrócić fakturę do zaksięgowania:\n"
                "        python -m eliczydlo ksef cofnij-pominiecie "
                f"--faktura-id {w['id']}"
            ),
        )
        for w in wiersze
    ]


def _problemy_duplikatow(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Miękkie duplikaty okresu — jedna z dwóch bramek, które
    wcześniej stały przed zamknięciem miesiąca osobno.

    Blokada jest OBCHODZALNA i to jest cała jej istota: program nie ma
    kolumny „obejrzałem, to nie duplikat", więc bez furtki miesiąc z
    dwiema kopiami tej samej faktury byłby nie do zamknięcia na zawsze.
    Nie blokuje za to WYSYŁKI — `waliduj_gotowosc_wysylki` furtki nie ma
    i nie powinna mieć (deklaracji do urzędu nie da się cofnąć), więc
    sygnał, którego program nie umie rozstrzygnąć sam, zamknąłby drogę do
    urzędu bez wyjścia."""
    return [
        Problem(
            kod="duplikat_dokumentu",
            krok=1,
            priorytet="Średni",
            numer_dokumentu=pierwszy.numer_dokumentu or "",
            opis=(
                f"Numer {pierwszy.numer_dokumentu!r} od kontrahenta "
                f"{pierwszy.kontrahent_nip} noszą dwa dokumenty "
                f"(id: {pierwszy.id}, {drugi.id}) — mogą być jednym "
                "zdarzeniem policzonym dwa razy."
            ),
            etykieta_akcji="Porównaj",
            cel_nawigacji="Dokumenty",
            blokuje_zamkniecie=True,
            blokuje_wysylke=False,
            obchodzalna=True,
            rozwiazanie=(
                "obejrzyj łańcuch wersji obu:\n"
                f"        python -m eliczydlo dokumenty wersje {pierwszy.id}\n"
                f"        python -m eliczydlo dokumenty wersje {drugi.id}\n"
                "    jeżeli jeden jest korektą drugiego, powiąż je jako wersje "
                "— powiązane wersje przestają być duplikatem i blokada znika "
                "sama"
            ),
        )
        for pierwszy, drugi in uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(
            conn, okres=okres
        )
    ]


def _problemy_bank(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 2 — pozycje wyciągu bez powiązania z fakturą.

    ODCZYT: `uslugi.bank.nierozliczone_pozycje`, nie
    `bank.dopasowanie.dopasuj_wszystkie` — ta druga liczy to samo, ale
    przy okazji ZAPISUJE dopasowania „pewne" i wpis do dziennika, więc
    wołanie jej przy rysowaniu ekranu mutowałoby bazę od patrzenia.

    Nie blokują — uzasadnienie w docstringu `Problem`."""
    return [
        Problem(
            kod="bank_nierozliczona_pozycja",
            krok=2,
            priorytet="Wysoki",
            numer_dokumentu=f"pozycja wyciągu #{pozycja.pozycja_id}",
            opis=(
                f"Pozycja wyciągu z {pozycja.data_waluty.isoformat()} bez powiązania "
                f"z fakturą: {pozycja.opis}"
            ),
            etykieta_akcji="Przejdź do Banku",
            cel_nawigacji="Bank",
            blokuje_zamkniecie=False,
            blokuje_wysylke=False,
            obchodzalna=False,
            rozwiazanie="python -m eliczydlo bank dopasuj",
        )
        for pozycja in uslugi_bank.nierozliczone_pozycje(conn, okres)
    ]



def _problemy_rozrachunkow(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 2 toru ksiąg — pozycja wyciągu, którą bank już dopasował do
    faktury, a której żadne rozliczenie rozrachunku jeszcze nie zdjęło.

    Robota do wykonania, nie blokada — dokładnie jak `_problemy_bank`
    wyżej: rozrachunek jest ewidencją POMOCNICZĄ obok księgi, a nie
    warunkiem prawdziwości deklaracji. Zablokowanie wysyłki JPK_V7M
    nierozliczonym rozrachunkiem zatrzymywałoby drogę do urzędu z
    powodu, którego deklaracja w ogóle nie wykazuje.

    ODCZYT: `uslugi.ksiegi.pozycje_wyciagu_bez_rozliczenia` — czytelnik
    `bank.dopasowanie`, który nie pisze do `wyciag_pozycja` ani jednej
    kolumny (`ksiegi.rozrachunki`, reguła 6 architektury)."""
    od, do = _granice_miesiaca(okres)
    return [
        Problem(
            kod="rozrachunek_nierozliczony",
            krok=2,
            priorytet="Średni",
            numer_dokumentu=f"pozycja wyciągu #{pozycja.pozycja_id}",
            opis=(
                f"Pozycja wyciągu z {pozycja.data_waluty.isoformat()} dopasowana "
                f"do faktury, bez rozliczenia rozrachunku: {pozycja.opis}"
            ),
            etykieta_akcji="Domknij rozrachunki",
            cel_nawigacji="Bank",
            blokuje_zamkniecie=False,
            blokuje_wysylke=False,
            obchodzalna=False,
            rozwiazanie=(
                "zamień dopasowania bankowe tego miesiąca na dekrety wpłat "
                "i rozliczenia rozrachunków:\n"
                "        python -m eliczydlo ksiegi rozrachunki domknij "
                f"--od {od.isoformat()} --do {do.isoformat()}"
            ),
        )
        for pozycja in uslugi_ksiegi.pozycje_wyciagu_bez_rozliczenia(
            conn, od=od, do=do
        )
    ]


def _problemy_ksiag(
    conn: sqlite3.Connection,
    okres: str,
    okres_obrotowy: ksiegi_model.OkresObrotowy | None,
) -> list[Problem]:
    """Krok 3 toru ksiąg — trzy kontrole bilansowe plus dekrety robocze.

    Wzorzec: `_problemy_bank` — czysty odczyt, budowa listy, żadnej
    mutacji. Cztery źródła, każde z własnym kodem problemu:

    1. **Brak okresu obrotowego** (`kod="brak_okresu_obrotowego"`).
       Miesiąc poza wszystkimi okresami nie ma czego domykać ani z czego
       liczyć zaliczki CIT. To jest ZDANIE, nie pusta lista: pusta lista
       wygląda jak „nic do zrobienia".
    2. **Dekret roboczy niezatwierdzony** (`kod="dekret_roboczy"`) —
       wymaganie. Blokuje ZAMKNIĘCIE i WYSYŁKĘ, symetrycznie do
       toru KPiR, który blokuje wysyłkę niekompletną fakturą: dekret
       niezatwierdzony znaczy, że księgi jeszcze nie widzą operacji,
       którą deklaracja mogłaby wykazać. Blokada jest ODWRACALNA —
       zatwierdzenie dekretu ją zdejmuje — i dlatego nieobchodzalna.
    3. **Obroty Wn = Ma i salda Wn = Ma** (`kod="obroty_niezgodne"`).
       Blokuje jedno i drugie: księga, w której suma Wn nie równa się
       sumie Ma, nie jest księgą, a kwoty deklaracji z niej wziętej nie
       są niczyimi kwotami.
    4. **Zgodność rozrachunków z księgą** (`kod=
       "rozrachunki_niezgodne_z_ksiega"`). Blokuje zamknięcie, NIE
       wysyłkę: różnica siedzi na koncie rozrachunkowym, którego JPK_V7M
       nie czyta — deklarację czyta się z rejestrów VAT.

    Kontroli `sprawdz` ta funkcja NIE woła: `uslugi.ksiegi
    .obroty_i_salda` i `zgodnosc_rozrachunkow_z_ksiega` oddają wynik
    razem z metodą właśnie po to, żeby wołający mógł niezgodność
    POKAZAĆ zamiast przerwać pracę wyjątkiem. Tu chodzi o pokazanie."""
    if okres_obrotowy is None:
        return [
            Problem(
                kod="brak_okresu_obrotowego",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=okres,
                opis=(
                    f"Miesiąc {okres} nie należy do żadnego okresu obrotowego "
                    "— księgi rachunkowe prowadzi się w okresie, nie w miesiącu "
                    "kalendarzowym"
                ),
                etykieta_akcji="Otwórz okres",
                cel_nawigacji="Księgi",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    "otwórz okres obrotowy obejmujący ten miesiąc:\n"
                    "        python -m eliczydlo ksiegi okres otworz "
                    "--nazwa NAZWA --od RRRR-MM-DD --do RRRR-MM-DD"
                ),
            )
        ]

    problemy: list[Problem] = []
    _, ostatni = _granice_miesiaca(okres)
    na_dzien = min(ostatni, okres_obrotowy.data_do)

    for dekret in _dekrety_miesiaca(conn, okres, okres_obrotowy):
        if str(dekret["status"]) != "roboczy":
            continue
        problemy.append(
            Problem(
                kod="dekret_roboczy",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=f"dekret {dekret['numer']}",
                opis=(
                    f"Dekret {dekret['numer']} z {dekret['data_operacji']} "
                    f"({dekret['opis']}) jest ROBOCZY — księgi go jeszcze nie "
                    "widzą, więc deklaracja nie ma prawa go wykazać"
                ),
                etykieta_akcji="Zatwierdź dekret",
                cel_nawigacji="Dziennik",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    "zatwierdź dekret — dopiero zatwierdzenie wprowadza go do "
                    "ksiąg (`uslugi.ksiegi.zatwierdz_dekret`; dekrety zakładane "
                    "przez `ksiegi dekret ksieguj`, `ksiegi dekret sprzedaz` i "
                    "`ksiegi dekret zakup` powstają od razu zatwierdzone, więc "
                    "roboczy w bazie znaczy dekret zapisany osobno). Jeżeli "
                    "dekret jest błędny, usuń przyczynę zamiast go zatwierdzać "
                    "— zatwierdzonego nie da się już wycofać inaczej niż "
                    "stornem (`ksiegi dekret storno`)."
                ),
            )
        )

    zestawienie = uslugi_ksiegi.obroty_i_salda(
        conn, okres_id=okres_obrotowy.id, na_dzien=na_dzien
    )
    if not zestawienie.zgadza_sie:
        problemy.append(
            Problem(
                kod="obroty_niezgodne",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=okres_obrotowy.nazwa,
                opis=(
                    "Zestawienie obrotów i sald nie domyka się na "
                    f"{na_dzien.isoformat()}: bilans otwarcia "
                    f"{formatuj_kwote(zestawienie.suma_bo_wn)} / "
                    f"{formatuj_kwote(zestawienie.suma_bo_ma)}, obroty "
                    f"{formatuj_kwote(zestawienie.suma_obrotow_wn)} / "
                    f"{formatuj_kwote(zestawienie.suma_obrotow_ma)}, salda "
                    f"{formatuj_kwote(zestawienie.suma_sald_wn)} / "
                    f"{formatuj_kwote(zestawienie.suma_sald_ma)} (Wn / Ma)"
                ),
                etykieta_akcji="Pokaż obroty",
                cel_nawigacji="Księgi",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    "obejrzyj zestawienie i znajdź stronę, która nie ma pary "
                    "— każdy zatwierdzony dekret ma sumę Wn równą sumie Ma, "
                    "więc różnica znaczy kwotę wprowadzoną do ksiąg z "
                    "pominięciem zatwierdzenia dekretu:\n"
                    f"        python -m eliczydlo ksiegi obroty --okres "
                    f"{okres_obrotowy.id} --na-dzien {na_dzien.isoformat()}"
                ),
            )
        )

    zgodnosc = uslugi_ksiegi.zgodnosc_rozrachunkow_z_ksiega(conn, na_dzien=na_dzien)
    if not zgodnosc.zgodne:
        problemy.append(
            Problem(
                kod="rozrachunki_niezgodne_z_ksiega",
                krok=3,
                priorytet="Średni",
                numer_dokumentu=zgodnosc.konto_numer,
                opis=(
                    f"Rozrachunki nie schodzą się z księgą na koncie "
                    f"{zgodnosc.konto_numer} dnia {na_dzien.isoformat()}: saldo "
                    f"konta {formatuj_kwote(zgodnosc.saldo_ksiegi)} zł, suma "
                    f"otwartych rozrachunków "
                    f"{formatuj_kwote(zgodnosc.suma_rozrachunkow)} zł, różnica "
                    f"{formatuj_kwote(zgodnosc.roznica)} zł"
                ),
                etykieta_akcji="Pokaż rozrachunki",
                cel_nawigacji="Bank",
                blokuje_zamkniecie=True,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    "ta różnica jest kwotą zaksięgowaną na koncie "
                    "rozrachunkowym, do której żaden rozrachunek się nie "
                    "przyznaje — najczęściej nadpłatą jeszcze "
                    "nierozdysponowaną albo dekretem, przy którym zapomniano "
                    "otworzyć rozrachunku. Obejrzyj zapisy tego konta:\n"
                    f"        python -m eliczydlo ksiegi ksiega --okres "
                    f"{okres_obrotowy.id} --konto {zgodnosc.konto_numer} "
                    f"--na-dzien {na_dzien.isoformat()}"
                ),
            )
        )

    return problemy


def _problemy_kontrola(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, rok: int
) -> list[Problem]:
    """Krok 3 — jakość tego, co JUŻ jest w księdze.

    Rozdział z krokiem 1 idzie za makietami: kafel „Kompletność
    dokumentów" (krok 1) pyta, czy dowód w ogóle wszedł; kafle „VAT i
    KPiR" oraz „Daty, NIP i kwoty" (krok 3) pytają, czy to, co weszło,
    ma komplet odpowiedników po drugiej stronie.

    Wybór gałęzi po `cfg.rodzaj_ksiegi`:
    tor ksiąg rachunkowych pyta o aktywny DEKRET zamiast
    wpisu KPiR — `uslugi.ksiegi_dokumenty.niezaksiegowane_w_ksiegach`.

    ## Co dokłada 

    Trzy rzeczy, wszystkie po tej samej stronie gałęzi:

    1. **Treść problemu.** `FakturaNiezaksiegowana.czego_brakuje` mówi
       „wpisu w KPiR" także wtedy, gdy przyszła z toru ksiąg — typ jest
       współdzielony, a ostrzega wprost, że wołający NIE powinien brać
       tego napisu do komunikatu. Spółka dostaje więc własne zdanie
       („bez aktywnego dekretu") i własną podpowiedź naprawy.
    2. **Podpowiedź naprawy.** `kpir zaksieguj przychod` odmówi spółce
       — bez tej gałęzi
       ekran spółki odsyłałby do polecenia kończącego się odmową. To jest
       druga z dwóch podpowiedzi KPiR-owych procesu; pierwsza siedzi
       w kroku 1 (`_problemy_dokumenty`).
    3. **Kontrole bilansowe i dekrety robocze** — `_problemy_ksiag`
       niżej. Tor KPiR nie ma czego tam sprawdzać: nie ma dekretów, nie
       ma kont i nie ma rozrachunków."""
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    problemy: list[Problem] = []

    faktury_bez_wpisu = (
        uslugi_ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)
        if ksiegi_handlowe
        else uslugi_faktury.niezaksiegowane(conn)
    )
    for faktura in faktury_bez_wpisu:
        # `miesiac is None` znaczy „faktura bez daty wystawienia" — kolumna
        # jest NULLowalna (migracja 0004), a `uslugi.faktury.niezaksiegowane`
        # celowo takiej faktury nie wyrzuca z listy. Traktujemy ja tak samo
        # jak `_nalezy_do_okresu` traktuje pusta date: NALEZY DO KAZDEGO
        # OKRESU. Samo `!=` odsialoby ja ze wszystkich miesiecy naraz, czyli
        # zniknelaby po cichu dokladnie ta faktura, ktora wyszla do KSeF i o
        # ktorej nie wiadomo, gdzie ja zaksiegowac.
        if faktura.miesiac is not None and faktura.miesiac != okres:
            continue
        problemy.append(
            Problem(
                kod="faktura_sprzedazy_niekompletna",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=faktura.numer,
                opis=(
                    "Faktura sprzedaży bez aktywnego dekretu w dzienniku"
                    if ksiegi_handlowe
                    else f"Faktura sprzedaży bez {faktura.czego_brakuje}"
                ),
                etykieta_akcji="Uzupełnij",
                cel_nawigacji="Faktury sprzedaży",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    (
                        f"zadekretuj fakturę {faktura.numer} w dzienniku — "
                        "dekret wiąże ją z księgami i zdejmuje tę blokadę:\n"
                        "        python -m eliczydlo ksiegi dekret sprzedaz "
                        f"--faktura-id {faktura.faktura_id} "
                        "--konto-przychodu KONTO --termin RRRR-MM-DD"
                    )
                    if ksiegi_handlowe
                    else (
                        f"uzupełnij brak przy fakturze {faktura.numer} — "
                        "`python -m eliczydlo kpir zaksieguj przychod "
                        f"--faktura-id {faktura.faktura_id} ...` wpisuje ją do "
                        "księgi POWIĄZANĄ z tą fakturą (bez --faktura-id "
                        "wpis powstaje osierocony i ten komunikat wraca)"
                    )
                ),
            )
        )

    for zakup in ksef_widok.faktury_zakupu_roku(conn, rok):
        if zakup.data_wystawienia[:7] != okres or zakup.status_walidacji_xsd != "blad":
            continue
        problemy.append(
            Problem(
                kod="zakup_kwarantanna_xsd",
                krok=3,
                priorytet="Średni",
                numer_dokumentu=zakup.numer_faktury,
                # Kwarantanna nie blokuje: faktura, która nie przeszła XSD,
                # NIE weszła do księgi, więc księga jest o nią spójna.
                # Blokowanie zamknięcia zmuszałoby do zaksięgowania dowodu
                # wadliwego albo do wiecznie otwartego miesiąca.
                opis="Faktura zakupu w kwarantannie — błąd walidacji XSD",
                etykieta_akcji="Obejrzyj",
                cel_nawigacji="Faktury zakupu",
                blokuje_zamkniecie=False,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    f"obejrzyj {zakup.sciezka_xml} i poproś wystawcę o poprawny "
                    "dokument — faktura wadliwa nie wchodzi do księgi"
                ),
            )
        )

    if ksiegi_handlowe:
        problemy.extend(
            _problemy_ksiag(conn, okres, _okres_obrotowy_miesiaca(conn, okres))
        )

    return problemy


def _problemy_wysylki(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 5 — próby wysyłki, które wyszły i nie wróciły.

    Blokują ZAMKNIĘCIE, nie wysyłkę. Program nie wie, czy dokument jest u
    odbiorcy; zapieczętowanie miesiąca utrwaliłoby tę niewiedzę na stałe.
    Wysyłki nie blokują, bo przed powtórną wysyłką broni już
    `uslugi.jpk.NierozstrzygnietaWysylkaJPKError` — druga bramka na ten
    sam warunek dawałaby dwa różne komunikaty o jednej rzeczy."""
    problemy: list[Problem] = []

    for proba in uslugi_ksef.otwarte_proby(conn):
        data_wystawienia: str | None = proba["data_wystawienia"]
        if not _nalezy_do_okresu(data_wystawienia, okres):
            continue
        problemy.append(
            Problem(
                kod="ksef_otwarta_proba",
                krok=5,
                priorytet="Wysoki",
                numer_dokumentu=str(proba["numer"]),
                opis=(
                    "Nierozstrzygnięta próba wysyłki do KSeF — nie wiadomo, czy "
                    "faktura jest w KSeF"
                    if data_wystawienia
                    else (
                        "Nierozstrzygnięta próba wysyłki do KSeF przy fakturze BEZ "
                        "DATY WYSTAWIENIA — nie wiadomo ani czy faktura jest w KSeF, "
                        "ani którego miesiąca dotyczy"
                    )
                ),
                etykieta_akcji="Rozstrzygnij",
                cel_nawigacji="Wysyłki",
                blokuje_zamkniecie=True,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    "python -m eliczydlo ksef rozstrzygnij --proba "
                    f"{proba['proba_id']}\n"
                    "    (gdy KSeF nie odpowiada: `ksef rozstrzygnij-recznie`; "
                    "wszystkie otwarte próby wypisuje `ksef proby`)"
                ),
            )
        )

    if uslugi_jpk.nierozstrzygnieta_proba(conn, okres, "prod") is not None:
        problemy.append(
            Problem(
                kod="jpk_otwarta_proba",
                krok=5,
                priorytet="Wysoki",
                numer_dokumentu=f"JPK_V7M {okres}",
                opis=(
                    "Nierozstrzygnięta próba wysyłki JPK_V7M — nie wiadomo, czy "
                    "deklaracja jest w urzędzie"
                ),
                etykieta_akcji="Rozstrzygnij",
                cel_nawigacji="Wysyłki",
                blokuje_zamkniecie=True,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    "sprawdź stan wysyłki po stronie urzędu i zapisz wynik, "
                    f"zanim zamkniesz {okres}"
                ),
            )
        )

    return problemy


def _status_z_problemow(problemy: list[Problem]) -> Status:
    return "Zakończone" if not problemy else "Wymaga uwagi"


def _krok(
    numer: int, status: Status, problemy: list[Problem], powod_blokady: str = ""
) -> StanKroku:
    return StanKroku(
        numer=numer,
        nazwa=NAZWY_KROKOW[numer - 1],
        status=status,
        powod_blokady=powod_blokady,
        problemy=tuple(problemy),
    )



def _stan_kroku_wyliczen_ksiegi(
    conn: sqlite3.Connection,
    okres: str,
    okres_obrotowy: ksiegi_model.OkresObrotowy | None,
) -> tuple[Status, str]:
    """Krok 4 toru ksiąg — czy DA SIĘ policzyć zaliczkę CIT.

    Status bierze się z WYNIKU `_zaliczka_cit_lub_powod`, czyli z tej
    samej funkcji, którą liczy się karta „Zaliczka CIT" kroku 4, a nie z
    osobnego sprawdzenia przesłanek. Do stały tu
    dwa niezależne tory rozumowania nad jednym pytaniem: krok stwierdzał
    „Zakończone", bo okres i kartoteka ISTNIEJĄ, a karta pokazywała
    kwotę albo myślnik na podstawie wyliczenia. Status ma świadczyć o
    dowodzie, nie o przesłankach dowodu.

    Uczciwie o zakresie tej zmiany: rozjazd obu torów jest DZIŚ
    nieosiągalny i zostało to sprawdzone, a nie założone. Obie drogi
    pytają o kartotekę tego samego dnia (`min(koniec miesiąca, okres
    .data_do)`), a `DzienPozaOkresemError` — uznany za
    szczelinę — nie zachodzi dla okresu wybranego przez
    `_okres_obrotowy_miesiaca`, bo ta funkcja bierze okres zawierający
    ostatni albo pierwszy dzień miesiąca, więc przycięty `na_dzien` leży
    w jego granicach zawsze. Zmianą jest to, że rozjazd przestał być
    możliwy Z KONSTRUKCJI, a nie przez zbieg okoliczności w dwóch
    kopiach warunku.

    Brak okresu obrotowego zostaje osobnym, pierwszym warunkiem: to
    jedyny brak, którego zdanie ma wskazać `ksiegi okres otworz`, a nie
    ekran podatkowy.

    ## Co to kosztuje i czym NIE grozi

    `_zaliczka_cit_lub_powod` liczy dochód narastająco, więc krok 4 toru
    ksiąg płaci tu za odczyt dziennika — inaczej niż tor KPiR, którego
    krok 4 pyta wyłącznie o przesłanki. Cena jest świadoma: `stan_
    miesiaca` nadal NIE NIESIE kwot (jego model ich nie ma), a status
    stwierdzający „Zakończone" nad kartą pokazującą „—" jest gorszy niż
    jeden odczyt więcej.

    Nowego trybu awarii to nie dodaje i zostało sprawdzone, a nie
    założone: obie reguły stawki CIT w `podatki.rejestr_regul` mają
    `obowiazuje_do=None` (od 2004 i od 2019), więc `rejestr_regul
    .wartosc` nie ma jak podnieść tu `BrakRegulyError` — inaczej niż na
    torze PIT, gdzie stawki kończą się z rokiem i `_kwoty_zamkniecia`
    musi łapać `BrakStawekDlaRokuError`."""
    if okres_obrotowy is None:
        return (
            "Zablokowane",
            f"Miesiąc {okres} nie należy do żadnego okresu obrotowego — nie ma "
            "okresu, za który liczyłaby się zaliczka CIT narastająco. Otwórz "
            "okres: `ksiegi okres otworz`.",
        )
    zaliczka_cit, powod = _zaliczka_cit_lub_powod(conn, okres)
    if zaliczka_cit is None:
        return "Zablokowane", powod
    if not _dekrety_miesiaca(conn, okres, okres_obrotowy):
        return (
            "Oczekuje",
            f"Brak dekretów w {okres} — nie ma z czego wyliczyć zaliczki CIT.",
        )
    return "Zakończone", ""


def stan_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> StanRozliczenia:
    """Liczy stan siedmiu kroków procesu dla `okres` ('RRRR-MM').

    Czysty ODCZYT — nie przyjmuje `Kontekst`, nie wchodzi w `operacja`,
    nie zostawia wpisu w dzienniku. Wołana przy każdym otwarciu każdego z
    pięciu ekranów procesu (makiety `28`–`32`) i przez obie walidacje
    niżej, więc jest jedynym miejscem, gdzie reguła statusu istnieje.

    Kwoty NIE wchodzą do tego modelu. Pasek kroków mówi „czy", nie „ile";
    kwoty ekran `29` bierze z `uslugi.podatki.dane_zaliczki`. Policzenie
    ich tutaj kazałoby każdemu z pięciu ekranów płacić za pełne
    wyliczenie narastające tylko po to, żeby narysować chevrony.

    ## Jedno wejście, rozgałęzienie w środku

    Ta funkcja odpowiada OBU formom prawnym i to nie jest wygoda, tylko
    jedyny kształt zgodny z regułą twardą 4. Gdyby istniały dwie funkcje
    (`stan_miesiaca_kpir` i `stan_miesiaca_ksiegi_handlowe`), wyboru
    między nimi musiałby dokonać wołający — czyli okno, i to byłoby
    dokładnie „okno liczy samo". Wzorzec powtórzony za `jpk/v7m.py:399
    -424`: jedna funkcja, jeden odczyt formy prawnej, dwie gałęzie.

    Co się rozgałęzia i dlaczego akurat to:

    * **zamknięcie** (`zamkniety`) — spółka pieczętuje OKRES OBROTOWY
      (`uslugi.ksiegi.zamknij_okres`, migracja 0036), nie miesiąc. Ustawa
      o rachunkowości zna zamknięcie ksiąg za rok obrotowy (art. 12 ust.
      2) i nie zna zamknięcia miesiąca. Miesiąc domyka się MIĘKKO i
      zostawia ślad — `domknij_miesiac` niżej.
    * **krok 2** — dochodzi pozycja wyciągu bez rozliczonego rozrachunku.
    * **krok 4** — zamiast stawek PIT i wpisów KPiR pyta o okres
      obrotowy, kartotekę podatkową spółki i dekrety miesiąca.
    * **krok 6** — `wplaty.RODZAJE_TORU_CIT` zamiast `RODZAJE_TORU_PIT`.
      Spółka nie płaci zaliczki PIT ani składki zdrowotnej przedsiębiorcy;
      pytanie o nie dawałoby krok 6 na zawsze „Oczekuje".
    * **krok 7** — treść odmowy mówi o okresie obrotowym.

    Kroki 1, 3 i 5 rozgałęziają się u siebie (`_problemy_dokumenty`,
    `_problemy_kontrola`, `_problemy_wysylki` — ten ostatni wcale, bo
    próby wysyłki KSeF nie zależą od rodzaju księgi)."""
    rok = int(okres[:4])
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    okres_obrotowy = (
        _okres_obrotowy_miesiaca(conn, okres) if ksiegi_handlowe else None
    )
    if ksiegi_handlowe:
        zamkniety = okres_obrotowy is not None and okres_obrotowy.status == "zamkniety"
    else:
        zamkniety = kpir_zamkniecie.czy_zamkniety(conn, okres)
    poza_zakresem = okres < cfg.data_rozpoczecia.strftime("%Y-%m")

    problemy_1 = _problemy_dokumenty(cfg, conn, okres, rok)
    problemy_2 = _problemy_bank(conn, okres)
    if ksiegi_handlowe:
        problemy_2 = problemy_2 + _problemy_rozrachunkow(conn, okres)
    problemy_3 = _problemy_kontrola(cfg, conn, okres, rok)
    problemy_5 = _problemy_wysylki(conn, okres)

    # Krok 3 melduje „Zakończone" po prostu wtedy, gdy nie ma problemów.
    # Sprawdzenie duplikatów okresu robi `uslugi.dokumenty
    # .nierozstrzygniete_duplikaty_okresu`, a wynik wchodzi do kroku 1
    # (dowód, który mógł wejść dwa razy, jest sprawą kompletności
    # dokumentów, nie kontroli tego, co już w księdze siedzi).
    status_3: Status = _status_z_problemow(problemy_3)

    # Krok 4 — wyliczenia. Sprawdzane jest „czy DA SIĘ policzyć", nie
    # wynik. Brak modułu stawek na rok to stan 9 makiety `29`: karty
    # pokazują „—", NIGDY 0,00 zł, i program odmawia zamiast podstawić
    # wartość zastępczą.
    #
    # Tor ksiąg pyta o co innego, bo o co innego mu chodzi: nie o stawki
    # PIT i wpisy KPiR, tylko o okres obrotowy, kartotekę podatkową spółki
    # (bez niej nie wiadomo, czy stawka CIT to 9% czy 19% — `podatki.cit
    # .ProfilCitNieustalonyError`) i o dekrety miesiąca.
    status_4: Status
    powod_4: str
    if ksiegi_handlowe:
        status_4, powod_4 = _stan_kroku_wyliczen_ksiegi(conn, okres, okres_obrotowy)
    elif not stawki.czy_dostepne(rok):
        status_4 = "Zablokowane"
        powod_4 = (
            f"Brak zakodowanych stawek podatkowych dla {rok} r. — program odmawia "
            "wyliczenia zamiast podstawić wartość zastępczą."
        )
    elif okres not in kpir_widok.miesiace_dostepne(conn, rok):
        status_4 = "Oczekuje"
        powod_4 = f"Brak wpisów KPiR w {okres} — nie ma z czego wyliczyć zaliczki."
    else:
        status_4 = "Zakończone"
        powod_4 = ""

    # Krok 5 — makieta `30` rysuje go jako „Zablokowane", gdy problemy
    # wcześniejszych kroków czynią księgę niekompletną.
    blokujace_wysylke = [p for p in problemy_1 + problemy_2 + problemy_3 if p.blokuje_wysylke]
    if blokujace_wysylke:
        status_5: Status = "Zablokowane"
        powod_5 = (
            f"Wysyłki zablokowane przez "
            f"{_liczebnik(len(blokujace_wysylke), 'problem', 'problemy', 'problemów')} "
            "wcześniejszych kroków."
        )
    else:
        status_5 = _status_z_problemow(problemy_5)
        powod_5 = ""

    # Krok 6 — płatności. NIGDY nie blokuje niczego. Decyzja kontraktu
    # (makieta `31`, stan 7): *„to nie jest blokada wynikająca z przepisu.
    # Wpłata podatku jest faktem gospodarczym, wolno jej dokonać i
    # zarejestrować przed złożeniem deklaracji"*. Migracja 0013 mówi to
    # samo o tabeli: `wplata` jest rejestrem pomocniczym OBOK księgi.
    #
    # `RODZAJE_TORU_*`, nie `RODZAJE` (komplet): ten drugi zawiera od
    # migracji 0037 także `zaliczka_cit`, więc pytanie nim trzymałoby krok
    # 6 jednoosobowej działalności na „Oczekuje" na zawsze — za wpłatę
    # podatku, którego ona nie płaci. To jest pierwszy konsument
    # `RODZAJE_TORU_CIT` (`podatki/wplaty.py:100`), wcześniej stałej
    # bez ani jednego wołającego.
    rodzaje_toru = (
        wplaty.RODZAJE_TORU_CIT if ksiegi_handlowe else wplaty.RODZAJE_TORU_PIT
    )
    zaplacone = {w.rodzaj for w in wplaty.lista(conn, rok=rok) if w.okres == okres}
    status_6: Status = "Zakończone" if set(rodzaje_toru) <= zaplacone else "Oczekuje"

    problemy = tuple(problemy_1 + problemy_2 + problemy_3 + problemy_5)
    blokujace_zamkniecie = tuple(p for p in problemy if p.blokuje_zamkniecie)

    czynnosc = "domknięcie" if ksiegi_handlowe else "zamknięcie"
    if zamkniety:
        status_7: Status = "Zakończone"
        mozna_zamknac = False
        powod_odmowy = (
            (
                f"Okres obrotowy {okres_obrotowy.nazwa} "
                f"({okres_obrotowy.data_od.isoformat()}–"
                f"{okres_obrotowy.data_do.isoformat()}) jest zamknięty pieczęcią "
                f"— miesiąc {okres} należy do ksiąg już zapieczętowanych."
            )
            if ksiegi_handlowe and okres_obrotowy is not None
            else f"Miesiąc {okres} jest już zamknięty."
        )
    elif poza_zakresem:
        status_7 = "Oczekuje"
        mozna_zamknac = False
        powod_odmowy = (
            f"Miesiąc poza zakresem prowadzonej księgi — rozliczenie zaczyna się od "
            f"{cfg.data_rozpoczecia.isoformat()}."
        )
    elif blokujace_zamkniecie:
        status_7 = "Zablokowane"
        mozna_zamknac = False
        powod_odmowy = (
            f"{_liczebnik(len(blokujace_zamkniecie), 'warunek', 'warunki', 'warunków')} "
            f"niespełnion{'y' if len(blokujace_zamkniecie) == 1 else 'e'} — rozwiąż "
            f"problemy z listy kontrolnej przed {czynnosc}m miesiąca."
        )
    elif ksiegi_handlowe and _domkniecie_miekkie_ts(conn, okres):
        # Miękkie domknięcie NIE jest pieczęcią: `mozna_zamknac`
        # zostaje prawdą, bo dopisanie dekretu do tego miesiąca dalej jest
        # dozwolone, a powtórne domknięcie dopisuje kolejny ślad. Status
        # „Zakończone" mówi o CZYNNOŚCI, która się odbyła, nie o zamku.
        status_7 = "Zakończone"
        mozna_zamknac = True
        powod_odmowy = ""
    else:
        status_7 = "Oczekuje"
        mozna_zamknac = True
        powod_odmowy = ""

    kroki = (
        _krok(1, _status_z_problemow(problemy_1), problemy_1),
        _krok(2, _status_z_problemow(problemy_2), problemy_2),
        _krok(3, status_3, problemy_3),
        _krok(4, status_4, [], powod_4),
        _krok(5, status_5, problemy_5, powod_5),
        _krok(6, status_6, []),
        _krok(7, status_7, [], powod_odmowy),
    )

    return StanRozliczenia(
        okres=okres,
        kroki=kroki,
        problemy=problemy,
        braki_konfiguracji=_blokady_uzytkownika(cfg),
        # Pusto: wszystkie sprawdzenia są wykonywane. Pole ZOSTAJE — kontrakt ekranu `18`,
        # stan 5, mówi, że krok bez wykonanego sprawdzenia ma pokazywać
        # „Nieznane", więc kolejna luka musi mieć gdzie się zgłosić.
        niedostepne_sprawdzenia=(),
        zamkniety=zamkniety,
        poza_zakresem_ksiegi=poza_zakresem,
        mozna_zamknac=mozna_zamknac,
        powod_odmowy_zamkniecia=powod_odmowy,
    )


def waliduj_gotowosc_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    mimo_ostrzezen: bool = False,
    uzasadnienie: str | None = None,
) -> tuple[Problem, ...]:
    """Odmawia zamknięcia miesiąca, którego księga jest niekompletna.
    Zwraca blokady OBCHODZONE — do zapisania w dzienniku przez wołającego.

    Miejsce wywołania: WEWNĄTRZ `uslugi.kpir.zamknij_miesiac_i_eksportuj`,
    w tej samej transakcji co pieczęć — nie tylko w ekranie. Ekran
    wywołuje ją dodatkowo, żeby wyszarzyć przycisk z powodem zamiast
    pokazać wyjątek po kliknięciu, ale gdyby był jedynym miejscem,
    warunek byłby regułą księgową w widgecie i nie obowiązywałby wiersza
    poleceń.

    ## Dlaczego to jest JEDNA brama, a nie dwie

    Dwa częściowo pokrywające się walidatory przed zamknięciem miesiąca
    (ten i `uslugi.kpir.odmow_gdy_niepewny`) dawałyby ten sam stan w dwóch
    różnych komunikatach, zależnie od tego, który zdążył pierwszy, a furtka
    drugiego byłaby nieosiągalna, bo pierwszy rzucałby wcześniej. Ta brama
    ma wszystko, czego tamta nie miała: duplikaty, podział na blokady
    obchodzalne i nie, oraz furtkę.

    ## Furtka: co wolno obejść i za jaką cenę

    Obejść wolno WYŁĄCZNIE blokady `obchodzalna=True` — te, o których
    program czegoś podejrzewa i nie ma gdzie zapisać „obejrzałem, w
    porządku". Blokada nieobchodzalna zostaje nieprzepuszczalna nawet
    przy `mimo_ostrzezen=True`: tam program nie podejrzewa, tylko WIE, że
    nie wie, i ma polecenie, które to rozstrzyga. Druga furtka na ten sam
    warunek przepuściłaby miesiąc BEZ zapisania, jaki był stan faktury w
    KSeF — a ta wiedza ma trafić do `proba_wysylki_ksef`, gdzie jej
    szukają wszyscy, nie do notatki przy zamknięciu.

    Obejście wymaga uzasadnienia, bo bez niego ślad w dzienniku mówi
    tylko „zamknięto wbrew ostrzeżeniu" i nie da się z niego odtworzyć,
    co właściciel wtedy sprawdził.

    Sama funkcja jest CICHA — nic nie zapisuje, także przy obejściu.
    Ślad w dzienniku zostawia wołający (`uslugi.kpir
    ._zapisz_obejscie_blokad`), w tej samej transakcji co pieczęć: albo
    zamknięcie i notatka „wbrew czemu" są w księdze razem, albo nie ma
    żadnego z nich. Gdyby pisała sama, byłaby operacją mutującą i ekran
    nie mógłby jej zawołać, żeby wyszarzyć przycisk."""
    blokujace = tuple(
        p for p in stan_miesiaca(cfg, conn, okres).problemy if p.blokuje_zamkniecie
    )
    if not blokujace:
        return ()

    nieobchodzalne = tuple(p for p in blokujace if not p.obchodzalna)
    if nieobchodzalne or not mimo_ostrzezen:
        if nieobchodzalne:
            ogon = (
                "Zamknięcie pieczętuje treść księgi; miesiąc zamknięty z brakiem "
                "wymagałby storna, nie poprawki. Tych powodów nie da się pominąć "
                "— każdy ma czynność albo polecenie, które go zdejmuje."
            )
        else:
            ogon = (
                "To są sygnały miękkie — program coś podejrzewa i nie ma gdzie "
                "zapisać „obejrzałem, w porządku”. Jeżeli wiesz, że to nie są "
                "duplikaty, powtórz polecenie z `--mimo-ostrzezen "
                '--uzasadnienie "co sprawdziłem"` — zamknięcie zapisze w '
                "dzienniku, wbrew czemu poszło."
            )
        raise MiesiacNiegotowyError(okres, blokujace, ogon)

    if not (uzasadnienie or "").strip():
        raise MiesiacNiegotowyError(
            okres,
            blokujace,
            f"Zamknięcie miesiąca {okres} wbrew ostrzeżeniom wymaga uzasadnienia "
            "— bez niego ślad w dzienniku nie mówi, co sprawdziłeś. Dopisz "
            '`--uzasadnienie "..."`.',
        )
    return blokujace


def waliduj_gotowosc_wysylki(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> None:
    """Odmawia wysyłki deklaracji za miesiąc o niekompletnej księdze.

    Miejsce wywołania: WEWNĄTRZ `uslugi.jpk.wyslij_v7m_i_zapisz`, w
    krótkiej transakcji przed zapisem `proba_wysylki_jpk` — czyli zanim
    cokolwiek poleci do urzędu.

    Sygnatura odbiega od, gdzie stoi
    `waliduj_gotowosc_wysylki(conn, okres)` bez `cfg`. Dokument podaje
    obok `waliduj_gotowosc_miesiaca(cfg, conn, okres)` Z `cfg`, a obie
    czytają ten sam `stan_miesiaca`, który `cfg` potrzebuje (zakres
    księgi, braki konfiguracji). Dwie różne sygnatury na jedną parę
    bliźniaczych bram byłyby pułapką przy czytaniu; wołający
    (`wyslij_v7m_i_zapisz`) i tak `cfg` ma."""
    blokujace = tuple(p for p in stan_miesiaca(cfg, conn, okres).problemy if p.blokuje_wysylke)
    if blokujace:
        raise WysylkaZablokowanaError(okres, blokujace)


def waliduj_gotowosc_roku(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> None:
    """Odmawia zamknięcia roku, w którego miesiącach zostało coś, czego
    program nie umie potwierdzić.

    Miejsce wywołania: WEWNĄTRZ `uslugi.kpir.zamknij_rok_i_eksportuj`, w
    tej samej transakcji co pieczęć roczna.

    ## Dlaczego bramka miesięczna tu nie wystarcza

    `kpir.zamkniecie_roku.waliduj_kompletnosc_roku` wymaga wszystkich
    miesięcy zamkniętych, więc bramkę miesięczną rok dziedziczy —
    ale TYLKO w chwili zamykania każdego miesiąca. Zmierzone: próba
    wysyłki otwarta PO zapieczętowaniu miesiąca nie jest już pytana przez
    nikogo i rok zamyka się nad nią bez słowa. Pieczęć roczna jest
    nieodwracalna tak samo jak miesięczna, więc pytanie musi paść jeszcze
    raz, tuż przed nią.

    ## Dlaczego tylko blokady NIEOBCHODZALNE

    Blokada obchodzalna (miękki duplikat) została już raz rozstrzygnięta
    przez właściciela przy zamykaniu miesiąca i ślad tego rozstrzygnięcia
    leży w dzienniku. Program nie ma gdzie zapisać „obejrzane, w
    porządku", więc ten sam duplikat siedzi w bazie dalej — pytanie o
    niego drugi raz przy zamknięciu roku byłoby blokadą NIE DO ZDJĘCIA:
    miesiąc już zamknięty, więc powiązać wersji nie sposób, a drugiej
    furtki rok nie dostaje. Rok pyta więc wyłącznie o to, czego program
    nie wie, a co da się rozstrzygnąć poleceniem.

    Miesiące spoza zakresu prowadzonej księgi są pomijane — tam nie ma
    czego pilnować, a `stan_miesiaca` sam je tak oznacza.

    ## Który zbiór miesięcy

    Tor KPiR pyta o dwanaście miesięcy roku kalendarzowego, bo rok
    podatkowy osoby fizycznej jest rokiem kalendarzowym i inny być nie
    może. Tor ksiąg pyta o miesiące OKRESU OBROTOWEGO — tego, który
    obejmuje `rok` — bo rok podatkowy spółki mieszka w `okres_obrotowy
    .data_od`/`data_do` (migracja 0033) i wolno mu być dłuższy niż
    dwanaście miesięcy. Brak okresu jest odmową
    (`BrakOkresuObrotowegoError`), nie cichym powrotem do kalendarza."""
    if _prowadzi_ksiegi(cfg):
        okres_obrotowy = ksiegi_model.okres_dla_daty(
            conn, date(rok, 12, 31)
        ) or ksiegi_model.okres_dla_daty(conn, date(rok, 1, 1))
        if okres_obrotowy is None:
            raise BrakOkresuObrotowegoError(rok)
        miesiace = _miesiace_okresu_obrotowego(okres_obrotowy)
    else:
        miesiace = [f"{rok}-{numer:02d}" for numer in range(1, 13)]

    wg_miesiaca: dict[str, tuple[Problem, ...]] = {}
    for okres in miesiace:
        stan = stan_miesiaca(cfg, conn, okres)
        if stan.poza_zakresem_ksiegi:
            continue
        blokujace = tuple(
            p for p in stan.problemy if p.blokuje_zamkniecie and not p.obchodzalna
        )
        if blokujace:
            wg_miesiaca[okres] = blokujace

    if wg_miesiaca:
        raise RokNiegotowyError(rok, wg_miesiaca)


class BrakOkresuObrotowegoError(KonfiguracjaError):
    """Rok, o który pyta brama, nie ma w bazie okresu obrotowego.

    Odmowa, nie podstawienie kalendarza. Wymaganie rokiem spółki
    jest OKRES OBROTOWY (`okres_obrotowy.data_od`–`data_do`, migracja
    0033), a nie dwanaście miesięcy nazwanych tak samo jak rok
    kalendarzowy — pierwszy okres spółki założonej w drugiej połowie roku
    wolno połączyć z rokiem następnym. Przyjęcie kalendarza „na wszelki
    wypadek" pytałoby o miesiące, których księgi nie obejmują, i milczało
    o miesiącach, które obejmują."""

    def __init__(self, rok: int) -> None:
        super().__init__(
            f"Rok {rok} nie należy do żadnego okresu obrotowego w tej bazie. "
            "Księgi rachunkowe zamyka się za OKRES OBROTOWY, nie za rok "
            "kalendarzowy — bez okresu nie wiadomo, które miesiące do niego "
            "należą.\n"
            "CO ZROBIĆ: `python -m eliczydlo ksiegi okres lista` pokazuje "
            "okresy tej bazy; `ksiegi okres otworz --nazwa NAZWA --od "
            "RRRR-MM-DD --do RRRR-MM-DD` zakłada brakujący."
        )


class KontrolaNiegotowaError(RuntimeError):
    """Kontroli miesiąca (krok 3) nie wolno oznaczyć zakończoną, dopóki
    zostają jej własne, nierozwiązane problemy (makieta 28) —.

    Własny strażnik, nie część kontraktu wprost: kontrakt (
   ) opisuje sam zapis — „brak tabeli na tę informację” — ale
    nie mówi, czy zapis ma sprawdzać cokolwiek przed zapisaniem. Bez tego
    sprawdzenia funkcja pisałaby do dziennika „kontrola zakończona” nawet
    gdy tabela „Wykryte problemy” pokazuje pięć wierszy — czyli dokładnie
    ten sam błąd, przed którym ostrzega cały moduł `Problem`: zapis, który
    mówi coś nieprawdziwego, jest gorszy niż brak zapisu. Blokuje TYLKO
    problemy własne kroku 3 (`stan.kroki[2].problemy`, dziś:
    `faktura_sprzedazy_niekompletna`, `zakup_kwarantanna_xsd`) — nie cały
    `stan.problemy` — bo przycisk na makiecie 28 dotyczy TEGO ekranu, nie
    całego procesu; odpowiednikiem dla całego procesu jest już
    `waliduj_gotowosc_miesiaca`."""

    def __init__(self, okres: str, problemy: tuple[Problem, ...]) -> None:
        self.okres = okres
        self.problemy = problemy
        wypunktowanie = _wypunktowanie(problemy)
        super().__init__(
            f"Kontrola miesiąca {okres} ma "
            f"{_liczebnik(len(problemy), 'nierozwiązany problem', 'nierozwiązane problemy', 'nierozwiązanych problemów')}"
            f" — nie można jej oznaczyć jako zakończonej:\n"
            f"{wypunktowanie}"
        )


def oznacz_kontrole_zakonczona(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> None:
    """`Oznacz kontrolę jako zakończoną` (makieta 28, krok 3) —.

    Jedyna mutacja z sześciu z tego zadania — pozostałe pięć to czysty
    odczyt. Kontrakt mówi wprost: „brak tabeli na
    tę informację — patrz braki schematu”, i żadna sekcja „braki schematu”
    w całym dokumencie nie proponuje dla niej ani kolumny, ani tabeli —
    sprawdzone grepem, nie zgadywane. Zapis idzie więc WYŁĄCZNIE do
    `dziennik_zdarzen`, tym samym wzorcem co `uslugi.kpir
    ._zapisz_obejscie_blokad` (decyzja bez własnej kolumny, tylko ślad w
    dzienniku) — nie dopisuje kolumny do `zamkniecie_miesiaca` ani nowej
    tabeli, bo żadna z nich nie została przez ten kontrakt zaprojektowana.

    Odmawia z `KontrolaNiegotowaError`, gdy krok 3 ma własne otwarte
    problemy (patrz docstring wyjątku) — to jest własny strażnik tej
    funkcji, nie część kontraktu opisana wprost;
    nie założone milcząco."""
    stan = stan_miesiaca(cfg, conn, okres)
    problemy_kroku_3 = stan.kroki[2].problemy
    if problemy_kroku_3:
        raise KontrolaNiegotowaError(okres, problemy_kroku_3)

    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja="kontrola_miesiaca.zakonczona",
                encja="kontrola_miesiaca",
                dane_po={"okres": okres},
            )


@dataclass(frozen=True)
class PozycjaWyliczenia:
    """Jedna karta ekranu Wyliczenia (makieta 29): PIT-36L, składka
    zdrowotna albo VAT."""

    nazwa: str
    kwota_tekst: str
    podstawa_tekst: str
    odliczenia_tekst: str
    zastrzezenie: str
    #: Te same kwoty jako `Decimal` (`None` = brak wiedzy albo „—”); ekran WWW
    #: formatuje je sam (separator tysięcy), a `*_tekst` zostają dla okna i CLI.
    kwota: Decimal | None = None
    podstawa: Decimal | None = None
    odliczenia: Decimal | None = None


@dataclass(frozen=True)
class WyliczeniaMiesiaca:
    """Model widoku ekranu „Rozliczenie miesiąca > Wyliczenia” (makieta
    29, krok 4) — /. `razem_tekst` jest sumą trzech pozycji od 
    (`jpk.dane.zbierz.p_51_do_zaplaty` dało VAT-owi realną kwotę do
    zapłaty — przedtem suma PIT+składka bez VAT czytałaby się jako pełne
    „razem”, którym by nie była). `policzono_ts` zostaje pusty zawsze:
    wyliczenie jest liczone na żądanie i nigdzie nie zapisywane
    — nie ma czego tu wstawić, dopóki
    nikt nie zaprojektuje tabeli historii wyliczeń."""

    okres: str
    pozycje: tuple[PozycjaWyliczenia, ...]
    #: Zobowiązania, których TEN PODMIOT nie ma — zdaniem z powodem, nie
    # kartą z kwotą i nie pustym miejscem (rozdział 2.4
    # Puste miejsce byłoby gorsze od zdania: właściciel
    #: nie odróżniłby „nie dotyczy" od „program tego jeszcze nie liczy".
    #: Tor KPiR ma tu pustą krotkę — jednoosobowa działalność płaci
    #: wszystkie trzy pozycje, które ekran rysuje.
    nie_dotyczy: tuple[str, ...]
    razem_tekst: str
    wersja_regul: str
    policzono_ts: str
    #: `razem_tekst` jako `Decimal` (`None`, gdy suma jest nieznana).
    razem: Decimal | None = None



# Zdania „nie dotyczy" dla spółki z o.o. — rozdział 2.4 
#: Podstawa prawna stoi w zdaniu, bo bez niej „nie dotyczy" jest
#: twierdzeniem programu, a z nią — cytatem, który da się sprawdzić.
NIE_DOTYCZY_SPOLKI: tuple[str, ...] = (
    "Składka zdrowotna — nie dotyczy spółki z o.o.: art. 66 ust. 1 ustawy "
    "o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych "
    "wymienia OSOBY podlegające ubezpieczeniu, nie osoby prawne. Składkę "
    "zdrowotną z działalności płaci osoba fizyczna, nie spółka.",
    "PIT-36L — nie dotyczy spółki z o.o.: podatek dochodowy osoby prawnej "
    "liczy się jako CIT (karta „Zaliczka CIT” wyżej), a PIT-36L jest "
    "zeznaniem osoby fizycznej opodatkowanej liniowo.",
)

#: Zastrzeżenie karty i zobowiązania CIT — bliźniacze do
#: `deklaracja.ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE` toru PIT.
#: Kontrakt `WyliczeniaMiesiaca` wymaga, żeby zastrzeżenie było pokazane
#: WPROST: kwota jest należna, nie zapłacona, i bez tego zdania karta
#: czytałaby się jak potwierdzenie zapłaty.
ZASTRZEZENIE_ZALICZKI_CIT = (
    "Kwota NALEŻNA, nie zapłacona. Liczona narastająco od początku okresu "
    "obrotowego i pomniejszona o zaliczki FAKTYCZNIE zaewidencjonowane "
    "(`podatki wplata --rodzaj zaliczka_cit`) — pusty rejestr wpłat znaczy "
    "„nie zapłacono”, bo program nie pobiera stanu mikrorachunku."
)


def _zaliczka_cit_lub_powod(
    conn: sqlite3.Connection, okres: str
) -> tuple[podatki_cit.Zaliczka | None, str]:
    """`(zaliczka, "")` albo `(None, powód)` — nigdy `(None, "")`.

    Dwa powody, dla których zaliczki CIT nie da się policzyć, i oba są
    ODMOWĄ z nazwanym brakiem, nie zerem: miesiąc poza okresami
    obrotowymi oraz brak kartoteki podatkowej spółki na ten dzień
    (`podatki.cit.ProfilCitNieustalonyError` — bez niej nie wiadomo, czy
    stawka to 9% czy 19%, a to różnica ponad połowy podatku).

    `DzienPozaOkresemError` łapany jest MIMO wyszukania okresu po dacie:
    `podatki.cit.zaliczka` przycina dzień do `okres.data_do` i sprawdza
    go po swojemu, więc miesiąc przecięty granicą okresów może tam
    jeszcze odpaść. Przepuszczenie tego wyjątku zabrałoby właścicielowi
    cały ekran wyliczeń za pytanie o jeden miesiąc."""
    okres_obrotowy = _okres_obrotowy_miesiaca(conn, okres)
    if okres_obrotowy is None:
        return None, (
            f"Miesiąc {okres} nie należy do żadnego okresu obrotowego — nie ma "
            "okresu, za który liczyłaby się zaliczka CIT narastająco "
            "(`ksiegi okres otworz`)."
        )
    try:
        return (
            uslugi_cit.zaliczka(conn, okres_id=okres_obrotowy.id, miesiac=okres),
            "",
        )
    except (
        podatki_cit.ProfilCitNieustalonyError,
        podatki_cit.DzienPozaOkresemError,
    ) as blad:
        return None, str(blad)


def _miesiace_zaliczek_lub_powod(
    conn: sqlite3.Connection, okres: str
) -> tuple[tuple[str, ...], str]:
    """`(miesiące, "")` albo `(powód)` — za które miesiące okresu
    obrotowego, do którego należy `okres`, spółka płaci zaliczkę CIT.

    Odpowiedź daje `uslugi.cit.miesiace_zaliczek`, czyli `ProfilCit
    .czestotliwosc_zaliczek` z kartoteki podatkowej. Bez tej funkcji krok
    6 stawiał zobowiązanie z tytułu zaliczki CIT w KAŻDYM miesiącu, więc
    spółka na zaliczkach kwartalnych dostawała osiem zobowiązań, których
    nie ma, każde z terminem wziętym wprost z kalendarza.

    Powód jest KRÓTKI, bo trafia do `ZobowiazanieDoZaplaty.nazwa` —
    długie zdanie z podstawą prawną stoi w `_zaliczka_cit_lub_powod`,
    które wypełnia kartę kroku"""
    okres_obrotowy = _okres_obrotowy_miesiaca(conn, okres)
    if okres_obrotowy is None:
        return (), "miesiąc poza okresami obrotowymi (`ksiegi okres otworz`)"
    try:
        return uslugi_cit.miesiace_zaliczek(conn, okres_id=okres_obrotowy.id), ""
    except podatki_cit.ProfilCitNieustalonyError:
        return (), "brak kartoteki podatkowej spółki (`cit profil ustal`)"


def _pozycja_cit(conn: sqlite3.Connection, okres: str) -> PozycjaWyliczenia:
    """Karta „Zaliczka CIT" kroku 4 — kształt `PozycjaWyliczenia`
    współdzielony z PIT-em i VAT-em.

    Slot `odliczenia_tekst` niesie tu ZALICZKI JUŻ ZAPŁACONE za miesiące
    tego okresu: CIT nie ma pola „odliczenia", a to jedyna wielkość, o
    którą podatek narastająco jest pomniejszany. Ten sam zabieg, którym
    karta VAT wkłada w ten slot `p_38_podatek_nalezny` — współdzielony
    jest kształt, nie znaczenie.

    Braku nie zastępuje zero: `_KWOTA_NIEZNANA` we wszystkich trzech
    polach i powód w `zastrzezenie`. Zero jest twierdzeniem („nic nie
    należne"), myślnik jest brakiem wiedzy."""
    zaliczka_cit, powod = _zaliczka_cit_lub_powod(conn, okres)
    if zaliczka_cit is None:
        return PozycjaWyliczenia(
            nazwa="Zaliczka CIT",
            kwota_tekst=_KWOTA_NIEZNANA,
            podstawa_tekst=_KWOTA_NIEZNANA,
            odliczenia_tekst=_KWOTA_NIEZNANA,
            zastrzezenie=powod,
        )
    return PozycjaWyliczenia(
        nazwa="Zaliczka CIT",
        kwota_tekst=f"{formatuj_kwote(zaliczka_cit.do_zaplaty)} zł",
        podstawa_tekst=f"{formatuj_kwote(zaliczka_cit.podstawa)} zł",
        odliczenia_tekst=f"{formatuj_kwote(zaliczka_cit.zaplacono)} zł",
        zastrzezenie=ZASTRZEZENIE_ZALICZKI_CIT,
        kwota=zaliczka_cit.do_zaplaty,
        podstawa=zaliczka_cit.podstawa,
        odliczenia=zaliczka_cit.zaplacono,
    )


def _wyliczenia_miesiaca_ksiegi(
    conn: sqlite3.Connection, okres: str
) -> WyliczeniaMiesiaca:
    """Krok 4 spółki: zaliczka CIT i VAT, plus dwa zdania „nie dotyczy".

    `wersja_regul` idzie przez `rejestr_regul.wersja_regul_cit`, nie
    `wersja_regul`: stempel ma nazywać reguły, którymi TA kwota została
    policzona. Stempel PIT-owy przy kwocie CIT-owej byłby napisem
    poprawnym składniowo i fałszywym co do treści.

    `razem_tekst` jest myślnikiem, gdy zaliczki CIT policzyć się nie
    dało — suma z nieznanym składnikiem nie jest sumą, a „VAT + 0" byłoby
    twierdzeniem, że CIT wynosi zero."""
    zaliczka_cit, _ = _zaliczka_cit_lub_powod(conn, okres)
    dane_jpk = jpk_dane.zbierz(conn, okres)

    cit = _pozycja_cit(conn, okres)
    vat = PozycjaWyliczenia(
        nazwa="VAT",
        kwota_tekst=f"{formatuj_kwote(dane_jpk.p_51_do_zaplaty)} zł",
        podstawa_tekst=f"{formatuj_kwote(dane_jpk.p_37_suma_podstaw)} zł",
        odliczenia_tekst=f"{formatuj_kwote(dane_jpk.p_38_podatek_nalezny)} zł",
        zastrzezenie="",
        kwota=dane_jpk.p_51_do_zaplaty,
        podstawa=dane_jpk.p_37_suma_podstaw,
        odliczenia=dane_jpk.p_38_podatek_nalezny,
    )

    razem_cit: Decimal | None = None
    if zaliczka_cit is None:
        razem_tekst = _KWOTA_NIEZNANA
    else:
        razem_cit = zaliczka_cit.do_zaplaty + dane_jpk.p_51_do_zaplaty
        razem_tekst = f"{formatuj_kwote(razem_cit)} zł"

    return WyliczeniaMiesiaca(
        okres=okres,
        pozycje=(cit, vat),
        nie_dotyczy=NIE_DOTYCZY_SPOLKI,
        razem_tekst=razem_tekst,
        razem=razem_cit,
        wersja_regul=rejestr_regul.wersja_regul_cit(
            date.fromisoformat(f"{okres}-01")
        ),
        policzono_ts="",
    )


def wyliczenia_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> WyliczeniaMiesiaca:
    """Składa PIT-36L, składkę zdrowotną i VAT w jeden model widoku
    (makieta 29) — /.

    PIT-36L i składka idą wprost z `uslugi.podatki.dane_zaliczki` (ISTNIEJE,
    ) — ta funkcja niczego nie liczy od nowa, tylko
    formatuje pola `WynikMiesiaca`/`DaneZaliczki` na napisy kwot, tym samym
    wzorcem co `uslugi/podatki.py` (`f"{formatuj_kwote(x)} zł"`).
    Zastrzeżenia (`zastrzezenie_zaliczki`/`zastrzezenie_skladka_
    zdrowotna`) MUSZĄ być pokazane wprost — kontrakt: „makieta ich nie
    rysuje, a mówią, że kwoty są należne, nie zapłacone”.

    Składka nie ma pola „odliczenia” w domenie (nic nie zmniejsza samej
    składki zdrowotnej) — `odliczenia_tekst="—"`, nie `"0,00 zł"`: zero
    tutaj byłoby zmyśloną liczbą, nie prawdziwą wartością z domeny.

    VAT: trzy pola czytają `jpk.dane.zbierz(conn, okres)` —
    `kwota_tekst` to `p_51_do_zaplaty` (ta sama wielkość co pole P_51
    prawdziwej deklaracji — NIE `podatek_nalezny`; makieta sumuje
    wszystkie trzy karty do „Razem do zapłaty”, więc karta VAT musi nieść
    dokładnie tę samą wielkość, którą Płatności każą przelać), `podstawa_
    tekst` to `p_37_suma_podstaw` (podstawa opodatkowania), a slot
    `odliczenia_tekst` niesie tu `p_38_podatek_nalezny` („Podatek
    należny” z makiety — VAT nie ma pola „odliczenia”, ten wiersz
    współdzieli kształt `PozycjaWyliczenia` z PIT/składką, nie jego
    znaczenie). `zastrzezenie` VAT-u zostaje pusty: `DaneZaliczki` ma
    gotowe zastrzeżenia dla PIT-u i składki, ale nic równoważnego nie
    istnieje dla VAT-u — wymyślenie własnego zdania ostrzegawczego
    byłoby dokładnie tym, przed czym broni zasada „brak danych = odmowa,
    nie wartość zastępcza”, zastosowana tu do TEKSTU, nie tylko do kwoty.

    `wersja_regul` liczony na pierwszy dzień `okres` (wzorem
    `kpir.zamkniecie.zamknij_miesiac`, które tak samo woa `wersja_regul
    (pierwszy_dzien)` przy PRAWDZIWYM zamknięciu) — żeby wyliczenie na
    żądanie pokazywało tę samą regułę, którą dostałoby zamknięcie tego
    miesiąca, gdyby zaszło dziś.

    ## Gałąź spółki

    `uslugi.podatki.dane_zaliczki` odmawia spółce od (brama
    `uslugi.kpir.wymagaj_kpir`) i to jest poprawne: PIT-36L i składka
    zdrowotna przedsiębiorcy nie są zobowiązaniami osoby prawnej. Ta
    funkcja nie liczy ich spółce: karta „Składka zdrowotna — 432,54 zł"
    pokazałaby minimalną składkę z art. 81 ustawy o świadczeniach opieki
    zdrowotnej jako zobowiązanie podmiotu, który jej nie ma w żadnej kwocie
    (reguła twarda 5: policzenie do końca NIE TEGO podatku).

    Spółka dostaje więc dwie karty (zaliczka CIT i VAT) oraz zdania
    `nie_dotyczy` w miejsce dwóch kart, których nie ma."""
    if _prowadzi_ksiegi(cfg):
        return _wyliczenia_miesiaca_ksiegi(conn, okres)
    dane = uslugi_podatki.dane_zaliczki(cfg, conn, okres)
    wynik = dane.wynik
    dane_jpk = jpk_dane.zbierz(conn, okres)

    pit = PozycjaWyliczenia(
        nazwa="PIT-36L",
        kwota_tekst=f"{formatuj_kwote(wynik.zaliczka_biezaca)} zł",
        podstawa_tekst=f"{formatuj_kwote(wynik.dochod_narastajaco)} zł",
        odliczenia_tekst=f"{formatuj_kwote(dane.odliczenie_skladki_zdrowotnej)} zł",
        zastrzezenie=dane.zastrzezenie_zaliczki,
        kwota=wynik.zaliczka_biezaca,
        podstawa=wynik.dochod_narastajaco,
        odliczenia=dane.odliczenie_skladki_zdrowotnej,
    )
    skladka = PozycjaWyliczenia(
        nazwa="Składka zdrowotna",
        kwota_tekst=f"{formatuj_kwote(wynik.skladka_zdrowotna)} zł",
        podstawa_tekst=f"{formatuj_kwote(wynik.dochod_podstawy_skladki)} zł",
        odliczenia_tekst="—",
        zastrzezenie=dane.zastrzezenie_skladka_zdrowotna,
        kwota=wynik.skladka_zdrowotna,
        podstawa=wynik.dochod_podstawy_skladki,
    )
    vat = PozycjaWyliczenia(
        nazwa="VAT",
        kwota_tekst=f"{formatuj_kwote(dane_jpk.p_51_do_zaplaty)} zł",
        podstawa_tekst=f"{formatuj_kwote(dane_jpk.p_37_suma_podstaw)} zł",
        odliczenia_tekst=f"{formatuj_kwote(dane_jpk.p_38_podatek_nalezny)} zł",
        zastrzezenie="",
        kwota=dane_jpk.p_51_do_zaplaty,
        podstawa=dane_jpk.p_37_suma_podstaw,
        odliczenia=dane_jpk.p_38_podatek_nalezny,
    )

    razem = wynik.zaliczka_biezaca + wynik.skladka_zdrowotna + dane_jpk.p_51_do_zaplaty
    wersja = rejestr_regul.wersja_regul(date.fromisoformat(f"{okres}-01"))

    return WyliczeniaMiesiaca(
        okres=okres,
        pozycje=(pit, skladka, vat),
        nie_dotyczy=(),
        razem_tekst=f"{formatuj_kwote(razem)} zł",
        wersja_regul=wersja,
        policzono_ts="",
        razem=razem,
    )


@dataclass(frozen=True)
class EtapWysylki:
    nazwa: str
    status: Literal["oczekuje", "w_toku", "zakonczony", "blad"]
    opis: str


@dataclass(frozen=True)
class PozycjaWysylki:
    nazwa: str
    podpis: str
    etapy: tuple[EtapWysylki, ...]
    mozna_wyslac: bool
    powod_odmowy: str


@dataclass(frozen=True)
class WysylkiMiesiaca:
    """Model widoku ekranu „Rozliczenie miesiąca > Wysyłki” (makieta 30,
    krok 5) —. `pozycje` ma DWA wiersze — JPK_V7M i KSeF — nie trzy z
    makiety: kontrakt sam ustalił, że „PIT-36L / zaliczka” i „ZUS DRA” nie
    są wysyłkami w tym programie (nie ma modułu e-Deklaracje ani klienta
    e-ZUS — decyzja ) i że KSeF jest realną wysyłką,
    której mockup nie rysuje. Ta funkcja idzie za ustaleniem kontraktu, nie
    za obrazkiem makiety."""

    okres: str
    pozycje: tuple[PozycjaWysylki, ...]
    zablokowane: bool
    powod_blokady: str
    cele_nawigacji: tuple[str, ...]


def _pozycja_jpk_v7m(conn: sqlite3.Connection, okres: str) -> PozycjaWysylki:
    """Cztery etapy JPK_V7M z tabeli `jpk_v7m_deklaracja` (czy wygenerowany
    XML) + `proba_wysylki_jpk` (czy jest nierozstrzygnięta próba) +
    `jpk_v7m_wysylka` (ostatni potwierdzony wynik).

    To jest własne odwzorowanie czterech nazwanych etapów na kolumny
    schematu — kontrakt cytuje te same trzy Żródła, ale
    mówi wprost „częściowo ISTNIEJE”, nie daje gotowej tabeli stan→etap.
    To własna interpretacja, nie potwierdzony
    kontrakt."""
    conn.row_factory = sqlite3.Row
    deklaracja = conn.execute(
        "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (okres,)
    ).fetchone()
    wygenerowany = deklaracja is not None and deklaracja["sciezka_xml"]

    wiersz = conn.execute(
        "SELECT status, sciezka_upo, komunikat_bledu, wyslano_ts "
        "FROM jpk_v7m_wysylka WHERE okres = ? AND srodowisko = 'prod' "
        "ORDER BY id DESC LIMIT 1",
        (okres,),
    ).fetchone()

    etap_walidacji = EtapWysylki(
        "Walidacja",
        "zakonczony" if wygenerowany else "oczekuje",
        "" if wygenerowany else "JPK_V7M nie został jeszcze wygenerowany dla tego okresu.",
    )

    if wiersz is not None:
        status = wiersz["status"]
        if status == "odrzucone":
            etapy = (
                etap_walidacji,
                EtapWysylki("Zatwierdzenie", "zakonczony", ""),
                EtapWysylki(
                    "Wysłanie", "blad", wiersz["komunikat_bledu"] or "Bramka odrzuciła deklarację."
                ),
                EtapWysylki("UPO / poświadczenie", "blad", "Brak UPO — deklaracja odrzucona."),
            )
            mozna_wyslac = False
            powod_odmowy = "Poprzednia wysyłka odrzucona — popraw dane i wygeneruj JPK ponownie."
        else:
            ma_upo = bool(wiersz["sciezka_upo"])
            etapy = (
                etap_walidacji,
                EtapWysylki("Zatwierdzenie", "zakonczony", ""),
                EtapWysylki("Wysłanie", "zakonczony", f"Wysłano {wiersz['wyslano_ts']}."),
                EtapWysylki(
                    "UPO / poświadczenie",
                    "zakonczony" if ma_upo else "w_toku",
                    wiersz["sciezka_upo"] or "Oczekiwanie na UPO z bramki.",
                ),
            )
            mozna_wyslac = False
            powod_odmowy = f"Deklaracja za {okres} została już wysłana."
    else:
        # Wisząca próba blokuje wysyłkę na TĘ SAMĄ bramkę, na którą by poszła
        # (`uslugi.jpk.wyslij_v7m_i_zapisz` sprawdza ją per środowisko):
        # `prod` — i jedyne dziś dozwolone `SRODOWISKO_DOZWOLONE` (test).
        # Panel pokazuje ją tutaj, żeby przycisk nie był aktywny dla wysyłki,
        # którą usługa i tak odrzuci. Nie zmienia to „złożono w urzędzie” ani
        # blokady zamknięcia miesiąca — te liczą wyłącznie `prod`.
        proba: sqlite3.Row | None = None
        for srodowisko_proby in ("prod", jpk_bramka.SRODOWISKO_DOZWOLONE):
            proba = uslugi_jpk.nierozstrzygnieta_proba(conn, okres, srodowisko_proby)
            if proba is not None:
                break
        if proba is not None:
            etapy = (
                etap_walidacji,
                EtapWysylki("Zatwierdzenie", "zakonczony", f"Wysyłka rozpoczęta {proba['rozpoczeto_ts']}."),
                EtapWysylki("Wysłanie", "w_toku", "Wynik nierozstrzygnięty — bramka nie potwierdziła odpowiedzi."),
                EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
            )
            mozna_wyslac = False
            powod_odmowy = (
                f"Nierozstrzygnięta poprzednia próba wysyłki na bramkę '{proba['srodowisko']}' "
                f"(proba_wysylki_jpk id={proba['id']}, {proba['rozpoczeto_ts']}) — nie wolno "
                f"wysłać ponownie. Sprawdź w e-Urzędzie Skarbowym, czy deklaracja za {okres} "
                "jest zarejestrowana; dopóki ten wiersz nie ma `zakonczono_ts`, program nie "
                "wyśle deklaracji drugi raz."
            )
        else:
            etapy = (
                etap_walidacji,
                EtapWysylki("Zatwierdzenie", "oczekuje", ""),
                EtapWysylki("Wysłanie", "oczekuje", ""),
                EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
            )
            mozna_wyslac = bool(wygenerowany)
            powod_odmowy = "" if wygenerowany else "Najpierw wygeneruj JPK_V7M (ekran VAT i JPK)."

    return PozycjaWysylki(
        nazwa="JPK_V7M",
        podpis="Deklaracja podatkowa",
        etapy=etapy,
        mozna_wyslac=mozna_wyslac,
        powod_odmowy=powod_odmowy,
    )


def _pozycja_ksef(conn: sqlite3.Connection, okres: str) -> PozycjaWysylki:
    """`uslugi.ksef
    .otwarte_proby` przyjmuje teraz `okres` — ten wiersz pokazuje więc
    próby TEGO miesiąca, nie stan ogólny programu. Filtr idzie po dacie
    WYSTAWIENIA faktury, nie po dacie próby (spóźniona dosyłka
    uruchomiona dziś ma dzisiejszy `rozpoczeto_ts`, ale dotyczy zeszłego
    miesiąca) — ta sama reguła co `_nalezy_do_okresu` w tym pliku,
    świadomie powtórzona w `ksef.proba._faktura_nalezy_do_okresu`, bo
    `ksef` i `rozliczenie` nie mają relacji importu. Faktura bez daty
    wystawienia należy do KAŻDEGO okresu — brak daty to brak wiedzy, nie
    brak przynależności."""
    otwarte = uslugi_ksef.otwarte_proby(conn, okres=okres)
    if otwarte:
        etapy = (
            EtapWysylki("Walidacja", "zakonczony", ""),
            EtapWysylki("Zatwierdzenie", "zakonczony", ""),
            EtapWysylki(
                "Wysłanie", "w_toku", f"{len(otwarte)} nierozstrzygniętych prób wysyłki do KSeF."
            ),
            EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
        )
        mozna_wyslac = False
        powod_odmowy = "Rozstrzygnij otwarte próby wysyłki do KSeF (`ksef rozstrzygnij`) najpierw."
    else:
        etapy = (
            EtapWysylki("Walidacja", "zakonczony", ""),
            EtapWysylki("Zatwierdzenie", "zakonczony", ""),
            EtapWysylki("Wysłanie", "zakonczony", ""),
            EtapWysylki("UPO / poświadczenie", "zakonczony", ""),
        )
        mozna_wyslac = True
        powod_odmowy = ""

    return PozycjaWysylki(
        nazwa="KSeF",
        podpis="Faktury sprzedaży wysłane do KSeF",
        etapy=etapy,
        mozna_wyslac=mozna_wyslac,
        powod_odmowy=powod_odmowy,
    )


def wysylki_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> WysylkiMiesiaca:
    """Składa dwie realne ścieżki wysyłki (JPK_V7M, KSeF) w jeden model
    widoku (makieta 30, krok 5) —.

    `zablokowane`/`powod_blokady`/`cele_nawigacji` NIE liczą blokad od
    nowa — czytają gotowy `stan_miesiaca(cfg, conn, okres)`: `kroki[4]`
    (krok 5, 0-indeksowany) już ma `status`/`powod_blokady` policzone z
    problemów kroków 1–3, a `cele_nawigacji` jest zbiorem `Problem
    .cel_nawigacji` z `stan.problemy` (PłASKA lista, dokładnie tak jak
    kontrakt żąda: „odsyłacze 'Przejdź do: Bank / Kontrola' | zbiór
    Problem.cel_nawigacji z stan.problemy”) — druga niezależna funkcja
    licząca te same blokady rozjechałaby się z bramką
    `waliduj_gotowosc_wysylki` dokładnie tak samo, jak rozjechałby się
    `blokady_zamkniecia_miesiaca`, gdyby liczył sam."""
    stan = stan_miesiaca(cfg, conn, okres)
    krok5 = stan.kroki[4]

    return WysylkiMiesiaca(
        okres=okres,
        pozycje=(_pozycja_jpk_v7m(conn, okres), _pozycja_ksef(conn, okres)),
        zablokowane=krok5.status == "Zablokowane",
        powod_blokady=krok5.powod_blokady,
        cele_nawigacji=tuple(sorted({p.cel_nawigacji for p in stan.problemy if p.blokuje_wysylke})),
    )


@dataclass(frozen=True)
class ZobowiazanieDoZaplaty:
    rodzaj: str
    nazwa: str
    kwota_tekst: str
    termin: str
    odbiorca: str
    rachunek: str
    tytul_przelewu: str
    zaplacono_tekst: str
    status: Literal["nieoplacone", "czesciowo", "oplacone"]
    #: Kwoty jako `Decimal` (`kwota=None`, gdy zobowiązania nie umiemy policzyć):
    #: ekran WWW formatuje je sam, a `*_tekst` zostają dla okna i CLI.
    kwota: Decimal | None = None
    zaplacono: Decimal | None = None


@dataclass(frozen=True)
class PlatnosciMiesiaca:
    """Model widoku ekranu „Rozliczenie miesiąca > Płatności” (makieta
    31, krok 6) — /.

    `razem_tekst`/`pozostalo_tekst` są od prawdziwymi sumami trzech
    zobowiązań: `jpk.dane.zbierz.p_51_do_zaplaty` dał VAT-owi realną
    kwotę, więc suma bez niego przestała być usprawiedliwiona (przedtem
    czytałaby się jak pełne „razem”, którym by nie była — dokładnie ten
    błąd, przed którym ostrzega kontrakt). `zarejestrowano_tekst` nadal
    sumuje wyłącznie PIT-36L i składkę: migracja 0029 otworzyła
    schemat na `wplata.rodzaj='vat'`, ale nie stworzyła żadnej WPŁATY —
    dopóki właściciel faktycznie nie zarejestruje żadnej wpłaty VAT,
    prawdziwa suma zarejestrowanych wpłat VAT jest zerem, a nie liczbą
    pominiętą z braku miejsca w schemacie."""

    okres: str
    pozycje: tuple[ZobowiazanieDoZaplaty, ...]
    razem_tekst: str
    zarejestrowano_tekst: str
    pozostalo_tekst: str
    zablokowane: bool
    powod_blokady: str
    #: `razem_tekst`/`zarejestrowano_tekst`/`pozostalo_tekst` jako `Decimal`
    #: (`None`, gdy suma jest nieznana).
    razem: Decimal | None = None
    zarejestrowano: Decimal | None = None
    pozostalo: Decimal | None = None


_NAZWY_MIESIECY_PL = {
    1: "styczeń", 2: "luty", 3: "marzec", 4: "kwiecień", 5: "maj", 6: "czerwiec",
    7: "lipiec", 8: "sierpień", 9: "wrzesień", 10: "październik", 11: "listopad", 12: "grudzień",
}
_RZYMSKIE_MIESIACE = {
    1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI",
    7: "VII", 8: "VIII", 9: "IX", 10: "X", 11: "XI", 12: "XII",
}


def _termin_kolejnego_miesiaca(rok: int, miesiac: int, dzien: int) -> date:
    """20./25. dnia miesiąca NASTĘPUJĄCEGO po `okres` (reguły cykliczne
    `terminarz.model._REGULY_CYKLICZNE`: „za poprzedni miesiąc”), przesunięte
    na dzień roboczy istniejącą `przesun_na_dzien_roboczy` — nie liczę tego
    algorytmu drugi raz, tylko składam datę i wołam istniejącą funkcję."""
    if miesiac == 12:
        nastepny = date(rok + 1, 1, dzien)
    else:
        nastepny = date(rok, miesiac + 1, dzien)
    return terminarz_model.przesun_na_dzien_roboczy(nastepny)


def _status_zobowiazania(
    nalezna: Decimal, zaplacona: Decimal
) -> Literal["nieoplacone", "czesciowo", "oplacone"]:
    if zaplacona <= 0:
        return "nieoplacone"
    if zaplacona >= nalezna:
        return "oplacone"
    return "czesciowo"



def _zobowiazanie_cit(
    zaliczka_cit: podatki_cit.Zaliczka | None,
    *,
    nip: str,
    nazwa_miesiaca: str,
    rok: int,
    termin: str,
    odbiorca: str,
    rachunek: str,
    wplacono: Decimal,
    powod: str,
) -> ZobowiazanieDoZaplaty:
    """Zobowiązanie kroku 6 toru CIT — kształt `ZobowiazanieDoZaplaty`
    współdzielony z PIT-em, VAT-em i składką.

    `rodzaj` to `wplaty.RODZAJ_ZALICZKA_CIT` — pierwszy konsument tej
    stałej i całej pary `RODZAJE_TORU_CIT` (`podatki/wplaty.py:100`),
    która od migracji 0037 stała bez ani jednego wołającego.

    `tytul_przelewu` niesie symbol CIT-8, tym samym wzorcem, którym
    zobowiązanie PIT-owe niesie PIT-36L. To NIE jest wartość domyślna
    podstawiona za brak danych: symbol formularza wynika z rodzaju
    zobowiązania, a nie z niczego, czego program by nie wiedział.

    Zaliczka nieznana (brak okresu obrotowego albo brak kartoteki
    podatkowej) daje `_KWOTA_NIEZNANA`, nie zero - z tego samego powodu
    co karta w kroku Status jest wtedy „nieoplacone”: program nie
    twierdzi, że zapłacono coś, czego nie umie policzyć.

    Zaliczka nieznana nie dostaje też ANI TERMINU, ANI TYTUŁU PRZELEWU:
    wołający podaje wtedy `termin=""`, a tytuł zostaje pusty. Data 20.
    dnia następnego miesiąca przy kwocie „—" była datą zapłaty czegoś,
    czego program nie umie policzyć, a tytuł przelewu zapraszał do
    wysłania przelewu na zgadniętą kwotę (reguła twarda
    5). `powod` mówi w NAZWIE pozycji, czego brakuje — to jedyne pole
    tego kształtu, które trafia na ekran i do wydruku CLI bez zmiany po
    stronie okna."""
    tytul = f"CIT-8 za {nazwa_miesiaca} {rok} / NIP {nip}"
    if zaliczka_cit is None:
        return ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            nazwa="Zaliczka CIT" + (f" — {powod}" if powod else ""),
            kwota_tekst=_KWOTA_NIEZNANA,
            termin=termin,
            odbiorca=odbiorca,
            rachunek=rachunek,
            tytul_przelewu="" if not termin else tytul,
            zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
            status="nieoplacone",
            zaplacono=wplacono,
        )
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        nazwa="Zaliczka CIT",
        kwota_tekst=f"{formatuj_kwote(zaliczka_cit.do_zaplaty)} zł",
        termin=termin,
        odbiorca=odbiorca,
        rachunek=rachunek,
        tytul_przelewu=tytul,
        zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
        status=_status_zobowiazania(zaliczka_cit.do_zaplaty, wplacono),
        kwota=zaliczka_cit.do_zaplaty,
        zaplacono=wplacono,
    )


def _tytul_przelewu_vat(nazwa_miesiaca: str, rok: int, nip: str) -> str:
    """Tytuł przelewu VAT — JEDEN dla obu form prawnych.

    Symbol to `VAT-7`, bo taki wpisuje w deklarację generator, który ten
    program ma (`jpk/v7m.py:151`: `kod.text = "VAT-7"`, `kodSystemowy`
    `"VAT-7 (23)"`) — struktura JPK_V7M jest MIESIĘCZNA. Do stało
    w obu gałęziach `VAT-7K`, czyli symbol formularza KWARTALNEGO,
    przepisany z gałęzi PIT-owej: przelew opisany
    kwartalnie przy deklaracji miesięcznej trafia w urzędzie na inne
    zobowiązanie niż to, które jest składane.

    Funkcja, a nie dwa f-stringi: dwa napisy rozjeżdżają się przy
    pierwszej zmianie, a tu już raz się rozjechały."""
    return f"VAT-7 za {nazwa_miesiaca} {rok} / NIP {nip}"


def _platnosci_miesiaca_ksiegi(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None = None,
) -> PlatnosciMiesiaca:
    """Krok 6 spółki: zaliczka CIT (20. dnia miesiąca następnego, art. 25
    ust. 1a ustawy o CIT) i VAT (25. dnia, art. 103 ust. 1 ustawy o VAT).

    Obie idą na ten sam mikrorachunek podatkowy i do tego samego urzędu
    skarbowego, więc jedno i drugie liczone jest RAZ — dokładnie tak, jak
    w gałęzi PIT-owej wyżej."""
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    nip = cfg.firma_nip
    nazwa_miesiaca = _NAZWY_MIESIECY_PL[miesiac]

    try:
        mikrorachunek = podatki_mikrorachunek.numer_z_odstepami(nip)
    except podatki_mikrorachunek.NieprawidlowyNipError:
        mikrorachunek = ""

    dzien_wytworzenia = dzisiaj if dzisiaj is not None else date.today()
    pierwszy_dzien_okresu, ostatni_dzien_okresu = _granice_miesiaca(okres)
    odbiorca_urzedu = uslugi_podatki.odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=dzien_wytworzenia,
    )

    termin_vat = _termin_kolejnego_miesiaca(rok, miesiac, 25).isoformat()

    # KTÓRE miesiące okresu dostają zobowiązanie z tytułu zaliczki CIT,
    # rozstrzyga kartoteka podatkowa, nie kalendarz.
    miesiace_zaliczek, powod_kalendarza = _miesiace_zaliczek_lub_powod(conn, okres)
    zaliczka_cit, powod_zaliczki = _zaliczka_cit_lub_powod(conn, okres)
    wplacono_cit = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT, rok=rok
    ).get(okres, Decimal("0"))
    if powod_kalendarza:
        cit = _zobowiazanie_cit(
            None,
            nip=nip,
            nazwa_miesiaca=nazwa_miesiaca,
            rok=rok,
            termin="",
            odbiorca=odbiorca_urzedu,
            rachunek=mikrorachunek,
            wplacono=wplacono_cit,
            powod=powod_kalendarza,
        )
    elif okres in miesiace_zaliczek:
        cit = _zobowiazanie_cit(
            zaliczka_cit,
            nip=nip,
            nazwa_miesiaca=nazwa_miesiaca,
            rok=rok,
            termin=_termin_kolejnego_miesiaca(rok, miesiac, 20).isoformat(),
            odbiorca=odbiorca_urzedu,
            rachunek=mikrorachunek,
            wplacono=wplacono_cit,
            powod=powod_zaliczki,
        )
    else:
        cit = None

    dane_jpk = jpk_dane.zbierz(conn, okres)
    kwota_vat = dane_jpk.p_51_do_zaplaty
    wplacono_vat = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok
    ).get(okres, Decimal("0"))
    vat = ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_VAT,
        nazwa="VAT",
        kwota_tekst=f"{formatuj_kwote(kwota_vat)} zł",
        termin=termin_vat,
        odbiorca=odbiorca_urzedu,
        rachunek=mikrorachunek,
        tytul_przelewu=_tytul_przelewu_vat(nazwa_miesiaca, rok, nip),
        zaplacono_tekst=f"{formatuj_kwote(wplacono_vat)} zł",
        status=_status_zobowiazania(kwota_vat, wplacono_vat),
        kwota=kwota_vat,
        zaplacono=wplacono_vat,
    )

    # Trzy różne stany, trzy różne sumy:
    # * miesiąc BEZ zaliczki (kwartalnik poza kwartałem) — CIT-a nie ma
    #   w ogóle i suma jest sumą samego VAT-u, bez myślnika;
    # * zaliczka NIEPOLICZALNA — suma z nieznanym składnikiem nie jest
    #   sumą, więc myślnik, nie „VAT + 0";
    # * zaliczka policzona — suma obu.
    kwota_cit = None if cit is None or zaliczka_cit is None else zaliczka_cit.do_zaplaty
    wplacono_cit_w_sumie = wplacono_cit if cit is not None else Decimal("0")
    razem_ksiegi: Decimal | None = None
    pozostalo_ksiegi: Decimal | None = None
    if cit is None:
        razem_ksiegi = kwota_vat
        pozostalo_ksiegi = max(kwota_vat - wplacono_vat, Decimal("0"))
        razem_tekst = f"{formatuj_kwote(razem_ksiegi)} zł"
        pozostalo_tekst = f"{formatuj_kwote(pozostalo_ksiegi)} zł"
    elif kwota_cit is None:
        razem_tekst = _KWOTA_NIEZNANA
        pozostalo_tekst = _KWOTA_NIEZNANA
    else:
        razem_ksiegi = kwota_cit + kwota_vat
        pozostalo_ksiegi = max(kwota_cit - wplacono_cit, Decimal("0")) + max(kwota_vat - wplacono_vat, Decimal("0"))
        razem_tekst = f"{formatuj_kwote(razem_ksiegi)} zł"
        pozostalo_tekst = f"{formatuj_kwote(pozostalo_ksiegi)} zł"

    stan = stan_miesiaca(cfg, conn, okres)
    krok5 = stan.kroki[4]

    return PlatnosciMiesiaca(
        okres=okres,
        pozycje=((cit, vat) if cit is not None else (vat,)),
        razem_tekst=razem_tekst,
        zarejestrowano_tekst=f"{formatuj_kwote(wplacono_cit_w_sumie + wplacono_vat)} zł",
        pozostalo_tekst=pozostalo_tekst,
        zablokowane=krok5.status == "Zablokowane",
        powod_blokady=krok5.powod_blokady,
        razem=razem_ksiegi,
        zarejestrowano=wplacono_cit_w_sumie + wplacono_vat,
        pozostalo=pozostalo_ksiegi,
    )


def platnosci_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None = None,
) -> PlatnosciMiesiaca:
    """Zestawia zobowiązania okresu (PIT-36L, składka zdrowotna, VAT) z
    wpłatami już zarejestrowanymi (makieta 31, krok 6) — /.

    `odbiorca` PIT-36L i VAT (oba idą do urzędu skarbowego) liczy od 
    `uslugi.podatki.odbiorca_urzedu_skarbowego(cfg, conn, ...)` — JEDNA
    funkcja rozstrzygająca, wołana też przez `uslugi.podatki
    .dane_platnosci` (patrz jej docstring dla pełnej, trzypoziomowej
    precedencji: profil z nazwą i adresem -> kod z `config.toml` przez
    `podatki.urzedy.znajdz` -> odmowa, dwa różne komunikaty). Lokalna
    funkcja, która nie sięgałaby do profilu, i `dane_platnosci`, która
    odrzucałaby to, co profil niesie, dawałyby dwie różne odpowiedzi.

    `dzisiaj` (opcjonalny, domyślnie `date.today`) jest `data_
    wytworzenia` dla reguły dwupoziomowej art. 18/18a Ordynacji
    podatkowej (`podatki.profil.obowiazujacy_dla_okresu`) — dzień, w
    którym KTOŚ PATRZY na ten ekran, nie dzień okresu. Parametr jest
    keyword-only i opcjonalny celowo: funkcja miała już wołających w
    testach z trzema pozycyjnymi argumentami (`cfg, conn, okres`) —
    dodanie WYMAGANEGO czwartego złamałoby ich bez potrzeby, skoro
    „dziś” ma naturalną wartość domyślną, której PIT-36L/VAT/`dane_
    platnosci` nie mają (tam `dzisiaj` steruje też statusem „po
    terminie", więc musi być jawny).

    `rachunek` PIT-36L i VAT (oba idą na mikrorachunek podatkowy
    — ten sam numer dla obu,: „VAT […] ten sam
    mikrorachunek co PIT”) liczy od `podatki.mikrorachunek
    .numer_z_odstepami(nip)` — algorytm MF zweryfikowany NA ŻYWO (patrz
    docstring modułu), nie zgadywany. Składka zdrowotna idzie na
    ODRĘBNY rachunek SKŁADKOWY ZUS — nie urząd skarbowy — który ZUS
    przydziela indywidualnie i nie wynika z żadnego publicznego wzoru z
    NIP-u ani z wykazu urzędów skarbowych; `odbiorca` i `rachunek`
    składki zostają więc oba puste (liczenie/nazywanie ich byłoby
    dokładnie tym zgadywaniem, przed którym ostrzega kontrakt) — TO
    zostaje bez zmian, dotyczy wyłącznie odbiorcy urzędu
    skarbowego.

    `zablokowane`/`powod_blokady` czytają `stan.kroki[4]` (krok 5,
    Wysyłki) — NIE `kroki[5]` (krok 6, Płatności): `stan_miesiaca` nigdy
    nie ustawia krokowi 6 statusu „Zablokowane” (decyzja docstring
    `stan_miesiaca`: „popłata podatku jest faktem gospodarczym, wolno jej
    dokonać i zarejestrować przed złożeniem deklaracji”), a mockup mimo to
    rysuje „Zablokowane” na tym ekranie — to jest INFORMACYJNE echo blokady
    kroku Wysyłki, nie własna blokada Płatności. Kwoty i `tytul_przelewu`
    zostają zawsze policzone, niezależnie od tej flagi — nic tu nie wolno
    ukryć pod pretekstem blokady, zgodnie z tą samą decyzją.

    ## Gałąź spółki

    Wszystko, co powyżej dotyczy PIT-36L i składki zdrowotnej, jest
    zobowiązaniem OSOBY FIZYCZNEJ. Spółka płaci zaliczkę CIT i VAT —
    `_platnosci_miesiaca_ksiegi` niżej. Wspólne zostają trzy rzeczy i to
    nie przypadkiem: mikrorachunek podatkowy (ten sam numer dla CIT, PIT
    i VAT), `uslugi.podatki.odbiorca_urzedu_skarbowego` (ten sam urząd) i
    reguła terminu (`_termin_kolejnego_miesiaca`). Drugi zestaw tych
    trzech dałby dwie odpowiedzi na jedno pytanie."""
    if _prowadzi_ksiegi(cfg):
        return _platnosci_miesiaca_ksiegi(cfg, conn, okres, dzisiaj=dzisiaj)
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    dane = uslugi_podatki.dane_zaliczki(cfg, conn, okres)
    wynik = dane.wynik
    dane_jpk = jpk_dane.zbierz(conn, okres)
    nip = cfg.firma_nip
    nazwa_miesiaca = _NAZWY_MIESIECY_PL[miesiac]
    rzymski = _RZYMSKIE_MIESIACE[miesiac]

    try:
        mikrorachunek = podatki_mikrorachunek.numer_z_odstepami(nip)
    except podatki_mikrorachunek.NieprawidlowyNipError:
        # `cfg.firma_nip` powinien być zawsze 10-cyfrowym NIP-em (walidacja
        # przy wczytaniu konfiguracji) — ta gałąź jest obroną w głąb, nie
        # oczekiwanym stanem: pusty `rachunek` zamiast zepsutego numeru,
        # nigdy odwrotnie.
        mikrorachunek = ""

    # Policzony RAZ, nie osobno dla PIT i VAT — ten sam odbiorca dla obu
    # (oba idą do tego samego urzędu skarbowego), dokładnie ta sama
    # zasada co przy `mikrorachunek` wyżej (jeden numer dla obu).
    dzien_wytworzenia = dzisiaj if dzisiaj is not None else date.today()
    pierwszy_dzien_okresu = date(rok, miesiac, 1)
    ostatni_dzien_okresu = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
    odbiorca_urzedu = uslugi_podatki.odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=dzien_wytworzenia,
    )

    termin_pit_zus = _termin_kolejnego_miesiaca(rok, miesiac, 20).isoformat()
    termin_vat = _termin_kolejnego_miesiaca(rok, miesiac, 25).isoformat()

    wplacono_pit = wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok).get(
        okres, Decimal("0")
    )
    pit = ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        nazwa="PIT-36L",
        kwota_tekst=f"{formatuj_kwote(wynik.zaliczka_biezaca)} zł",
        termin=termin_pit_zus,
        odbiorca=odbiorca_urzedu,
        rachunek=mikrorachunek,
        tytul_przelewu=f"PIT-36L za {nazwa_miesiaca} {rok} / NIP {nip}",
        zaplacono_tekst=f"{formatuj_kwote(wplacono_pit)} zł",
        status=_status_zobowiazania(wynik.zaliczka_biezaca, wplacono_pit),
        kwota=wynik.zaliczka_biezaca,
        zaplacono=wplacono_pit,
    )

    wplacono_skladka = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok
    ).get(okres, Decimal("0"))
    skladka = ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        nazwa="Składka zdrowotna",
        kwota_tekst=f"{formatuj_kwote(wynik.skladka_zdrowotna)} zł",
        termin=termin_pit_zus,
        odbiorca="",
        rachunek="",
        tytul_przelewu=f"Składka zdrowotna {rzymski} {rok}, NIP {nip}",
        zaplacono_tekst=f"{formatuj_kwote(wplacono_skladka)} zł",
        status=_status_zobowiazania(wynik.skladka_zdrowotna, wplacono_skladka),
        kwota=wynik.skladka_zdrowotna,
        zaplacono=wplacono_skladka,
    )

    # VAT: kwota z `jpk.dane.zbierz` (jak `wyliczenia_miesiaca` —
    # ta sama wielkość, nie druga niezależna suma). `wplacono_vat` czyta
    # realnie zaewidencjonowane wpłaty rodzaju 'vat' — migracja 0029
    # dopuściła ten rodzaj w schemacie, więc zero już nie jest faktem
    # o bazie, tylko sumą, którą trzeba policzyć jak pozostałe wpłaty.
    kwota_vat = dane_jpk.p_51_do_zaplaty
    wplacono_vat = wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok).get(
        okres, Decimal("0")
    )
    vat = ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_VAT,
        nazwa="VAT",
        kwota_tekst=f"{formatuj_kwote(kwota_vat)} zł",
        termin=termin_vat,
        odbiorca=odbiorca_urzedu,
        rachunek=mikrorachunek,
        tytul_przelewu=_tytul_przelewu_vat(nazwa_miesiaca, rok, nip),
        zaplacono_tekst=f"{formatuj_kwote(wplacono_vat)} zł",
        status=_status_zobowiazania(kwota_vat, wplacono_vat),
        kwota=kwota_vat,
        zaplacono=wplacono_vat,
    )

    razem = wynik.zaliczka_biezaca + wynik.skladka_zdrowotna + kwota_vat
    zarejestrowano = wplacono_pit + wplacono_skladka + wplacono_vat
    pozostalo = (
        max(wynik.zaliczka_biezaca - wplacono_pit, Decimal("0"))
        + max(wynik.skladka_zdrowotna - wplacono_skladka, Decimal("0"))
        + max(kwota_vat - wplacono_vat, Decimal("0"))
    )

    stan = stan_miesiaca(cfg, conn, okres)
    krok5 = stan.kroki[4]

    return PlatnosciMiesiaca(
        okres=okres,
        pozycje=(pit, skladka, vat),
        razem_tekst=f"{formatuj_kwote(razem)} zł",
        zarejestrowano_tekst=f"{formatuj_kwote(zarejestrowano)} zł",
        pozostalo_tekst=f"{formatuj_kwote(pozostalo)} zł",
        zablokowane=krok5.status == "Zablokowane",
        powod_blokady=krok5.powod_blokady,
        razem=razem,
        zarejestrowano=zarejestrowano,
        pozostalo=pozostalo,
    )


# ---: Rozliczenie miesiąca > Zamknięcie (krok 7 z 7) -------
#
# Ostatni z
# pięciu ekranów procesu i drugi mutujący (pierwszy: krok 3, `oznacz_
# kontrole_zakonczona` wyżej). Wszystko poniżej jest CZYSTYM ODCZYTEM —
# mutacja zamknięcia zostaje tam, gdzie była: `uslugi.kpir.zamknij_
# miesiac_i_eksportuj`.


#: Nazwy trzech kwot podsumowania, w kolejności z makiety `32`. Muszą się
#: zgadzać z `PozycjaWyliczenia.nazwa`, które produkuje `wyliczenia_
#: miesiaca` — stan 9 podstawia pod te same nazwy „—”, więc bez jednej
#: wspólnej listy dwa stany TEGO SAMEGO ekranu miałyby dwie różne listy
#: nazw i tabela zmieniałaby wiersze przy przełączeniu roku.
_NAZWY_KWOT_ZAMKNIECIA: tuple[str, ...] = ("PIT-36L", "Składka zdrowotna", "VAT")

#: To samo dla toru ksiąg rachunkowych — dwie pozycje, bo spółka nie
#: płaci ani PIT-36L, ani składki zdrowotnej przedsiębiorcy (rozdział
# 2.4 Trzeci wiersz z myślnikiem udawałby, że kwota
#: istnieje, tylko nie została policzona.
_NAZWY_KWOT_ZAMKNIECIA_KSIEGI: tuple[str, ...] = ("Zaliczka CIT", "VAT")

#: Kwota, której program nie umie policzyć. NIGDY „0,00 zł” — kontrakt
#:, stan 9: *„Podsumowanie kwot pokazuje »—«, nigdy zera”*.
#: Zero jest twierdzeniem („nic nie należne”), myślnik jest brakiem
#: wiedzy, a to są dwie różne odpowiedzi.
_KWOTA_NIEZNANA = "—"


@dataclass(frozen=True)
class Artefakt:
    """Jeden plik, który proces miesiąca po sobie zostawia — wiersz
    panelu „Wygenerowane artefakty” (makieta `32`).

    `format` niesie PRAWDZIWY format pliku, nie ten z obrazka. Makieta
    rysuje „Raport rozliczenia — Gotowy · PDF” i „Zapisy księgowe —
    Gotowe · PDF”; program nie ma generatora PDF w żadnej postaci, a
    `kpir.eksport.eksportuj_kpir` pisze CSV. Napis „PDF” przy pliku
    `.csv` byłby drobnym kłamstwem, po którym właściciel szuka na dysku
    pliku, którego nie ma.

    `gotowy` mówi WYŁĄCZNIE, czy plik istnieje na dysku w chwili
    odczytu. Rozmiaru ani daty modyfikacji ten typ nie niesie —
    kontrakt ich nie zamawia, a makieta pokazuje przy nich napisy
    („dziś, 08:45”), które musiałyby być zmyślone."""

    nazwa: str
    format: str
    sciezka: str
    gotowy: bool


@dataclass(frozen=True)
class PodsumowanieZamkniecia:
    """Model widoku ekranu „Rozliczenie miesiąca > Zamknięcie” (makieta
    `32`, krok 7) — komplet jednym odczytem, wzorem `WyliczeniaMiesiaca`
    i `PlatnosciMiesiaca` wyżej.

    Pole `kopia_zapasowa_opis`, które kontrakt wymienia w „Modelu
    widoku”, jest tu ŚWIADOMIE POMINIĘTE — patrz `podsumowanie_
    zamkniecia` niżej, akapit `BRAK W PROGRAMIE:`."""

    okres: str
    #: Okres obrotowy, do którego miesiąc należy — `None` i pusty napis w
    #: torze KPiR, gdzie jednostką zamknięcia jest MIESIĄC. Dla spółki
    #: jednostką zamknięcia jest OKRES (ustawa o rachunkowości, art. 12
    #: ust. 2; pieczęć z migracji 0036), a miesiąc domyka się miękko —
    #: Bez tych dwóch pól ekran kroku 7 spółki mówiłby o
    #: „zamknięciu miesiąca", czyli o czynności, której w jej torze nie ma.
    okres_obrotowy_id: int | None
    okres_obrotowy_nazwa: str
    #: Te same siedem pozycji co pasek chevronów — `StanRozliczenia
    #: .kroki` bez zmiany kształtu. Ekran nie liczy statusu sam.
    lista_kontrolna: tuple[StanKroku, ...]
    #: (nazwa, kwota jako napis). W stanie 9 kwotą jest `_KWOTA_NIEZNANA`.
    kwoty: tuple[tuple[str, str], ...]
    razem_tekst: str
    artefakty: tuple[Artefakt, ...]
    #: `zamkniecie_miesiaca.suma_kontrolna_kpir` (napis
    #: `przychod=…;koszty=…`) dla miesiąca ZAMKNIĘTEGO, pusty napis dla
    #: otwartego — miesiąc niezamknięty sumy kontrolnej po prostu nie ma.
    suma_kontrolna: str
    wersja_regul: str
    mozna_zamknac: bool
    #: Puste dokładnie wtedy, gdy `mozna_zamknac`.
    powod_odmowy: str
    zamkniety: bool
    #: `zamkniecie_miesiaca.zamknieto_ts`; pusty dla miesiąca otwartego.
    zamknieto_ts: str
    poza_zakresem_ksiegi: bool
    #: Brak choćby jednego wpisu KPiR w okresie (stan 3, „pusty
    #: pierwotny”). Zamknięcie pustego miesiąca jest technicznie możliwe
    #: — ekran ma o tym powiedzieć, nie odmówić.
    pusty: bool
    #: Pas ostrzegawczy stanu 9; pusty, gdy stawki na rok są zakodowane.
    ostrzezenie_regul: str
    #: Kwoty z `kwoty` i `razem_tekst` jako `Decimal` (ta sama kolejność;
    #: `None` = kwota nieznana, „—”). Ekran WWW formatuje je sam, a gdy
    #: wartości nie ma, zostawia napis usługi — nieznane nie staje się zerem.
    kwoty_dec: tuple[Decimal | None, ...] = ()
    razem: Decimal | None = None


def _katalog_konfiguracji(cfg: Konfiguracja, klucz: str) -> Path | None:
    """Katalog z `[sciezki]` albo `None`, gdy klucza w `config.toml` nie
    ma.

    `Konfiguracja.sciezka` podnosi `KeyError` dla nieznanego klucza (poza
    `xsd`, który ma wartość domyślną) — a brak wpisu `biezace` jest
    brakiem KONFIGURACJI, czyli stanem 9, nie awarią odczytu (stan 5).
    Wyjątek przepuszczony wyżej zabrałby właścicielowi cały ekran razem z
    listą kontrolną, zamiast jednego wiersza tabeli artefaktów."""
    try:
        return cfg.sciezka(klucz)
    except KeyError:
        return None


def _artefakt(nazwa: str, format_pliku: str, sciezka: Path | None) -> Artefakt:
    if sciezka is None:
        return Artefakt(nazwa=nazwa, format=format_pliku, sciezka="", gotowy=False)
    return Artefakt(
        nazwa=nazwa,
        format=format_pliku,
        sciezka=str(sciezka),
        gotowy=sciezka.is_file(),
    )



def _sciezka_jpk_v7m(
    conn: sqlite3.Connection, okres: str, *, rok: int, biezace: Path | None
) -> Path | None:
    """Gdzie leży (albo miałby leżeć) XML deklaracji miesiąca.

    Pierwszeństwo ma ścieżka Z BAZY: to ona mówi, gdzie plik naprawdę
    powstał, także wtedy, gdy `config.toml` wskazywał wtedy inny katalog.
    Konwencja nazwy jest dopiero drugim strzałem, dla okresu bez wiersza
    deklaracji. Wspólna dla obu form prawnych — JPK_V7M składa i spółka,
    i jednoosobowa działalność, i składa go tak samo."""
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (okres,)
        ).fetchone()
    finally:
        conn.row_factory = poprzednie_row_factory

    if wiersz is not None and wiersz["sciezka_xml"]:
        return Path(str(wiersz["sciezka_xml"]))
    if biezace is not None:
        return biezace / str(rok) / "jpk" / f"JPK_V7M_{okres}.xml"
    return None


def _sciezka_zestawienia_ksiag(
    conn: sqlite3.Connection, okres: str, *, eksport: Path | None
) -> Path | None:
    """Gdzie leży (albo miałby leżeć) zrzut obrotów i sald okresu
    obrotowego, do którego należy `okres` — `None`, gdy nie ma katalogu
    eksportu albo okresu obrotowego.

    Ścieżkę wylicza `uslugi.eksport.zestawienie_okresu_do_eksportu`,
    czyli DOKŁADNIE ta funkcja, która ten plik zapisuje. Do stała
    tu własna para parametrów (`na_dzien` = koniec miesiąca,
    `syntetycznie=False`), a `nazwa_pliku_zestawienia` niesie oba — więc
    przewidziana nazwa nie trafiała w zapisany plik NIGDY i krok 7
    spółki zawsze mówił „brak pliku".

    Skutkiem uzgodnienia zrzut jest CAŁOOKRESOWY, nie przycięty na
    koniec miesiąca: taki plik program naprawdę pisze po każdej mutacji
    księgi. Panel artefaktów mówi „czy plik jest", a nie „jaki plik
    chcielibyśmy mieć"."""
    if eksport is None:
        return None
    okres_obrotowy = _okres_obrotowy_miesiaca(conn, okres)
    if okres_obrotowy is None:
        return None
    _, sciezka = uslugi_eksport.zestawienie_okresu_do_eksportu(
        conn, okres_obrotowy, eksport_dir=eksport
    )
    return sciezka


def artefakty_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[Artefakt, ...]:
    """Trzy pliki, których szuka panel „Wygenerowane artefakty” makiety
    `32`, sprawdzone przez ISTNIENIE na dysku — nie przez wpis w bazie i
    nie przez domysł.

    Kontrakt wymienia dokładnie te trzy („sprawdza, które pliki (XML JPK,
    eksporty KPiR, wydruk zaliczki) istnieją”) i każdy ma w programie
    jedno, zmierzone miejsce zapisu:

    - `JPK_V7M_{okres}.xml` — `jpk.v7m.generuj` pisze do
      `cfg.sciezka("biezace") / rok / "jpk"` i UPSERT-uje ścieżkę do
      `jpk_v7m_deklaracja.sciezka_xml`. Pierwszeństwo ma ścieżka Z BAZY:
      to ona mówi, gdzie plik naprawdę powstał, także wtedy, gdy
      `config.toml` wskazywał wtedy inny katalog. Konwencja nazwy jest
      dopiero drugim strzałem, dla okresu bez wiersza deklaracji.
    - `kpir-{rok}.csv` — `kpir.eksport.eksportuj_kpir` przez
      `uslugi.eksport.eksportuj_po_zmianie`, do `cfg.sciezka("eksport")`.
      To jest „Zapisy księgowe” z makiety, i jest CSV.
    - `{okres}-zaliczka.md` — wydruk zaliczki miesięcznej
      (`podatki.deklaracja.generuj_wydruk` zapisany przez
      `gui.polecenia.zapisz_wydruk_zaliczki` i przez CLI `podatki
      zaliczka --miesiac` w to samo miejsce). To jest „Raport
      rozliczenia” z makiety, i jest plikiem tekstowym Markdown.

    BRAK W PROGRAMIE: formatu PDF. Makieta opisuje dwa z tych trzech
    plików jako `PDF` („Raport rozliczenia — Gotowy · PDF”, „Zapisy
    księgowe — Gotowe · PDF”); w całym `src/eliczydlo/` nie ma
    generatora PDF ani zależności, która by go dawała. Ta funkcja nie
    udaje, że ma — pokazuje `MD` i `CSV`. Dorobienie PDF-a jest osobnym
    zadaniem, nie przemilczeniem tutaj.

    BRAK W PROGRAMIE: rozmiaru i daty artefaktu. Makieta pisze przy
    kopii zapasowej „Zaktualizowana · dziś, 08:45”. `Artefakt` niesie
    wyłącznie `gotowy` — plik, którego nie ma, dostaje `gotowy=False` i
    pustą resztę; wstawienie tu `os.stat` dałoby datę PLIKU, nie datę
    czynności księgowej, a to są dwie różne rzeczy i tylko drugą warto
    pokazywać przy zamknięciu.

    ## Gałąź spółki

    Dwa z trzech wierszy są KPiR-owe i spółce nie odpowiadają: eksport
    `kpir-{rok}.csv` nigdy dla niej nie powstanie (brama `uslugi.kpir
    .wymagaj_kpir`), a wydruku zaliczki CIT program nie wytwarza w żadnej
    postaci — `uslugi.cit` ma wyłącznie eksport ROCZNEJ ewidencji do
    CIT-8. Spółka dostaje więc dwa wiersze: wspólną deklarację JPK_V7M i
    zrzut obrotów i sald (`ksiegi obroty --csv`). Trzeci wiersz z pustą
    ścieżką byłby gorszy niż jego brak: wyglądałby jak plik, który się
    nie wygenerował, a nie jak plik, którego program nie robi.

    Nazwę pliku zestawienia liczy `ksiegi.eksport.nazwa_pliku_
    zestawienia`, a nie własny f-string tutaj. To jest ta sama zasada, co
    przy ścieżce XML wyżej: konwencja nazwy ma JEDNO miejsce, bo dwa
    rozjeżdżają się przy pierwszej zmianie."""
    rok = int(okres[:4])
    biezace = _katalog_konfiguracji(cfg, "biezace")
    eksport = _katalog_konfiguracji(cfg, "eksport")
    sciezka_xml = _sciezka_jpk_v7m(conn, okres, rok=rok, biezace=biezace)

    if _prowadzi_ksiegi(cfg):
        return (
            _artefakt("Deklaracja JPK_V7M", "XML", sciezka_xml),
            _artefakt(
                "Zapisy księgowe (obroty i salda)",
                "CSV",
                _sciezka_zestawienia_ksiag(conn, okres, eksport=eksport),
            ),
        )

    sciezka_kpir = None if eksport is None else eksport / f"kpir-{rok}.csv"
    sciezka_zaliczki = (
        None
        if biezace is None
        else biezace / str(rok) / "deklaracje" / f"{okres}-zaliczka.md"
    )

    return (
        _artefakt("Raport rozliczenia (wydruk zaliczki)", "MD", sciezka_zaliczki),
        _artefakt("Deklaracja JPK_V7M", "XML", sciezka_xml),
        _artefakt("Zapisy księgowe (KPiR)", "CSV", sciezka_kpir),
    )


def _kwoty_zamkniecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, poza_zakresem: bool
) -> tuple[
    tuple[tuple[str, str], ...], str, str, tuple[Decimal | None, ...], Decimal | None
]:
    """`(kwoty, razem_tekst, ostrzezenie_regul, kwoty_dec, razem)` — stany 4
    i 9 rozstrzygnięte w jednym miejscu; dwa ostatnie to te same kwoty jako
    `Decimal` (`None` = nieznana).

    Gdy `podatki.stawki.czy_dostepne(rok)` jest fałszem, kwoty są
    myślnikami, a nie zerami, i wraca zdanie ostrzegawcze. `mozna_
    zamknac` tym NIE steruje: zamknięcie miesiąca jest czynnością
    KSIĘGOWĄ, nie podatkową (kontrakt, stan 9; tak samo `kpir.zamkniecie
    .zamknij_miesiac` dopuszcza miesiąc spoza zakresu reguł).

    Wyjątek `BrakStawekDlaRokuError` jest łapany MIMO sprawdzenia
    predykatem — nie na wszelki wypadek, tylko dlatego, że zostało
    ZMIERZONE: `wyliczenia_miesiaca` dla 2027 r. podnosi go z wnętrza
    `uslugi.podatki.dane_zaliczki`. Predykat i wyjątek pytają o to samo,
    ale predykat pyta o rok okresu, a wyliczenie narastające sięga też
    innych miesięcy — więc jedna droga bez drugiej zostawia ekran bez
    listy kontrolnej przy braku, który stan 9 ma pokazywać spokojnym
    pasem.

    `poza_zakresem` (stan 4) jest sprawdzany PRZED wyliczeniem i to też
    jest pomiar, nie ostrożność: `podatki.deklaracja.wylicz_narastajaco`
    podnosi dla miesiąca wcześniejszego niż `cfg.data_rozpoczecia`
    `ValueError("Zakres pusty lub odwrócony: 2026-07 > 2026-03")`, bo
    narastające liczenie idzie OD daty rozpoczęcia DO okresu i ten zakres
    wychodzi odwrócony. Miesiąc sprzed księgi nie ma kwot nie dlatego, że
    program ich nie umie policzyć, tylko dlatego, że ich NIE MA — więc
    myślnik jest tu odpowiedzią prawdziwą, a nie zastępczą. Bez tego
    sprawdzenia stan 4 („zamknięcie nie dotyczy tego okresu") pokazywałby
    się jako stan 5 („błąd odczytu"), czyli awaria zamiast wyjaśnienia.
    Zdanie ostrzegawcze zostaje wtedy PUSTE — pas stanu 9 mówi o braku
    stawek, a to jest inny powód i inne działanie naprawcze.

    ## Gałąź spółki

    Zmienia się LISTA NAZW zastępczych i warunek wejścia w wyliczenie.
    Tor ksiąg nie pyta `podatki.stawki.czy_dostepne` — ten predykat
    odpowiada o stawki PIT i składkę zdrowotną, których spółka nie ma;
    stawkę CIT rozstrzyga kartoteka podatkowa, a jej brak `wyliczenia_
    miesiaca` pokazuje już wewnątrz karty (`_pozycja_cit`), myślnikiem z
    powodem zamiast zerem. Podwójne pytanie tutaj dałoby drugi słownik
    warunków na tę samą rzecz."""
    rok = int(okres[:4])
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    nazwy_zastepcze = (
        _NAZWY_KWOT_ZAMKNIECIA_KSIEGI if ksiegi_handlowe else _NAZWY_KWOT_ZAMKNIECIA
    )
    if poza_zakresem:
        return (
            tuple((nazwa, _KWOTA_NIEZNANA) for nazwa in nazwy_zastepcze),
            _KWOTA_NIEZNANA,
            "",
            tuple(None for _ in nazwy_zastepcze),
            None,
        )
    if ksiegi_handlowe or stawki.czy_dostepne(rok):
        try:
            wyliczenia = wyliczenia_miesiaca(cfg, conn, okres)
        except stawki.BrakStawekDlaRokuError:
            pass
        else:
            return (
                tuple((p.nazwa, p.kwota_tekst) for p in wyliczenia.pozycje),
                wyliczenia.razem_tekst,
                "",
                tuple(p.kwota for p in wyliczenia.pozycje),
                wyliczenia.razem,
            )
    return (
        tuple((nazwa, _KWOTA_NIEZNANA) for nazwa in nazwy_zastepcze),
        _KWOTA_NIEZNANA,
        f"Zamknięcie zapisze się bez wersji reguł — brak zakodowanych stawek dla {rok}.",
        tuple(None for _ in nazwy_zastepcze),
        None,
    )


def podsumowanie_zamkniecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> PodsumowanieZamkniecia:
    """Składa komplet ekranu kroku 7 (makieta `32`) w jeden model widoku.

    Czysty ODCZYT — jak `stan_miesiaca`, którego jest nadbudową: nie
    otwiera transakcji, nie przyjmuje `Kontekst`, nie pisze do dziennika.
    Mutacją zamknięcia zostaje `uslugi.kpir.zamknij_miesiac_i_eksportuj`.

    ## Który słownik blokad jest prawdziwy

    Ten, który liczy `stan_miesiaca` przez `Problem.blokuje_zamkniecie` —
    i to nie jest wybór stylistyczny. `mozna_zamknac`, `powod_odmowy`,
    `lista_kontrolna`, `zamkniety` i `poza_zakresem_ksiegi` idą tu wprost
    z `stan_miesiaca(cfg, conn, okres)`, bo DOKŁADNIE ten sam warunek
    sprawdza `waliduj_gotowosc_miesiaca` wewnątrz `uslugi.kpir.zamknij_
    miesiac_i_eksportuj`, w tej samej transakcji co pieczęć. Ekran, który
    liczyłby bramkę własnym, drugim słownikiem, prędzej czy później
    pokazałby przycisk aktywny przed operacją, która i tak odmówi — albo
    (gorzej) wyszarzony tam, gdzie CLI przepuszcza. Jeden warunek, jedno
    miejsce.

    Nic tu nie jest liczone od nowa: kwoty pochodzą z `wyliczenia_
    miesiaca` (ta sama trójka PIT-36L / składka / VAT i to samo `razem_
    tekst`, które widzi krok 4), a nie z drugiego przebiegu przez
    `dane_zaliczki`.

    ## Czego ten model NIE niesie i dlaczego

    BRAK W PROGRAMIE: 64-znakowej „Ścieżki audytu (hash)” z makiety.
    `kpir.zamkniecie_roku.hash_tresci_roku` jest ROCZNY; miesięcznego
    odpowiednika (`hash_tresci_miesiaca`) nie ma, a jego zdefiniowanie —
    które tabele wchodzą do skrótu, jaka kanonizacja, co zrobić z
    remanentami rocznymi i z odpisami amortyzacyjnymi rozłożonymi na
    miesiące — jest decyzją PROJEKTOWĄ, nie mechaniką do dopisania po
    drodze. `suma_kontrolna` niesie więc to, CO PROGRAM MA:
    `zamkniecie_miesiaca.suma_kontrolna_kpir`, czyli napis
    `przychod=…;koszty=…` zapisany przy pieczęci, i pusty napis dla
    miesiąca jeszcze otwartego.

    BRAK W PROGRAMIE: „Punktu kontrolnego” `KP-2026-03-01 08:45:12`.
    Pojęcie nie istnieje w programie w żadnej postaci — ani tabeli, ani
    kolumny, ani funkcji. Nie jest tu podstawione niczym zastępczym.

    BRAK W PROGRAMIE: stanu kopii zapasowej („Zaktualizowana · dziś,
    08:45”). `core.backup.zrob_snapshot` istnieje i robi zrzut, ale
    HISTORII backupów schemat nie trzyma — nie ma tabeli, z której dałoby
    się odczytać „kiedy ostatnio”. Dlatego pole `kopia_zapasowa_opis`,
    które kontrakt wymienia w „Modelu widoku”, jest w
    `PodsumowanieZamkniecia` POMINIĘTE: puste pole na ekranie jest
    uczciwsze niż pole wypełnione datą wziętą z `mtime` pliku bazy,
    która mówi o czym innym.

    BRAK W PROGRAMIE: ponownego uwierzytelnienia („Windows Hello”).
    Uwierzytelnianie użytkownika jest poza zakresem i nie ma w
    `src/eliczydlo/` modułu, na którym mogłoby się oprzeć.

    ## Stan 3 („pusty pierwotny”) nie jest odmową

    `pusty` mówi tylko, że `kpir.widok.miesiace_dostepne` nie zna tego
    okresu. Zamknięcie miesiąca BEZ wpisów jest technicznie możliwe i
    bywa prawdziwą czynnością (miesiąc bez zdarzeń też trzeba
    zapieczętować), więc ta flaga NIE wchodzi do `mozna_zamknac` —
    jest zdaniem do pokazania, nie warunkiem."""
    rok = int(okres[:4])
    miesiac = int(okres[5:7])

    stan = stan_miesiaca(cfg, conn, okres)
    kwoty, razem_tekst, ostrzezenie_regul, kwoty_dec, razem = _kwoty_zamkniecia(
        cfg, conn, okres, poza_zakresem=stan.poza_zakresem_ksiegi
    )

    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    okres_obrotowy = (
        _okres_obrotowy_miesiaca(conn, okres) if ksiegi_handlowe else None
    )

    conn.row_factory = sqlite3.Row
    if ksiegi_handlowe:
        # Pieczęć spółki jest pieczęcią OKRESU, nie miesiąca — jej suma
        # kontrolna obejmuje cały okres i przypisanie jej do jednego
        # miesiąca byłoby nieprawdą. `zamknieto_ts` bierze się z tego, co
        # NAPRAWDĘ zaszło: z pieczęci okresu, gdy okres zamknięty, a poza
        # tym ze śladu miękkiego domknięcia w dzienniku.
        pieczec = (
            None
            if okres_obrotowy is None
            else uslugi_ksiegi.pieczec_okresu(conn, okres_obrotowy.id)
        )
        if pieczec is not None:
            zamknieto_ts = str(pieczec["zamknieto_ts"] or "")
            suma_kontrolna = str(pieczec["suma_kontrolna"] or "")
        else:
            zamknieto_ts = _domkniecie_miekkie_ts(conn, okres)
            suma_kontrolna = ""
        pusty = okres_obrotowy is None or not _dekrety_miesiaca(
            conn, okres, okres_obrotowy
        )
        wersja_regul = rejestr_regul.wersja_regul_cit(date(rok, miesiac, 1))
    else:
        wiersz = conn.execute(
            "SELECT zamknieto_ts, suma_kontrolna_kpir FROM zamkniecie_miesiaca "
            "WHERE okres = ?",
            (okres,),
        ).fetchone()
        if wiersz is None:
            zamknieto_ts = ""
            suma_kontrolna = ""
        else:
            zamknieto_ts = str(wiersz["zamknieto_ts"] or "")
            suma_kontrolna = str(wiersz["suma_kontrolna_kpir"] or "")
        pusty = okres not in kpir_widok.miesiace_dostepne(conn, rok)
        wersja_regul = rejestr_regul.wersja_regul(date(rok, miesiac, 1))

    return PodsumowanieZamkniecia(
        okres=okres,
        okres_obrotowy_id=None if okres_obrotowy is None else okres_obrotowy.id,
        okres_obrotowy_nazwa="" if okres_obrotowy is None else okres_obrotowy.nazwa,
        lista_kontrolna=stan.kroki,
        kwoty=kwoty,
        razem_tekst=razem_tekst,
        artefakty=artefakty_miesiaca(cfg, conn, okres),
        suma_kontrolna=suma_kontrolna,
        wersja_regul=wersja_regul,
        mozna_zamknac=stan.mozna_zamknac,
        powod_odmowy=stan.powod_odmowy_zamkniecia,
        zamkniety=stan.zamkniety,
        zamknieto_ts=zamknieto_ts,
        poza_zakresem_ksiegi=stan.poza_zakresem_ksiegi,
        pusty=pusty,
        ostrzezenie_regul=ostrzezenie_regul,
        kwoty_dec=kwoty_dec,
        razem=razem,
    )


class DomkniecieNieDotyczyError(KonfiguracjaError):
    """`rozliczenie domknij` wołane na podmiocie prowadzącym KPiR.

    Miękkie domknięcie istnieje dlatego, że ustawa o rachunkowości
    nie zna zamknięcia miesiąca — zna zamknięcie ksiąg za rok obrotowy
    (art. 12 ust. 2). Jednoosobowa działalność ma zamknięcie miesiąca
    PRAWDZIWE, z pieczęcią i sumą kontrolną (`kpir.zamkniecie
    .zamknij_miesiac`). Dołożenie jej drugiej, słabszej drogi domknięcia
    dałoby dwie czynności o tej samej nazwie i różnej mocy — a to jest
    dokładnie ten rodzaj rozjazdu, którego pilnuje reguła twarda 4."""

    def __init__(self) -> None:
        super().__init__(
            "Miękkie domknięcie miesiąca dotyczy wyłącznie ksiąg rachunkowych. "
            "Podatkowa księga przychodów i rozchodów ma zamknięcie miesiąca "
            "PRAWDZIWE — z pieczęcią i sumą kontrolną.\n"
            "CO ZROBIĆ: `python -m eliczydlo kpir zamknij --okres RRRR-MM`."
        )


def domknij_miesiac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    mimo_ostrzezen: bool = False,
    uzasadnienie: str | None = None,
) -> tuple[Problem, ...]:
    """Miękkie domknięcie miesiąca spółki — wymaganie.

    Zwraca blokady OBCHODZONE, tak jak `waliduj_gotowosc_miesiaca`, i
    zapisuje je w dzienniku razem z resztą śladu.

    ## Co to jest, a czego NIE JEST

    NIE jest pieczęcią. Twarde zamknięcie ksiąg zostaje tam, gdzie stoi:
    `uslugi.ksiegi.zamknij_okres` z pieczęcią z migracji 0036, i obejmuje
    OKRES OBROTOWY, bo tylko takie zamknięcie zna ustawa o rachunkowości
    (art. 12 ust. 2). Ta funkcja nie zapisuje sumy kontrolnej, nie
    blokuje dopisania dekretu do tego miesiąca i nie odbiera prawa do
    poprawki. Cena jest znana i zapisana w: właściciel może wpisać
    dekret do miesiąca, za który wysłał już JPK_V7M — program pokaże to
    jako problem w kroku 3, ale nie zabroni.

    JEST śladem. Reguła twarda 3 mówi, że dowodem jest wiersz w bazie, a
    nie napis na ekranie; status „domknięty" bez śladu byłby napisem.
    Wpis `rozliczenie_miesiac_domkniety` w `dziennik_zdarzen` niesie
    cztery rzeczy: OKRES, WERSJĘ REGUŁ użytych do sprawdzenia, LISTĘ
    SPEŁNIONYCH WARUNKÓW (statusy kroków 1–6) i — gdy domknięcie poszło
    wbrew ostrzeżeniom — listę „WBREW CZEMU" wraz z uzasadnieniem. Z tego
    wpisu da się odtworzyć, kiedy i na jakiej podstawie miesiąc uznano za
    domknięty; z napisu „domknięto" nie da się nic.

    ## Dlaczego furtka jest ta sama, co przy zamknięciu KPiR

    `waliduj_gotowosc_miesiaca` woła się tu bez zmian — razem z jej
    podziałem na blokady obchodzalne i nie oraz z wymogiem uzasadnienia
    przy obejściu. Druga, własna furtka znaczyłaby drugi słownik
    warunków; ta sama funkcja znaczy, że ekran spółki i ekran
    jednoosobowej działalności wyszarzają przycisk z tego samego powodu.

    Zapis idzie WYŁĄCZNIE do dziennika, w kopercie `operacja` i w
    transakcji — wzorem `oznacz_kontrole_zakonczona` wyżej. Nowej tabeli
    nie dokłada, bo miękkie domknięcie nie ma stanu do przechowania:
    całą jego treścią jest to, że w danej chwili warunki były spełnione."""
    if not _prowadzi_ksiegi(cfg):
        raise DomkniecieNieDotyczyError()

    obchodzone = waliduj_gotowosc_miesiaca(
        cfg, conn, okres, mimo_ostrzezen=mimo_ostrzezen, uzasadnienie=uzasadnienie
    )
    stan = stan_miesiaca(cfg, conn, okres)
    dane_po: dict[str, object] = {
        "okres": okres,
        "wersja_regul": rejestr_regul.wersja_regul_cit(
            date.fromisoformat(f"{okres}-01")
        ),
        "warunki_spelnione": [
            f"krok {krok.numer} {krok.nazwa}: {krok.status}"
            for krok in stan.kroki[:6]
        ],
        "wbrew_czemu": [
            {
                "kod": problem.kod,
                "numer_dokumentu": problem.numer_dokumentu,
                "opis": problem.opis,
            }
            for problem in obchodzone
        ],
        "uzasadnienie": (uzasadnienie or "").strip(),
    }

    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja=ZDARZENIE_DOMKNIECIE_MIESIACA,
                encja="rozliczenie_miesiaca",
                dane_po=dane_po,
            )
    return obchodzone
