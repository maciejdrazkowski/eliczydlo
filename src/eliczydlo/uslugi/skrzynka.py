"""Skrzynka pracy: WYLICZANA lista tego, co czeka na użytkownika.

## Kolejka WYJĄTKÓW, nie kolejka zadań

Zawężenie jest wiążące i jest najważniejszą decyzją tego pliku. Dla
jednej osoby bez pracowników kolejka zadań zespołu jest ceremonią, ale
kolejka WYJĄTKÓW WYMAGAJĄCYCH DECYZJI ma sens. Reguła jest tutaj, w
kodzie: pozycja
wchodzi do skrzynki wtedy i tylko wtedy, gdy program CZEGOŚ NIE WIE albo
CZEGOŚ ODMAWIA i potrzebuje człowieka. Rzecz, którą program umie zrobić
sam, nie jest pozycją skrzynki — jest jego robotą.

## Czysta funkcja stanu bazy

`skrzynka_pracy` niczego nie zapisuje i nie ma własnej tabeli. Nie ma
w szczególności stanu „przeczytane"/„nowe" ani zakładki `Nowe`: taki
stan wymagałby TABELI. Wpis „widziałem to zadanie" nie jest zdarzeniem
księgowym i
nie ma prawa powstać jako produkt uboczny otwarcia ekranu (ten sam powód,
dla którego `uslugi.diagnostyka` nic nie mutuje). Kategorie skrzynki są
więc cztery — bez `Nowe`.

Skutek uboczny jest zamierzony: dwa wywołania na niezmienionej bazie
zwracają wynik identyczny co do porządku i treści, a pozycja znika
dokładnie wtedy, gdy stan, który ją powołał, przestaje istnieć. Nie ma
czego „odhaczać" i nie ma jak zgubić pozycji przez przypadkowe
odhaczenie.

Źródło „Kalendarz publikacji” czyta tabelę `monitoring_potwierdzenia`. Zapisuje ją nie skrzynka, tylko `uslugi.monitoring.potwierdz` (przycisk w oknie, trasa strony i CLI `monitoring potwierdz`); skrzynka widzi skutek przy następnym odczycie.

## Skąd biorą się pozycje

Dziewiętnaście źródeł, każde już istniejące — ten moduł niczego nie liczy sam,
tylko AGREGUJE (wzorzec: `uslugi.diagnostyka.stan_systemu`):

| źródło | funkcja | co wnosi |
|---|---|---|
| Rozliczenie miesiąca | `uslugi.rozliczenie.stan_miesiaca` | `problemy` (blokady zamknięcia i wysyłki, duplikaty, brakujące wpisy) i `braki_konfiguracji` (pola `config.toml` blokujące JPK) |
| Zamknięcia | `uslugi.kpir.dane_zamkniec` + `stan_miesiaca` (KPiR) albo `ksiegi.model.okres_dla_daty` + `uslugi.ksiegi.dekrety_okresu` (księgi rachunkowe) | miesiące gotowe do zamknięcia albo do miękkiego domknięcia, a niezamknięte |
| Terminarz | `terminarz.model.najblizsze` z zestawem złożonym TUTAJ | nadchodzące terminy skarbowe TEGO podmiotu |
| Dosyłki offline | zapytanie o `faktura_sprzedazy` ze `status='offline'` (kolumny `offline_przypadek`, `offline_przypadek_zakonczono`, migracja 0052 i 0053) | obowiązek dosyłki do KSeF: otwarty dla zadeklarowanej awarii i niedostępności bez daty zakończenia, po terminie dla przypadków z datą |
| Zaległości | `uslugi.zaleglosci.zaleglosci` | wymagalne terminy zaliczki PIT i składki zdrowotnej bez pokrycia wpłatą; ZUA z umowy i ZWUA właściciela po terminie bez odnotowanego złożenia |
| KSeF | `uslugi.ksef.otwarte_proby` | przerwane wysyłki bez znanego wyniku |
| Certyfikat KSeF | `uslugi.diagnostyka.stan_sekretow` | certyfikat KSeF środowiska domyślnego wygasa w ciągu 30 dni: pozycja z terminem końca ważności, bo nowy certyfikat wymaga wniosku przed tym dniem |
| Dziennik | `uslugi.diagnostyka.nieudane_operacje` | nieudane biegi backupu, eksportu, pobrań |
| Automat KSeF | `uslugi.harmonogram.ostrzezenie_dla_pulpitu` | milczący albo przerwany automat pobierania |
| Rozliczenie roczne | `uslugi.podatki.dane_rozliczenia_rocznego` | karta „Brakujące elementy" |
| Umowy i polisy | `uslugi.umowy.wygasajace` | umowy i polisy wygasające w progu z `config.toml` albo wygasłe i niezamknięte |
| Stawki na nowy rok | `podatki.stawki` (`gotowosc_roku` dla osoby fizycznej, `braki_roku` dla spółki) | od 1 grudnia: osoba fizyczna dostaje brak modułu `stawki_{rok}` albo reguł PIT, składki zdrowotnej i ZUS na rok następny; spółka dostaje brak reguły CIT albo limitu zwolnienia z VAT w rejestrze, z aktami, z których wartość wziąć |
| Salda wyciągów | `uslugi.bank.rozjazdy_sald` (`bank.salda`) | rozjazd łańcucha sald (migracje 0059 i 0060): saldo otwarcia wyciągu != saldo zamknięcia poprzednika tego rachunku, z kwotą różnicy; rozstrzygnięta para nie wraca |
| Limit zwolnienia VAT | `uslugi.zwolnienie_vat.licznik` | zużycie rocznego limitu zwolnienia podmiotowego z VAT (art. 113): ostrzeżenie przy 80%, alarm przy 95%, odmowa stawek roku płynie do błędów źródeł |
| KSeF od 2027 | `uslugi.kontrole` | grudzień 2026: koniec wyjątku faktur poza KSeF (liczby offline24; limitu 10 000 zł z art. 145m program nie liczy, bo przepis liczy tylko sprzedaż udokumentowaną fakturami poza KSeF, których program nie wystawia), numer KSeF w tytule przelewu (art. 108g) — każda każe sprawdzić Dz.U. przed 1.01.2027, bo program nowelizacji nie śledzi; grudzień 2027: stan prawny kar z art. 106ni od 1.01.2028 |
| ZUS ZUA albo ZZA z umowy | `uslugi.zus.terminy_zgloszen_zus` | 7 dni od `obowiazuje_od` umowy z kodem tytułu, z przesunięciem z soboty i dnia wolnego na dzień roboczy (art. 57 § 4 KPA); rodzaj wynika z zakresu umowy (ZZA, gdy tylko zdrowotna); znika po odnotowaniu złożenia tego rodzaju tej umowy. Po upływie terminu pozycja przechodzi do `uslugi.zaleglosci.zaleglosci` jako „Po terminie” |
| Biała lista | `uslugi.kontrahenci.faktury_wymagajace_sprawdzenia` | faktury zakupu powyżej 15 000 zł bez potwierdzonego rachunku w wykazie MF |
| Limit kas | `uslugi.skrzynka._pozycje_kasy_limitu` | sprzedaż konsumentów netto powyżej progu 20 000 zł (dla podatnika rozpoczętego w roku: w proporcji do dni): w roku następnym od 1 stycznia zwolnienie nie przysługuje; w roku narastająco powyżej progu zwolnienie traci moc po dwóch miesiącach od miesiąca przekroczenia (DU/2024/1902 § 3 ust. 1, § 5 ust. 1) |
| Zapłata poza MPP | `uslugi.skrzynka._pozycje_zaplat_poza_mpp` | zapłata za fakturę zakupu z P_18A = 1 i kwotą powyżej progu, zatwierdzona jako poza MPP (`bank rozstrzygnij --mpp nie`): ryzyko do 30 % podatku od pozycji z załącznika nr 15 (płatności od 1.11.2019) i korekta kosztu wg daty wystawienia faktury |
| Ulga 90 dni | `uslugi.kontrole.rozrachunki_po_terminie` | rozrachunki ksiąg niezapłacone 90 dni po terminie: dłużnik (zwiększenie przychodu, korekta odliczonego VAT) i wierzyciel (obniżenie przychodu albo podstawy opodatkowania, korekta podatku należnego) |
| Próg skali | `uslugi.kontrole.prog_skali` | dochód narastająco wobec progu 120 000 zł (80 i 95 procent udziału); pozycja tylko przy formie wg skali; bez profilu podatkowego pozycja „Zablokowane” |
| Forma opodatkowania | `uslugi.kontrole.termin_wyboru_formy_opodatkowania` | miesiąc pierwszego przychodu z ksiąg wyznacza termin oświadczenia o formie (art. 9a ust. 2 ustawy o PIT: 20. dzień miesiąca następnego, pierwszy przychód w grudniu — koniec roku) |
| CIT na nowy rok | `uslugi.kontrole.profil_cit_pokrywa_rok` | grudzień: kartoteka podatkowa spółki nie obejmuje roku następnego albo status małego podatnika lub rozpoczynającego nie jest potwierdzony na ten rok |
| Kalendarz publikacji | `uslugi.monitoring.braki` | roczna publikacja przepisowa (minimalne wynagrodzenie, obwieszczenie o kwocie zdrowotnej) nie nadeszła, a rejestr reguł nie zna jej wartości: od 1 grudnia ostrzeżenie, po oknie brak; pozycja znika po regule w rejestrze albo po potwierdzeniu przeglądu, które działa do dnia odmowy; spółka dostaje tylko klucze czytane przez listę płac (rozstrzyga usługa `monitoring`) |

Awaria JEDNEGO źródła nie gasi skrzynki — każde jest w osobnym
`try/except`, a powód trafia do `Skrzynka.bledy_zrodel` (ten sam wzorzec
i ten sam powód co `StanSystemu.automat_blad`: puste źródło po awarii
jest nieodróżnialne od źródła, które naprawdę nic nie zgłasza, i bez
osobnego pola ekran pokazałby „nic nie czeka" tam, gdzie prawda brzmi
„nie udało się sprawdzić").

## Rodzaj księgi rozstrzyga TUTAJ

Cztery źródła mają dwie
gałęzie — `Terminarz`, `Zamknięcia`, `Rozliczenie roczne` i `Stawki na nowy rok` —
i wszystkie cztery pytają o rodzaj księgi w TYM module, przez
`uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe`. `terminarz.model`
zostaje katalogiem dat bez wiedzy o formie prawnej, a ekran
Skrzynki nie filtruje niczego sam (reguła twarda 4: okno woła tę samą
funkcję co wiersz poleceń).

Spółka nie dostaje tu terminów toru KPiR (składka ZUS, zaliczka PIT-36L,
JPK_PKPiR), podpowiedzi `kpir zamknij` ani karty rozliczenia rocznego osoby
 fizycznej. Spółka nie dostaje też źródła „Kalendarz publikacji”: wszystkie trzy
 publikacje zasilają klucze czytane wyłącznie przez tor osoby fizycznej."""

from __future__ import annotations

import calendar
import hashlib
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from eliczydlo.bank.dopasowanie import waluta_wyciagu
from eliczydlo.bank.salda import RozjazdSalda
from eliczydlo.bank.przelew_mpp import kwoty_pln_zakupu, obowiazek_mpp
from eliczydlo.bledy import (
    BankError,
    KonfiguracjaError,
    KpirError,
    KsiegiError,
    NieprawidloweDaneError,
    PodatkiError,
    VatJpkError,
)
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.odtworz import ZakupXmlError
from eliczydlo.core import odczyt
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.kontrahenci.bialalista import ZDANIE_SKUTKU_SPOZA_WYKAZU
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.kpir.stan import stan_ksiegi
from eliczydlo.ksef.dosylka import (
    termin_dosylki_awarii,
    termin_dosylki_niedostepnosci,
    termin_dosylki_offline24,
)
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as place_lista
from eliczydlo.place import pit11 as place_pit11
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as kartoteka_vat
from eliczydlo.podatki import stawki as podatki_stawki
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.podatki import ordynacja_terminy as podatki_ordynacja_terminy
from eliczydlo.podatki import pcc as podatki_pcc
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.podatki.momenty import dzien_w_polsce
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.terminarz.swieta import dzien_roboczy_numer
from eliczydlo.terminarz.model import najblizsze
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.jpk import szyfrowanie as jpk_szyfrowanie
from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import harmonogram as uslugi_harmonogram
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import kontrole as uslugi_kontrole
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import monitoring as uslugi_monitoring
from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import podatki_lokalne as uslugi_podatki_lokalne
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import tpr as uslugi_tpr
from eliczydlo.uslugi import umowy as uslugi_umowy
from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat
from eliczydlo.oss import model as oss_model
from eliczydlo.oss import sprzedaz as oss_sprzedaz
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.uslugi import przeksztalcenie as uslugi_przeksztalcenie
from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie
from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje
from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat
from eliczydlo.uslugi import nadplaty as uslugi_nadplaty
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi import zmiana_danych_podmiotu as uslugi_zmiana_danych
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import estonski as uslugi_estonski
from eliczydlo.uslugi import ift as uslugi_ift
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.place import zfss as place_zfss
from eliczydlo.zus.kedu import termin_wyrejestrowania
from eliczydlo.uslugi import sme as uslugi_sme
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi import zamkniecie_okresu as uslugi_zamkniecie
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.rejestr_vat import raport_kasy as rv_raport_kasy

__all__ = [
    "Kategoria",
    "Waga",
    "KATEGORIE",
    "liczba_pozycji_czeka",
    "PozycjaSkrzynki",
    "Skrzynka",
    "skrzynka_pracy",
    "terminy_podmiotu",
    "terminy_zapisow",
]

#: Cztery zakładki skrzynki pracy, bez `Nowe` — patrz docstring modułu.
#: Kolejność jest częścią kontraktu: ekran układa kafle licznikowe wprost
#: z `Skrzynka.liczniki` i nie ma ich po czym posortować sam.
Kategoria = Literal["Zablokowane", "Do decyzji", "Do zatwierdzenia", "Terminy"]

KATEGORIE: tuple[Kategoria, ...] = (
    "Zablokowane",
    "Do decyzji",
    "Do zatwierdzenia",
    "Terminy",
)

#: Ta sama skala co `uslugi.rozliczenie.Priorytet` — celowo TA SAMA, bo
#: większość pozycji skrzynki to `rozliczenie.Problem` przepisany na
#: wiersz listy, a dwie skale wagi w jednym oknie znaczyłyby, że kolor
#: przy pozycji zależy od tego, skąd przyszła.
Waga = Literal["Wysoki", "Średni", "Niski"]

_PORZADEK_WAGI: dict[str, int] = {"Wysoki": 0, "Średni": 1, "Niski": 2}

#: Napis wagi dla człowieka. „Waga” jest rodzaju żeńskiego, więc przymiotnik też. Wartości
#: typu `Waga` zostają męskie: po nich sortuje się i dobiera kolor, a testy je czytają.
_ETYKIETA_WAGI: dict[str, str] = {"Wysoki": "Wysoka", "Średni": "Średnia", "Niski": "Niska"}

#: Ile dni przed terminem ustawowym termin przestaje być „w tle" i staje
#: się pozycją o wadze `Wysoki`. Siedem, bo tyle wynosi odstęp między
#: dwoma cyklicznymi terminami miesiąca (20. i 25.) — próg krótszy
#: kazałby zdążyć z JPK w pięć dni, dłuższy trzymałby w skrzynce oba
#: terminy przez cały miesiąc i zamieniłby ją w kalendarz.
DNI_TERMIN_PILNY = 7


def liczba_pozycji_czeka(ile: int) -> str:
    """„1 pozycja czeka”, „2 pozycje czekają”, „22 pozycje czekają”, „5 pozycji czeka”.

    Odmiana z `rozliczenie.liczebnik`. Ekran okna i strona składają z tego zdanie nad listą,
    więc odmianę liczy usługa, a nie każdy klient osobno."""
    return uslugi_rozliczenie.liczebnik(ile, "pozycja czeka", "pozycje czekają", "pozycji czeka")


def _skrot(tekst: str) -> str:
    """Osiem znaków skrótu tekstu — do sklejania stabilnych
    identyfikatorów z pozycji, które własnego klucza nie mają (termin,
    brak konfiguracji, brakujący element roczny). Skrót zamiast surowego
    tekstu, bo identyfikator wędruje do ekranu jako klucz wiersza, a
    zdanie po polsku z przecinkami i cudzysłowami kluczem być nie
    powinno. Deterministyczny: to samo zdanie zawsze daje ten sam
    identyfikator, także między uruchomieniami programu (`hash`
    Pythona jest solony i tego NIE gwarantuje)."""
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()[:8]


@dataclass(frozen=True)
class PozycjaSkrzynki:
    """Jeden wiersz listy „Zadania" skrzynki pracy."""

    #: Stabilny klucz wiersza: ta sama sytuacja daje ten sam
    #: identyfikator przy każdym wywołaniu, także po restarcie programu.
    #: Ekran trzyma po nim zaznaczenie i pozycję przewijania przy
    #: odświeżeniu. Kształt `rodzaj:…` — patrz funkcje `_pozycje_*`.
    identyfikator: str
    kategoria: Kategoria
    waga: Waga
    #: Nagłówek wiersza — krótkie nazwanie sytuacji („Faktura z KSeF
    #: wymaga klasyfikacji").
    tytul: str
    #: JEDNO zdanie po polsku, gotowe do pokazania bez obróbki: co jest
    #: nie tak i dlaczego to czeka na człowieka.
    zdanie: str
    #: Termin, po którym lista się sortuje. `None` znaczy „nie ma daty",
    #: nie „na już" — takie pozycje idą na koniec, nie na początek.
    termin: date | None
    #: 'Dziś' / 'Jutro' / 'Po terminie od 3 dni' / '25.03.2026' — postać
    #: na ekranie. Pusty, gdy `termin` jest `None`.
    termin_tekst: str
    #: Skąd pozycja przyszła: 'KSeF', 'Bank', 'JPK', 'Terminarz',
    #: 'Zamknięcia', 'Dziennik', 'Rozliczenie roczne', 'Konfiguracja',
    #: 'Stawki', 'Kalendarz publikacji', 'VAT'. Pigułka przy wierszu
    #: na makiecie.
    zrodlo: str
    #: Nazwa ekranu, do którego odsyła wiersz — ta sama konwencja co
    #: `rozliczenie.Problem.cel_nawigacji` („Dokumenty", „Wysyłki").
    #: Pusty, gdy pozycji nie da się uczciwie przypiąć do ekranu.
    cel_nawigacji: str
    #: Czym to zdjąć: polecenie wiersza poleceń albo nazwana czynność.
    #: Odróżnia się od `cel_nawigacji`, które mówi GDZIE kliknąć —
    #: `naprawa` działa też bez okna (ten sam podział co
    #: `Problem.rozwiazanie` a `Problem.etykieta_akcji`).
    naprawa: str

    @property
    def waga_napis(self) -> str:
        """Waga do pokazania na ekranie, na stronie i w wierszu poleceń: „Wysoka”, „Średnia”, „Niska”."""
        return _ETYKIETA_WAGI[self.waga]


@dataclass(frozen=True)
class Skrzynka:
    #: Okres, dla którego liczono problemy miesiąca — 'RRRR-MM'.
    okres: str
    rok: int
    #: Posortowane: najpierw termin (bez terminu na końcu), potem waga,
    #: na końcu identyfikator. Porządek jest CAŁKOWITY, więc dwa
    #: wywołania na niezmienionej bazie dają tę samą listę.
    pozycje: tuple[PozycjaSkrzynki, ...]
    #: (kategoria, liczba) w kolejności `KATEGORIE`, poprzedzone parą
    #: ('Wszystkie', suma) — pięć kafli licznikowych.
    liczniki: tuple[tuple[str, int], ...]
    #: (nazwa źródła, komunikat) dla źródeł, które padły albo których nie policzono
    #: (certyfikat KSeF na kopii bez połączenia). Puste, gdy wszystkie policzyły się do końca.
    #: Ekran MUSI to pokazać: bez tego pusta skrzynka po awarii wygląda jak spokojny dzień.
    bledy_zrodel: tuple[tuple[str, str], ...]


#: Powód w pasie źródeł i w `bledy_zrodel`, gdy skrzynka liczy się z kopii ksiąg (okno bez połączenia, MCP).
#: Ten sam tekst w obu klientach, więc musi być prawdziwy w obu: obaj czytają kopię.
POWOD_CERTYFIKAT_NIESPRAWDZONY = (
    "nie został sprawdzony, bo ten odczyt idzie z kopii ksiąg, a certyfikat KSeF leży w sekretach serwera. "
    "Sprawdza go skrzynka czytana z serwera, czyli okno połączone z serwerem."
)
#: Powód w pasie źródeł i w `bledy_zrodel` dla korekty art. 89b liczonej z kopii (XML faktury zakupu leży na serwerze).
POWOD_KOREKTA_NIESPRAWDZONA = (
    "nie została policzona, bo termin faktury zakupu jest w XML na serwerze, a ten odczyt idzie z kopii ksiąg. "
    "Korektę pokaże skrzynka czytana z serwera, czyli okno połączone z serwerem."
)


def _termin_tekst(termin: date, dzisiaj: date) -> str:
    dni = (termin - dzisiaj).days
    if dni < 0:
        return f"Po terminie od {-dni} dni" if dni < -1 else "Po terminie od wczoraj"
    if dni == 0:
        return "Dziś"
    if dni == 1:
        return "Jutro"
    return termin.strftime("%d.%m.%Y")


def _okres_z_daty(dzien: date) -> str:
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _miesiac_wstecz(okres: str, miesiace: int) -> str:
    """`RRRR-MM` cofnięty o `miesiace` miesięcy."""
    indeks = int(okres[:4]) * 12 + int(okres[5:7]) - 1 - miesiace
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def _okresy_do_konca(
    okresy: list[ksiegi_model.OkresObrotowy], koniec: date | None
) -> list[ksiegi_model.OkresObrotowy]:
    """Okresy obrotowe przycięte do dnia `koniec`: okres, który zaczął się później, odpada,
    a okres trwający dalej kończy się tym dniem (zamknięcie ksiąg na dzień wykreślenia)."""
    if koniec is None:
        return okresy
    return [
        o if o.data_do <= koniec else replace(o, data_do=koniec)
        for o in okresy
        if o.data_od <= koniec
    ]


# --- źródło 1: problemy i braki konfiguracji bieżącego miesiąca -------------


#: Kody `rozliczenie.Problem`, których do skrzynki NIE przepisujemy, bo
#: ten sam FAKT wnosi inne, węższe źródło. Dziś jeden: otwarta próba
#: wysyłki KSeF jest jednocześnie `Problem(kod='ksef_otwarta_proba')`
#: bieżącego miesiąca i wierszem `uslugi.ksef.otwarte_proby`.
#:
#: Jedna sytuacja ma dawać JEDEN wiersz — dwa wiersze o tej samej
#: fakturze, różniące się tylko sformułowaniem, uczą właściciela, że
#: skrzynkę można przewijać bez czytania, i to jest dokładny sposób, w
#: jaki kolejka wyjątków zamienia się w kolejkę zadań. Wygrywa źródło
#: węższe (`_pozycje_ksef`), bo zna identyfikator próby i potrafi podać
#: gotowe polecenie rozstrzygające; `Problem` zna wyłącznie numer
#: faktury. Wygrywa też DLATEGO, że działa poza wybranym okresem:
#: `stan_miesiaca` widzi tylko `okres`, a przerwana wysyłka sprzed
#: dwóch miesięcy blokuje księgę tak samo.
#: `call_off_zalegly` ma już pozycję „Call-off po terminie” z `rejestr_vat.przemieszczenia.przeterminowane`, która
#: działa poza wybranym okresem, więc zaległość w `stan_miesiaca` nie może dać drugiej pozycji o tej samej wysyłce.
_KODY_POKRYTE_INDZIEJ = frozenset({"ksef_otwarta_proba", "call_off_zalegly"})


def _pozycje_rozliczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, z_brakami_konfiguracji: bool = True
) -> tuple[PozycjaSkrzynki, ...]:
    """`rozliczenie.Problem` przepisany na wiersz skrzynki. Podział na
    `Zablokowane` i `Do decyzji` idzie po `blokuje_*`, NIE po
    `priorytet` — to jest ten sam rozdział, który `Problem` opisuje w
    swoim docstringu („priorytet mówi, na co patrzeć najpierw; blokada
    mówi, czy program ma odmówić"). Nieuzgodniona pozycja wyciągu ma
    priorytet wysoki i blokady nie ma; wpadnie więc na górę listy w
    kategorii `Do decyzji`, nie do `Zablokowane`."""
    if uslugi_zaleglosci.okres_po_koncu(okres, uslugi_zaleglosci.koniec_podmiotu(cfg, conn)):
        return ()
    bramka = uslugi_rozliczenie.bramka_miesiaca(cfg, conn, okres)
    if bramka.poza_zakresem_ksiegi:
        return ()

    pozycje: list[PozycjaSkrzynki] = []
    for problem in bramka.problemy:
        if problem.kod in _KODY_POKRYTE_INDZIEJ:
            continue
        blokuje = problem.blokuje_zamkniecie or problem.blokuje_wysylke
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=(
                    f"problem:{okres}:{problem.kod}:{_skrot(problem.numer_dokumentu)}"
                ),
                kategoria="Zablokowane" if blokuje else "Do decyzji",
                waga=problem.priorytet,
                tytul=(
                    f"{problem.etykieta_akcji}: {problem.numer_dokumentu}"
                    if problem.numer_dokumentu
                    else problem.etykieta_akcji
                ),
                zdanie=problem.opis,
                termin=None,
                termin_tekst="",
                zrodlo=problem.cel_nawigacji or "Rozliczenie miesiąca",
                cel_nawigacji=problem.cel_nawigacji,
                naprawa=problem.rozwiazanie,
            )
        )

    if z_brakami_konfiguracji:
        for brak in bramka.braki_konfiguracji:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"konfiguracja:{_skrot(brak)}",
                    kategoria="Zablokowane",
                    waga="Wysoki",
                    tytul="Brakuje danych w config.toml",
                    zdanie=brak,
                    termin=None,
                    termin_tekst="",
                    zrodlo="JPK",
                    cel_nawigacji="Ustawienia firmy",
                    naprawa="Uzupełnij pole w config.toml i uruchom program ponownie.",
                )
            )
    return tuple(pozycje)


_MIESIECY_WSTECZ_ROZLICZENIA = 12


def _pozycje_rozliczenia_wstecz(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, jawny: bool
) -> tuple[PozycjaSkrzynki, ...]:
    """Problemy blokujące okresu i, gdy okres nie jest jawnie wybrany, także wcześniejszych
    niezamkniętych miesięcy (do `_MIESIECY_WSTECZ_ROZLICZENIA` wstecz). Bez tego zablokowany
    grudzień znika od 1 stycznia, a termin JPK (25.01) dalej obowiązuje i nikt tego nie widzi.
    Miesiąc zamknięty pomija się: jego problemy nic już nie blokują. Wiersz wcześniejszego
    miesiąca dostaje miesiąc w tytule, bo sam tego nie mówi. Braki konfiguracji nie zależą od miesiąca,
    więc wcześniejsze miesiące dokładają tylko swoje problemy; braki z bieżącego miesiąca już są w pozycjach."""
    pozycje = list(_pozycje_rozliczenia(cfg, conn, okres))
    if jawny:
        return tuple(pozycje)
    miesiac = okres
    try:
        miesiac_startowy: str | None = cfg.data_rozpoczecia.strftime("%Y-%m")
    except KonfiguracjaError:
        # Brak daty startu to braki konfiguracji, już wypisane w pozycjach; wtedy cofanie idzie jak dotąd.
        miesiac_startowy = None
    for _ in range(_MIESIECY_WSTECZ_ROZLICZENIA):
        miesiac = _poprzedni_okres(miesiac)
        if miesiac_startowy is not None and miesiac < miesiac_startowy:
            # Przed startem działalności nie ma zobowiązań ani profilu do sprawdzenia, więc nie ma czego blokować.
            break
        if uslugi_zamkniecie.czy_miesiac_zamkniety(cfg, conn, miesiac):
            continue
        pozycje.extend(
            replace(p, tytul=f"{p.tytul} ({miesiac})")
            for p in _pozycje_rozliczenia(cfg, conn, miesiac, z_brakami_konfiguracji=False)
        )
    return tuple(pozycje)


# --- źródło 2: miesiące gotowe do zamknięcia, a niezamknięte ---------------


def _miesiace_z_dekretami(conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy) -> tuple[str, ...]:
    """Miesiące 'RRRR-MM', w których okres obrotowy ma choć jeden dekret
    — liczone po dacie OPERACJI, tak samo jak `rozliczenie
    ._dekrety_miesiaca`. Miesiąc bez dekretu nie jest kandydatem do
    domknięcia z tego samego powodu, dla którego miesiąc bez wpisów nie
    jest kandydatem do zamknięcia KPiR."""
    return tuple(
        sorted(
            {
                str(w["data_operacji"])[:7]
                for w in uslugi_ksiegi.daty_dekretow(conn, okres.id, okres.data_od, okres.data_do)
            }
        )
    )


def _pozycje_domkniec_spolki(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_biezacy: str
) -> tuple[PozycjaSkrzynki, ...]:
    """Miesiąc ksiąg rachunkowych gotowy do MIĘKKIEGO DOMKNIĘCIA.

    Odpowiednik `_pozycje_zamkniec` po stronie spółki, a nie jego kopia:
    ksiąg rachunkowych nie zamyka się co miesiąc. Pieczęć obejmuje cały
    okres obrotowy (`ksiegi zamknij`, art. 12 ust. 2 ustawy o
    rachunkowości), a miesiąc zostawia wyłącznie ŚLAD w dzienniku
    zdarzeń — dlatego naprawa wskazuje `rozliczenie domknij`, a nie
    `kpir zamknij` (skrzynka podpowiadała polecenie, które
    spółce odmówi) ani `ksiegi zamknij` (to zamknęłoby cały rok).

    Miesiąc już domknięty odpada: `stan_miesiaca` stawia wtedy krok 7 na
    „Zakończone" (czyta ślad `rozliczenie_miesiac_domkniety`), a pozycja,
    która nie znika po wykonaniu czynności, uczy przewijania skrzynki bez
    czytania."""
    # Wszystkie otwarte okresy, nie tylko ten z 1. dniem bieżącego miesiąca: po zmianie roku obrotowego
    # miesiące poprzedniego, jeszcze niezapieczętowanego okresu nie mogą znikać ze skrzynki.
    koniec = uslugi_zaleglosci.koniec_podmiotu(cfg, conn)
    kandydaci = [
        (miesiac, okres_obrotowy)
        for okres_obrotowy in ksiegi_model.okresy(conn)
        if okres_obrotowy.status == "otwarty"
        for miesiac in _miesiace_z_dekretami(conn, okres_obrotowy)
    ]
    pozycje: list[PozycjaSkrzynki] = []
    widziane: set[str] = set()
    for miesiac, okres_obrotowy in kandydaci:
        if miesiac in widziane or miesiac >= okres_biezacy or uslugi_zaleglosci.okres_po_koncu(miesiac, koniec):
            continue
        widziane.add(miesiac)
        bramka = uslugi_rozliczenie.bramka_miesiaca(cfg, conn, miesiac)
        if bramka.poza_zakresem_ksiegi or not bramka.mozna_zamknac:
            continue
        if bramka.krok7.status == "Zakończone":
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"domkniecie:{miesiac}",
                kategoria="Do zatwierdzenia",
                waga="Wysoki",
                tytul=f"Miesiąc {miesiac} gotowy do domknięcia",
                zdanie=(
                    f"Miesiąc {miesiac} ma dekrety w okresie obrotowym "
                    f"„{okres_obrotowy.nazwa}”, przeszedł wszystkie sprawdzenia i "
                    "nie ma jeszcze śladu domknięcia — zostaje decyzja. "
                    "Domknięcie NIE jest pieczęcią: dopisanie dekretu do tego "
                    "miesiąca pozostaje dozwolone."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="Rozliczenie miesiąca",
                cel_nawigacji="Rozliczenie miesiąca",
                naprawa=f"python -m eliczydlo rozliczenie domknij --okres {miesiac}",
            )
        )
    return tuple(pozycje)


def _pozycje_przeksztalcenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Otwarcie ksiąg spółki po przekształceniu JDG: w ciągu 15 dni od dnia wpisu do KRS (art. 12 ust. 1
    pkt 3 ustawy o rachunkowości). Pozycja znika, gdy okres obrotowy obejmuje dzień wpisu, bo wtedy
    księgi są otwarte. Baza JDG takiej pozycji nie ma: jej księgi zamyka dzień wpisu, a nie otwiera."""
    if cfg.rodzaj_ksiegi != "ksiegi_handlowe":
        return ()
    wpis = podatki_cit.wpis_przeksztalcenia(conn)
    if wpis is None or ksiegi_model.okres_dla_daty(conn, wpis) is not None:
        return ()
    termin = wpis + timedelta(days=uslugi_przeksztalcenie.DNI_NA_OTWARCIE_KSIAG)
    return (
        PozycjaSkrzynki(
            identyfikator="termin:otwarcie-ksiag-przeksztalcenia",
            kategoria="Terminy",
            waga="Wysoki",
            tytul="Otwarcie ksiąg spółki po przekształceniu",
            zdanie=(
                f"Spółka powstała z przekształcenia JDG na dzień wpisu {wpis.isoformat()}, a jej księgi "
                f"nie mają okresu obrotowego od tego dnia. Otwarcie w ciągu {uslugi_przeksztalcenie.DNI_NA_OTWARCIE_KSIAG} dni "
                "(art. 12 ust. 1 pkt 3 ustawy o rachunkowości)."
            ),
            termin=termin,
            termin_tekst=_termin_tekst(termin, dzisiaj),
            zrodlo="Przekształcenie",
            cel_nawigacji="Księgi rachunkowe",
            naprawa=(
                "python -m eliczydlo ksiegi okres otworz --nazwa <nazwa> "
                "--od <RRRR-MM-DD> --do <RRRR-MM-DD>"
            ),
        ),
    )


def _pozycje_zamkniecia_przed_likwidacja(
    conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Zamknięcie okresu, który kończy się dniem przed otwarciem likwidacji, dopóki ten okres jest otwarty.

    Bez tej pozycji okres zostaje otwarty po terminie bez żadnego sygnału, bo otwarcie likwidacji go
    nie zamyka. Pozycja podaje polecenie `ksiegi zamknij --okres`, a ekran Zamknięcia to samo miejsce w oknie."""
    zamkniecie = _termin_zamkniecia_okresu_przed(conn)
    if zamkniecie is None:
        return ()
    termin, _opis, okres = zamkniecie
    dni = (termin - dzisiaj).days
    return (
        PozycjaSkrzynki(
            identyfikator=f"termin:zamkniecie-okresu-przed-likwidacja:{okres.id}",
            kategoria="Terminy",
            waga="Wysoki" if dni <= DNI_TERMIN_PILNY else "Niski",
            tytul=f"Zamknięcie okresu „{okres.nazwa}” przed likwidacją",
            zdanie=(
                f"Okres „{okres.nazwa}” kończy się dniem przed otwarciem likwidacji i jest nadal otwarty; "
                "zamknięcie (przeksięgowanie wyniku i pieczęć) to osobna czynność, a termin to 3 miesiące "
                "od otwarcia (UoR art. 12 ust. 2 pkt 6)."
            ),
            termin=termin,
            termin_tekst=_termin_tekst(termin, dzisiaj),
            zrodlo="Zamknięcia",
            cel_nawigacji="Zamknięcia",
            naprawa=(
                f"python -m eliczydlo ksiegi zamknij --okres {okres.id} --zatwierdzono <data zatwierdzenia> "
                "albo --bez-zatwierdzenia"
            ),
        ),
    )


def _pozycje_zamkniec(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, okres_biezacy: str
) -> tuple[PozycjaSkrzynki, ...]:
    """Miesiąc, który ma wpisy, nie jest zamknięty, już się skończył i
    `stan_miesiaca` mówi `mozna_zamknac` — czyli wszystko jest gotowe i
    brakuje wyłącznie decyzji. To jedyna kategoria `Do zatwierdzenia`.

    Miesiąc BIEŻĄCY jest pomijany świadomie: jeszcze trwa, więc
    „gotowy do zamknięcia" znaczyłoby tylko tyle, że nic dotąd nie
    zepsuto. Miesiąc bez wpisów też — zamykanie pustego miesiąca jest
    czynnością, ale nie jest wyjątkiem wymagającym decyzji.

    „Ma wpisy" liczy się z `kpir.stan.stan_ksiegi`, NIE z
    `WierszZamkniecia.liczba_wpisow`. To drugie pole wygląda na
    odpowiedź na to pytanie, a nią nie jest: `uslugi.kpir
    ._liczba_wpisow_zamkniec_miesiaca` czyta je z wpisu dziennika
    operacji `zamkniecie_miesiaca`, więc miesiąc NIEZAMKNIĘTY ma tam
    zawsze `None` — a tu interesują nas wyłącznie miesiące
    niezamknięte. Warunek zbudowany na tym polu odrzucałby komplet
    kandydatów i kategoria `Do zatwierdzenia` byłaby pusta zawsze.

    Podmiot na księgach rachunkowych idzie GAŁĘZIĄ OBOK
    (`_pozycje_domkniec_spolki`), a nie tędy: `uslugi.kpir.dane_zamkniec`
    i `kpir.stan.stan_ksiegi` czytają wyłącznie tor podatkowej księgi,
    więc na bazie spółki dawały pustkę nie do odróżnienia od „nic nie
    czeka"."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return _pozycje_domkniec_spolki(cfg, conn, okres_biezacy)

    # Poprzedni rok też: grudzień niezamkniętego roku nie może zniknąć 1 stycznia.
    wiersze = [w for r in (rok - 1, rok) for w in uslugi_kpir.dane_zamkniec(cfg, conn, r).miesiace]
    miesiace_z_wpisami = {m.miesiac for r in (rok - 1, rok) for m in stan_ksiegi(conn, r).miesiace}
    koniec = uslugi_zaleglosci.koniec_podmiotu(cfg, conn)
    pozycje: list[PozycjaSkrzynki] = []
    for wiersz in wiersze:
        if wiersz.zamkniety or wiersz.okres >= okres_biezacy or uslugi_zaleglosci.okres_po_koncu(wiersz.okres, koniec):
            continue
        if wiersz.okres not in miesiace_z_wpisami:
            continue
        bramka = uslugi_rozliczenie.bramka_miesiaca(cfg, conn, wiersz.okres)
        if bramka.poza_zakresem_ksiegi or not bramka.mozna_zamknac:
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"zamkniecie:{wiersz.okres}",
                kategoria="Do zatwierdzenia",
                waga="Wysoki",
                tytul=f"Miesiąc {wiersz.okres} gotowy do zamknięcia",
                zdanie=(
                    f"Miesiąc {wiersz.okres} ma wpisy, przeszedł wszystkie "
                    "sprawdzenia i nie jest zamknięty — zostaje decyzja o "
                    "zapieczętowaniu księgi."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="Zamknięcia",
                cel_nawigacji="Zamknięcia",
                naprawa=f"python -m eliczydlo kpir zamknij --okres {wiersz.okres}",
            )
        )
    return tuple(pozycje)


# --- źródło 3: terminy skarbowe --------------------------------------------


#: Dopisek do terminów, których plik program W OGÓLE NIE WYTWARZA (TPR). Bez tego zdania pozycja
#: w skrzynce brzmiałaby jak przypomnienie o kliknięciu w programie, a właściciel musi zrobić ten
#: dokument POZA nim i wrócić z potwierdzeniem. CIT-8 i e-Sprawozdanie program wytwarza, więc dostają
#: polecenie eksportu (`_zdanie_z_generatorem`), a nie ten dopisek.
_DOPISEK_BRAK_GENERATORA = (
    "Program nie wytwarza tego pliku — po złożeniu odnotuj je poleceniem "
    "`zlozenia dodaj`."
)


def _zdanie_z_generatorem(polecenie: str) -> str:
    """Zdanie dokumentu, który program wytwarza: podaje polecenie eksportu i odnotowanie złożenia."""
    return f"Plik wytwarza program: `{polecenie}`; po złożeniu odnotuj go poleceniem `zlozenia dodaj`."


def _zdanie_sprawozdania(okres: ksiegi_model.OkresObrotowy) -> str:
    """e-Sprawozdanie program wytwarza tylko za okres kończący się 31.12 (`ksiegi sprawozdanie xml`)."""
    if okres.data_do == date(okres.data_do.year, 12, 31):
        return _zdanie_z_generatorem(f"python -m eliczydlo ksiegi sprawozdanie xml --rok {okres.data_do.year}")
    return _DOPISEK_BRAK_GENERATORA


def _koniec_miesiaca(rok: int, miesiac: int) -> date:
    """Ostatni dzień wskazanego miesiąca — bez `calendar`, bo jedyne, co
    z niego było potrzebne, to ta jedna arytmetyka."""
    if miesiac == 12:
        return date(rok, 12, 31)
    return date(rok, miesiac + 1, 1) - timedelta(days=1)


def termin_cit8(dzien_bilansowy: date) -> date:
    """Termin złożenia CIT-8 dla dnia bilansowego (zob. `_termin_cit8`)."""
    return _termin_cit8(dzien_bilansowy)


def _termin_cit8(dzien_bilansowy: date) -> date:
    """Termin złożenia CIT-8 — KONIEC trzeciego miesiąca po dniu
    bilansowym, art. 27 ust. 1 ustawy o CIT („do końca trzeciego miesiąca
    roku następnego").

    Liczony od `okres_obrotowy.data_do`, NIE od 31 grudnia: rok podatkowy
    spółki wolno przesunąć względem kalendarza (migracja 0033), a wtedy
    kalendarzowe 30 kwietnia jest cudzą datą."""
    rok = dzien_bilansowy.year + (1 if dzien_bilansowy.month > 9 else 0)
    miesiac = (dzien_bilansowy.month + 3 - 1) % 12 + 1
    return _koniec_miesiaca(rok, miesiac)


def _termin_sprawozdania(dzien_bilansowy: date) -> date:
    """Termin sporządzenia sprawozdania finansowego — dzień bilansowy
    PLUS TRZY MIESIĄCE arytmetycznie, art. 52 ust. 1 ustawy o
    rachunkowości („nie później niż w ciągu 3 miesięcy od dnia
    bilansowego").

    To NIE JEST ta sama data co `_termin_cit8` i do była
    dla roku obrotowego kończącego się 30.09 CIT-8
    przypada 31.12 (koniec trzeciego miesiąca), a sprawozdanie 30.12
    (trzy miesiące od dnia bilansowego). Zbieżność przy 31 grudnia jest
    przypadkiem arytmetyki, nie wspólną regułą — dwie podstawy prawne,
    dwie funkcje.

    Dzień miesiąca przycinany do długości miesiąca docelowego (30.11 +
    3 miesiące = 28 albo 29 lutego), bo inaczej data nie istnieje."""
    rok = dzien_bilansowy.year + (1 if dzien_bilansowy.month > 9 else 0)
    miesiac = (dzien_bilansowy.month + 3 - 1) % 12 + 1
    koniec = _koniec_miesiaca(rok, miesiac)
    return min(date(rok, miesiac, 1) + timedelta(days=dzien_bilansowy.day - 1), koniec)


def _o_miesiace(dzien: date, miesiace: int) -> date:
    """`dzien` przesunięty o `miesiace` arytmetycznie, dzień przycinany do
    długości miesiąca docelowego (31.12 + 6 miesięcy = 30.06)."""
    indeks = dzien.month - 1 + miesiace
    rok, miesiac = dzien.year + indeks // 12, indeks % 12 + 1
    return date(rok, miesiac, min(dzien.day, _koniec_miesiaca(rok, miesiac).day))


def _termin_zatwierdzenia(dzien_bilansowy: date) -> date:
    """Termin zatwierdzenia sprawozdania przez zgromadzenie: 6 miesięcy od
    dnia bilansowego (art. 53 ust. 1 ustawy o rachunkowości)."""
    return _o_miesiace(dzien_bilansowy, 6)


def _termin_zestawienia_obrotow(dzien_bilansowy: date) -> date:
    """Zestawienie obrotów i sald za rok obrotowy: do 85. dnia po dniu
    bilansowym (art. 24 ust. 5 pkt 2 ustawy o rachunkowości)."""
    return dzien_bilansowy + timedelta(days=85)


#: Dopisek do terminu aktualizacji CRBR po zmianie w KRS. Zmiana zarządu sama nie zmienia danych z
#: art. 59 (nazwy, siedziby, beneficjenta), więc program pokazuje termin z tym zastrzeżeniem, a nie obowiązek.
_DOPISEK_CRBR_PO_ZMIANIE_KRS = (
    "Aktualizacja jest potrzebna, gdy zmiana dotyczy danych z CRBR (nazwy, siedziby albo beneficjenta "
    "rzeczywistego). Sama zmiana składu zarządu jej nie wywołuje, chyba że zarząd zastępuje beneficjenta "
    "(art. 2 ust. 2 pkt 1 lit. a tiret piąte)."
)


def _termin_crbr(data_zdarzenia: date) -> date | None:
    """Termin zgłoszenia albo aktualizacji w CRBR: 14 dni roboczych od zdarzenia (art. 60 ust. 1 pkt 1,
    ust. 1a pkt 1 i ust. 2 ustawy o przeciwdziałaniu praniu pieniędzy). Zdarzenie sprzed wejścia w życie
    rozdziału 6 nie rodzi obowiązku, więc nie ma terminu (`None`)."""
    klucz = rejestr_regul.CRBR_TERMIN_DNI_ROBOCZYCH
    if data_zdarzenia < rejestr_regul.poczatek(klucz):
        return None
    return dzien_roboczy_numer(data_zdarzenia, int(rejestr_regul.wartosc(klucz, data_zdarzenia)))


def _brak_crbr_wpis_przed_rozdzialem_6(data_wpisu: date) -> _BrakTerminu:
    """Wpis do KRS przed wejściem w życie rozdziału 6 zgłasza beneficjentów w 9 miesięcy od tego wejścia
    (art. 195 ustawy o przeciwdziałaniu praniu pieniędzy), czyli do 13.07.2020. Ten dzień minął, więc lista
    terminów go nie pokaże. Program nie prowadzi zapisu zgłoszeń do CRBR, więc nie wie, czy je złożono:
    zostaje uwaga do sprawdzenia, a nie termin."""
    poczatek = rejestr_regul.poczatek(rejestr_regul.CRBR_TERMIN_DNI_ROBOCZYCH)
    koniec = _o_miesiace(poczatek, 9)
    return _BrakTerminu(
        identyfikator=f"termin:crbr-przed-rozdzialem-6:{data_wpisu.isoformat()}",
        tytul="Zgłoszenie beneficjentów do CRBR po wpisie sprzed rozdziału 6",
        zdanie=(
            f"Spółka wpisana do KRS {data_wpisu.isoformat()}, przed {poczatek.strftime('%d.%m.%Y')}, miała zgłosić "
            f"beneficjentów rzeczywistych do CRBR do {koniec.strftime('%d.%m.%Y')} (art. 195 ustawy o przeciwdziałaniu "
            "praniu pieniędzy). Program nie prowadzi zapisu zgłoszeń do CRBR, więc nie wie, czy je złożono."
        ),
        cel_nawigacji="",
        naprawa="Sprawdź w CRBR, czy zgłoszenie jest. Program nie składa zgłoszeń do CRBR.",
    )


def _terminy_zdarzen(
    zdarzenia: tuple[uslugi_zdarzenia.Zdarzenie, ...],
    zakonczony: ksiegi_model.OkresObrotowy | None,
) -> tuple[list[tuple[date, str]], list[tuple[date, str]], list[_BrakTerminu]]:
    """`(przesuwane, nieprzesuwane, braki)` z dat zdarzeń spółki.

    Terminy rejestrowe (NIP, REGON, CRBR, KRS, otwarcie ksiąg) i PCC od umowy
    spółki liczą się z dat wpisanych przez człowieka. Pozycji bez daty nie ma:
    program nie wie, że zdarzenie zaszło, dopóki ktoś go nie wpisze.
    Termin roczny (zatwierdzenie, KRS po uchwale) liczy się z dnia bilansowego
    zakończonego okresu i wymaga uchwały z tym dniem bilansowym; bez niej
    wraca brak, nie data z kalendarza."""
    przesuwane: list[tuple[date, str]] = []
    nieprzesuwane: list[tuple[date, str]] = []
    braki: list[_BrakTerminu] = []

    pierwsze = [z.data for z in zdarzenia if z.rodzaj in ("umowa_spolki", "wpis_krs")]
    if pierwsze:
        nieprzesuwane.append(
            (
                min(pierwsze) + timedelta(days=15),
                "Otwarcie ksiąg rachunkowych: 15 dni od pierwszego zdarzenia",
            )
        )

    for zdarzenie in zdarzenia:
        if zdarzenie.rodzaj == "wpis_krs":
            nieprzesuwane.append(
                (
                    zdarzenie.data + timedelta(days=21),
                    f"NIP i REGON po wpisie do KRS z {zdarzenie.data.isoformat()}",
                )
            )
            termin_crbr = _termin_crbr(zdarzenie.data)
            if termin_crbr is not None:
                nieprzesuwane.append(
                    (
                        termin_crbr,
                        f"Zgłoszenie do CRBR po wpisie do KRS z {zdarzenie.data.isoformat()}",
                    )
                )
            else:
                braki.append(_brak_crbr_wpis_przed_rozdzialem_6(zdarzenie.data))
        elif zdarzenie.rodzaj == "zbycie_udzialow":
            termin_crbr = _termin_crbr(zdarzenie.data)
            if termin_crbr is not None:
                nieprzesuwane.append(
                    (
                        termin_crbr,
                        f"Zgłoszenie do CRBR po zbyciu udziałów z {zdarzenie.data.isoformat()}",
                    )
                )
        elif zdarzenie.rodzaj == "zmiana_krs":
            nieprzesuwane.append(
                (
                    zdarzenie.data + timedelta(days=7),
                    f"Zgłoszenie zmiany do KRS z {zdarzenie.data.isoformat()}",
                )
            )
            termin_crbr = _termin_crbr(zdarzenie.data)
            if termin_crbr is not None:
                nieprzesuwane.append(
                    (
                        termin_crbr,
                        f"Aktualizacja CRBR po zmianie w KRS z {zdarzenie.data.isoformat()}\n"
                        f"{_DOPISEK_CRBR_PO_ZMIANIE_KRS}",
                    )
                )
        elif zdarzenie.rodzaj == "umowa_spolki" and zdarzenie.forma == "s24":
            kwota = podatki_pcc.podatek_od_umowy_spolki(
                zdarzenie.kapital_grosze or 0,
                zdarzenie.oplaty_grosze or 0,
                zdarzenie.data,
            )
            if kwota > 0:
                przesuwane.append(
                    (
                        podatki_pcc.termin_zaplaty(zdarzenie.data),
                        f"PCC od umowy spółki z {zdarzenie.data.isoformat()}: {kwota} zł",
                    )
                )

    if zakonczony is None:
        return przesuwane, nieprzesuwane, braki
    uchwaly = [
        z
        for z in zdarzenia
        if z.rodzaj == "uchwala_zatwierdzenia" and z.bilans == zakonczony.data_do
    ]
    nieprzesuwane.append(
        (
            _termin_zestawienia_obrotow(zakonczony.data_do),
            f"Zestawienie obrotów i sald za okres obrotowy „{zakonczony.nazwa}”",
        )
    )
    nieprzesuwane.append(
        (
            _termin_zatwierdzenia(zakonczony.data_do),
            f"Zatwierdzenie sprawozdania za okres obrotowy „{zakonczony.nazwa}” przez zgromadzenie",
        )
    )
    if uchwaly:
        ostatnia = max(uchwaly, key=lambda z: z.data)
        nieprzesuwane.append(
            (
                ostatnia.data + timedelta(days=15),
                f"Złożenie sprawozdania w KRS za okres obrotowy „{zakonczony.nazwa}”, 15 dni od uchwały",
            )
        )
    else:
        braki.append(_brak_uchwaly(zakonczony))
    return przesuwane, nieprzesuwane, braki


def _brak_uchwaly(zakonczony: ksiegi_model.OkresObrotowy) -> _BrakTerminu:
    """Termin złożenia sprawozdania w KRS liczy się od uchwały, której nie ma."""
    return _BrakTerminu(
        identyfikator=f"termin:brak-uchwaly:{zakonczony.data_do.isoformat()}",
        tytul="Brak uchwały zatwierdzającej: termin KRS niepoliczalny",
        zdanie=(
            f"Okres obrotowy „{zakonczony.nazwa}” nie ma wpisanej uchwały zatwierdzającej "
            "sprawozdanie, więc termin złożenia w KRS nie jest policzalny."
        ),
        cel_nawigacji="",
        naprawa=(
            "python -m eliczydlo zdarzenia dodaj --rodzaj uchwala_zatwierdzenia "
            f"--bilans {zakonczony.data_do.isoformat()} --data <data uchwały>"
        ),
    )


#: Początki opisów terminów zgłoszeń ZUS: ZUA albo ZZA z umowy (`uslugi.zus.terminy_zgloszen_zus`) i ZWUA właściciela
#: (`_terminy_zakonczenia`). Zgłoszenie składa się z kartoteki płacowej, więc Skrzynka wiąże je z „Osoby i umowy”,
#: a nie z deklaracjami podatkowymi.
_PREFIKSY_TERMINOW_ZUS = ("ZUS ZUA, umowa nr ", "ZUS ZZA, umowa nr ", "ZUS ZWUA ")


def _polecenie_zlozenia(rodzaj: str, rok: str) -> str:
    """Polecenie odnotowania złożenia dokumentu, którego program nie wytwarza. `rodzaj` podaje się
    już w cudzysłowie, jeśli ma spacje. Rok to okres rejestru złożeń (`RRRR`), wymagany dla CIT-8."""
    return (
        f"python -m eliczydlo zlozenia dodaj --kanal inny --rodzaj {rodzaj} "
        f"--okres {rok} --zlozono <data z potwierdzenia>"
    )


def _pozycja_terminu(termin: terminarz_model.Termin, dzisiaj: date) -> PozycjaSkrzynki:
    dni = (termin.data - dzisiaj).days
    zgloszenie_zus = termin.opis.startswith(_PREFIKSY_TERMINOW_ZUS)
    tytul, _, dopisek = termin.opis.partition("\n")
    if termin.naprawa is not None:
        naprawa = termin.naprawa
    elif zgloszenie_zus:
        naprawa = "Sprawdź termin w panelu Zgłoszenia ZUS na ekranie Osoby i umowy."
    else:
        naprawa = "Sprawdź kwotę i termin na ekranie Podatki i deklaracje."
    return PozycjaSkrzynki(
        identyfikator=(
            f"termin:{termin.data_ustawowa.isoformat()}:{_skrot(termin.opis)}"
        ),
        kategoria="Terminy",
        waga="Wysoki" if dni <= DNI_TERMIN_PILNY else "Niski",
        tytul=tytul,
        zdanie=(
            f"Termin {termin.data.strftime('%d.%m.%Y')}"
            + (
                " (przesunięty z "
                f"{termin.data_ustawowa.strftime('%d.%m.%Y')}, bo termin "
                "ustawowy przypadał w dzień wolny)"
                if termin.data != termin.data_ustawowa
                else ""
            )
            + f": {tytul}."
            + (f" {dopisek}" if dopisek else "")
        ),
        termin=termin.data,
        termin_tekst=_termin_tekst(termin.data, dzisiaj),
        zrodlo="Terminarz",
        cel_nawigacji="Osoby i umowy" if zgloszenie_zus else "Podatki i deklaracje",
        naprawa=naprawa,
    )


@dataclass(frozen=True)
class _BrakTerminu:
    """Termin, którego program POLICZYĆ NIE UMIE, razem z powodem.

    Jeden opis braku obsługuje dwa ekrany: Skrzynka robi z niego kartę
    (`_pozycje_towarzyszace`), Pulpit — jedno zdanie pod listą
    terminów. Bez tego typu
    powód istniałby tylko w Skrzynce, a Pulpit spółki bez okresu
    obrotowego wyglądałby dokładnie jak „nic nie czeka"."""

    identyfikator: str
    tytul: str
    zdanie: str
    cel_nawigacji: str
    naprawa: str


#: Ogłoszenie o otwarciu likwidacji (KSH art. 279) bez daty. Od niej liczy się podział majątku
#: (art. 286 § 1), więc bez niej program nie wie, kiedy spółka może dzielić majątek.
_BRAK_OGLOSZENIA_LIKWIDACJI = _BrakTerminu(
    identyfikator="termin:ogloszenie-likwidacji",
    tytul="Ogłoszenie o otwarciu likwidacji i wezwanie wierzycieli (art. 279 KSH)",
    zdanie=(
        "Likwidatorzy ogłaszają o rozwiązaniu spółki i otwarciu likwidacji, wzywając wierzycieli do zgłoszenia "
        "wierzytelności w terminie trzech miesięcy od ogłoszenia (art. 279 KSH). Bez daty ogłoszenia program "
        "nie policzy najwcześniejszego podziału majątku (art. 286 § 1 KSH)."
    ),
    cel_nawigacji="",
    naprawa="python -m eliczydlo ksiegi likwidacja ogloszenie --data RRRR-MM-DD",
)

def _brak_tpr_bez_okresu(najwczesniej: date) -> _BrakTerminu:
    """Sprzedaż z podmiotem powiązanym poza każdym okresem obrotowym: termin TPR
    liczy się od okresu, a bez niego program nie wie, który rok jest tego rokiem."""
    return _BrakTerminu(
        identyfikator="termin:tpr-bez-okresu",
        tytul="Informacja TPR: sprzedaż z podmiotem powiązanym poza okresem obrotowym",
        zdanie=(
            f"Sprzedaż z podmiotem powiązanym z dnia {najwczesniej.strftime('%d.%m.%Y')} nie wpada w żaden "
            "okres obrotowy, więc program nie policzy terminu informacji o cenach transferowych "
            "(art. 11t ust. 1 ustawy o CIT)."
        ),
        cel_nawigacji="Księgi rachunkowe",
        naprawa=(
            "python -m eliczydlo ksiegi okres otworz --nazwa <nazwa> "
            "--od <RRRR-MM-DD> --do <RRRR-MM-DD>"
        ),
    )


#: Baza bez ani jednego okresu obrotowego — jedyny powód, dla którego po
# termin CIT-8 i termin sprawozdania są niepoliczalne.
#: Okres OTWARTY, ale jeszcze niezakończony, powodem NIE JEST: obowiązek
#: roczny wtedy jeszcze nie powstał, więc jego brak na liście nie jest
#: brakiem wiedzy.
_BRAK_OKRESU = _BrakTerminu(
    identyfikator="termin:brak-okresu-obrotowego",
    tytul="Brak okresu obrotowego — terminy CIT-8 i sprawozdania niepoliczalne",
    zdanie=(
        "Baza nie ma ani jednego okresu obrotowego, a termin CIT-8 i termin "
        "sprawozdania finansowego liczą się od ostatniego dnia okresu "
        "(art. 27 ust. 1 ustawy o CIT, art. 52 ust. 1 ustawy o "
        "rachunkowości) — program nie podstawia tu 31 grudnia ani żadnej "
        "innej daty z kalendarza."
    ),
    cel_nawigacji="Księgi rachunkowe",
    naprawa=(
        "python -m eliczydlo ksiegi okres otworz --nazwa <nazwa> "
        "--od <RRRR-MM-DD> --do <RRRR-MM-DD>"
    ),
)

#: Bez kartoteki podatkowej program nie wie, czy spółka płaci zaliczki
#: miesięcznie, czy kwartalnie (`podatki.cit.miesiace_zaliczek`).
#: Wpisanie 20. dnia KAŻDEGO miesiąca byłoby dla spółki kwartalnej datą
# wymyśloną, wbrew regule twardej 5.
_BRAK_KARTOTEKI_CIT = _BrakTerminu(
    identyfikator="termin:brak-kartoteki-cit",
    tytul="Brak kartoteki podatkowej — termin zaliczki CIT niepoliczalny",
    zdanie=(
        "Nie wiadomo, za które miesiące spółka płaci zaliczkę CIT — "
        "miesięcznie czy kwartalnie (art. 25 ust. 1a i ust. 1b ustawy o "
        "CIT). Program nie wpisuje tu 20. dnia każdego miesiąca: dla spółki "
        "na zaliczkach kwartalnych byłaby to data wymyślona."
    ),
    cel_nawigacji="Podatek CIT",
    # Nazwy przełączników przepisane z parsera (`__main__.py`, `cit
    # profil ustal`), nie z pamięci: podpowiedź naprawy, której program
    # nie zna, jest gorsza od jej braku.
    naprawa=(
        "python -m eliczydlo cit profil ustal --od <RRRR-MM-DD> "
        "--status <maly|rozpoczynajacy|pozostaly|ryczalt> "
        "--zaliczki <miesieczna|kwartalna> --podstawa '<skąd wiadomo>'"
    ),
)


def _spolka_ryczalt(conn: sqlite3.Connection, dzien: date) -> bool:
    """Kartoteka CIT obowiązująca w `dzien` to ryczałt od dochodów spółek. Bez kartoteki odpowiedź brzmi nie;
    brak kartoteki zgłasza zaliczka (`_BRAK_KARTOTEKI_CIT`). Termin rozlicza się według statusu z ostatniego dnia
    okresu, którego dotyczy, a nie z dzisiaj: po zmianie formy od 1.01 klasyczny rok nadal ma zaliczkę i CIT-8."""
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=dzien)
    return profil is not None and profil.status_podatnika == "ryczalt"


def _brak_okresu_na_dzis(dzisiaj: date) -> _BrakTerminu:
    """Okresy w bazie SĄ, ale dzisiejszy dzień do żadnego nie należy —
    luka między okresami albo dzień sprzed pierwszego z nich. Zaliczka
    CIT liczy się narastająco w okresie, więc bez okresu obejmującego
    dziś nie ma za co jej policzyć."""
    return _BrakTerminu(
        identyfikator="termin:dzis-poza-okresami",
        tytul="Dzisiejszy dzień poza okresami obrotowymi — zaliczka CIT niepoliczalna",
        zdanie=(
            f"Dzień {dzisiaj.isoformat()} nie należy do żadnego okresu "
            "obrotowego w tej bazie, a zaliczka CIT liczy się narastająco w "
            "okresie (art. 25 ust. 1 ustawy o CIT) — nie ma okresu, za który "
            "miałaby się policzyć."
        ),
        cel_nawigacji="Księgi rachunkowe",
        naprawa=(
            "python -m eliczydlo ksiegi okres otworz --nazwa <nazwa> "
            "--od <RRRR-MM-DD> --do <RRRR-MM-DD>"
        ),
    )


def _brak_dalszych_zaliczek(nazwa_okresu: str) -> _BrakTerminu:
    """Okres ma kartotekę i miesiące zaliczek, ale termin każdej z nich
    już minął — zostaje rozliczenie roczne. Zdanie, nie polecenie: nie
    ma tu czego naprawiać."""
    return _BrakTerminu(
        identyfikator="termin:zaliczki-cit-po-terminie",
        tytul="Brak kolejnej zaliczki CIT w tym okresie obrotowym",
        zdanie=(
            f"Okres obrotowy „{nazwa_okresu}” nie ma już zaliczki CIT, której "
            "termin by nie minął — rozliczenie okresu zamyka CIT-8."
        ),
        cel_nawigacji="Podatek CIT",
        naprawa="Sprawdź zapłacone zaliczki na ekranie Podatek CIT.",
    )


def okresy_zlozone(conn: sqlite3.Connection, warunek: str) -> frozenset[int]:
    """Id okresów obrotowych, za które jest złożenie spełniające `warunek`.

    Rejestr złożeń trzyma tylko rok okresu (`RRRR`, rok początku). Gdy w tym roku jest jeden okres, każde złożenie
    za rok dotyczy jego. Gdy są dwa albo więcej okresów o tym samym kluczu, np. przed i po otwarciu likwidacji,
    złożenia paruje się z okresami po kolei, od najwcześniejszego końca: złożenie zalicza się do okresu, jeśli jego
    data jest późniejsza niż koniec tego okresu. Złożenie przed końcem okresu nie może go zamknąć, bo CIT-8 i
    sprawozdanie składa się po dniu bilansowym."""
    okresy = ksiegi_model.okresy(conn)
    zlozone: set[int] = set()
    for rok in {o.data_od.year for o in okresy}:
        grupa = sorted((o for o in okresy if o.data_od.year == rok), key=lambda o: o.data_do)
        daty = zlozenia_model.daty_zlozen_warunkiem(conn, warunek, str(rok))
        if len(grupa) == 1:
            if daty:
                zlozone.add(grupa[0].id)
            continue
        for okres in grupa:
            dopasowana = next((d for d in daty if d > okres.data_do), None)
            if dopasowana is not None:
                daty.remove(dopasowana)
                zlozone.add(okres.id)
    return frozenset(zlozone)


def _termin_zaliczki_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, koniec: date | None = None
) -> tuple[tuple[date, str] | None, _BrakTerminu | None]:
    """`(termin, None)` albo `(None, brak)` dla najbliższej zaliczki CIT.

    Zaliczka za ostatni miesiąc albo kwartał roku podatkowego ma termin już w następnym roku, więc
    najpierw liczą się miesiące okresu, który skończył się przed `dzisiaj`. Odnotowane złożenie CIT-8 za ten okres
    nie zdejmuje zaliczki: zaliczki za ostatni miesiąc nie wpłaca się tylko przy zapłacie podatku (art. 25 ust. 1a
    ustawy o CIT), a program zapłaty nie widzi, więc termin zostaje z warunkiem w zdaniu."""
    zakonczone = [o for o in ksiegi_model.okresy(conn) if o.data_do < dzisiaj]
    if zakonczone:
        poprzedni = max(zakonczone, key=lambda o: o.data_do)
        if not _spolka_ryczalt(conn, poprzedni.data_do):
            zeznanie = poprzedni.id in okresy_zlozone(conn, zlozenia_model.WARUNEK_CIT8)
            termin, _ = _termin_zaliczki_okresu(
                cfg, conn, poprzedni, dzisiaj, koniec, zeznanie_zlozone=zeznanie
            )
            if termin is not None:
                return termin, None
    okres = ksiegi_model.okres_dla_daty(conn, dzisiaj)
    if okres is None:
        return None, (
            _BRAK_OKRESU
            if not ksiegi_model.okresy(conn)
            else _brak_okresu_na_dzis(dzisiaj)
        )
    # Spółka na ryczałcie nie płaci zaliczek CIT (art. 28h ust. 1 ustawy o CIT). To fakt, który program zna,
    # więc nie jest brakiem wiedzy i nie trafia do braków skrzynki.
    if _spolka_ryczalt(conn, okres.data_do):
        return None, None
    return _termin_zaliczki_okresu(cfg, conn, okres, dzisiaj, koniec)


#: Warunek z art. 25 ust. 1a ustawy o CIT dopisany do terminu zaliczki, gdy zeznanie za okres już odnotowano.
_DOPISEK_ZEZNANIE_ZLOZONE = (
    "Zeznanie za ten okres odnotowano, ale zaliczki za ostatni miesiąc nie wpłaca się tylko wtedy, gdy zeznanie "
    "złożono przed tym terminem i zapłacono podatek (art. 25 ust. 1a ustawy o CIT). Program nie widzi zapłaty, "
    "więc pozycja zostaje do terminu."
)


def _termin_zaliczki_okresu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: ksiegi_model.OkresObrotowy,
    dzisiaj: date,
    koniec: date | None,
    *,
    zeznanie_zlozone: bool = False,
) -> tuple[tuple[date, str] | None, _BrakTerminu | None]:
    """Najbliższy niemniony termin zaliczki CIT z miesięcy jednego okresu obrotowego.

    Które miesiące spółka rozlicza zaliczką, rozstrzyga `uslugi.cit.miesiace_zaliczek`, czyli
    częstotliwość zaliczek z kartoteki podatkowej. Zwracana jest data ustawowa (20. dzień miesiąca po
    miesiącu rozliczeniowym); na dzień roboczy przesuwa ją `najblizsze` (art. 12 § 5 Ordynacji)."""
    try:
        miesiace = uslugi_cit.miesiace_zaliczek(cfg, conn, okres_id=okres.id)
    except PodatkiError as blad:
        if blad.kod != "podatki.profil_cit_nieustalony":
            raise
        return None, _BRAK_KARTOTEKI_CIT

    # Zaliczka kwartalna obejmuje trzy miesiące kończące się miesiącem rozliczeniowym, więc odpada
    # dopiero wtedy, gdy jej PIERWSZY miesiąc jest po wykreśleniu, a nie gdy po nim jest miesiąc rozliczeniowy.
    wstecz = 2 if uslugi_cit.czestotliwosc_zaliczek(conn, okres_id=okres.id) == "kwartalna" else 0
    opis = terminarz_model.REGULA_ZALICZKA_CIT[1]
    for miesiac in miesiace:
        # Zaliczka, której okres zaczyna się po wykreśleniu, nie powstaje, więc nie ma ani terminu, ani braku.
        if uslugi_zaleglosci.okres_po_koncu(_miesiac_wstecz(miesiac, wstecz), koniec):
            return None, None
        rok_m, numer_m = int(miesiac[:4]), int(miesiac[5:7])
        rok_t, numer_t = (rok_m + 1, 1) if numer_m == 12 else (rok_m, numer_m + 1)
        dzien = terminarz_model.dzien_terminu(
            terminarz_model.REGULA_ZALICZKA_CIT, date(rok_m, numer_m, 1)
        )
        ustawowa = date(rok_t, numer_t, dzien)
        if terminarz_model.przesun_na_dzien_roboczy(ustawowa) >= dzisiaj:
            dopisek = f"\n{_DOPISEK_ZEZNANIE_ZLOZONE}" if zeznanie_zlozone else ""
            return (ustawowa, f"{opis} za {miesiac} (narastająco){dopisek}"), None
    return None, _brak_dalszych_zaliczek(okres.nazwa)


def _ostatni_zakonczony_okres(
    okresy: list[ksiegi_model.OkresObrotowy], dzisiaj: date
) -> ksiegi_model.OkresObrotowy | None:
    """Okres obrotowy o najpóźniejszym `data_do` spośród tych, które JUŻ
    SIĘ SKOŃCZYŁY — niezależnie od statusu.

    Status („otwarty"/„zamknięty") mówi o pieczęci księgowej, a termin
    złożenia CIT-8 i sporządzenia sprawozdania biegnie od DNIA
    BILANSOWEGO, nie od pieczęci. Do oba terminy liczyły się
    wyłącznie z okresu OTWARTEGO zawierającego dziś, więc znikały
    dokładnie w chwili, w której obowiązek stawał się realny: rok
    zapieczętowany w styczniu zabierał z ekranu termin z 31 marca
    ."""
    zakonczone = [o for o in okresy if o.data_do < dzisiaj]
    if not zakonczone:
        return None
    return max(zakonczone, key=lambda o: o.data_do)


def _lata_wyplat_zatwierdzonych(conn: sqlite3.Connection) -> set[int]:
    """Lata, w których jest zatwierdzona lista płac z wypłatą."""
    return {
        lista.data_wyplaty.year
        for lista in place_lista.lista_list(conn)
        if lista.status == place_lista.STATUS_ZATWIERDZONA
    }


def _terminy_pit4r(conn: sqlite3.Connection, koniec: date | None = None) -> list[tuple[date, str]]:
    """Termin PIT-4R za każdy rok, w którym jest zatwierdzona lista płac z wypłatą.

    Bez zatwierdzonej listy za rok nie ma czego wykazać, więc nie ma i terminu. Rok, w którym płatnik
    zaprzestał działalności, ma termin z dnia zaprzestania (`_terminy_zakonczenia`), nie zwykły.
    Odnotowane złożenie w rejestrze zdejmuje termin roku."""
    lata = {
        rok
        for rok in _lata_wyplat_zatwierdzonych(conn)
        if not _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT4R, rok)
    }
    if koniec is not None:
        lata = {rok for rok in lata if not _zaprzestanie_w_roku_pit4r(rok, koniec)}
    return terminarz_model.pit4r_roczny(sorted(lata))


def _terminy_iwa(conn: sqlite3.Connection, dzisiaj: date, *, dolicz_wlasciciela: bool) -> list[tuple[date, str]]:
    """Termin informacji ZUS-IWA za każdy rok, w którym płatnik ma co najmniej 10 ubezpieczonych
    do wypadkowego. Liczy to kartoteka umów płacowych (`place_kartoteka.lata_z_informacja_iwa`)."""
    return terminarz_model.zus_iwa_roczny(
        place_kartoteka.lata_z_informacja_iwa(conn, dzisiaj, dolicz_wlasciciela=dolicz_wlasciciela),
        place_kartoteka.lata_z_potwierdzona_ciagloscia(conn),
    )


def _terminy_zawiadomienia_stopy(
    conn: sqlite3.Connection, dzisiaj: date, *, dolicz_wlasciciela: bool
) -> list[tuple[date, str]]:
    """Zawiadomienie ZUS o stopie na rok następny za każdy rok ZUS-IWA (płatnik od 10 ubezpieczonych)."""
    return terminarz_model.zawiadomienie_stopy_roczne(
        place_kartoteka.lata_z_informacja_iwa(conn, dzisiaj, dolicz_wlasciciela=dolicz_wlasciciela)
    )


def _zaprzestanie_w_roku_pit4r(rok: int, koniec: date) -> bool:
    """Czy zaprzestanie wypada w oknie PIT-4R za `rok`: od 1.01 roku do końca stycznia roku następnego."""
    return date(rok, 1, 1) <= koniec < date(rok + 1, 2, 1)


def _terminy_pit11_na_wniosek(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Termin PIT-11 po wniosku pracownika (art. 39 ust. 2 ustawy o PIT) dla każdego wniosku,
    na który informacja za ten rok jeszcze nie wyszła."""
    return [terminarz_model.pit11_na_wniosek(data) for data in place_pit11.wnioski_bez_informacji(conn)]


def _terminy_ppk(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Informacja o ponownym zapisie do PPK za każdą umowę z deklaracją rezygnacji (art. 23 ust. 5
    ustawy o PPK): termin to najbliższy ostatni dzień lutego cyklu od dnia rezygnacji. Termin
    ustawowy bez przesunięcia, więc idzie przez `terminy_jednorazowe_nieprzesuwane`."""
    return [
        (
            place_kartoteka.termin_ponownego_zapisu_ppk(umowa.ppk_rezygnacja),
            "Informacja o ponownym zapisie do PPK dla uczestnika, który złożył rezygnację "
            f"{umowa.ppk_rezygnacja.strftime('%d.%m.%Y')} (art. 23 ust. 5 ustawy o PPK)",
        )
        for umowa in place_kartoteka.lista_umow(conn)
        if umowa.ppk_rezygnacja is not None
    ]


def _zaprzestanie_w_roku_pit11(rok: int, koniec: date) -> bool:
    """Czy zaprzestanie wypada przed terminami PIT-11 za `rok`: do końca lutego roku następnego."""
    return date(rok, 1, 1) <= koniec < date(rok + 1, 3, 1)


def _termin_pit11_po_zaprzestaniu(data: date, koniec: date) -> bool:
    """Czy ustawowy termin PIT-11 (`data`, przed przesunięciem) wypada w dniu zaprzestania albo po nim.

    Liczy się data PO przesunięciu na dzień roboczy, bo to ona jest terminem: 31.01 w sobotę przesuwa się
    na poniedziałek, więc zaprzestanie w niedzielę jest jeszcze przed nim, a surowa data by to przeoczyła."""
    return _zaprzestanie_w_roku_pit11(data.year - 1, koniec) and (
        terminarz_model.przesun_na_dzien_roboczy(data) >= koniec
    )


#: Fragment opisu PIT-11 do urzędu skarbowego (art. 42g ust. 1 pkt 1 ustawy o PIT). Termin do podatnika ma osobne złożenie.
_PIT11_URZAD = "do urzędu skarbowego"
#: Zdanie w opisie PIT-11: złożenie odnotowuje się dopiero po wysłaniu informacji wszystkim osobom, bo rejestr ma jedno
#: „PIT-11 za rok” bez osoby, a wpis zdejmuje termin i zaległość za wszystkich.
_ZDANIE_PIT11_ODNOTOWANIE = "Odnotuj złożenie dopiero po wysłaniu PIT-11 wszystkim osobom."


def _terminy_pit11(conn: sqlite3.Connection, koniec: date | None = None) -> list[tuple[date, str]]:
    """Terminy PIT-11 (urząd i podatnik) za każdy rok z zatwierdzoną wypłatą. Bez wypłaty
    w roku nie ma czego wykazać, więc nie ma terminu. Termin, który wypada w dniu zaprzestania albo po nim,
    zastępuje `_terminy_pit_przy_zaprzestaniu`, bo przy zaprzestaniu obowiązek wypada dniem zaprzestania.
    Odnotowane złożenie zdejmuje termin do urzędu skarbowego; termin do podatnika zostaje, bo rejestr złożeń
    nie ma jego złożenia."""
    wynik: list[tuple[date, str]] = []
    for rok in sorted(_lata_wyplat_zatwierdzonych(conn)):
        urzad_zlozony = _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT11, rok)
        for data, opis in terminarz_model.pit11_roczny([rok]):
            if urzad_zlozony and _PIT11_URZAD in opis:
                continue
            if koniec is not None and _termin_pit11_po_zaprzestaniu(data, koniec):
                continue
            wynik.append((data, f"{opis}\n{_ZDANIE_PIT11_ODNOTOWANIE}"))
    return wynik


def _lata_pit8ar(conn: sqlite3.Connection) -> list[int]:
    """Lata z podatkiem zryczałtowanym, za które płatnik składa roczny PIT-8AR: zlecenia i dzieła 12 %, nierezydenci
    z list płac oraz dywidendy i odsetki wspólnika z pobranym PIT. Rok bez takiego podatku nie ma deklaracji."""
    lata = set(place_lista.lata_ryczaltu(conn))
    return sorted(lata | uslugi_dywidenda.lata_z_pit(conn))


def _zlozono_roczny(conn: sqlite3.Connection, warunek: str, rok: int) -> bool:
    """Czy odnotowano złożenie rocznego dokumentu za `rok` (okres `RRRR` w rejestrze złożeń)."""
    return zlozenia_model.zlozono_warunkiem(conn, warunek, str(rok))


def _terminy_pit8ar_roczne(conn: sqlite3.Connection, koniec: date | None) -> list[tuple[date, str]]:
    """Roczny PIT-8AR za każdy rok z podatkiem zryczałtowanym (art. 42 ust. 1a ustawy o PIT), do końca stycznia roku
    następnego. Złożenie odnotowane w rejestrze zdejmuje termin. Rok, w którym zaprzestanie wypada w oknie PIT-4R,
    ma termin z dnia zaprzestania (`_terminy_pit_przy_zaprzestaniu`), nie zwykły."""
    lata = [rok for rok in _lata_pit8ar(conn) if not _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT8AR, rok)]
    if koniec is not None:
        lata = [rok for rok in lata if not _zaprzestanie_w_roku_pit4r(rok, koniec)]
    return terminarz_model.pit8ar_roczny(lata)


def _terminy_pit_przy_zaprzestaniu(conn: sqlite3.Connection, koniec: date) -> list[tuple[date, str, str]]:
    """PIT-4R, PIT-11 i PIT-8AR przy zaprzestaniu działalności: nieprzesuwalne, z dnia zaprzestania.

    Art. 38 ust. 1b ustawy o PIT (PIT-4R, a przez art. 42 ust. 1a także PIT-8AR) i art. 42g ust. 2 (PIT-11): gdy
    zaprzestanie wypada przed terminem, obowiązek wykonuje się najpóźniej w dniu zaprzestania. Dla PIT-11 wpis powstaje
    tylko, gdy któryś z jego ustawowych terminów (po przesunięciu) wypada w dniu zaprzestania albo po nim. Złożony
    dokument nie ma wpisu. Niezłożony zostaje także po dniu zaprzestania (`_terminy_zaprzestania_po_terminie`)."""
    wynik: list[tuple[date, str, str]] = []
    for rok in sorted(_lata_wyplat_zatwierdzonych(conn)):
        if _zaprzestanie_w_roku_pit4r(rok, koniec) and not _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT4R, rok):
            data, opis = terminarz_model.pit4r_przy_zaprzestaniu(rok, koniec)
            wynik.append((data, opis, _polecenie_zlozenia("PIT-4R", str(rok))))
        if not _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT11, rok) and any(
            _termin_pit11_po_zaprzestaniu(data, koniec) for data, _opis in terminarz_model.pit11_roczny([rok])
        ):
            wynik.append(
                (
                    koniec,
                    f"PIT-11 za {rok} r. przy zaprzestaniu działalności: informacja do urzędu i podatnika "
                    "do dnia zaprzestania, bez przesunięcia (art. 42g ust. 2 ustawy o PIT)",
                    _polecenie_zlozenia("PIT-11", str(rok)),
                )
            )
    for rok in _lata_pit8ar(conn):
        if _zaprzestanie_w_roku_pit4r(rok, koniec) and not _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT8AR, rok):
            wynik.append(
                (
                    koniec,
                    f"PIT-8AR za {rok} r. przy zaprzestaniu działalności: deklaracja do dnia zaprzestania "
                    "(art. 42 ust. 1a w zw. z art. 38 ust. 1b ustawy o PIT)",
                    _polecenie_zlozenia("PIT-8AR", str(rok)),
                )
            )
    return wynik


def _terminy_zaprzestania_po_terminie(
    conn: sqlite3.Connection, koniec: date | None, dzisiaj: date
) -> list[terminarz_model.Termin]:
    """Niezłożone PIT-4R, PIT-11 i PIT-8AR przy zaprzestaniu, gdy dzień zaprzestania już minął: zostają jako „Po
    terminie” do odnotowania złożenia. `najblizsze` pomija terminy minione, więc ta pozycja dokładana jest tutaj."""
    if koniec is None or koniec >= dzisiaj:
        return []
    return [
        terminarz_model.Termin(
            data=data,
            opis=f"Po terminie: {opis}",
            data_ustawowa=data,
            naprawa=polecenie,
        )
        for data, opis, polecenie in _terminy_pit_przy_zaprzestaniu(conn, koniec)
    ]


def _zalegly_termin(data_ustawowa: date, data: date, opis: str, naprawa: str) -> terminarz_model.Termin:
    """Termin, który minął bez odnotowanego złożenia. `data` to termin po przesunięciu na dzień roboczy, a opis
    zaczyna się od „Po terminie”, żeby pozycja była widoczna jako zaległa."""
    return terminarz_model.Termin(
        data=data, opis=f"Po terminie: {opis}", data_ustawowa=data_ustawowa, naprawa=naprawa
    )


def _zalegly_roczny(
    ustawowa: date, opis: str, rodzaj: str, rok: int, dzisiaj: date
) -> list[terminarz_model.Termin]:
    """Roczny obowiązek, którego termin po przesunięciu minął: pozycja „Po terminie” z poleceniem odnotowania
    złożenia, bo program takiego dokumentu nie wysyła."""
    data = terminarz_model.przesun_na_dzien_roboczy(ustawowa)
    if data >= dzisiaj:
        return []
    polecenie = _polecenie_zlozenia(rodzaj, str(rok))
    if rodzaj == "PIT-11":
        opis = f"{opis}\n{_ZDANIE_PIT11_ODNOTOWANIE}"
    return [_zalegly_termin(ustawowa, data, f"{opis}\nZłożone poza programem odnotuj: `{polecenie}`.", polecenie)]


def _terminy_roczne_po_terminie(
    conn: sqlite3.Connection, koniec: date | None, dzisiaj: date
) -> list[terminarz_model.Termin]:
    """PIT-4R, PIT-11 do urzędu skarbowego i PIT-8AR za rok bez odnotowanego złożenia, których termin minął.
    Rok, w którym zaprzestanie wypada w oknie tego terminu, ma własną pozycję z `_terminy_zaprzestania_po_terminie`,
    więc tu nie wchodzi."""
    wynik: list[terminarz_model.Termin] = []
    # Zaległy PIT-4R i PIT-11 dotyczy tylko lat z pozycjami, które wchodzą do tego formularza. Rok z samym ryczałtem
    # 12 % (PIT-8AR) nie ma ani jednego, ani drugiego, więc bez tego filtru dostawałby zaległość na stałe.
    lata_pit4r = place_lista.lata_pozycji_zaliczki_skali(conn)
    for rok in sorted(_lata_wyplat_zatwierdzonych(conn)):
        zaprzestanie_pit4r = koniec is not None and _zaprzestanie_w_roku_pit4r(rok, koniec)
        if rok in lata_pit4r and not zaprzestanie_pit4r and not _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT4R, rok):
            ustawowa, opis = terminarz_model.pit4r_roczny([rok])[0]
            wynik.extend(_zalegly_roczny(ustawowa, opis, "PIT-4R", rok, dzisiaj))
        if not _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT11, rok) and place_pit11.pozycje_zatwierdzone_roku(
            conn, rok
        ):
            for ustawowa, opis in terminarz_model.pit11_roczny([rok]):
                if _PIT11_URZAD not in opis:
                    continue
                if koniec is not None and _termin_pit11_po_zaprzestaniu(ustawowa, koniec):
                    continue
                wynik.extend(_zalegly_roczny(ustawowa, opis, "PIT-11", rok, dzisiaj))
    for rok in _lata_pit8ar(conn):
        zaprzestanie_pit8ar = koniec is not None and _zaprzestanie_w_roku_pit4r(rok, koniec)
        if zaprzestanie_pit8ar or _zlozono_roczny(conn, zlozenia_model.WARUNEK_PIT8AR, rok):
            continue
        ustawowa, opis = terminarz_model.pit8ar_roczny([rok])[0]
        wynik.extend(_zalegly_roczny(ustawowa, opis, "PIT-8AR", rok, dzisiaj))
    return wynik


def _terminy_pit4(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Termin zaliczek PIT-4 (art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT) za każdy miesiąc wypłaty, w którym
    zatwierdzone listy niosą dodatnią sumę zaliczek. Bez zatwierdzonej listy nie ma terminu."""
    okresy = place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn)
    bez_rodzaju = place_lista.okresy_bez_rodzaju(conn)
    wynik: list[tuple[date, str]] = []
    for okres in sorted(set(okresy) | set(bez_rodzaju)):
        termin = terminarz_model.termin_pit4(okres)
        if okres in bez_rodzaju:
            # Termin zostaje, kwoty nie ma: pozycja bez rodzaju. Jeden wpis z poleceniem zamiast kwoty.
            komunikat = place_lista.komunikat_bez_rodzaju(okres, bez_rodzaju[okres])
            wynik.append((termin.data_ustawowa, f"{termin.opis}: {komunikat}"))
        else:
            wynik.append((termin.data_ustawowa, termin.opis))
    return wynik


def _terminy_wyplat_wspolnikow(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> list[terminarz_model.Termin]:
    """Terminy z zapisanych wypłat dla wspólników spółki, od `dzisiaj`: wpłata zryczałtowanego podatku od dywidend
    i odsetek od pożyczki (art. 30a ust. 1 ustawy o PIT, do 20. dnia następnego miesiąca). Wpłaca się podatek pobrany
    (art. 42 ust. 1), więc wypłata bez pobranego PIT nie ma terminu. Roczny PIT-8AR daje `_terminy_pit8ar_roczne`,
    który widzi też złożenie w rejestrze. Gałąź spółki jest jedynym miejscem, gdzie wypłaty wspólników są wpisywane,
    więc tę funkcję woła tylko ona."""
    wyplaty = uslugi_dywidenda.wyplaty_wspolnikow_miedzy(cfg, conn, date.min, date.max)
    terminy: list[terminarz_model.Termin] = []
    for rok, miesiac in sorted({(w.data_wyplaty.year, w.data_wyplaty.month) for w in wyplaty if w.pit > 0}):
        termin = terminarz_model.termin_zryczaltowanego_podatku(date(rok, miesiac, 1))
        if termin.data >= dzisiaj:
            terminy.append(
                terminarz_model.Termin(
                    data=termin.data,
                    opis=(
                        f"Wpłata zryczałtowanego podatku od dywidend i odsetek wypłaconych w {miesiac:02d}.{rok} "
                        "(art. 30a ust. 1 ustawy o PIT)"
                    ),
                    data_ustawowa=termin.data_ustawowa,
                )
            )
    return terminy


def _terminy_pit8ar(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Termin zryczałtowanego podatku z zleceń 12 % (PIT-8AR, art. 42 ust. 1 ustawy o PIT) za każdy miesiąc
    wypłaty, w którym zatwierdzone listy niosą dodatni podatek. Bez zatwierdzonej listy nie ma terminu."""
    okresy = uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(conn)
    return [
        (termin.data_ustawowa, termin.opis)
        for termin in (terminarz_model.termin_pit8ar_zlecen(okres) for okres in sorted(okresy))
    ]


def _terminy_wplat_ppk(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Termin wpłat PPK za każdy miesiąc wypłaty z dodatnią wpłatą (art. 28 ust. 4 ustawy o PPK).
    Data ustawowa, a przesunięcie na dzień roboczy robi `najblizsze`, jak przy PIT-4."""
    okresy = place_lista.wplaty_ppk_po_miesiacu_wyplaty(conn)
    return [
        (termin.data_ustawowa, termin.opis)
        for termin in (terminarz_model.termin_wplat_ppk(okres) for okres in sorted(okresy))
    ]


def _termin_zamkniecia_okresu_przed(
    conn: sqlite3.Connection,
) -> tuple[date, str, ksiegi_model.OkresObrotowy] | None:
    """`(termin, opis, okres)` zamknięcia okresu, który kończy się dniem przed otwarciem likwidacji,
    albo `None`, gdy go nie ma.

    Istnieje, dopóki ten okres ma status 'otwarty'. Otwarcie go nie zamyka, a zamknięcie (przeksięgowanie
    wyniku, pieczęć) jest osobną czynnością. Termin to 3 miesiące od otwarcia (UoR art. 12 ust. 2 pkt 6).
    Status rozstrzyga o istnieniu pozycji, nie zegar: po zamknięciu znika, a po terminie zostaje jako zaległa."""
    otwarta = uslugi_likwidacja.stan(conn)
    if otwarta is None:
        return None
    okres = ksiegi_model.okres_po_id(conn, otwarta.okres_przed_id)
    if okres.status != "otwarty":
        return None
    termin = _o_miesiace(otwarta.data_otwarcia, 3)
    opis = (
        "Zamknięcie ksiąg na dzień "
        f"{(otwarta.data_otwarcia - timedelta(days=1)).isoformat()}, najpóźniej 3 miesiące od "
        f"{otwarta.data_otwarcia.isoformat()} (UoR art. 12 ust. 2 pkt 6)"
    )
    return termin, opis, okres


def _terminy_spolki(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, *, po_terminie: bool = True
) -> tuple[list[terminarz_model.Termin], tuple[_BrakTerminu, ...]]:
    """`(terminy, braki)` — terminy spółki i opisy tego, czego z tej
    bazy policzyć się NIE DA.

    JPK_V7 liczy się z kalendarza. Zaliczka CIT liczy się z kartoteki
    podatkowej (`_termin_zaliczki_cit`). CIT-8 i sprawozdanie finansowe
    liczą się z dnia bilansowego ostatniego ZAKOŃCZONEGO okresu
    (`_ostatni_zakonczony_okres`) — a gdy okresu nie ma w ogóle, nie
    liczą się wcale i wraca powód. Pusta lista bez powodu byłaby tu
    gorsza od ostrzeżenia, bo wygląda dokładnie jak „nic nie czeka"
    ."""
    koniec = uslugi_zaleglosci.koniec_podmiotu(cfg, conn)
    okresy = _okresy_do_konca(ksiegi_model.okresy(conn), koniec)
    braki: list[_BrakTerminu] = []
    zaliczka, brak_zaliczki = _termin_zaliczki_cit(cfg, conn, dzisiaj, koniec)
    if brak_zaliczki is not None:
        braki.append(brak_zaliczki)

    przesuwane: list[terminarz_model.TerminJednorazowy] = []
    nieprzesuwane: list[terminarz_model.TerminJednorazowy] = []
    # Terminy, które minęły bez odnotowanego złożenia, idą osobno: `najblizsze` odrzuca daty przed dzisiaj.
    zalegle: list[terminarz_model.Termin] = []
    if zaliczka is not None:
        przesuwane.append(zaliczka)
    otwarta_likwidacja = uslugi_likwidacja.stan(conn)
    if otwarta_likwidacja is not None:
        # KRS art. 22 ust. 1: zgłoszenie otwarcia likwidacji w 7 dni od tego dnia.
        nieprzesuwane.append(
            (
                otwarta_likwidacja.data_otwarcia + timedelta(days=7),
                f"Zgłoszenie otwarcia likwidacji do KRS z {otwarta_likwidacja.data_otwarcia.isoformat()}",
            )
        )
        # Od otwarcia osoby reprezentujące spółkę to likwidatorzy, więc ich zmianę zgłasza się do CRBR
        # tak samo jak każdą zmianę informacji. Termin liczy się od dnia otwarcia, jak przy wpisie i zbyciu.
        termin_crbr = _termin_crbr(otwarta_likwidacja.data_otwarcia)
        if termin_crbr is not None:
            nieprzesuwane.append(
                (
                    termin_crbr,
                    f"Zgłoszenie zmiany do CRBR (likwidatorzy) z {otwarta_likwidacja.data_otwarcia.isoformat()}",
                )
            )
        # Księgi likwidacji otwiera się w ciągu 15 dni od dnia rozpoczęcia likwidacji (UoR art. 12 ust. 1 pkt 5).
        # Program otwiera je przy wpisie otwarcia, więc termin pokazuje, do kiedy taki wpis musi nastąpić.
        nieprzesuwane.append(
            (
                otwarta_likwidacja.data_otwarcia + timedelta(days=15),
                f"Otwarcie ksiąg likwidacji: 15 dni od {otwarta_likwidacja.data_otwarcia.isoformat()} (UoR art. 12 ust. 1 pkt 5)",
            )
        )
        # Zamknięcie okresu przed otwarciem idzie z jego statusu, nie z daty: patrz `_termin_zamkniecia_okresu_przed`.
        zamkniecie = _termin_zamkniecia_okresu_przed(conn)
        if zamkniecie is not None:
            termin_zamkniecia, opis_zamkniecia, _okres = zamkniecie
            nieprzesuwane.append((termin_zamkniecia, opis_zamkniecia))
        if otwarta_likwidacja.data_ogloszenia is None:
            braki.append(_BRAK_OGLOSZENIA_LIKWIDACJI)
        else:
            # Pierwszy dzień wolnego podziału majątku (KSH art. 286 § 1, termin według art. 112 KC).
            # Po tym dniu pozycja nie ma już czego pilnować, więc znika.
            podzial = uslugi_likwidacja.podzial_najwczesniej(otwarta_likwidacja.data_ogloszenia)
            if dzisiaj <= podzial:
                nieprzesuwane.append(
                    (podzial, f"Podział majątku najwcześniej {podzial.strftime('%d.%m.%Y')} (art. 286 § 1 KSH)")
                )
    przesuwane.extend(_terminy_pit4r(conn, koniec))
    if koniec is not None:
        nieprzesuwane.extend(_terminy_pit_przy_zaprzestaniu(conn, koniec))
    przesuwane.extend(_terminy_iwa(conn, dzisiaj, dolicz_wlasciciela=cfg.forma_prawna == "jdg"))
    nieprzesuwane.extend(_terminy_zawiadomienia_stopy(conn, dzisiaj, dolicz_wlasciciela=cfg.forma_prawna == "jdg"))
    nieprzesuwane.extend(_terminy_vat_r(conn))
    przesuwane.extend(_terminy_pit11(conn, koniec))
    przesuwane.extend(_terminy_pit11_na_wniosek(conn))
    przesuwane.extend(_terminy_pit4(conn))
    przesuwane.extend(_terminy_pit8ar(conn))
    przesuwane.extend(_terminy_pit8ar_roczne(conn, koniec))
    przesuwane.extend(_terminy_vat26(conn))
    przesuwane.extend(_terminy_wplat_ppk(conn))

    nieprzesuwane.extend(_terminy_ppk(conn))
    jpk_kr_pd, brak_jpk_kr_pd = _terminy_jpk_kr_pd(cfg, conn, okresy)
    przesuwane.extend(jpk_kr_pd)
    braki.extend(brak_jpk_kr_pd)

    # Informację TPR składa się poza programem, więc pozycja dostaje ten sam dopisek co CIT-8
    # i naprawę „zlozenia dodaj” z rodzajem TPR i okresem. Złożona informacja znika z zestawu.
    # Termin liczy się per okres, żeby złożenie dało się przypisać do okresu (`okresy_zlozone`).
    zlozone_tpr = okresy_zlozone(conn, zlozenia_model.WARUNEK_TPR)
    for okres in okresy:
        if okres.id in zlozone_tpr:
            continue
        for d, opis, rok in uslugi_tpr.terminy_tpr_spolki(conn, [okres])[0]:
            opis_tpr = f"{opis} {_DOPISEK_BRAK_GENERATORA}"
            naprawa_tpr = _polecenie_zlozenia("TPR", rok)
            przesuniety = terminarz_model.przesun_na_dzien_roboczy(d)
            if przesuniety < dzisiaj:
                zalegle.append(_zalegly_termin(d, przesuniety, opis_tpr, naprawa_tpr))
            else:
                przesuwane.append((d, opis_tpr, naprawa_tpr))
    _, tpr_bez_okresu = uslugi_tpr.terminy_tpr_spolki(conn, okresy)
    if tpr_bez_okresu is not None:
        braki.append(_brak_tpr_bez_okresu(tpr_bez_okresu))

    zakonczony = _ostatni_zakonczony_okres(okresy, dzisiaj)
    if zakonczony is None:
        if not ksiegi_model.okresy(conn) and _BRAK_OKRESU not in braki:
            braki.append(_BRAK_OKRESU)
    # Okres skrócony do wykreślenia kończy się przed terminem poprzedniego okresu, więc CIT-8 i
    # sprawozdanie poprzedniego okresu zostają w zestawie, dopóki ich termin nie minął.
    zlozone_cit8 = okresy_zlozone(conn, zlozenia_model.WARUNEK_CIT8)
    zlozone_sprawozdania = okresy_zlozone(conn, zlozenia_model.WARUNEK_SPRAWOZDANIE)
    # Każdy zamknięty okres bez złożenia zostaje w zestawie. Gdy jego termin minął, pozycja wchodzi jako
    # „Po terminie”, bo `najblizsze` odrzuca daty przed dzisiaj (a skrócony okres nie zasłania poprzedniego).
    for zamkniety in [o for o in okresy if o.data_do < dzisiaj]:
        # Złożenie nieodrzucone za okres zdejmuje termin; naprawa podaje rodzaj i rok wprost.
        # CIT-8 spółki na ryczałcie nie istnieje: rozlicza go CIT-8E za rok (art. 28r ust. 1 ustawy o CIT), niżej.
        rok = str(zamkniety.data_od.year)
        if not _spolka_ryczalt(conn, zamkniety.data_do) and zamkniety.id not in zlozone_cit8:
            termin_cit8 = _termin_cit8(zamkniety.data_do)
            opis_cit8 = (
                f"CIT-8 za okres obrotowy „{zamkniety.nazwa}” — złożenie do "
                f"urzędu skarbowego\n{_zdanie_z_generatorem(f'python -m eliczydlo cit cit8 eksport --rok {zamkniety.data_do.year}')}"
            )
            naprawa_cit8 = _polecenie_zlozenia("CIT-8", rok)
            przesuniety = terminarz_model.przesun_na_dzien_roboczy(termin_cit8)
            if przesuniety < dzisiaj:
                zalegle.append(_zalegly_termin(termin_cit8, przesuniety, opis_cit8, naprawa_cit8))
            else:
                przesuwane.append((termin_cit8, opis_cit8, naprawa_cit8))
        if zamkniety.id not in zlozone_sprawozdania:
            termin_sprawozdania = _termin_sprawozdania(zamkniety.data_do)
            opis_sprawozdania = (
                f"Sprawozdanie finansowe za okres obrotowy „{zamkniety.nazwa}” — "
                f"sporządzenie i podpisanie\n{_zdanie_sprawozdania(zamkniety)}"
            )
            naprawa_sprawozdania = _polecenie_zlozenia("'Sprawozdanie finansowe'", rok)
            # Sprawozdanie nie przesuwa się na dzień roboczy, więc po terminie to dzień ustawowy przed dzisiaj.
            if termin_sprawozdania < dzisiaj:
                zalegle.append(
                    _zalegly_termin(termin_sprawozdania, termin_sprawozdania, opis_sprawozdania, naprawa_sprawozdania)
                )
            else:
                nieprzesuwane.append((termin_sprawozdania, opis_sprawozdania, naprawa_sprawozdania))

    # Spółka na ryczałcie składa CIT-8E za każdy zamknięty rok, który kończy się 31.12 w ryczałcie
    # (art. 28r ust. 1 ustawy o CIT). Program wytwarza ten plik (`estonski cit8e`), więc zdanie podaje polecenie.
    lata_ryczaltu = sorted(
        {
            o.data_do.year
            for o in okresy
            if o.data_do < dzisiaj
            and o.data_do == date(o.data_do.year, 12, 31)
            and _spolka_ryczalt(conn, o.data_do)
        }
    )
    for rok_ryczaltu in lata_ryczaltu:
        if zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8E, str(rok_ryczaltu)):
            continue
        termin, opis = terminarz_model.cit8e_roczny([rok_ryczaltu])[0]
        polecenie = (
            f"python -m eliczydlo estonski cit8e --rok {rok_ryczaltu} --imie <imię> --nazwisko <nazwisko> "
            "--data-wypelnienia RRRR-MM-DD"
        )
        opis_cit8e = f"{opis}\n{_zdanie_z_generatorem(polecenie)}"
        naprawa_cit8e = _polecenie_zlozenia("CIT-8E", str(rok_ryczaltu))
        przesuniety = terminarz_model.przesun_na_dzien_roboczy(termin)
        if przesuniety < dzisiaj:
            zalegle.append(_zalegly_termin(termin, przesuniety, opis_cit8e, naprawa_cit8e))
        else:
            przesuwane.append((termin, opis_cit8e, naprawa_cit8e))

    zdarzeniowe_przesuwane, zdarzeniowe_nieprzesuwane, braki_zdarzen = _terminy_zdarzen(
        uslugi_zdarzenia.odczytaj(conn), zakonczony
    )
    przesuwane.extend(zdarzeniowe_przesuwane)
    nieprzesuwane.extend(zdarzeniowe_nieprzesuwane)
    braki.extend(braki_zdarzen)

    brak_jpk_vat = _brak_jpk_vat(cfg, conn, dzisiaj, koniec)
    if brak_jpk_vat is not None:
        braki.append(brak_jpk_vat)
    reguly = (*_reguly_jpk(cfg, conn, dzisiaj), *_reguly_dra(cfg, conn, dzisiaj))
    if koniec is not None:
        reguly = tuple(r for r in reguly if terminarz_model.regula_obowiazuje_do(r, dzisiaj, koniec))
    terminy = najblizsze(
        dzisiaj,
        reguly_cykliczne=reguly,
        terminy_jednorazowe=tuple(przesuwane),
        terminy_jednorazowe_nieprzesuwane=tuple(nieprzesuwane),
    )
    zalegle.extend(_terminy_roczne_po_terminie(conn, koniec, dzisiaj))
    terminy = sorted(
        [
            *terminy,
            *_terminy_zaprzestania_po_terminie(conn, koniec, dzisiaj),
            *(zalegle if po_terminie else ()),
        ],
        key=lambda t: (t.data, t.opis),
    )
    return terminy, tuple(braki)


#: Okres zaczynający się po tym dniu niesie JPK_KR_PD tylko u spółki na
#: JPK_V7M (art. 66 ust. 2 pkt 2 ustawy z 29.10.2021 w brzmieniu DU/2023/1059).
_KONIEC_ROKU_2025 = date(2025, 12, 31)
#: Okres zaczynający się po tym dniu niesie JPK_KR_PD u każdej spółki (pkt 3).
_KONIEC_ROKU_2026 = date(2026, 12, 31)


def _czy_jpk_v7m(cfg: Konfiguracja, conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy) -> bool | None:
    """Czy spółka płaci VAT miesięcznie (JPK_V7M) w okresie. `None`, gdy profil
    podatkowy nie pozwala tego rozstrzygnąć. Miesiącem odczytu jest koniec okresu."""
    klucz = _okres_z_daty(okres.data_do)
    dotyczy = podatki_profil.jpk_dotyczy_okresu(cfg, conn, klucz, cfg.data_rozpoczecia)
    if dotyczy is False:
        return False
    if dotyczy is None:
        return None
    kwartalny = podatki_profil.jpk_kwartalny(conn, klucz, cfg.data_rozpoczecia)
    if kwartalny is None:
        return None
    return not kwartalny


def _brak_metody_vat_jpk_kr_pd(nazwa_okresu: str, naprawa: str) -> _BrakTerminu:
    # Spółka nie ma profilu podatkowego: metodę VAT czyta z kartoteki statusu VAT spółki, a naprawą jest rada z jej wpisów.
    return _BrakTerminu(
        identyfikator=f"termin:jpk-kr-pd-metoda-vat:{nazwa_okresu}",
        tytul=f"Nie wiadomo, czy okres „{nazwa_okresu}” ma przesłać JPK_KR_PD",
        zdanie=(
            f"Okres „{nazwa_okresu}” zaczyna się w 2026 r. Przesłanie ksiąg (JPK_KR_PD) "
            "dotyczy spółki w tym okresie tylko wtedy, gdy płaci VAT miesięcznie "
            "(JPK_V7M, art. 66 ust. 2 pkt 2 ustawy z 29.10.2021 w brzmieniu DU/2023/1059). "
            "Kartoteka statusu VAT spółki tego nie rozstrzyga, więc program nie wpisuje terminu."
        ),
        cel_nawigacji="Podatki i deklaracje",
        naprawa=naprawa,
    )


#: Dopisek przy JPK_KR_PD za okres objęty zwolnieniem z części ksiąg (Dz.U. 2026 poz. 1444).
#: Pozycji nie zdejmuje: plik obejmuje całe księgi, a program nie ma danych o warunku z art. 9
#: ust. 1d ustawy o CIT, więc nie rozstrzyga, czy zwolnienie dotyczy tej spółki.
_DOPISEK_ZWOLNIENIE_ST_CIT = (
    "Możliwe zwolnienie z części ksiąg w zakresie ewidencji środków trwałych (rozporządzenie "
    "z Dz.U. 2026 poz. 1444, § 1 pkt 1 i 2). Pozycja zostaje: plik obejmuje całe księgi, "
    "a program nie ma danych o warunku z art. 9 ust. 1d ustawy o CIT."
)


def _terminy_jpk_kr_pd(
    cfg: Konfiguracja, conn: sqlite3.Connection, okresy: list[ksiegi_model.OkresObrotowy]
) -> tuple[list[tuple[date, str]], list[_BrakTerminu]]:
    """Terminy przesłania ksiąg JPK_KR_PD (art. 9 ust. 1c i 1e ustawy o CIT) za
    okresy obrotowe, za które obowiązek już jest, i braki tam, gdzie profil VAT
    nie pozwala tego rozstrzygnąć.

    Termin to koniec siódmego miesiąca po zakończeniu roku, przesunięty na dzień
    roboczy przez `najblizsze` (art. 12 Ordynacji podatkowej)."""
    terminy: list[tuple[date, str]] = []
    braki: list[_BrakTerminu] = []
    for okres in okresy:
        if okres.data_od <= _KONIEC_ROKU_2025:
            continue
        if okres.data_od <= _KONIEC_ROKU_2026:
            v7m = _czy_jpk_v7m(cfg, conn, okres)
            if v7m is None:
                klucz = _okres_z_daty(okres.data_do)
                pierwszy, ostatni = uslugi_vat_spolki.zakres_jpk(
                    klucz, kwartalna=True, od_dzialalnosci=cfg.data_rozpoczecia
                )
                naprawa = uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy, ostatni=ostatni)
                braki.append(_brak_metody_vat_jpk_kr_pd(okres.nazwa, naprawa))
                continue
            if not v7m:
                continue
        rok_t = okres.data_do.year + (1 if okres.data_do.month > 5 else 0)
        miesiac_t = (okres.data_do.month + 7 - 1) % 12 + 1
        opis = (
            f"JPK_KR_PD za okres obrotowy „{okres.nazwa}”: przesłanie ksiąg do "
            "urzędu skarbowego (art. 9 ust. 1c ustawy o CIT)"
        )
        if rejestr_regul.zwolnienie_na_dzien(rejestr_regul.KSIEGI_ST_CIT_ZWOLNIENIE, okres.data_od):
            opis = f"{opis}\n{_DOPISEK_ZWOLNIENIE_ST_CIT}"
        terminy.append((_koniec_miesiaca(rok_t, miesiac_t), opis))
    return terminy, braki


#: Pierwszy rok, za który JPK_PKPiR obowiązuje podatnika składającego
#: JPK_V7M (art. 66 ust. 1 pkt 1 ustawy zmieniającej, Dz.U. 2021 poz. 2105):
#: rok podatkowy po 31.12.2025.
_ROK_JPK_KPIR_MIESIECZNY = 2026

#: Pierwszy rok dla pozostałych podatników, czyli składających JPK_V7K, zwolnionych
#: z VAT i bez VAT (art. 66 ust. 1 pkt 2): rok podatkowy po 31.12.2026.
_ROK_JPK_KPIR_POZOSTALI = 2027


def _brak_jpk_kpir(rok: int) -> _BrakTerminu:
    """JPK_PKPiR za `rok` może obowiązywać, ale profil nie mówi, czy firma składa
    JPK_V7M, czy JPK_V7K. Termin zgadnięty z kalendarza byłby dokładnie tym, czego
    program nie wpisuje."""
    return _BrakTerminu(
        identyfikator=f"termin:jpk-kpir-nieustalony:{rok}",
        tytul=f"JPK_PKPiR za {rok} r. niepoliczalny: profil nie rozstrzyga metody JPK",
        zdanie=(
            f"Profil podatkowy nie mówi jednoznacznie, czy w {rok} r. w czynnych "
            "miesiącach firma składa JPK_V7M czy JPK_V7K, a od tego zależy, czy za "
            "ten rok składa się JPK_PKPiR (art. 66 ust. 1 ustawy zmieniającej, "
            "Dz.U. 2021 poz. 2105). Program nie wpisuje terminu zgadywanego."
        ),
        cel_nawigacji="Podatki i deklaracje",
        naprawa="python -m eliczydlo podatki profil pokaz",
    )


def _jpk_st_za_rok(rok: int) -> bool:
    """Czy JDG składa za `rok` JPK_ST (ewidencję środków trwałych i WNiP).

    Rozporządzenie MFiG z Dz.U. 2026 poz. 1695 (§ 1 pkt 2, a dla ryczałtu poz. 1697 § 1)
    zwalnia z tego obowiązku za lata 2026–2028, a w rejestrze reguł zwolnienie kończy się z 2028 r.
    Od roku 2029 obowiązek wraca, bo tak stanowi art. 24a ust. 1e pkt 1 ustawy o PIT."""
    return not rejestr_regul.zwolnienie_na_dzien(rejestr_regul.JPK_ST_PIT_ZWOLNIENIE, date(rok, 1, 1))


def _obowiazek_jpk_kpir(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[bool | None, str]:
    """`(obowiązek, uwaga)` JPK_PKPiR za `rok`; JPK_ST idzie osobno (`_jpk_st_za_rok`).
    `None`, gdy profil nie rozstrzyga: wtedy program nie zgaduje i nie wpisuje terminu.

    Rok 2026 zależy od miesięcy: wystarczy jeden czynny miesiąc składany jako JPK_V7M,
    żeby obowiązek był (wariant wcześniejszy). Rok mieszany, czyli taki, w którym
    obok miesięcy JPK_V7M jest kwartalna albo zwolniona część działalności, dostaje uwagę."""
    if rok < _ROK_JPK_KPIR_MIESIECZNY:
        return False, ""
    if rok >= _ROK_JPK_KPIR_POZOSTALI:
        return True, ""
    poczatek = (cfg.data_rozpoczecia.year, cfg.data_rozpoczecia.month)
    jest_miesieczny = False
    jest_inny_tryb = False
    for miesiac in range(1, 13):
        okres = f"{rok:04d}-{miesiac:02d}"
        dotyczy = podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia)
        if dotyczy is None:
            return None, ""
        if dotyczy is False:
            # Miesiąc z działalnością, w którym VAT nie dotyczy firmy, czyni rok mieszanym.
            jest_inny_tryb = jest_inny_tryb or (rok, miesiac) >= poczatek
            continue
        kwartalna = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
        if kwartalna is None:
            return None, ""
        if kwartalna:
            jest_inny_tryb = True
        else:
            jest_miesieczny = True
    if not jest_miesieczny:
        return False, ""
    if jest_inny_tryb:
        return (
            True,
            "Rok mieszany: w części miesięcy firma nie składa JPK_V7M (zwolniona, "
            "niezarejestrowana albo kwartalna). Program przyjmuje wcześniejszy obowiązek "
            "(art. 66 ust. 1 pkt 1 ustawy zmieniającej); rozstrzyga doradca.",
        )
    return True, ""


def _termin_jpk_kpir(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[tuple[int, str] | None, _BrakTerminu | None]:
    """`((rok, uwaga), None)` albo `(None, brak)` dla najbliższego JPK_PKPiR, którego
    termin jeszcze nie minął. Lata bez obowiązku są pomijane, więc po roku z samym
    JPK_V7K pierwszy plik wypada za następny rok."""
    rok = terminarz_model.rok_jpk_kpir_nastepny(dzisiaj)
    while True:
        obowiazek, uwaga = _obowiazek_jpk_kpir(cfg, conn, rok)
        if obowiazek is None:
            return None, _brak_jpk_kpir(rok)
        if obowiazek:
            return (rok, uwaga), None
        rok += 1


def _okres_najblizszego_jpk(dzisiaj: date) -> str:
    """Okres (RRRR-MM), za który płynie NAJBLIŻSZY nieminiony termin JPK_V7: miesiąc przed terminem."""
    termin = najblizsze(
        dzisiaj, reguly_cykliczne=(terminarz_model.REGULA_JPK_VAT,), terminy_jednorazowe=()
    )[0]
    return _okres_z_daty(termin.data_ustawowa.replace(day=1) - timedelta(days=1))


def _brak_jpk_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, koniec: date | None
) -> _BrakTerminu | None:
    """Brak terminu JPK_V7, gdy profil nie rozstrzyga statusu VAT okresu najbliższego terminu.

    `None`, gdy status jest znany (także wtedy, gdy VAT nie dotyczy) albo gdy reguła już minęła
    po `koniec`. Zgadnięty miesięczny JPK_V7 byłby dokładnie tym, czego program nie wpisuje."""
    okres = _okres_najblizszego_jpk(dzisiaj)
    dotyczy, powod = podatki_profil.jpk_dotyczy_okresu_z_powodem(cfg, conn, okres, cfg.data_rozpoczecia)
    if dotyczy is not None:
        return None
    if koniec is not None and not terminarz_model.regula_obowiazuje_do(
        terminarz_model.REGULA_JPK_VAT, dzisiaj, koniec
    ):
        return None
    spolka = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    zrodlo = _ZRODLO_STATUSU_SPOLKI if spolka else _ZRODLO_STATUSU_FIRMY
    if not spolka:
        naprawa = _NAPRAWA_PROFILU
    elif powod:
        # Przyczyna siedzi w danych korekt, a nie w kartotece: rada o wpisie kartoteki wskazałaby zły krok.
        naprawa = _NAPRAWA_PRZYCZYNY
    else:
        pierwszy, ostatni = uslugi_vat_spolki.zakres_jpk(okres, kwartalna=True, od_dzialalnosci=cfg.data_rozpoczecia)
        naprawa = uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy, ostatni=ostatni)
    return _BrakTerminu(
        identyfikator=f"termin:jpk-vat-nieustalony:{okres}",
        tytul=f"JPK_V7 za {okres} niepoliczalny: {zrodlo.nazwa_tytul} nie rozstrzyga statusu VAT",
        zdanie=(
            f"{zrodlo.nazwa_zdanie} nie mówi, czy za {okres} firma jest czynnym podatnikiem VAT, a od tego "
            "zależy, czy składa JPK_V7 i wpłatę VAT. Program nie wpisuje terminu zgadywanego."
            + (f" Przyczyna: {powod}" if powod else "")
        ),
        cel_nawigacji="Podatki i deklaracje",
        naprawa=naprawa,
    )


def _reguly_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[tuple[str, str], ...]:
    """Reguła JPK (V7M albo V7K) albo nic — wg profilu podatkowego
    (`podatki.profil`) dla okresu, którego dotyczy NAJBLIŻSZY termin.
    Firma niezarejestrowana albo zwolniona w tym okresie nie ma terminu
    JPK (przed datą rejestracji jako czynny podatnik VAT go nie ma).
    Metoda miesięczna daje zwykłą regułę JPK_V7 i wpłaty VAT; kwartalna —
    regułę pliku z samą ewidencją (miesiące 1 i 2 kwartału, BEZ wpłaty)
    albo regułę pliku z deklaracją kwartalną i jedyną wpłatą kwartału
    (art. 103 ust. 2 ustawy o VAT). Gdy metody z profilu wybrać się nie
    da (`None` tri-stanu), a firma była czynna, reguła JPK_V7 zostaje
    z zastrzeżeniem z opisu. Gdy status VAT okresu jest nieznany (`dotyczy` to `None`), reguły nie ma
    wcale: zamiast terminu pokazuje się brak z naprawą profilu (`_brak_jpk_vat`), bo zgadnięty termin
    to zgadywanie statusu (reguła twarda 5)."""
    okres = _okres_najblizszego_jpk(dzisiaj)
    dotyczy = podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia)
    if dotyczy is None or dotyczy is False:
        return ()
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is True:
        regula = (
            terminarz_model.REGULA_JPK_V7K_KWARTAL
            if int(okres[5:7]) % 3 == 0
            else terminarz_model.REGULA_JPK_V7K_EWIDENCJA
        )
        return (regula,)
    return (terminarz_model.REGULA_JPK_VAT,)


def _reguly_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[tuple[str, str], ...]:
    """Reguła DRA i RCA toru ksiąg albo nic — dzień wg FORMY PRAWNEJ
    (`uslugi.zus.regula_dra_terminu`: 15. osoba prawna, 20. pozostałe),
    a pozycja tylko wtedy, gdy kartoteka płacowa ma w miesiącu, którego ten
    termin dotyczy, kogoś do zgłoszenia (`place.kartoteka
    .czy_platnik_skladek`). Podmiot bez osób zgłoszonych nie jest płatnikiem
    składek (art. 4 pkt 2 ustawy o systemie ubezpieczeń społecznych) i
    żadnej deklaracji nie składa — termin zmyślony byłby dokładnie tym,
    czym były trzy cudze terminy, które spółka dostawała kiedyś z katalogu."""
    regula = uslugi_zus.regula_dra_terminu(cfg)
    termin = najblizsze(
        dzisiaj, reguly_cykliczne=(regula,), terminy_jednorazowe=()
    )[0]
    pierwszy = termin.data_ustawowa.replace(day=1)
    okres = _okres_z_daty(pierwszy - timedelta(days=1))
    dotyczy = place_kartoteka.czy_platnik_skladek(conn, okres, z_roboczymi=True)
    return () if dotyczy is False else (regula,)


def _terminy_zmian_ksef(dzisiaj: date) -> tuple[terminarz_model.Termin, ...]:
    """Terminy pakietu „KSeF od 2027" (grudzień 2026) jako jednorazowe
    NIEPRZESUWANE daty ustawowe — te same daty, które niosą pozycje
    Skrzynki z `_pozycje_zmian_ksef`. `terminy_podmiotu` jest JEDNYM
    źródłem terminów dla Skrzynki i Pulpitu, więc koniec wyjątku
    offline24 i wejście kar wchodzą też na Pulpit — inaczej ekrany
    rozjeżdżają się co do tego, kiedy kończą się terminy (ogniwo 9
    odbioru porównuje daty obu ekranów). Daty nieprzesuwane, bo pozycje
    pokazują je bez przesunięcia na dzień roboczy. Kary z art. 106ni wchodzą
    1.01.2028, więc ich termin jest w grudniu 2027, nie w pakiecie grudnia 2026."""
    if dzisiaj.month != 12:
        return ()
    if dzisiaj.year == uslugi_kontrole.KSEF_KARY_OD.year - 1:
        return (
            terminarz_model.Termin(
                uslugi_kontrole.KSEF_KARY_OD,
                "Kary za faktury poza KSeF (art. 106ni ustawy o VAT)",
                uslugi_kontrole.KSEF_KARY_OD,
            ),
        )
    if dzisiaj.year != ROK_ZMIAN_KSEF:
        return ()
    termin_roku = date(ROK_ZMIAN_KSEF, 12, 31)
    nowy_rok = date(ROK_ZMIAN_KSEF + 1, 1, 1)
    return (
        terminarz_model.Termin(
            termin_roku,
            "Koniec wyjątku faktur poza KSeF (art. 145m ustawy o VAT)",
            termin_roku,
        ),
        terminarz_model.Termin(
            nowy_rok,
            "Numer KSeF w tytule przelewu (art. 108g ustawy o VAT)",
            nowy_rok,
        ),
    )


def _terminy_zakonczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, koniec: date
) -> tuple[tuple[tuple[date, str], ...], tuple[terminarz_model.TerminJednorazowy, ...]]:
    """Terminy, które rodzi zakończenie działalności JDG w dniu `koniec`: (przesuwalne, nieprzesuwalne).

    ZWUA właściciela liczy się od ostatniego dnia tytułu do ubezpieczeń (`zus.kedu.termin_wyrejestrowania`, data
    ustawowa; przesunięcie z dnia wolnego robi `najblizsze`) i znika, gdy złożenie tego ZWUA jest odnotowane: wpisem
    z identyfikatorem `zus.identyfikator_zwua_wlasciciela` albo skrótem pliku z programu. ZWUA pracownika ma inny
    identyfikator i tego wiersza nie zdejmuje. Wycena spisu z natury biegnie 14 dni
    od jego zakończenia; znika, gdy spis z tego dnia już zapisano z pozycjami i wartościami."""
    wynik: list[terminarz_model.TerminJednorazowy] = []
    przesuwalne: list[tuple[date, str]] = []
    identyfikator = uslugi_zus.identyfikator_zwua_wlasciciela(conn, koniec=koniec)
    zwua_zlozone = identyfikator is not None and uslugi_zus.zgloszenie_zlozone(
        cfg, conn, rodzaj="ZWUA", identyfikator=identyfikator
    )
    if not zwua_zlozone:
        przesuwalne.append(
            termin_wyrejestrowania(
                koniec,
                "ZUS ZWUA właściciela: wyrejestrowanie z ubezpieczeń po zakończeniu działalności "
                "(7 dni od ostatniego dnia tytułu)\n"
                + (
                    "Zgłoś: python -m eliczydlo zus wyrejestrowanie --przyczyna <kod z załącznika nr 24>; po złożeniu "
                    "pliku z programu odnotuj `zlozenia dodaj --kanal inny --rodzaj ZWUA --identyfikator "
                    f"{identyfikator} --zlozono <data> --plik-zlozony <ścieżka>`."
                    if identyfikator is not None
                    else "Zgłoś: po dodaniu właściciela z okresem ubezpieczenia w profilu ubezpieczeniowym, bo bez okresu "
                    "program nie zna kodu tytułu ZWUA."
                ),
            )
        )
    spis_zapisany = conn.execute(
        "SELECT 1 FROM remanent WHERE rok = ? AND typ = 'koncowy'", (koniec.year,)
    ).fetchone()
    if spis_zapisany is None:
        wynik.append(
            (
                koniec + timedelta(days=terminarz_model.dni_na_wycene_spisu(koniec)),
                f"Wycena spisu z natury na dzień zakończenia {koniec.isoformat()}: najpóźniej "
                f"{terminarz_model.dni_na_wycene_spisu(koniec)} dni od zakończenia spisu",
            )
        )
    wynik.extend(_terminy_pit_przy_zaprzestaniu(conn, koniec))
    return tuple(przesuwalne), tuple(wynik)


def _terminy_vat_r(conn: sqlite3.Connection) -> tuple[tuple[date, str], ...]:
    """Zgłoszenie VAT-R przed zmianą statusu VAT na czynny w profilu podatnika.

    Art. 96 ust. 5 ustawy o VAT: zgłoszenie (aktualizację) składa się przed dniem, od którego status
    się zmienia: przed pierwszą sprzedażą opodatkowaną, przed utratą zwolnienia albo przed początkiem
    miesiąca rezygnacji ze zwolnienia. Zmiana profilu wchodzi zawsze od jego dnia początku, więc każdy
    z tych terminów wypada w dniu poprzedzającym ten dzień. Termin nie przesuwa się na dzień roboczy: zgłoszenie
    ma być złożone przed zdarzeniem, a przesunięcie wypadłoby już po nim."""
    profile = sorted(podatki_profil.lista(conn), key=lambda p: p.obowiazuje_od)
    return tuple(
        (
            nowy.obowiazuje_od - timedelta(days=1),
            f"zgłoszenie VAT-R przed {nowy.obowiazuje_od.isoformat()}: zmiana statusu VAT na czynny "
            "(art. 96 ust. 5 ustawy o VAT)",
        )
        for poprzedni, nowy in zip(profile, profile[1:])
        if nowy.status_vat == "czynny" and poprzedni.status_vat != "czynny"
    )

def _kwartalny_bez_kasowej(okres: kartoteka_vat.OkresVat) -> bool:
    """Okres czynnego podatnika na deklaracjach kwartalnych bez metody kasowej: ten, którego wejście rodzi zawiadomienie."""
    return okres.status_vat == "czynny" and okres.czestotliwosc_jpk == "kwartalna" and okres.metoda_kasowa is False


def _terminy_zawiadomienia_kwartalnego(
    conn: sqlite3.Connection, dzisiaj: date
) -> list[terminarz_model.Termin]:
    """Zawiadomienie przed pierwszym kwartałem na deklaracjach kwartalnych (art. 99 ust. 3 pkt 1
    ustawy o VAT). Dotyczy profilu kwartalnego bez metody kasowej: mali podatnicy na metodzie
    kasowej składają kwartalnie bez zawiadomienia (art. 99 ust. 2), a przy braku odpowiedzi
    o metodę termin nie powstaje, bo odmowa właśnie wymaga tej odpowiedzi."""
    wynik: list[terminarz_model.Termin] = []
    okresy = kartoteka_vat.okresy(conn)
    poprzedni: kartoteka_vat.OkresVat | None = None
    for okres in okresy:
        # Zawiadomienie idzie przy WEJŚCIU w kwartalne bez metody kasowej. Zmiana danych w tym samym
        # rejimie (adres urzędu, forma PIT) nie jest pierwszym kwartałem i nie rodzi terminu.
        wchodzi = _kwartalny_bez_kasowej(okres) and not (poprzedni is not None and _kwartalny_bez_kasowej(poprzedni))
        poprzedni = okres
        if not wchodzi:
            continue
        poczatek = okres.obowiazuje_od
        if poczatek.day != 1 or poczatek.month not in (1, 4, 7, 10):
            continue
        termin = terminarz_model.termin_zawiadomienia_kwartalnego(poczatek)
        if termin.data >= dzisiaj:
            wynik.append(termin)
    return wynik


# `po_terminie=False` pomija pozycje „Po terminie” (zaległe obowiązki). Kalendarz i prognoza biorą zestaw z dnia
# próbki, więc zaległości z dnia pierwszego pomiaru nie są dla nich terminami eksportu ani wpłat.
def terminy_podmiotu(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, *, po_terminie: bool = True
) -> list[terminarz_model.Termin]:
    """Zestaw terminów podmiotu — JEDNO źródło dla Skrzynki i Pulpitu.

    Pulpit (`uslugi.pulpit`) woła tę funkcję zamiast filtrować katalog
    `terminarz.najblizsze` po napisie („PIT-36L", „PKPiR"): dwa filtry
    dla dwóch ekranów jednego podmiotu rozjeżdżałyby się. POWÓD niepełnej listy bierze z
    `uwaga_terminow` niżej: sama lista dat milczy o tym, czego na niej
    brakuje i dlaczego."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return sorted(
            [
                *_terminy_spolki(cfg, conn, dzisiaj, po_terminie=po_terminie)[0],
                *_terminy_wyplat_wspolnikow(cfg, conn, dzisiaj),
                *_terminy_zmian_ksef(dzisiaj),
                *_terminy_zawiadomienia_kwartalnego(conn, dzisiaj),
                *najblizsze(
                    dzisiaj,
                    reguly_cykliczne=(),
                    terminy_jednorazowe=uslugi_zus.terminy_zgloszen_zus(cfg, conn),
                ),
            ],
            key=lambda t: (t.data, t.opis),
        )
    # Tor KPiR: DRA jako cykliczna pozycja, JPK_V7 tylko gdy dotyczy okresu, zaliczki i ryczałt
    # (`_wplaty_pit_i_ryczaltu`, każda wg formy z profilu na swój okres), roczne terminy z
    # `terminarz.model.roczne_kpir` (zeznanie wg formy na 1.01 roku zeznania); JPK_PKPiR wchodzi
    # tylko za rok, którego obowiązek profil rozstrzyga; JPK_ST dochodzi do tego terminu, gdy za
    # ten rok zwolnienie nie obowiązuje.
    koniec = uslugi_zaleglosci.koniec_podmiotu(cfg, conn)
    jpk_kpir, _brak = _termin_jpk_kpir(cfg, conn, dzisiaj)
    jpk_za_rok, jpk_uwaga = jpk_kpir if jpk_kpir is not None else (None, "")
    przesuwane, nieprzesuwane_roczne = terminarz_model.roczne_kpir(
        dzisiaj,
        jpk_za_rok=jpk_za_rok,
        forma_zeznania=_forma_zeznania(cfg, conn, dzisiaj),
        jpk_uwaga=jpk_uwaga,
        jpk_st=jpk_za_rok is None or _jpk_st_za_rok(jpk_za_rok),
        po_zakonczeniu=koniec,
    )
    nieprzesuwane: list[terminarz_model.TerminJednorazowy] = [*nieprzesuwane_roczne]
    reguly_cykliczne: tuple[tuple[str, str], ...] = (
        terminarz_model.REGULA_DRA,
        *_reguly_jpk(cfg, conn, dzisiaj),
    )
    przesuwalne_zakonczenia: tuple[tuple[date, str], ...] = ()
    if koniec is not None:
        reguly_cykliczne = tuple(
            r for r in reguly_cykliczne if terminarz_model.regula_obowiazuje_do(r, dzisiaj, koniec)
        )
        przesuwalne_zakonczenia, nieprzesuwalne_zakonczenia = _terminy_zakonczenia(cfg, conn, koniec)
        nieprzesuwane = [*nieprzesuwane, *nieprzesuwalne_zakonczenia]
    return sorted(
        [
            *najblizsze(
                dzisiaj,
                reguly_cykliczne=reguly_cykliczne,
                terminy_jednorazowe=(
                    *przesuwane,
                    *uslugi_tpr.terminy_tpr(cfg, conn),
                    *_terminy_pit4r(conn, koniec),
                    *_terminy_iwa(conn, dzisiaj, dolicz_wlasciciela=cfg.forma_prawna == "jdg"),
                    *_terminy_pit11(conn, koniec),
                    *_terminy_pit11_na_wniosek(conn),
                    *_terminy_pit4(conn),
                    *_terminy_pit8ar(conn),
                    *_terminy_pit8ar_roczne(conn, koniec),
                    *_terminy_vat26(conn),
                    *uslugi_podatki_lokalne.terminy(conn),
                    *_terminy_wplat_ppk(conn),
                    *uslugi_czynnosci.terminy(conn),
                    *przesuwalne_zakonczenia,
                    *uslugi_zus.terminy_zgloszen_zus(cfg, conn),
                ),
                terminy_jednorazowe_nieprzesuwane=(
                    *nieprzesuwane,
                    *_terminy_ppk(conn),
                    *_terminy_vat_r(conn),
                    *_terminy_zawiadomienia_stopy(conn, dzisiaj, dolicz_wlasciciela=cfg.forma_prawna == "jdg"),
                    *uslugi_zmiana_danych.terminy(conn),
                ),
            ),
            *_wplaty_pit_i_ryczaltu(cfg, conn, dzisiaj)[0],
            *_terminy_zaprzestania_po_terminie(conn, koniec, dzisiaj),
            *(_terminy_roczne_po_terminie(conn, koniec, dzisiaj) if po_terminie else ()),
            *_terminy_zmian_ksef(dzisiaj),
            *_terminy_zawiadomienia_kwartalnego(conn, dzisiaj),
        ],
        key=lambda t: (t.data, t.opis),
    )


def _forma_zeznania(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> str | None:
    """Forma z profilu na 1 stycznia roku zeznania rocznego (zeznanie za R wg formy na 1.01.R, przy
    początku działalności, gdy ten jest późniejszy). `None`, gdy profilu nie ma: wtedy nie ma pozycji
    zeznania, a `uwaga_terminow` mówi dlaczego."""
    rok = terminarz_model.rok_zeznania_nastepnego(dzisiaj)
    return podatki_profil.forma_na_1_stycznia(conn, rok, cfg.data_rozpoczecia)


#: Naprawa, gdy brak JPK_V7 ma przyczynę w opisie (błąd danych korekt): kartoteka i profil nie są przyczyną, więc nie wskazują ich.
_NAPRAWA_PRZYCZYNY = "Usuń przyczynę podaną w opisie i sprawdź ponownie."
#: Naprawa braku profilu podatkowego: zapis profilu z formą. Wspólna dla braku zeznania i wpłat.
_NAPRAWA_PROFILU = (
    "python -m eliczydlo podatki profil zapisz --od <RRRR-MM-DD> "
    "--forma-opodatkowania <liniowy|skala|ryczalt> "
    "--status-vat <czynny|zwolniony|niezarejestrowany> "
    "--czestotliwosc-jpk <miesieczna|kwartalna> "
    "--kod-urzedu-skarbowego <KOD> --nazwa-urzedu <nazwa> "
    "--adres-urzedu <adres>"
)


def _profil_okresu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> podatki_profil.ProfilPodatkowy | None:
    """Profil obowiązujący pierwszego dnia okresu `okres` (przycięty do początku działalności)."""
    return podatki_profil.na_dzien_albo_brak(
        conn, podatki_profil.dni_okresu(okres, cfg.data_rozpoczecia)[0]
    )


def _wplata_za_okres(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    profil: podatki_profil.ProfilPodatkowy,
) -> tuple[str, str] | None:
    """`("miesieczna" albo "kwartalna", opis)` wpłaty zaliczki PIT albo ryczałtu płatnej w terminie za
    miesiąc `okres` (RRRR-MM); `None`, gdy za ten miesiąc wpłaty nie ma (kwartalne miesiące 1 i 2).

    `profil` to profil obowiązujący pierwszego dnia okresu. Wpłatę rozstrzyga też profil pierwszego
    dnia kwartału przy wpłatach kwartalnych ryczałtu (art. 21 ust. 1a ustawy o ryczałcie); jego brak
    rzuca `_BrakProfiluWplaty`, bo program nie wie, czy wpłata była miesięczna czy kwartalna."""
    forma = profil.forma_opodatkowania
    zaliczka = terminarz_model.opis_formy(forma).zaliczka
    if forma == "ryczalt":
        if profil.wplaty_ryczaltu == "miesieczna":
            return "miesieczna", f"{zaliczka} za {okres[5:7]}.{okres[:4]}"
        if not zaliczki_sposob.koniec_kwartalu(okres):
            return None
        pierwszy = f"{okres[:5]}{int(okres[5:7]) - 2:02d}"
        profil_kwartalu = _profil_okresu(cfg, conn, pierwszy)
        if profil_kwartalu is None:
            raise _BrakProfiluWplaty(date(int(pierwszy[:4]), int(pierwszy[5:7]), 1))
        if profil_kwartalu.wplaty_ryczaltu != "kwartalna":
            return None
        return "kwartalna", f"{zaliczka} za {terminarz_model.opis_kwartalu(okres)}"
    # Sposób z bramką art. 22k ust. 11, tą samą funkcją co silnik zaliczek. Odmowa nie daje terminu ani kwoty.
    try:
        sposob = podatki_deklaracja.sposob_zaliczek_za_okres(conn, okres, cfg.data_rozpoczecia)
    except PodatkiError as blad:
        raise _OdmowaSposobu(blad, profil) from blad
    if sposob == zaliczki_sposob.SPOSOB_KWARTALNE:
        if not zaliczki_sposob.koniec_kwartalu(okres):
            return None
        return "kwartalna", f"{zaliczka} za {terminarz_model.opis_kwartalu(okres)}"
    return "miesieczna", f"{zaliczka} za poprzedni miesiąc"


class _OdmowaSposobu(Exception):
    """Sposob zaliczek PIT nie przysługuje albo brak odpowiedzi o wcześniejszej działalności: wpłata nie ma
    terminu ani kwoty, jest powod odmowy z silnika. `profil` to profil okresu, z którego wzięto odpowiedź."""

    def __init__(self, blad: PodatkiError, profil: podatki_profil.ProfilPodatkowy) -> None:
        super().__init__(str(blad))
        self.blad = blad
        self.profil = profil


class _BrakProfiluWplaty(Exception):
    """Wpłata nie ma profilu na dzień `dzien`: program nie wie, jaka wpłata i jaka nazwa."""

    def __init__(self, dzien: date) -> None:
        super().__init__(dzien)
        self.dzien = dzien


def _wplaty_pit_i_ryczaltu(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[list[terminarz_model.Termin], date | None, _OdmowaSposobu | None]:
    """Najbliższa wpłata miesięczna i najbliższa kwartalna zaliczki PIT albo ryczałtu osoby fizycznej
    (art. 44 ust. 6 ustawy o PIT, art. 21 ust. 1 i 1a ustawy o ryczałcie); każda z nich wg formy z
    profilu na pierwszy dzień swojego okresu. Zmiana formy albo sposobu wpłat od 1 stycznia zmienia
    więc terminy od tej daty, a wpłata za grudzień dalej należy się wg profilu grudnia.

    Po końcu działalności zostaje jeszcze wpłata kwartalna za kwartał, w którym się skończyła: okres to
    miesiąc 3 tego kwartału, termin jak za pełny kwartał, tak samo jak w widoku miesiąca i zaległościach.

    Zwraca terminy i dzień pierwszego okresu bez profilu, zanim obie wpłaty są znane (`None`, gdy
    wszystkie okresy mają profil). Taki okres to brak, nie wpłata z domyślną nazwą."""
    try:
        koniec = kpir_zamkniecie_roku.koniec_dzialalnosci(conn, cfg.data_zakonczenia)
    except KpirError:
        # Rozjazd daty końca pokazuje `_brak_konca_dzialalnosci`; bez końca nie wiadomo, które miesiące są płatne.
        return [], None, None
    # Bez końca oba progi leżą poza każdym miesiącem, więc żadnego nie odcinają.
    koniec_m = "9999-12" if koniec is None else _okres_z_daty(koniec)
    ostatni_m = "9999-12" if koniec is None else zaliczki_sposob.miesiac_3_kwartalu(koniec)
    od = (dzisiaj.replace(day=1) - timedelta(days=1)).replace(day=1)
    wynik: dict[str, terminarz_model.Termin] = {}
    brak: date | None = None
    odmowa: _OdmowaSposobu | None = None
    for okres, termin in terminarz_model.wystapienia(
        od, dzisiaj + timedelta(days=400), terminarz_model.REGULA_ZALICZKA_PIT
    ):
        if okres > ostatni_m:
            break
        if koniec_m < okres < ostatni_m:
            continue
        if termin.data < dzisiaj:
            continue
        # Miesiąc sprzed rozpoczęcia działalności nie ma wpłaty ani braku profilu. Bez tej odmowy profil
        # z dnia startu (przycięty `dni_okresu`) dokładałby zaliczkę za miesiąc, w którym firmy nie było.
        if okres < _okres_z_daty(cfg.data_rozpoczecia):
            continue
        profil = _profil_okresu(cfg, conn, okres)
        if profil is None:
            brak = brak or date(int(okres[:4]), int(okres[5:7]), 1)
            continue
        try:
            wplata = _wplata_za_okres(cfg, conn, okres, profil)
        except _BrakProfiluWplaty as blad:
            brak = brak or blad.dzien
            continue
        except _OdmowaSposobu as blad:
            # Odmowa dotyczy wpłaty kwartalnej i liczy się tylko, dopóki jej najbliższy termin nie jest znany.
            # Odmowa za późniejszy okres (np. rok następny bez kursu) nie zasłania już ustalonego terminu.
            if "kwartalna" not in wynik:
                odmowa = odmowa or blad
            continue
        if wplata is None or wplata[0] in wynik:
            continue
        if okres > koniec_m and wplata[0] != "kwartalna":
            continue
        rodzaj, opis = wplata
        wynik[rodzaj] = terminarz_model.Termin(
            data=termin.data, opis=opis, data_ustawowa=termin.data_ustawowa
        )
        if len(wynik) == 2:
            break
    return list(wynik.values()), brak, odmowa


def _brak_sposobu_zaliczek(odmowa: _OdmowaSposobu) -> _BrakTerminu:
    """Zaliczka PIT kwartalna, której sposób odmawia (art. 22k ust. 11): program nie podaje terminu ani kwoty
    kwartalnej, tylko powód z silnika, np. brak odpowiedzi o wcześniejszej działalności w roku startu.

    Brak odpowiedzi o wcześniejszą działalność naprawia `popraw --id N --wczesniejsza-dzialalnosc` dla konkretnego profilu,
    bo `profil zapisz` nie nakłada się na istniejący profil. Pozostałe odmowy (przychód, rok bez kursu) mają naprawę
    w tekście silnika, więc tu zostaje naprawa zwykłego profilu."""
    if odmowa.blad.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi":
        naprawa = (
            f"python -m eliczydlo podatki profil popraw --id {odmowa.profil.id} --wczesniejsza-dzialalnosc <tak|nie>"
        )
    else:
        naprawa = _NAPRAWA_PROFILU
    return _BrakTerminu(
        identyfikator="termin:wplata-sposob-zaliczek",
        tytul="Wpłata zaliczki PIT kwartalnej: program nie wie, czy sposób przysługuje",
        zdanie=str(odmowa.blad),
        cel_nawigacji="Podatki i deklaracje",
        naprawa=naprawa,
    )


def _brak_wplaty(dzien: date) -> _BrakTerminu:
    """Brak wpłaty zaliczki PIT albo ryczałtu za miesiąc `dzien`: profilu na ten dzień nie ma."""
    return _BrakTerminu(
        identyfikator=f"termin:wplata-forma:{dzien:%Y-%m}",
        tytul=f"Wpłata PIT albo ryczałtu za {dzien:%m.%Y}: brak profilu",
        zdanie=(
            f"Wpłata za {dzien:%m.%Y} zależy od formy opodatkowania i sposobu wpłat z profilu, a profilu "
            f"na {dzien:%d.%m.%Y} nie ma. Program nie wie, czy wpłata jest miesięczna czy kwartalna "
            "ani jaką ma nazwę, więc terminu nie wstawia."
        ),
        cel_nawigacji="Podatki i deklaracje",
        naprawa=_NAPRAWA_PROFILU,
    )


def _brak_zeznania(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, koniec: date | None
) -> _BrakTerminu | None:
    """Brak profilu na 1 stycznia roku zeznania: program nie wie, czy zeznanie to PIT-36L, PIT-36 czy
    PIT-28, i nie wstawia pozycji zeznania za domyślny wzór. `None`, gdy zeznanie jest znane albo
    rok leży po zakończeniu działalności (wtedy zeznania nie ma)."""
    rok = terminarz_model.rok_zeznania_nastepnego(dzisiaj)
    if koniec is not None and rok > koniec.year:
        return None
    if _forma_zeznania(cfg, conn, dzisiaj) is not None:
        return None
    return _BrakTerminu(
        identyfikator=f"termin:zeznanie-forma:{rok}",
        tytul=f"Zeznanie roczne za {rok}: brak profilu, nie wiadomo, który wzór",
        zdanie=(
            f"Zeznanie roczne za {rok} r.: brak profilu podatkowego na 1 stycznia {rok} "
            "(albo na początek działalności), więc program nie wie, czy to PIT-36L, PIT-36 czy PIT-28. "
            "Pozycji zeznania nie wstawia, dopóki forma nie jest znana."
        ),
        cel_nawigacji="Podatki i deklaracje",
        naprawa=_NAPRAWA_PROFILU,
    )


def uwaga_terminow(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> str:
    """Jedno zdanie (albo kilka sklejonych) o tym, dlaczego lista
    `terminy_podmiotu` jest NIEPEŁNA — puste, gdy jest pełna.

    Tor KPiR ma powód tylko wtedy, gdy profil nie pozwala ustalić, czy za
    rok składa się JPK_PKPiR. Spółce brakuje terminów, gdy nie ma
    okresu obrotowego albo kartoteki podatkowej — i to jest brak wiedzy
    programu, który ma być widoczny na ekranie, a nie zamilczany pustym
    miejscem (reguła twarda 5)."""
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        braki = _braki_toru_kpir(cfg, conn, dzisiaj)
        return " ".join(brak.zdanie for brak in braki)
    return " ".join(brak.zdanie for brak in _terminy_spolki(cfg, conn, dzisiaj)[1])


def _pozycja_konca_poza_ksef(dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Karta tylko GRUDNIA 2026: ostatni dzień faktur poza KSeF bez
    obowiązku dosyłki przy sprzedaży do 10 000 zł w miesiącu (art. 145m
    ustawy o VAT). Od 1.01.2027 faktura krajowa B2B musi być
    ustrukturyzowana (art. 106ga ust. 1 ustawy o VAT), a poza systemem idzie
    tylko: offline24 z dosyłką do następnego dnia roboczego po
    wystawieniu (art. 106nda), stan awarii albo niedostępności z dosyłką
    po ustaniu przyczyny (art. 106nf, 106nh) albo awaria ogłoszona
    w środkach przekazu, przy której dosyłki nie ma (art. 106ng).
    Poza grudniem karta nie ma czego mówić: wcześniej termin jest za
    odległy, żeby wypychał ważniejsze pozycje, a później o spóźnionych
    dosyłkach mówi osobne źródło „Dosyłki offline24"."""
    if not date(2026, 12, 1) <= dzisiaj <= date(2026, 12, 31):
        return ()
    return (
        PozycjaSkrzynki(
            identyfikator="ksef-poza-systemem-koniec",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul="31.12.2026: ostatni dzień faktur poza KSeF przy sprzedaży do 10 000 zł",
            zdanie=(
                "Od 1.01.2027 faktura sprzedaży musi być ustrukturyzowana i wysłana "
                "do KSeF: wyjątek pozwalający wystawiać poza systemem BEZ dosyłki "
                "przy sprzedaży do 10 000 zł w miesiącu obowiązuje tylko do "
                "31.12.2026 (art. 145m ustawy o VAT, dodany ustawą z 5.08.2025 r., "
                "Dz.U. 2025 poz. 1203). Tryb offline zostaje jako offline24 "
                "(art. 106nda) z dosyłką najpóźniej następnego dnia roboczego po "
                "wystawieniu, a poza nim poza systemem idzie tylko stan awarii "
                "albo niedostępności KSeF (art. 106nf, 106nh) albo awaria "
                "ogłoszona w środkach przekazu bez dosyłki (art. 106ng) — "
                "deklaruje to opcja --awaria."
            ),
            # Bez pola termin: Pulpit i Skrzynka pokazują TE SAME daty
            # (test ogniwa 9), a ta karta jest ogłoszeniem zmiany prawa,
            # nie terminem z terminarza — data graniczna stoi w tytule
            # i w zdaniu, więc właściciel jej nie przeoczy.
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="",
            naprawa=(
                "Wystaw i wyślij faktury sprzedaży przez KSeF (faktury wystaw, "
                "domyślny tryb online); poza KSeF bez dosyłki wolno jeszcze do "
                "31.12.2026 przy sprzedaży do 10 000 zł w tym miesiącu, a tryb "
                "offline od stycznia wymaga dosyłki przez ksef dosylka."
            ),
        ),
    )


def _pozycje_offline_niedoslane(
    conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Obowiązek dosyłki do KSeF faktur ze statusem 'offline', w trzech
    stanach za stanem bazy:

    - 'awaria' i 'niedostepnosc' BEZ daty zakończenia: pozycja BEZ
      terminu („Do decyzji") — bieg terminu zaczyna się dopiero od dnia
      zakończenia przyczyny wskazanego w komunikacie MF
      (art. 106ne ust. 1 i 4 ustawy o VAT), którego program nie czyta,
      więc zamiast zgadywać datę (reguła twarda 5) program prosi o nią;
      obowiązek jest OTWARTY i przemilczony groziłby karą do 100 %
      podatku (art. 106ni ust. 1 pkt 3, od 1.01.2028), a przy
      niedostępności po zakończeniu zostaje tylko następny dzień
      roboczy (art. 106nh ust. 2);
    - z datą zakończenia (i offline24, która ma termin od daty
      wystawienia): pozycja „Terminy" PO TERMINIE, gdy dzień graniczny
      mija — awaria: 7. dzień roboczy od zakończenia (art. 106nf
      ust. 4), niedostępność: następny dzień roboczy (art. 106nh
      ust. 2), offline24: następny dzień roboczy po wystawieniu
      (art. 106nda ust. 2); liczy je `ksef.dosylka`;
    - 'komunikat' (awaria ogłoszona w środkach przekazu, art. 106ne
      ust. 3): dosyłki nie ma wcale (art. 106ng w zw. z art. 106nf
      ust. 7 i art. 106nha pkt 2) — pozycji nie dostaje i z listy
      `ksef dosylka` jest wyłączona.

    Dosłana faktura (numer KSeF w bazie) znika stąd sama, za stanem."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT id, numer, data_wystawienia, offline_przypadek, "
        "offline_przypadek_zakonczono FROM faktura_sprzedazy "
        "WHERE status = 'offline' "
        "AND (nr_ksef IS NULL OR nr_ksef = '') "
        "AND (offline_przypadek IS NULL OR offline_przypadek <> 'komunikat') "
        "ORDER BY id"
    ).fetchall()
    pozycje: list[PozycjaSkrzynki] = []
    for wiersz in wiersze:
        faktura_id = int(wiersz["id"])
        numer = str(wiersz["numer"])
        przypadek = wiersz["offline_przypadek"]
        zakonczono = (
            date.fromisoformat(str(wiersz["offline_przypadek_zakonczono"]))
            if wiersz["offline_przypadek_zakonczono"]
            else None
        )
        if przypadek in ("awaria", "niedostepnosc") and zakonczono is None:
            opis = (
                "awarii KSeF ogłoszonej w Biuletynie Informacji "
                "Publicznej"
                if przypadek == "awaria"
                else "niedostępności KSeF"
            )
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"ksef-dosylka-otwarta:{faktura_id}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul=(
                        f"Dosyłka faktury {numer} do KSeF: termin nie "
                        "rusza jeszcze bieg"
                    ),
                    zdanie=(
                        f"Faktura {numer} została wystawiona poza KSeF "
                        f"w zadeklarowanym stanie {opis}. Termin dosyłki "
                        "zacznie biec od dnia zakończenia przyczyny "
                        "wskazanego w komunikacie MF, a program "
                        "komunikatów MF nie czyta — podaj datę "
                        "zakończenia z komunikatu, żeby program mógł "
                        "powiedzieć, kiedy jest „po terminie”. Bez tego "
                        "obowiązek dosyłki istnieje i nie minął; za "
                        "niedosłanie grozi kara do 100 % podatku "
                        "(art. 106ni ust. 1 pkt 3 ustawy o VAT, od "
                        f"{uslugi_kontrole.KSEF_KARY_OD.strftime('%d.%m.%Y')})."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="KSeF",
                    cel_nawigacji="",
                    naprawa=(
                        f"python -m eliczydlo ksef przypadek --faktura "
                        f"{faktura_id} --zakonczono RRRR-MM-DD"
                    ),
                )
            )
            continue
        if przypadek == "awaria":
            assert zakonczono is not None
            termin = termin_dosylki_awarii(zakonczono)
            podstawa = (
                f"7 dni roboczych od zakończenia awarii {zakonczono.strftime('%d.%m.%Y')} "
                "(art. 106nf ust. 4 ustawy o VAT)"
            )
        elif przypadek == "niedostepnosc":
            assert zakonczono is not None
            termin = termin_dosylki_niedostepnosci(zakonczono)
            podstawa = (
                f"następny dzień roboczy po zakończeniu niedostępności {zakonczono.strftime('%d.%m.%Y')} "
                "(art. 106nh ust. 2 ustawy o VAT)"
            )
        else:
            wystawienia = date.fromisoformat(str(wiersz["data_wystawienia"]))
            termin = termin_dosylki_offline24(wystawienia)
            podstawa = (
                f"następny dzień roboczy po wystawieniu ({wystawienia.strftime('%d.%m.%Y')}, "
                "offline24, art. 106nda ust. 2 ustawy o VAT)"
            )
        if dzisiaj <= termin:
            # Faktura jest do dosłania już od wystawienia, więc pozycja z terminem pojawia się od razu,
            # a nie dopiero po jego upływie, gdy obowiązek jest już naruszony.
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"ksef-dosylka-w-terminie:{faktura_id}",
                    kategoria="Terminy",
                    waga="Wysoki",
                    tytul=f"Dosyłka faktury {numer} do KSeF: czeka na wysłanie",
                    zdanie=(
                        f"Faktura {numer} do dziś nie ma numeru KSeF. Termin dosyłki — {podstawa} — "
                        f"upływa {termin.strftime('%d.%m.%Y')}; od "
                        f"{uslugi_kontrole.KSEF_KARY_OD.strftime('%d.%m.%Y')} za niedosłanie grozi kara z art. 106ni "
                        "ust. 1 ustawy o VAT."
                    ),
                    termin=termin,
                    termin_tekst=_termin_tekst(termin, dzisiaj),
                    zrodlo="KSeF",
                    cel_nawigacji="Wysyłki",
                    naprawa="python -m eliczydlo ksef dosylka",
                )
            )
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"ksef-dosylka-po-terminie:{faktura_id}",
                kategoria="Terminy",
                waga="Wysoki",
                tytul=f"Dosyłka faktury {numer} do KSeF po terminie",
                zdanie=(
                    f"Faktura {numer} do dziś nie ma numeru KSeF, a jej "
                    f"termin dosyłki — {podstawa} — upłynął "
                    f"{termin.strftime('%d.%m.%Y')}; od "
                    f"{uslugi_kontrole.KSEF_KARY_OD.strftime('%d.%m.%Y')} grozi "
                    "za to kara z art. 106ni ust. 1 ustawy o VAT."
                ),
                termin=termin,
                termin_tekst=_termin_tekst(termin, dzisiaj),
                zrodlo="KSeF",
                cel_nawigacji="Wysyłki",
                naprawa="python -m eliczydlo ksef dosylka",
            )
        )
    return tuple(pozycje)


def _pozycje_terminow(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """`terminarz.najblizsze` zwraca dla każdej reguły cyklicznej
    najbliższe NIEMINIONE wystąpienie, więc terminu przekroczonego nie
    ma tam z czego wziąć — i to jest prawda o programie, nie
    przeoczenie tego modułu. Waga rośnie, gdy do terminu zostaje mniej
    niż `DNI_TERMIN_PILNY` dni.

    KTÓRE terminy policzyć, rozstrzyga się TUTAJ, w warstwie usług
    `terminarz.model` jest
    katalogiem dat i nie wie, jaką księgę prowadzi podmiot. Wcześniej
    ta funkcja brała cały katalog i spółka dostawała trzy cudze terminy —
    składkę ZUS, zaliczkę PIT-36L i JPK_PKPiR — a żadnego swojego.

    Listę terminów bierze z `terminy_podmiotu`, czyli z DOKŁADNIE tej
    samej funkcji, co Pulpit; pozycje towarzyszące — z osobnej nazwanej
    funkcji niżej. Do warunek toru stał tu drugi raz i dwa ekrany
    pytały o formę prawną osobno."""
    terminy = terminy_podmiotu(cfg, conn, dzisiaj)
    # Terminy pakietu „KSeF od 2027" (grudzień 2026) pomijane: Skrzynka
    # ma dla tych samych dat pełniejsze pozycje ze źródła
    # `_pozycje_zmian_ksef`, a kopia z Terminarza pokazywała je drugi
    # raz — z uboższym zdaniem i naprawą odsyłającą do ekranu, na którym
    # tych terminów nie ma. Pulpit bierze te daty nadal z
    # `terminy_podmiotu` (ogniwo 9 porównuje daty obu ekranów), więc
    # jedno źródło zostaje.
    opisy_zmian_ksef = {t.opis for t in _terminy_zmian_ksef(dzisiaj)}
    # Zamknięcie okresu przed likwidacją ma własną pozycję z wskazaniem polecenia (`_pozycje_zamkniecia_przed_likwidacja`).
    pominiete = set(opisy_zmian_ksef)
    zamkniecie = _termin_zamkniecia_okresu_przed(conn)
    if zamkniecie is not None:
        pominiete.add(zamkniecie[1])
    return (
        tuple(
            _pozycja_terminu(t, dzisiaj)
            for t in terminy
            if t.opis not in pominiete
        )
        + _pozycje_towarzyszace(cfg, conn, dzisiaj)
        + _pozycje_ryczaltu_niezaplaconego(conn, dzisiaj)
        + _pozycja_konca_poza_ksef(dzisiaj)
        + _pozycje_wyrejestrowania_vat(cfg, conn)
        + _pozycje_wplat_placowych(conn, dzisiaj)
        + _pozycje_ift1r(cfg, conn, dzisiaj)
    )


def _pozycje_ryczaltu_niezaplaconego(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Ryczałt od podziału zysku i ukrytych zysków, od którego wpłacono mniej niż należny (art. 28t ust. 1 ustawy
    o CIT). Termin to `termin_wplaty` pozycji. Po terminie pozycja ma etykietę „Po terminie” i znika dopiero po
    wpłacie, bo program widzi wpłaty, a nie upływ terminu."""
    pozycje: list[PozycjaSkrzynki] = []
    for podstawa in uslugi_estonski.niezaplacone(conn):
        do_wplaty = Decimal(podstawa.ryczalt_grosze - podstawa.zaplacono_grosze) / 100
        po_terminie = podstawa.termin_wplaty < dzisiaj
        pilny = (podstawa.termin_wplaty - dzisiaj).days <= DNI_TERMIN_PILNY
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"ryczalt:niezaplacony:{podstawa.id}",
                kategoria="Terminy",
                waga="Wysoki" if po_terminie or pilny else "Średni",
                tytul=("Po terminie: " if po_terminie else "")
                + f"ryczałt od dochodów spółek do wpłaty {formatuj_kwote(do_wplaty)} zł",
                zdanie=(
                    f"Ryczałt od pozycji z {podstawa.data.strftime('%d.%m.%Y')}: należny "
                    f"{formatuj_kwote(Decimal(podstawa.ryczalt_grosze) / 100)} zł, wpłacono "
                    f"{formatuj_kwote(Decimal(podstawa.zaplacono_grosze) / 100)} zł. Termin wpłaty "
                    f"{podstawa.termin_wplaty.strftime('%d.%m.%Y')} (art. 28t ust. 1 ustawy o CIT)."
                ),
                termin=podstawa.termin_wplaty,
                termin_tekst=_termin_tekst(podstawa.termin_wplaty, dzisiaj),
                zrodlo="Podatki",
                cel_nawigacji="Estoński CIT",
                naprawa=(
                    f"python -m eliczydlo estonski podstawa zaplac --id {podstawa.id} --kwota <zł> "
                    "albo przycisk „Zapisz wpłatę” na ekranie Estoński CIT"
                ),
            )
        )
    return tuple(pozycje)


def _pozycje_ift1r(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """IFT z wypłat wspólników i umów zlecenia albo dzieła za każdy rok z wypłatami i każdy zamknięty okres obrotowy
    z wypłatami, dopóki nie ma złożenia w rejestrze złożeń. Nie tylko za poprzedni rok: niezłożona informacja nie może
    zniknąć 1 stycznia drugiego roku po wypłacie. Nierezydent osoba fizyczna: IFT-1R za rok do końca lutego roku
    następnego (art. 42 ust. 2 pkt 2 PIT). Nierezydent osoba prawna: IFT-2R za każdy zamknięty okres obrotowy spółki,
    do końca trzeciego miesiąca po jego końcu (art. 26 ust. 3 pkt 2 i ust. 3a CIT). Rok bieżący nie ma pozycji IFT-1R,
    bo jego wypłaty są jeszcze niepełne.
    Po terminie pozycja zostaje z etykietą „Po terminie” (także pytania o rezydencję), bo milczenie nie znaczy, że nic
    nie zalega. Złożenie IFT-1R zdejmuje pozycję nierezydenta za ten rok; złożenie IFT-2R zdejmuje pozycję okresu
    z kluczem RRRR-MM (miesiąc końca okresu). Pytania o rezydencję i rozbieżności od złożenia nie zależą: znikają,
    gdy wpis rezydencji albo poprawka listy usuwa przyczynę.
    Wypłaty bez wpisanej rezydencji to pytanie, nie zgadywanie. Rezydent Polski nie daje pozycji. JDG ma w zestawieniu
    tylko wypłaty z umów (dywidend i odsetek nie ma), więc pozycje z umów dostaje tak samo jak spółka.
    Pozycje list bez rodzaju umowy nie wchodzą do zestawień; wszystkie lata dostają za nie jedną pozycję `ift:bez-rodzaju`."""
    pozycje: list[PozycjaSkrzynki] = []
    bez_rodzaju: set[int] = set()
    termin_bez_rodzaju: date | None = None
    for rok in _lata_wyplat_ift(cfg, conn):
        zestawienie = uslugi_ift.zestawienie(cfg, conn, rok, pomin_bez_rodzaju=True)
        if zestawienie.bez_rodzaju:
            bez_rodzaju.update(zestawienie.bez_rodzaju)
            # Jedna pozycja za wszystkie lata dostaje termin IFT-1R najstarszego z nich.
            if termin_bez_rodzaju is None:
                termin_bez_rodzaju = terminarz_model.przesun_na_dzien_roboczy(
                    date(rok + 1, 2, calendar.monthrange(rok + 1, 2)[1])
                )
        if rok < dzisiaj.year:
            pozycje.extend(_pozycje_ift1r_roku(conn, zestawienie, dzisiaj))
            if zestawienie.bez_okresu:
                pozycje.append(_pozycja_ift_bez_okresu(zestawienie.bez_okresu, rok))
        pozycje.extend(_pozycje_ift2r_roku(conn, zestawienie, dzisiaj))
    if termin_bez_rodzaju is not None:
        pozycje.append(_pozycja_ift_bez_rodzaju(tuple(sorted(bez_rodzaju)), termin_bez_rodzaju, dzisiaj))
    pozycje.extend(_pozycja_wpisow_zlego_okresu(conn))
    return tuple(pozycje)


def _zakres_wyplat(wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...]) -> str:
    """Zakres dat wypłat do zdania: program podaje daty, a nie rok, bo wypłaty w pytaniu mogą być z roku poprzedniego."""
    od = min(w.data_wyplaty for w in wyplaty)
    do = max(w.data_wyplaty for w in wyplaty)
    return f"z dnia {od:%d.%m.%Y}" if od == do else f"z dat od {od:%d.%m.%Y} do {do:%d.%m.%Y}"


def _pozycja_ift_bez_okresu(wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...], rok: int) -> PozycjaSkrzynki:
    """Osoba prawna nierezydent z wypłatą poza każdym okresem obrotowym spółki (`uslugi.ift`, `bez_okresu`). Bez okresu
    nie wiadomo, który IFT-2R, więc termin się nie liczy, a pozycja zostaje, aż ktoś założy okres."""
    kwota, pit = _kwoty_wyplat(wyplaty)
    return PozycjaSkrzynki(
        identyfikator=f"placowe:ift2r:{rok}:bez-okresu",
        kategoria="Do decyzji",
        waga="Wysoki",
        tytul=f"IFT-2R za {rok}: wypłaty dla nierezydenta osoby prawnej poza okresem obrotowym",
        zdanie=(
            f"Wypłaty {_zakres_wyplat(wyplaty)} dla nierezydentów (osoby prawne) na kwotę {kwota} zł, podatek {pit} zł, "
            "nie mieszczą się w żadnym okresie obrotowym spółki. Bez okresu nie wiadomo, który IFT-2R je obejmuje, "
            "a program nie zgaduje. Załóż okres obrotowy obejmujący dzień wypłaty, a program przypisze wypłatę do IFT-2R."
        ),
        termin=None,
        termin_tekst="",
        zrodlo="Podatki",
        cel_nawigacji="Wypłaty wspólników i z umów",
        naprawa="python -m eliczydlo ksiegi okres otworz",
    )


def _lata_wyplat_ift(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[int, ...]:
    """Lata, które mogą mieć wypłatę wchodzącą do IFT: rok wypłaty (IFT-1R) i rok końca każdego okresu obrotowego,
    który tę wypłatę obejmuje (IFT-2R). Liczą się wypłaty, które zestawienie może zaliczyć do IFT: dywidendy i odsetki
    bez rezydencji PL (tylko spółka) oraz pozycje zatwierdzonych list z umów zlecenia, dzieła i powołania (rodzaj
    z pozycji). Pozycja bez rodzaju też wyznacza rok, żeby Skrzynka ją pokazała. Rok bez takiej wypłaty nie jest
    przeliczany ani zestawiany."""
    daty: list[str] = []
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        daty += [
            str(w[0])
            for w in conn.execute(
                "SELECT data_wyplaty FROM dywidenda WHERE rezydencja_kraj IS NULL OR rezydencja_kraj <> 'PL' "
                "UNION ALL "
                "SELECT data_wyplaty FROM odsetki_wspolnika WHERE rezydencja_kraj IS NULL OR rezydencja_kraj <> 'PL'"
            ).fetchall()
        ]
    rodzaje = place_lista.RODZAJE_RYCZALTU_NIEREZYDENTA
    daty += [
        str(w[0])
        for w in conn.execute(
            "SELECT l.data_wyplaty FROM pozycja_listy_plac p "
            "JOIN lista_plac l ON l.id = p.lista_plac_id "
            "WHERE l.status = 'zatwierdzona' AND l.data_wyplaty IS NOT NULL "
            f"AND (p.rodzaj_umowy IS NULL OR p.rodzaj_umowy IN ({', '.join('?' * len(rodzaje))}))",
            rodzaje,
        ).fetchall()
    ]
    lata_wyplat = {int(data[:4]) for data in daty}
    # Okres obrotowy obejmujący wypłatę może kończyć się później niż w roku następnym (pierwszy okres po zmianie roku może trwać dłużej niż dwanaście miesięcy),
    # więc bierze się rok końca każdego okresu, który wypłatę obejmuje.
    lata = set(lata_wyplat)
    for okres in ksiegi_model.okresy(conn):
        if any(okres.data_od.year <= rok <= okres.data_do.year for rok in lata_wyplat):
            lata.add(okres.data_do.year)
    return tuple(sorted(lata))


def _pozycje_ift1r_roku(
    conn: sqlite3.Connection, zestawienie: uslugi_ift.ZestawienieIft, dzisiaj: date
) -> list[PozycjaSkrzynki]:
    """Pozycje IFT-1R za rok `zestawienie.rok`. Termin to koniec lutego roku następnego, po przesunięciu na dzień roboczy.
    Złożenie IFT-1R zdejmuje tylko pozycję nierezydenta. Pytania o wypłaty bez rezydencji i rozbieżności zostają, bo
    jedno złożenie nie zamyka obowiązku za wszystkich odbiorców, a pytanie zdejmuje wpis rezydencji."""
    rok = zestawienie.rok
    termin = terminarz_model.przesun_na_dzien_roboczy(date(rok + 1, 2, calendar.monthrange(rok + 1, 2)[1]))
    pozycje: list[PozycjaSkrzynki] = []
    ift1r_zlozony = zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_IFT1R, str(rok))
    if zestawienie.ift1r and not ift1r_zlozony:
        pozycje.append(_pozycja_ift1r_nierezydent(zestawienie.ift1r, rok, termin, dzisiaj))
    if zestawienie.bez_rezydencji:
        pozycje.append(_pozycja_ift_bez_rezydencji(zestawienie.bez_rezydencji, rok, termin, dzisiaj))
    if zestawienie.rozbiezne:
        pozycje.append(_pozycja_ift_rozbiezne(zestawienie.rozbiezne, rok, termin, dzisiaj))
    return pozycje


def _pozycje_wplat_wspolnikow(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Wpłata podatku z wypłaty wspólnikowi (dywidenda, zaliczka, odsetki) do 20. dnia po wypłacie (PIT art. 42 ust. 1).
    Zapis pokazuje termin tylko raz, więc pozycja przypomina o nim do dnia terminu. Bez księg handlowych (JDG) takich
    wypłat nie ma."""
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    pozycje: list[PozycjaSkrzynki] = []
    for wpis in uslugi_dywidenda.wplaty_do_terminu(cfg, conn, od=dzisiaj):
        if wpis.rodzaj == "dywidenda":
            opis = "dywidendy"
        elif wpis.rodzaj == "zaliczka":
            opis = "zaliczki na dywidendę"
        else:
            opis = "odsetek od pożyczki wspólnika"
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"wspolnicy:wplata:{wpis.tabela}:{wpis.id}",
                kategoria="Terminy",
                waga="Średni",
                tytul=f"Wpłata podatku z wypłaty wspólnikowi: {wpis.wspolnik}",
                zdanie=(
                    f"Od {opis} wypłaconej {wpis.data_wyplaty:%d.%m.%Y} na kwotę {wpis.kwota:.2f} zł podatek "
                    f"{wpis.pit:.2f} zł wpłaci się do {wpis.termin_wplaty:%d.%m.%Y} (art. 42 ust. 1 PIT). "
                    "Program nie wie, czy wpłata poszła, więc pozycja zostaje do tego dnia."
                ),
                termin=wpis.termin_wplaty,
                termin_tekst=_termin_tekst(wpis.termin_wplaty, dzisiaj),
                zrodlo="Podatki",
                cel_nawigacji="Wypłaty wspólników i z umów",
                naprawa=f"python -m eliczydlo place wyplaty-lista --rok {wpis.data_wyplaty.year}",
            )
        )
    return tuple(pozycje)


def _pozycje_ift2r_roku(
    conn: sqlite3.Connection, zestawienie: uslugi_ift.ZestawienieIft, dzisiaj: date
) -> list[PozycjaSkrzynki]:
    """IFT-2R za każdy zamknięty okres obrotowy spółki z wypłatami, który jest w zestawieniu. Termin ustawowy (art. 26 ust. 3a
    CIT) po przesunięciu na dzień roboczy; po nim pozycja zostaje z etykietą „Po terminie”, dopóki złożenia nie ma w rejestrze
    złożeń za ten okres (klucz RRRR-MM, miesiąc końca). Okres, który trwa albo kończy się dziś, nie ma pozycji: jego wypłaty
    są jeszcze niepełne."""
    pozycje: list[PozycjaSkrzynki] = []
    for grupa in zestawienie.ift2r:
        if grupa.okres.data_do >= dzisiaj or zlozenia_model.zlozono_warunkiem(
            conn, zlozenia_model.WARUNEK_IFT2R, f"{grupa.okres.data_do:%Y-%m}"
        ):
            continue
        termin = terminarz_model.przesun_na_dzien_roboczy(grupa.termin)
        pozycje.append(_pozycja_ift2r_nierezydent(grupa, termin, dzisiaj))
    return pozycje


def _pozycja_ift_bez_rodzaju(pozycje: tuple[int, ...], termin: date, dzisiaj: date) -> PozycjaSkrzynki:
    """Jedna pozycja za wszystkie wypłaty bez rodzaju: program nie zgaduje rodzaju z karty, więc kwoty tych pozycji
    nie ma w IFT. Naprawa wpisuje rodzaj z dokumentów, po czym zestawienie wraca do pełnej kwoty."""
    numery = ", ".join(str(p) for p in pozycje)
    naprawa = "; ".join(
        f"python -m eliczydlo place lista pozycja-rodzaj --id {p} --rodzaj R" for p in pozycje
    )
    return PozycjaSkrzynki(
        identyfikator="ift:bez-rodzaju",
        kategoria="Do zatwierdzenia",
        waga="Wysoki",
        tytul="IFT: pozycje list płac bez rodzaju umowy",
        zdanie=(
            f"Zatwierdzone pozycje list nr {numery} nie mają rodzaju umowy, więc ich wypłat nie ma w zestawieniu IFT. "
            "Wpisz rodzaj z dokumentów, a potem sprawdź zestawienie `place ift1r zestawienie`."
        ),
        termin=termin,
        termin_tekst=_termin_tekst(termin, dzisiaj),
        zrodlo="Podatki",
        cel_nawigacji="Wypłaty wspólników i z umów",
        naprawa=naprawa,
    )


def _pozycja_wpisow_zlego_okresu(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Wpisy IFT zapisane przed regułą okresu (IFT-2R z samym rokiem, IFT bez okresu) nie zamykają pozycji, bo predykaty ich
    nie dopasowują. Program nie zgaduje, który okres obrotowy miały na myśli, więc pokazuje to jako sprawę do decyzji,
    zamiast pominąć po cichu."""
    liczba = zlozenia_model.wpisy_ift_zlego_okresu(conn)
    if liczba == 0:
        return ()
    return (
        PozycjaSkrzynki(
            identyfikator="placowe:ift:wpisy-zlego-okresu",
            kategoria="Do decyzji",
            waga="Średni",
            tytul="IFT w rejestrze złożeń ma okres w starym kształcie",
            zdanie=(
                f"W rejestrze złożeń wpisy IFT-1R albo IFT-2R z okresem w starym kształcie: {liczba}. "
                "IFT-1R za rok (RRRR), IFT-2R za miesiąc końca okresu obrotowego (RRRR-MM). Program ich nie dopasowuje, "
                "więc nie zamykają pozycji IFT. Odnotuj złożenie jeszcze raz z poprawnym okresem; starego wpisu nie "
                "usuwa się, zostaje w rejestrze."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Podatki",
            cel_nawigacji="Wypłaty wspólników i z umów",
            naprawa="python -m eliczydlo zlozenia lista",
        ),
    )


def _pozycja_ift_rozbiezne(
    wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...], rok: int, termin: date, dzisiaj: date
) -> PozycjaSkrzynki:
    ryczalt = tuple(w for w in wyplaty if w.podstawa_zaliczki == "ryczalt_20")
    rezydent = tuple(w for w in wyplaty if w.podstawa_zaliczki != "ryczalt_20")
    zdania: list[str] = []
    if ryczalt:
        zdania.append(
            f"Ryczałt 20 % przy osobie z rezydencją PL: {len(ryczalt)} wypłat, {_kwoty_wyplat(ryczalt)[1]} zł. Jest w "
            "wierszu 1 PIT-8AR, a brakuje go w IFT-1R: na czas przygotowania IFT wpisz osobie kraj z dnia wypłaty "
            "(`place rezydencja ustaw`)."
        )
    if rezydent:
        zdania.append(
            f"Zaliczka jak dla rezydenta przy osobie z innego kraju: {len(rezydent)} wypłat, "
            f"{_kwoty_wyplat(rezydent)[1]} zł. Jest w PIT-4R i PIT-11 (niska umowa zlecenia w PIT-8AR), a nie w IFT: "
            "sprawdź, czy w dniu wypłaty osoba była rezydentem Polski."
        )
    return PozycjaSkrzynki(
        identyfikator=f"placowe:ift1r:{rok}:rozbiezne",
        kategoria="Do decyzji",
        waga="Wysoki",
        tytul=f"IFT i PIT za {rok}: podstawa zaliczki z listy a rezydencja osoby",
        zdanie=(
            f"W {rok} r. podstawa zaliczki zapisana na liście płac nie zgadza się z rezydencją osoby w kartotece, a "
            "zatwierdzonej pozycji program nie przelicza. " + " ".join(zdania)
        ),
        termin=termin,
        termin_tekst=_termin_tekst(termin, dzisiaj),
        zrodlo="Podatki",
        cel_nawigacji="Wypłaty wspólników i z umów",
        naprawa=f"python -m eliczydlo place ift1r zestawienie --rok {rok}",
    )


def _kwoty_wyplat(wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...]) -> tuple[Decimal, Decimal]:
    return (
        sum((w.kwota for w in wyplaty), Decimal("0")),
        sum((w.pit for w in wyplaty), Decimal("0")),
    )


def _zdanie_certyfikatow(wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...], dzisiaj: date) -> str:
    """Przy certyfikacie program mówi, że stawka z umowy wymaga decyzji człowieka; liczy ustawową."""
    z_certyfikatem = sorted({w.rezydencja.odbiorca for w in wyplaty if w.rezydencja and w.rezydencja.cert_data})
    if not z_certyfikatem:
        return ""
    return (
        f" Odbiorcy z certyfikatem rezydencji: {', '.join(z_certyfikatem)}. Stawkę z umowy o unikaniu podwójnego "
        "opodatkowania ustala człowiek; program liczy stawkę ustawową."
    )


def _pozycja_ift1r_nierezydent(
    wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...], rok: int, termin: date, dzisiaj: date
) -> PozycjaSkrzynki:
    kwota, pit = _kwoty_wyplat(wyplaty)
    return PozycjaSkrzynki(
        identyfikator=f"placowe:ift1r:{rok}:nierezydent",
        # Po terminie zostaje w „Terminach”, jak zaległości (`_pozycje_zaleglosci`): o opóźnieniu mówi `termin_tekst`.
        kategoria="Terminy",
        waga="Wysoki",
        tytul=f"IFT-1R za {rok}: wypłaty dla nierezydenta osoby fizycznej",
        zdanie=(
            f"W {rok} r. było {len(wyplaty)} wypłat dla nierezydentów (osoby fizyczne) na kwotę {kwota} zł, "
            f"podatek {pit} zł. Złóż IFT-1R (art. 42 ust. 2 pkt 2 PIT) i przepisz kwoty z zestawienia; program "
            "nie wypełnia wzoru tej deklaracji. Złożenie odnotuj w rejestrze złożeń (`python -m eliczydlo zlozenia dodaj "
            f"--kanal inny --rodzaj IFT-1R --okres {rok} --zlozono <data>`), wtedy pozycja znika."
            + _zdanie_certyfikatow(wyplaty, dzisiaj)
        ),
        termin=termin,
        termin_tekst=_termin_tekst(termin, dzisiaj),
        zrodlo="Podatki",
        cel_nawigacji="Wypłaty wspólników i z umów",
        naprawa=f"python -m eliczydlo place ift1r zestawienie --rok {rok}",
    )


def _pozycja_ift2r_nierezydent(grupa: uslugi_ift.GrupaIft2r, termin: date, dzisiaj: date) -> PozycjaSkrzynki:
    okres = grupa.okres
    rok = okres.data_do.year
    wyplaty = grupa.wyplaty
    kwota, pit = _kwoty_wyplat(wyplaty)
    # Dla roku kalendarzowego klucz zostaje `rok`, jak w stanie skrzynki sprzed zmiany okresu.
    if okres.data_od == date(rok, 1, 1) and okres.data_do == date(rok, 12, 31):
        identyfikator = f"placowe:ift2r:{rok}:nierezydent"
        nazwa = str(rok)
        kiedy = f"W {rok} r."
    else:
        zakres = f"{okres.data_od:%d.%m.%Y}–{okres.data_do:%d.%m.%Y}"
        identyfikator = f"placowe:ift2r:{okres.data_od.isoformat()}:{okres.data_do.isoformat()}:nierezydent"
        nazwa = f"okres {zakres}"
        kiedy = f"W okresie {zakres}"
    return PozycjaSkrzynki(
        identyfikator=identyfikator,
        kategoria="Terminy",
        waga="Wysoki",
        tytul=f"IFT-2R za {nazwa}: wypłaty dla nierezydenta osoby prawnej",
        zdanie=(
            f"{kiedy} było {len(wyplaty)} wypłat dla nierezydentów (osoby prawne) na kwotę {kwota} zł, "
            f"podatek {pit} zł. Złóż IFT-2R (art. 26 ust. 3 pkt 2 i ust. 3a CIT) i przepisz kwoty z zestawienia; "
            "program nie wypełnia wzoru tej deklaracji. Złożenie odnotuj w rejestrze złożeń (`python -m eliczydlo "
            f"zlozenia dodaj --kanal inny --rodzaj IFT-2R --okres {okres.data_do:%Y-%m} --zlozono <data>`), wtedy pozycja znika."
            + _zdanie_certyfikatow(wyplaty, dzisiaj)
        ),
        termin=termin,
        termin_tekst=_termin_tekst(termin, dzisiaj),
        zrodlo="Podatki",
        cel_nawigacji="Wypłaty wspólników i z umów",
        naprawa=f"python -m eliczydlo place ift1r zestawienie --rok {rok}",
    )


def _pozycja_ift_bez_rezydencji(
    wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...], rok: int, termin: date, dzisiaj: date
) -> PozycjaSkrzynki:
    kwota, _pit = _kwoty_wyplat(wyplaty)
    # Pytanie obejmuje wypłaty z roku kalendarzowego i z okresu obrotowego kończącego się w tym roku, więc rok
    # kalendarzowy w zdaniu bywa nieprawdziwy. Zdanie podaje zakres dat wypłat, a nie rok.
    odbiorcy = ", ".join(sorted({w.wspolnik for w in wyplaty}))
    wspolnicy = [w for w in wyplaty if w.rodzaj not in uslugi_ift.RODZAJE_CYWILNE]
    z_umow = [w for w in wyplaty if w.rodzaj in uslugi_ift.RODZAJE_CYWILNE]
    czesci: list[str] = []
    if wspolnicy:
        czesci.append(f"{len(wspolnicy)} wypłat wspólników")
    if z_umow:
        czesci.append(f"{len(z_umow)} wypłat z umów zlecenia albo dzieła")
    wskazowki: list[str] = []
    if wspolnicy:
        wskazowki.append("Wspólnika wpisz nazwą i krajem (`place rezydencja ustaw`).")
    if z_umow:
        wskazowki.append(
            "Osobę z umowy wpisz razem z jej numerem z `place umowa lista` („osoba nr N”, `--ubezpieczony N`): "
            "sama nazwa nie łączy wypłaty z umową."
        )
    return PozycjaSkrzynki(
        identyfikator=f"placowe:ift1r:{rok}:bez-rezydencji",
        kategoria="Do decyzji",
        waga="Wysoki",
        tytul=f"IFT za {rok}: wypłaty bez wpisanej rezydencji odbiorcy",
        zdanie=(
            f"Wypłaty {_zakres_wyplat(wyplaty)} bez wpisanej rezydencji to {' i '.join(czesci)} na łączną kwotę {kwota} zł. "
            f"Odbiorcy bez rezydencji: {odbiorcy}. "
            + " ".join(wskazowki)
            + " Bez tego nie wiadomo, czy trzeba złożyć IFT-1R albo IFT-2R, a program nie zgaduje. Informację składa się "
            "dla wszystkich odbiorców z tej listy, a wpis w rejestrze złożeń robi się dopiero po złożeniu informacji dla "
            "wszystkich, bo zamyka obowiązek za każdego z nich."
        ),
        termin=termin,
        termin_tekst=_termin_tekst(termin, dzisiaj),
        zrodlo="Podatki",
        cel_nawigacji="Wypłaty wspólników i z umów",
        naprawa=f"python -m eliczydlo place ift1r zestawienie --rok {rok}",
    )


def _pozycje_wplat_placowych(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Wpłata na PFRON za poprzedni miesiąc i odpis na ZFŚS za bieżący rok: kwota z programu albo
    zdanie, czego brakuje w rejestrze. Pozycja PFRON istnieje tylko, gdy firma ma obowiązek (art. 21 ust. 1),
    a odpis ZFŚS tylko przy obowiązku albo wyborze Funduszu na wniosek (art. 3 ust. 1)."""
    return _pozycje_pfron(conn, dzisiaj) + _pozycje_zfss(conn, dzisiaj)


def _pozycje_pfron(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    termin = najblizsze(
        dzisiaj, reguly_cykliczne=(terminarz_model.REGULA_PFRON_WPLATA,), terminy_jednorazowe=()
    )[0]
    okres = _okres_z_daty(termin.data_ustawowa.replace(day=1) - timedelta(days=1))
    identyfikator = f"placowe:pfron:{okres}"
    try:
        wplata = uslugi_place.zestawienie_pfron(
            conn, okres, etaty_wylaczone=None, etaty_wylaczone_z_orzeczeniem=None
        )
    except (PodatkiError, NieprawidloweDaneError) as blad:
        return (
            PozycjaSkrzynki(
                identyfikator=identyfikator,
                kategoria="Zablokowane",
                waga="Wysoki",
                tytul=f"Wpłata na PFRON za {okres} bez kwoty",
                zdanie=str(blad),
                termin=termin.data,
                termin_tekst=_termin_tekst(termin.data, dzisiaj),
                zrodlo="Płace",
                cel_nawigacji="Kartoteka płacowa",
                naprawa=(
                    f"python -m eliczydlo place pfron zestawienie --okres {okres} --wylaczone-etaty N "
                    "--wylaczone-z-orzeczeniem M"
                ),
            ),
        )
    if not wplata.obowiazek:
        return ()
    stawka = rejestr_regul.procent_tekst(rejestr_regul.PFRON_STAWKA_WPLATY, date.fromisoformat(f"{okres}-01"))
    return (
        PozycjaSkrzynki(
            identyfikator=identyfikator,
            kategoria="Terminy",
            waga="Wysoki",
            tytul=f"Wpłata na PFRON za {okres}: {wplata.kwota} zł",
            zdanie=(
                f"Przy {wplata.etaty_zatrudnienia} etatach brakuje {wplata.brakujace_etaty} etatu do wskaźnika "
                f"6 % osób niepełnosprawnych (art. 21 ust. 1). Kwota to {stawka} % przeciętnego wynagrodzenia "
                f"z komunikatu GUS ({wplata.przecietne_wynagrodzenie} zł) razy brakujące etaty. "
                f"Wpłać i przepisz kwoty do deklaracji DEK-I-0 do dnia terminu. {wplata.zastrzezenie}"
            ),
            termin=termin.data,
            termin_tekst=_termin_tekst(termin.data, dzisiaj),
            zrodlo="Płace",
            cel_nawigacji="Kartoteka płacowa",
            naprawa=f"python -m eliczydlo place pfron zestawienie --okres {okres}",
        ),
    )


def _pozycje_zfss(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    rok = dzisiaj.year
    styczen = date(rok, 1, 1)
    obowiazkowy = place_zfss.obowiazek(place_kartoteka.etaty_w_okresie(conn, styczen, styczen), dzien=styczen)
    # Terminy rat wiążą tylko fundusz z mocy prawa. Fundusz na wniosek pracodawcy poniżej 50 etatów ich nie ma
    # (art. 6 ust. 2a), więc nie tworzy pozycji terminowych nawet przy błędzie zestawienia.
    if not obowiazkowy:
        return ()
    try:
        zestawienie = uslugi_place.zestawienie_zfss(conn, rok, dzisiaj=dzisiaj)
    except (PodatkiError, NieprawidloweDaneError) as blad:
        raty = najblizsze(
            dzisiaj,
            reguly_cykliczne=(),
            terminy_jednorazowe=(
                (date(rok, 5, 31), "Odpis na ZFŚS: pierwsza rata"),
                (date(rok, 9, 30), "Odpis na ZFŚS: druga rata"),
            ),
        )
        return tuple(
            PozycjaSkrzynki(
                identyfikator=f"placowe:zfss:{rok}:{rata.data_ustawowa.isoformat()}",
                kategoria="Zablokowane",
                waga="Wysoki",
                tytul=f"Odpis na ZFŚS za {rok} bez kwoty: rata do {rata.data_ustawowa.strftime('%d.%m.%Y')}",
                zdanie=str(blad),
                termin=rata.data,
                termin_tekst=_termin_tekst(rata.data, dzisiaj),
                zrodlo="Płace",
                cel_nawigacji="Kartoteka płacowa",
                naprawa=f"python -m eliczydlo place zfss zestawienie --rok {rok}",
            )
            for rata in raty
        )
    odpis = zestawienie.odpis
    if odpis.kwota == 0 or not odpis.terminy_ustawowe:
        return ()
    rozkład = (
        (date(rok, 5, 31), odpis.pierwsza_rata, "co najmniej 75 % odpisu do 31 maja (art. 6 ust. 2)"),
        (date(rok, 9, 30), odpis.druga_rata, "reszta odpisu, całość do 30 września (art. 6 ust. 2)"),
    )
    terminy = najblizsze(
        dzisiaj,
        reguly_cykliczne=(),
        terminy_jednorazowe=tuple((data, opis) for data, _, opis in rozkład),
    )
    pozycje: list[PozycjaSkrzynki] = []
    for wpis in terminy:
        kwota = next(k for data, k, _ in rozkład if data == wpis.data_ustawowa)
        opis = next(o for data, _, o in rozkład if data == wpis.data_ustawowa)
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"placowe:zfss:{rok}:{wpis.data_ustawowa.isoformat()}",
                kategoria="Terminy",
                waga="Wysoki",
                tytul=f"Odpis na ZFŚS za {rok}: {kwota} zł do {wpis.data_ustawowa.strftime('%d.%m.%Y')}",
                zdanie=(
                    f"Odpis {odpis.kwota} zł: {odpis.etaty_przecietne} etatu przeciętnie razy "
                    f"37,5 % podstawy {odpis.podstawa} zł (art. 5 ust. 2 ustawy o ZFŚS). "
                    f"Do przekazania {opis}."
                ),
                termin=wpis.data,
                termin_tekst=_termin_tekst(wpis.data, dzisiaj),
                zrodlo="Płace",
                cel_nawigacji="Kartoteka płacowa",
                naprawa=f"python -m eliczydlo place zfss zestawienie --rok {rok}",
            )
        )
    if zestawienie.planowana and dzisiaj >= date(rok, 10, 1):
        # Po 30 września obie raty minęły, a kwota nadal jest planowana: bez tej pozycji korekta w końcu roku
        # nie pojawia się nigdzie w Skrzynce.
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"placowe:zfss:{rok}:korekta",
                kategoria="Terminy",
                waga="Średni",
                tytul=f"Odpis na ZFŚS za {rok} ({odpis.kwota} zł) jest planowany: skoryguj do końca roku",
                zdanie=(
                    f"Odpis liczy się z przeciętnej {zestawienie.etaty_przecietne} etatu, w której miesiące "
                    "jeszcze nie minęły, są wzięte ze stanu na dziś. W końcu roku zapisz faktyczną "
                    "przeciętną liczbę etatów i skoryguj odpis (§ 3 ust. 1 rozporządzenia z 9.03.2009)."
                ),
                termin=date(rok, 12, 31),
                termin_tekst=_termin_tekst(date(rok, 12, 31), dzisiaj),
                zrodlo="Płace",
                cel_nawigacji="Kartoteka płacowa",
                naprawa=f"python -m eliczydlo place zfss zestawienie --rok {rok}",
            )
        )
    return tuple(pozycje)


def _pozycje_wyrejestrowania_vat(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Wyrejestrowanie z VAT po zakończeniu JDG: do 2026 VAT-Z, od 2027 wniosek o wykreślenie z CEIDG
    zamiast VAT-Z (art. 96 ust. 6, 6a i 6b ustawy o VAT, DU/2026/1270).

    Ustawa nie podaje terminu zgłoszenia, więc pozycja nie ma daty i nie wynika z niej żadna data. Znika,
    gdy w rejestrze złożeń jest odnotowane złożenie tego dokumentu od dnia zakończenia."""
    koniec = uslugi_zaleglosci.koniec_podmiotu(cfg, conn)
    if koniec is None or uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    # Art. 96 ust. 6 dotyczy podatnika zarejestrowanego. Okresy z kartoteki VAT sprzed końca decydują; bez nich
    # liczy status na dzień końca (profil, a w razie braku config).
    statusy = [o.status_vat for o in kartoteka_vat.okresy(conn) if o.obowiazuje_od <= koniec]
    niezarejestrowany = (
        all(s == "niezarejestrowany" for s in statusy)
        if statusy
        else podatki_profil.status_vat_biezacy(cfg, conn, koniec) == "niezarejestrowany"
    )
    if niezarejestrowany:
        return ()
    if koniec.year >= uslugi_zakonczenie.ROK_WNIOSEK_CEIDG_ZAMIAST_VAT_Z:
        rodzaje: tuple[str, ...] = ("CEIDG-1", "VAT-Z")
        rodzaj_pozycji = "CEIDG-1"
        kanal = "ceidg"
        tytul = "Wniosek o wykreślenie z CEIDG zamiast VAT-Z"
        zdanie = (
            "Od 1.01.2027 wniosek o wykreślenie z CEIDG zastępuje VAT-Z (art. 96 ust. 6a i 6b ustawy o VAT); "
            "bez takiego wniosku trzeba złożyć VAT-Z. Ustawa nie podaje terminu, więc program nie liczy daty."
        )
    else:
        rodzaje = ("VAT-Z",)
        rodzaj_pozycji = "VAT-Z"
        kanal = "inny"
        tytul = "Zgłoszenie zaprzestania VAT-Z"
        zdanie = (
            "Zgłoszenie zaprzestania działalności w VAT (art. 96 ust. 6 ustawy o VAT). "
            "Ustawa nie podaje terminu, więc program nie liczy daty."
        )
    if any(uslugi_zlozenia.czy_zlozono_bezokresowo_od(conn, rodzaj=r, od=koniec) for r in rodzaje):
        return ()
    return (
        PozycjaSkrzynki(
            identyfikator=f"wyrejestrowanie-vat:{rodzaj_pozycji}:{koniec.isoformat()}",
            kategoria="Terminy",
            waga="Wysoki",
            tytul=tytul,
            zdanie=zdanie,
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="Podatki i deklaracje",
            naprawa=(
                f"python -m eliczydlo zlozenia dodaj --kanal {kanal} --rodzaj {rodzaj_pozycji} "
                f"--zlozono RRRR-MM-DD"
            ),
        ),
    )


def _pozycja_braku_terminu(brak: _BrakTerminu) -> PozycjaSkrzynki:
    """Karta „czegoś nie umiem policzyć i dlatego" — pozycja BEZ daty.

    `Zablokowane`/`Wysoki`, bo brak terminu, który ustawa przewiduje, nie
    jest drobiazgiem: właściciel nie zobaczy na tym ekranie dnia, w
    którym coś ma złożyć, i musi wiedzieć, czego programowi brakuje."""
    return PozycjaSkrzynki(
        identyfikator=brak.identyfikator,
        kategoria="Zablokowane",
        waga="Wysoki",
        tytul=brak.tytul,
        zdanie=brak.zdanie,
        termin=None,
        termin_tekst="",
        zrodlo="Terminarz",
        cel_nawigacji=brak.cel_nawigacji,
        naprawa=brak.naprawa,
    )


def _pozycje_towarzyszace(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Pozycje, które NIE SĄ terminami: opisy braków (`_BrakTerminu`) obu
    torów ksiąg.

    Zostają w Skrzynce, a nie w `terminy_podmiotu`, bo Pulpit pokazuje
    DATY — powód niepełnej listy dostaje osobno, jednym zdaniem z
    `uwaga_terminow`."""
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return tuple(_pozycja_braku_terminu(b) for b in _braki_toru_kpir(cfg, conn, dzisiaj))
    braki = _terminy_spolki(cfg, conn, dzisiaj)[1]
    return tuple(_pozycja_braku_terminu(b) for b in braki)


def _pozycje_likwidacji_bez_terminu(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> tuple[PozycjaSkrzynki, ...]:
    """Obowiązki likwidatorów jako osobne źródło: zależą tylko od otwartej likwidacji, więc nie znikają,
    gdy terminarz odmówi z innego powodu (np. nieuzupełniony status VAT w konfiguracji)."""
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    otwarta = uslugi_likwidacja.stan(conn)
    return () if otwarta is None else _obowiazki_likwidacji_bez_terminu(otwarta)


def _brak_konca_dzialalnosci(cfg: Konfiguracja, conn: sqlite3.Connection) -> _BrakTerminu | None:
    """Rozjazd daty końca JDG: config i wpis przekształcenia podają różne dni. Bez tej daty program nie
    wie, które zaliczki są płatne, więc pozycja podaje obie daty i to, co poprawić, zamiast wywracać Skrzynkę."""
    try:
        kpir_zamkniecie_roku.koniec_dzialalnosci(conn, cfg.data_zakonczenia)
    except KpirError as blad:
        return _BrakTerminu(
            identyfikator="termin:koniec-dzialalnosci",
            tytul="Koniec działalności: config i wpis przekształcenia nie zgadzają się",
            zdanie=str(blad),
            cel_nawigacji="Podatki i deklaracje",
            naprawa="python -m eliczydlo przeksztalcenie korekta --data RRRR-MM-DD --potwierdz \"KORYGUJ WPIS PRZEKSZTAŁCENIA\"",
        )
    return None


def _braki_toru_kpir(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> list[_BrakTerminu]:
    """Terminy toru KPiR, których program nie umie policzyć: brak JPK_PKPiR za rok, brak statusu VAT dla JPK_V7,
    brak profilu na zeznanie roczne, brak profilu na wpłatę zaliczki albo ryczałtu i rozjazd daty końca
    działalności."""
    brak_wplaty, odmowa_wplaty = _wplaty_pit_i_ryczaltu(cfg, conn, dzisiaj)[1:]
    braki = [
        _brak_konca_dzialalnosci(cfg, conn),
        _termin_jpk_kpir(cfg, conn, dzisiaj)[1],
        _brak_jpk_vat(cfg, conn, dzisiaj, uslugi_zaleglosci.koniec_podmiotu(cfg, conn)),
        _brak_zeznania(cfg, conn, dzisiaj, uslugi_zaleglosci.koniec_podmiotu(cfg, conn)),
        None if brak_wplaty is None else _brak_wplaty(brak_wplaty),
        None if odmowa_wplaty is None else _brak_sposobu_zaliczek(odmowa_wplaty),
    ]
    return [b for b in braki if b is not None]


def _obowiazki_likwidacji_bez_terminu(otwarta: uslugi_likwidacja.Likwidacja) -> tuple[PozycjaSkrzynki, ...]:
    """Obowiązki likwidatorów, których ustawa nie wiąże z datą. Program nie zna dnia, w którym
    stają się wymagalne, więc pozycja mówi, czego wymagają, i nie ma terminu. Program nie zapisuje
    wykonania tych czynności, więc pozycje zostają, dopóki likwidacja jest w bazie."""
    return (
        PozycjaSkrzynki(
            identyfikator="likwidacja:bilans-otwarcia",
            kategoria="Do zatwierdzenia",
            waga="Średni",
            tytul="Bilans otwarcia likwidacji do zatwierdzenia (art. 281 § 1 KSH)",
            zdanie=(
                "Likwidatorzy sporządzają bilans otwarcia likwidacji i składają go zgromadzeniu wspólników "
                "do zatwierdzenia. Ustawa nie podaje terminu."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="",
            naprawa="Czynność poza programem: bilans sporządzają likwidatorzy, zatwierdza zgromadzenie wspólników.",
        ),
        PozycjaSkrzynki(
            identyfikator="likwidacja:sprawozdanie-likwidatorow",
            kategoria="Do zatwierdzenia",
            waga="Średni",
            tytul="Sprawozdanie likwidatorów po roku obrotowym (art. 281 § 2 KSH)",
            zdanie=(
                "Po upływie każdego roku obrotowego likwidacji likwidatorzy składają zgromadzeniu wspólników "
                "sprawozdanie ze swojej działalności oraz sprawozdanie finansowe. Ustawa nie podaje terminu; "
                "terminy sprawozdania finansowego są w pozycjach zakończonego roku obrotowego."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="",
            naprawa="Czynność poza programem: sprawozdanie sporządzają likwidatorzy, przyjmuje je zgromadzenie wspólników.",
        ),
        PozycjaSkrzynki(
            identyfikator="likwidacja:sprawozdanie-likwidacyjne",
            kategoria="Terminy",
            waga="Średni",
            tytul="Sprawozdanie likwidacyjne: ogłoszenie i wniosek o wykreślenie (art. 288 § 1 KSH)",
            zdanie=(
                "Po zatwierdzeniu przez zgromadzenie wspólników sprawozdania na dzień poprzedzający podział "
                "majątku i po zakończeniu likwidacji likwidatorzy ogłaszają je w siedzibie spółki i składają sądowi "
                "rejestrowemu z wnioskiem o wykreślenie spółki. Ustawa nie podaje terminu."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="",
            naprawa=(
                "Czynność poza programem: ogłoszenie w siedzibie spółki, złożenie do sądu rejestrowego "
                "z wnioskiem o wykreślenie."
            ),
        ),
        PozycjaSkrzynki(
            identyfikator="likwidacja:przechowanie-ksiag",
            kategoria="Do decyzji",
            waga="Średni",
            tytul="Przechowanie ksiąg i dokumentów (art. 288 § 3 KSH)",
            zdanie=(
                "Księgi i dokumenty rozwiązanej spółki oddaje się na przechowanie osobie wskazanej w umowie spółki "
                "albo w uchwale wspólników. Bez takiego wskazania przechowawcę wyznacza sąd rejestrowy. "
                "Ustawa nie podaje terminu."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="",
            naprawa="Czynność poza programem: przekazać księgi przechowawcy wskazanemu w umowie albo uchwale.",
        ),
        PozycjaSkrzynki(
            identyfikator="likwidacja:zamkniecie-ksiag-koniec",
            kategoria="Terminy",
            waga="Średni",
            tytul="Zamknięcie ksiąg na dzień zakończenia likwidacji (art. 12 ust. 2 pkt 2 UoR)",
            zdanie=(
                "Księgi zamyka się na dzień zakończenia likwidacji, najpóźniej w 3 miesiące od tego dnia. "
                "Dzień zakończenia nie jest programowi znany, więc termin nie jest wpisany."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="",
            naprawa="Czynność poza programem: zamknięcie ksiąg na dzień zakończenia likwidacji.",
        ),
    )


def _pozycje_zaleglosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, *, z_kopii: bool
) -> tuple[PozycjaSkrzynki, ...]:
    """Obowiązki PO TERMINIE — z tej
    samej funkcji, co polecenie `rozliczenie zaleglosci` i karta Pulpitu
    (`uslugi.zaleglosci.zaleglosci`, reguła twarda 4). Zawsze `Wysoki`:
    termin minął, a w bazie nie ma śladu wykonania.

    Okres, dla którego program nie umiał rozstrzygnąć, czy obowiązek
    istnieje (`nie_sprawdzono`), idzie jako pozycja `Do decyzji` BEZ
    daty — milczenie wyglądałoby jak „nic nie zalega” (reguła 5)."""
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj, z_kopii=z_kopii)
    # Bez filtra końca działalności: zaleglosci sam zostawia po zakończeniu obowiązki płatnika (DRA, PIT-4, PIT-8AR).
    pozycje = [
        PozycjaSkrzynki(
            identyfikator=f"zalegle:{z.obowiazek}:{z.okres}:{z.czego_brak}",
            kategoria="Terminy",
            waga="Wysoki",
            tytul=f"Po terminie: {z.obowiazek} za {z.okres}",
            zdanie=z.zdanie,
            termin=z.termin,
            termin_tekst=_termin_tekst(z.termin, dzisiaj),
            zrodlo="Terminarz",
            cel_nawigacji=(
                "Osoby i umowy" if z.obowiazek.startswith(_PREFIKSY_TERMINOW_ZUS) else "Podatki i deklaracje"
            ),
            naprawa=z.naprawa,
        )
        for z in wynik.pozycje

    ]
    pozycje.extend(
        PozycjaSkrzynki(
            # Obowiązek, nie powód: treść wyjątku w powodzie zmienia się
            # między biegami, a z nią zmieniałby się identyfikator.
            identyfikator=f"zalegle-nieustalone:{n.okres}:{n.obowiazek}",
            kategoria="Do decyzji",
            waga="Średni",
            tytul=f"Nie ustalono zaległości za {n.okres}",
            zdanie=f"Program nie umie sprawdzić, czy za {n.okres} coś zalega: {n.powod}.",
            termin=None,
            termin_tekst="",
            zrodlo="Terminarz",
            cel_nawigacji="",
            naprawa=(
                "Uzupełnij brakujące dane okresu (kartoteka statusu VAT spółki, ewidencje)."
                if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
                else "Uzupełnij brakujące dane okresu (profil podatkowy, ewidencje)."
            ),
        )
        for n in wynik.nie_sprawdzono

    )
    return tuple(pozycje)


def _pozycje_rat_decyzji(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Raty z decyzji organu, których termin jeszcze nie minął (także dziś). Zaległe raty
    są w `Zaległościach`, więc tu tylko to, co dopiero nadejdzie."""
    pozycje: list[PozycjaSkrzynki] = []
    for decyzja in uslugi_decyzje.lista(conn):
        if decyzja.data_decyzji > dzisiaj:
            continue
        nazwa = uslugi_decyzje.NAZWY_ZOBOWIAZAN[decyzja.zobowiazanie]
        for rata in decyzja.raty:
            if rata.pozostalo <= 0 or rata.termin < dzisiaj:
                continue
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"rata-decyzji:{decyzja.id}:{rata.nr}",
                    kategoria="Terminy",
                    waga="Wysoki" if (rata.termin - dzisiaj).days <= 7 else "Średni",
                    tytul=f"Rata {rata.nr} z {len(decyzja.raty)}: {nazwa} za {decyzja.okres}",
                    zdanie=(
                        f"Rata {rata.nr} z decyzji z {decyzja.data_decyzji:%d.%m.%Y} "
                        f"({decyzja.podstawa}) wynosi {formatuj_kwote(rata.pozostalo)} zł."
                    ),
                    termin=rata.termin,
                    termin_tekst=_termin_tekst(rata.termin, dzisiaj),
                    zrodlo="Terminarz",
                    cel_nawigacji="Podatki i deklaracje",
                    naprawa=(
                        f"Po wpłacie odnotuj ją: python -m eliczydlo podatki decyzja zaplac "
                        f"--id {decyzja.id} --rata {rata.nr} --data <dzień wpłaty> --kwota <kwota>."
                    ),
                )
            )
    return tuple(pozycje)


#: Kanał, którym odnotowuje się złożenie korekty JPK z kwotą P_51 przez `zlozenia dodaj` (`ZLOZENIA_KANALY`).
#: Kanał `jpk_v7m` nie jest w tej liście, więc korekty JPK_V7M odnotowuje się jako e-Deklaracje.
_KANAL_KOREKTY_JPK: dict[str, str] = {"JPK_V7M": "edeklaracje", "JPK_V7K": "jpk_v7k"}


def _naprawa_kwoty_korekty(nadplata: uslugi_nadplaty.Nadplata) -> str:
    """Kwota P_51 korekty idzie przez rejestr złożeń, a nie przez deklarację: `jpk v7m` nie niesie kwoty złożenia
    odnotowanego poza programem. Okres bez miesiąca (sam rok, brak) nie może zamknąć pozycji samą korektą: nadpłatę
    liczy się z dwóch złożeń z tym samym okresem RRRR-MM, więc odnotowuje się oba. Różne kwoty z jednego dnia to błąd do
    odrzucenia, a nie brak do dopisania."""
    kanal = _KANAL_KOREKTY_JPK[nadplata.rodzaj]
    if nadplata.kwota_sprzeczna:
        return (
            f"Złożenia korekty z {nadplata.korekta_zlozona:%d.%m.%Y} podają różne kwoty P_51: sprawdź je poleceniem "
            f"python -m eliczydlo zlozenia lista --okres {nadplata.okres}, a błędny wpis ręczny odrzuć: "
            "python -m eliczydlo zlozenia status --id <id> --status odrzucone."
        )
    if len(nadplata.okres) != 7:
        return (
            "Odnotuj z okresem RRRR-MM złożenie pierwotne i korektę, w korekcie z kwotą P_51: "
            f"python -m eliczydlo zlozenia dodaj --kanal {kanal} --rodzaj {nadplata.rodzaj} --okres <RRRR-MM> "
            f"--zlozono {nadplata.pierwotna_zlozona.isoformat()}; "
            f"python -m eliczydlo zlozenia dodaj --kanal {kanal} --rodzaj {nadplata.rodzaj} --okres <RRRR-MM> "
            f"--zlozono {nadplata.korekta_zlozona.isoformat()} --kwota <P_51>."
        )
    return (
        "Odnotuj złożenie korekty z kwotą P_51: python -m eliczydlo zlozenia dodaj "
        f"--kanal {kanal} --rodzaj {nadplata.rodzaj} --okres {nadplata.okres} "
        f"--zlozono {nadplata.korekta_zlozona.isoformat()} --kwota <P_51>."
    )


def _pozycje_nadplat(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Zwrot nadpłaty z korekty JPK_V7M (art. 77 § 1 OP) z terminem, po kwocie z deklaracji."""
    pozycje: list[PozycjaSkrzynki] = []
    for nadplata in uslugi_nadplaty.pozycje(conn):
        if nadplata.termin is None:
            # Nieaktualne obniżenie naprawia się usunięciem wpisu; brak kwoty P_51 korekty — jej odnotowaniem z kwotą.
            naprawa = (
                "Usuń nieaktualne obniżenie (podatki rachunek-vat obnizenie-usun --id z obnizenie-lista) i wpisz je "
                "ponownie z bieżącą kwotą."
                if nadplata.obnizenie_nieaktualne
                else _naprawa_kwoty_korekty(nadplata)
            )
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"nadplata-nieustalona:{nadplata.okres}",
                    kategoria="Do decyzji",
                    waga="Średni",
                    tytul=f"Nadpłata VAT za {nadplata.okres}: kwota nieustalona",
                    zdanie=nadplata.opis,
                    termin=None,
                    termin_tekst="",
                    zrodlo="Terminarz",
                    cel_nawigacji="Podatki i deklaracje",
                    naprawa=naprawa,
                )
            )
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"nadplata:{nadplata.okres}:{nadplata.korekta_zlozona.isoformat()}",
                kategoria="Terminy",
                waga="Wysoki" if nadplata.termin <= dzisiaj else "Średni",
                tytul=f"Zwrot nadpłaty VAT za {nadplata.okres}: {formatuj_kwote(nadplata.kwota or Decimal('0'))} zł",
                zdanie=nadplata.opis,
                termin=nadplata.termin,
                termin_tekst=_termin_tekst(nadplata.termin, dzisiaj),
                zrodlo="Terminarz",
                cel_nawigacji="Podatki i deklaracje",
                naprawa=(
                    "Sprawdź rachunek; zwrot wykonuje urząd (art. 77 § 1 OP). Gdy urząd zwróci albo zaliczy "
                    f"pieniądze, zapisz to: podatki wplata zwrot --rodzaj {nadplata.rodzaj} --okres {nadplata.okres} "
                    "--data <data> --kwota <kwota> --sposob zwrot|zaliczenie."
                ),
            )
        )
    return tuple(pozycje)


# --- źródło 4: przerwane wysyłki KSeF --------------------------------------


def _pozycje_ksef(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Próba wysyłki bez znanego wyniku. Zawsze `Zablokowane` i zawsze
    `Wysoki`: dopóki program nie wie, czy tamta wysyłka doszła,
    ponowienie na ślepo grozi duplikatem w rejestrze krajowym, a
    zamknięcie miesiąca jest odmawiane (`rozliczenie
    .waliduj_gotowosc_miesiaca`)."""
    pozycje: list[PozycjaSkrzynki] = []
    for proba in uslugi_ksef.otwarte_proby(conn):
        proba_id = int(proba["proba_id"])
        numer = str(proba["numer"] or f"id={proba['faktura_id']}")
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"ksef-proba:{proba_id}",
                kategoria="Zablokowane",
                waga="Wysoki",
                tytul=f"Przerwana wysyłka faktury {numer}",
                zdanie=(
                    f"Faktura {numer} była wysyłana do KSeF "
                    f"({proba['srodowisko']}, {proba['rozpoczeto_ts']}) i program "
                    "nie zna wyniku tej próby — nie wolno wysłać jej ponownie na "
                    "ślepo, bo powstałby duplikat w rejestrze krajowym."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="KSeF",
                cel_nawigacji="Wysyłki",
                naprawa=(
                    f"python -m eliczydlo ksef rozstrzygnij --proba {proba_id}"
                ),
            )
        )
    return tuple(pozycje)


# --- źródło 5: nieudane biegi z dziennika ----------------------------------


def _pozycje_nieudanych(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Wpisy `*.nieudana` z dziennika — nieudany zrzut kopii, nieudana
    wysyłka do celu zdalnego, przerwane pobranie. Kategoria `Do decyzji`,
    nie `Zablokowane`: nieudany backup niczego w programie nie blokuje,
    ale nikt się o nim nie dowie, jeżeli nie stanie w kolejce."""
    pozycje: list[PozycjaSkrzynki] = []
    for wiersz in uslugi_diagnostyka.nieudane_operacje(conn):
        powod = str(wiersz["reason"] or "")
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"nieudana:{int(wiersz['id'])}",
                kategoria="Do decyzji",
                waga="Średni",
                tytul=f"Nieudana operacja: {wiersz['operacja']}",
                zdanie=(
                    f"{wiersz['ts']} — operacja {wiersz['operacja']} na "
                    f"{wiersz['encja']} nie powiodła się"
                    + (f": {powod}." if powod else ".")
                ),
                termin=None,
                termin_tekst="",
                zrodlo="Dziennik",
                cel_nawigacji="Historia",
                naprawa=(
                    "Sprawdź szczegóły wpisu w Historii i powtórz operację, "
                    "gdy powód ustanie."
                ),
            )
        )
    return tuple(pozycje)


# --- źródło 8: zapłata za fakturę zakupu poza MPP -------------------------


def _koszt_zaksiegowany_z_faktury(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal | None:
    """Koszt, który KPiR ma z faktury zakupu netto: suma kolumn 12–15 wpisów o `zrodlo_id` równym id tej
    faktury i wpisów storna tej faktury (`storno_faktury_zakupu_id`), które wchodzą z minusem. Storno wycofania
    zdejmuje więc koszt, a wycofana faktura nie wygląda na dalej kosztowną. Korekta zakupu ma własny wpis pod
    własnym id, więc tu się nie liczy. Brak wpisu daje None, bo wtedy program nie zna kosztu i nie podaje kwoty."""
    wiersze = conn.execute(
        "SELECT kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki "
        "FROM kpir_wpis WHERE (zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?) OR storno_faktury_zakupu_id = ?",
        (faktura_zakupu_id, faktura_zakupu_id),
    ).fetchall()
    if not wiersze:
        return None
    return sum((Decimal(kwota or "0") for wiersz in wiersze for kwota in wiersz), Decimal("0"))


def _kwota_z_waluty(kwota: Decimal, waluta: str) -> str:
    """Kwota w walucie faktury. Złotówki oznacza się „zł”, obce waluty kodem ISO."""
    return f"{formatuj_kwote(kwota)} {'zł' if waluta == 'PLN' else waluta}"


def _powod_braku_kwoty_waluty(waluta_rachunku: str | None, waluta_faktury: str) -> str | None:
    """Proporcja zapłaty do brutto ma sens tylko, gdy płatność i brutto są w tej samej walucie. Kursu
    płatności program nie zna, więc przy różnych walutach nie przelicza i nie podaje kwoty. `None` = waluty zgodne."""
    if waluta_rachunku is None:
        return "waluta rachunku nie jest znana w kartotece, więc nie wiadomo, w jakiej walucie jest zapłata"
    if waluta_rachunku != waluta_faktury:
        return f"zapłata jest w walucie rachunku ({waluta_rachunku}), a faktura w {waluta_faktury}"
    return None


def _procent(udzial: Decimal) -> str:
    """Udział ułamkowy jako procent z dwoma miejscami po przecinku, np. „50,00 %”."""
    return f"{formatuj_kwote(udzial * 100)} %"


def _naprawa_braku_kwoty_pln(
    blad: BankError, *, conn: sqlite3.Connection | None = None, faktura_id: int | None = None
) -> str:
    """Co uzupełnić, gdy nie wiadomo kwoty faktury w złotych. Przyczyna jest w `__cause__` błędu z `kwoty_pln_zakupu`:
    nieczytelny albo brakujący XML naprawia się przywróceniem pliku, a brak kursu uzupełnieniem kursu. Tekst nie zgaduje.
    Przy korekcie bez faktury pierwotnej w programie `conn` i `faktura_id` (korekta) pozwalają podać numer KSeF oryginału
    z XML i id korekty, czyli którą fakturę zaksięgować."""
    if isinstance(blad.__cause__, ZakupXmlError):
        return (
            "Przywróć plik XML tej faktury z własnej kopii katalogu faktur albo pobierz go z aplikacji KSeF po numerze KSeF; "
            "wtedy program policzy próg i sankcję w złotych."
        )
    if isinstance(blad.__cause__, KsiegiError):
        if blad.__cause__.kod == "ksiegi.korekta_waluta_bez_xml":
            return "Pobierz XML tej korekty z KSeF i zaksięguj ją ponownie; wtedy program policzy próg i sankcję w złotych."
        if blad.__cause__.kod == "ksiegi.korekta_waluta_inna_waluta":
            return "Korekta i jej faktura pierwotna mają różne waluty, więc program nie przeliczy korekty tą fakturą. Sprawdź, czy korekta wskazuje właściwą fakturę."
        return _zdanie_braku_oryginalu(conn, faktura_id)
    if (
        isinstance(blad.__cause__, VatJpkError)
        and blad.__cause__.kod == "rejestr_vat.kurs_vat_brak"
        and conn is not None
        and faktura_id is not None
    ):
        oryginal = rv_model.oryginal_korekty_waluty(conn, faktura_id)
        if oryginal is not None:
            return _zdanie_kursu_oryginalu(conn, oryginal)
    return "Uzupełnij kurs tej faktury; wtedy program policzy próg i sankcję w złotych."


def _zdanie_kursu_oryginalu(conn: sqlite3.Connection, oryginal_id: int) -> str:
    """Porada przy braku kursu VAT faktury pierwotnej korekty w walucie: uzupełnić trzeba kurs oryginału, bo VAT korekty
    przelicza się po kursie tej faktury (art. 31a ustawy o VAT), a kurs samej korekty nic nie zmienia."""
    numer = conn.execute("SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (oryginal_id,)).fetchone()[0]
    return (
        f"Uzupełnij kurs faktury pierwotnej {numer} (id {oryginal_id}): "
        f"python -m eliczydlo kurs uzupelnij --faktura {oryginal_id} --z-nbp. "
        "Kurs tej korekty nie wystarczy."
    )


def _zdanie_braku_oryginalu(conn: sqlite3.Connection | None, faktura_id: int | None) -> str:
    """Porada przy korekcie bez faktury pierwotnej: numer KSeF z XML korekty i id korekty, o ile je wiadomo."""
    if conn is None or faktura_id is None:
        return "Pobierz z KSeF i zaksięguj fakturę pierwotną tej korekty; wtedy program policzy próg i sankcję w złotych."
    numery = faktury_odtworz.nr_ksef_korygowanych_zakupu(conn, faktura_id)
    nr_ksef = next((n for n in numery if n is not None), None)
    if nr_ksef is None:
        return "Pobierz z KSeF i zaksięguj fakturę pierwotną tej korekty; wtedy program policzy próg i sankcję w złotych."
    return (
        f"Zaksięguj fakturę pierwotną {nr_ksef} (korekta id {faktura_id}); wtedy program policzy próg i sankcję w złotych."
    )


def _polecenia_rozstrzygniecia_mpp(pozycja_id: int, faktura_id: int, rodzaj: str) -> str:
    """Gotowe polecenia do karty zapłaty poza MPP: rozstrzygnięcie (datę wpisuje człowiek) i cofnięcie, z id z bazy.
    Przycisk ekranu Bank („Rozstrzygnij zapłatę poza MPP…”) robi to samo."""
    return (
        f"`bank mpp-rozstrzygnij --pozycja {pozycja_id} --faktura {faktura_id} --rodzaj {rodzaj} --data RRRR-MM-DD`; "
        f"cofnięcie: `bank mpp-cofnij --pozycja {pozycja_id} --faktura {faktura_id} --rodzaj {rodzaj}`. "
        "Ten sam zapis jest na ekranie Bank, przycisk „Rozstrzygnij zapłatę poza MPP…”."
    )


def _pozycje_zaplat_poza_mpp(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Zapłata za fakturę zakupu, która podlegała MPP, a poszła zwykłym przelewem. Znacznik
    `zaplata_mpp = 0` ustawia zatwierdzenie dopasowania, więc pozycja nie powstaje z domysłu.
    Dodatkowe zobowiązanie to 30 % podatku od pozycji z załącznika nr 15 (art. 108a ust. 7 ustawy o VAT,
    od płatności z 1.11.2019 r.). Program zna tylko podatek całej faktury, więc kwota jest najwyżej możliwa. Koszt wyłącza się według daty wystawienia faktury: dla faktur sprzed
    1.01.2027 r. dawny art. 22p ust. 1 pkt 3 PIT i art. 15d ust. 1 pkt 3 CIT. Program nie księguje
    korekty kosztu sam, więc pozycja mówi, ile zmniejszyć i w którym miesiącu.

    Obejmuje zapłaty pojedyncze i przydziały rozdziału (`wyciag_pozycja_przypisanie_zakup`) z `zaplata_mpp = 0`.
    Przydział liczy się z własną kwotą, nie z całego przelewu, a jego identyfikator to `pozycja-faktura`, żeby dwie
    faktury z jednego przelewu miały różne pozycje."""
    pozycje: list[PozycjaSkrzynki] = []
    #: Suma płatności poza MPP już wziętych do kosztu, osobno dla każdej faktury.
    poza_mpp: dict[int, Decimal] = {}
    #: Faktury, dla których sankcja już wyszła: art. 108a ust. 7 liczy się raz od faktury, nie od płatności.
    sankcja_wydana: set[int] = set()
    #: Rozstrzygnięcia człowieka. `dostawca_rozliczyl_vat` zdejmuje sankcję całej faktury, `koszt_skorygowany` kartę kosztu
    #: jednej płatności. Płatność z takim rozstrzygnięciem dalej wchodzi do `poza_mpp`, żeby limit kolejnych płatności był
    #: liczony poprawnie.
    sankcja_zamknieta: set[int] = {
        int(r[0])
        for r in conn.execute(
            "SELECT faktura_zakupu_id FROM mpp_rozstrzygniecie WHERE rodzaj = 'dostawca_rozliczyl_vat'"
        ).fetchall()
    }
    koszt_zamkniety: set[tuple[int, int]] = {
        (int(r[0]), int(r[1]))
        for r in conn.execute(
            "SELECT wyciag_pozycja_id, faktura_zakupu_id FROM mpp_rozstrzygniecie WHERE rodzaj = 'koszt_skorygowany'"
        ).fetchall()
    }
    # Kwota przydziału w groszach zapisana jako tekst z kropką, bez zaokrągleń przez float.
    wiersze = conn.execute(
        "SELECT CAST(p.id AS TEXT) AS klucz, p.id AS pozycja_id, p.data_waluty, p.kwota, f.numer_faktury, "
        "f.data_wystawienia, f.brutto, f.waluta, f.sciezka_xml, f.id AS faktura_id, f.reprezentacja, "
        "f.anulowano_data, p.rachunek_wlasny "
        "FROM wyciag_pozycja AS p "
        "JOIN faktura_zakupu AS f ON f.id = p.faktura_zakupu_id "
        "WHERE p.zaplata_mpp = 0 "
        "UNION ALL "
        "SELECT p.id || '-' || a.faktura_zakupu_id, p.id, p.data_waluty, "
        "(a.kwota_grosze / 100) || '.' || printf('%02d', a.kwota_grosze % 100), f.numer_faktury, "
        "f.data_wystawienia, f.brutto, f.waluta, f.sciezka_xml, f.id, f.reprezentacja, f.anulowano_data, "
        "p.rachunek_wlasny "
        "FROM wyciag_pozycja_przypisanie_zakup AS a "
        "JOIN wyciag_pozycja AS p ON p.id = a.pozycja_id "
        "JOIN faktura_zakupu AS f ON f.id = a.faktura_zakupu_id "
        "WHERE a.zaplata_mpp = 0 "
        "ORDER BY pozycja_id, faktura_id"
    ).fetchall()
    for wiersz in wiersze:
        platnosc = date.fromisoformat(wiersz["data_waluty"])
        numer = wiersz["numer_faktury"] or f"id {wiersz['pozycja_id']}"
        try:
            podlega = obowiazek_mpp(conn, wiersz["faktura_id"], platnosc)
        except BankError as blad:
            if blad.kod != "bank.mpp_brak_kursu":
                raise
            # Bez kursu program nie zna kwoty sankcji, więc pozycja mówi, co uzupełnić, zamiast milczeć.
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"zaplata-poza-mpp-kurs:{wiersz['klucz']}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul=f"Zapłata poza MPP za fakturę {numer}: nie wiadomo, czy jest sankcja",
                    zdanie=str(blad),
                    termin=None,
                    termin_tekst="",
                    zrodlo="Bank",
                    cel_nawigacji="Bank",
                    naprawa=_naprawa_braku_kwoty_pln(blad, conn=conn, faktura_id=wiersz["faktura_id"]),
                )
            )
            continue
        if podlega is not True:
            continue
        vat_pln, _brutto_pln = kwoty_pln_zakupu(conn, wiersz["faktura_id"])
        zaplata = abs(Decimal(wiersz["kwota"]))
        brutto = Decimal(wiersz["brutto"])
        faktura_id = wiersz["faktura_id"]
        # Kwota z wyciągu jest w walucie rachunku, więc zdanie nazywa tę walutę; nieznana waluta to sama liczba.
        waluta = waluta_wyciagu(conn, wiersz["rachunek_wlasny"])
        kwota_zaplaty = formatuj_kwote(zaplata) if waluta is None else _kwota_z_waluty(zaplata, waluta)
        powod_braku_kwoty = _powod_braku_kwoty_waluty(waluta, wiersz["waluta"])
        # Koszt wyłącza się z wpłat razem co najwyżej do brutto faktury: płatność ponad brutto nie dokłada
        # części kosztu. Przy różnych walutach płatności i brutto nie ma wspólnej miary, więc limitu nie liczy się
        # (kwoty i tak nie są podawane, patrz `powod_braku_kwoty`).
        if powod_braku_kwoty is None:
            zaplata_koszt = min(zaplata, brutto - poza_mpp.get(faktura_id, Decimal("0")))
            poza_mpp[faktura_id] = poza_mpp.get(faktura_id, Decimal("0")) + max(zaplata_koszt, Decimal("0"))
        else:
            zaplata_koszt = zaplata
        if (
            faktura_id not in sankcja_wydana
            and faktura_id not in sankcja_zamknieta
            and rejestr_regul.obowiazuje_klucz(
                rejestr_regul.VAT_ZAPLATA_POZA_MPP_STAWKA, platnosc
            )
        ):
            sankcja_wydana.add(faktura_id)
            sankcja = (vat_pln * rejestr_regul.wartosc(rejestr_regul.VAT_ZAPLATA_POZA_MPP_STAWKA, platnosc)).quantize(
                Decimal("0.01")
            )
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"zaplata-poza-mpp-sankcja:{wiersz['klucz']}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul=f"Zapłata poza MPP za fakturę {numer}: ryzyko sankcji do {formatuj_kwote(sankcja)} zł",
                    zdanie=(
                        f"Zapłata {kwota_zaplaty} z dnia {platnosc.isoformat()} za fakturę {numer} "
                        "poszła zwykłym przelewem, a faktura podlega MPP (art. 108a ust. 1a ustawy o VAT). "
                        "Dodatkowe zobowiązanie to 30 % podatku od pozycji z załącznika nr 15, co najwyżej "
                        f"{formatuj_kwote(sankcja)} zł (art. 108a ust. 7). Wyłączenia z ust. 8 program nie widzi: "
                        "gdy dostawca rozliczył cały podatek z tej faktury, sankcji nie ma. Przy fakturze z pozycjami "
                        "spoza załącznika nr 15 kwota jest niższa o podatek od tych pozycji."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="Bank",
                    cel_nawigacji="Bank",
                    naprawa=(
                        "Sprawdź u dostawcy, czy rozliczył podatek z tej faktury. Jeśli tak, zapisz rozstrzygnięcie: "
                        + _polecenia_rozstrzygniecia_mpp(
                            wiersz["pozycja_id"], wiersz["faktura_id"], "dostawca_rozliczyl_vat"
                        )
                    ),
                )
            )
        if zaplata_koszt <= 0 or (int(wiersz["pozycja_id"]), faktura_id) in koszt_zamkniety:
            continue
        data_wystawienia = date.fromisoformat(wiersz["data_wystawienia"])
        if (
            rejestr_regul.obowiazuje_klucz(rejestr_regul.MPP_ZAPLATA_POZA_MPP_WYKLUCZA_KOSZT, data_wystawienia)
            and rejestr_regul.wartosc(rejestr_regul.MPP_ZAPLATA_POZA_MPP_WYKLUCZA_KOSZT, data_wystawienia) == 1
        ):
            if wiersz["reprezentacja"]:
                # Reprezentacja nie jest kosztem uzyskania przychodów (art. 23 ust. 1 pkt 23 ustawy o PIT),
                # więc płatność poza MPP nie ma czego wyłączać.
                continue
            koszt_zaksiegowany = _koszt_zaksiegowany_z_faktury(conn, wiersz["faktura_id"])
            # Wycofana faktura, z kosztem zdjętym przez storno albo bez wpisu w KPiR, nie ma kosztu do zmniejszenia.
            if wiersz["anulowano_data"] is not None and (koszt_zaksiegowany is None or koszt_zaksiegowany <= 0):
                continue
            miesiac = f"{platnosc.month:02d}.{platnosc.year}"
            zaplata_w_brutto = min(zaplata_koszt, brutto)
            # Środek rozpoznaje flaga w rejestrze VAT, a nie zerowy koszt w KPiR: zeruje go też decyzja „to nie środek”.
            srodek = uslugi_kpir.czy_zakup_srodkiem(conn, wiersz["faktura_id"])
            if powod_braku_kwoty is None:
                udzial = _procent(zaplata_w_brutto / brutto)
                udzial_zdanie = f"Płatność poza MPP to {udzial} wartości brutto faktury."
            else:
                udzial = "udział zapłaty w brutto"
                udzial_zdanie = f"Udziału program nie podaje: {powod_braku_kwoty}; kursu płatności nie zna."
            if koszt_zaksiegowany is not None and koszt_zaksiegowany <= 0 and not srodek:
                # Zerowy koszt bez flagi środka: zakup oznaczono „to nie środek”, a KPiR i tak ma zero. Koszt nie idzie
                # przez odpisy, więc program nie pisze o nich, tylko nie wie, gdzie koszt jest, i nie zgaduje kwoty.
                tytul_koszt = f"Zapłata poza MPP za fakturę {numer}: koszt do sprawdzenia"
                opis_kwoty = (
                    "KPiR ma z tej faktury zero zł, a zakup oznaczono jako nie środek trwały, więc program nie wie, "
                    f"gdzie jest koszt, i nie podaje kwoty. Koszt ujęty innym wpisem zmniejsz o część zapłaconą poza MPP "
                    f"w miesiącu {miesiac} (art. 22p ust. 2 PIT, art. 15d ust. 2 CIT), a nieujęty w tej części pomiń "
                    "(art. 22p ust. 1 pkt 3 PIT, art. 15d ust. 1 pkt 3 CIT)."
                )
                naprawa_koszt = (
                    "Sprawdź, gdzie w księgach jest koszt tej faktury, i zmniejsz go o część zapłaconą poza MPP. "
                    "Program tej korekty nie księguje sam."
                )
            elif koszt_zaksiegowany is not None and koszt_zaksiegowany <= 0:
                # Środek z zerowym kosztem w KPiR: KPiR zeruje koszt tylko dla środka powyżej progu (kpir/model.py),
                # bo reprezentację odrzucono wyżej. Koszt idzie wtedy przez odpisy, które program księguje w pełnej kwocie.
                tytul_koszt = f"Zapłata poza MPP za fakturę {numer}: część odpisów do wyłączenia"
                opis_kwoty = (
                    "Faktura jest środkiem trwałym albo WNiP, więc jej koszt idzie przez odpisy amortyzacyjne "
                    "(art. 22p ust. 3 pkt 1 ustawy o PIT, art. 15d ust. 3 pkt 1 ustawy o CIT), a w KPiR z tej faktury "
                    f"nie ma kosztu. {udzial_zdanie} Udział dotyczy tylko tej części odpisu, która przypada na wartość "
                    "z tej faktury: gdy wartość początkowa środka obejmuje też inne koszty, ta część jest mniejsza, "
                    "a program jej nie wylicza. "
                    f"Odpisy już zaliczone do kosztów zmniejsz o tę część w miesiącu "
                    f"{miesiac}, a gdy nie można, zwiększ przychody (art. 22p ust. 2 pkt 2 PIT, art. 15d ust. 2 pkt 2 CIT). "
                    "Z każdego następnego odpisu tej części nie zaliczaj do kosztów. Program księguje odpisy w pełnej kwocie, "
                    "tej części sam nie wyłącza i nie podaje ich kwot."
                )
                naprawa_koszt = (
                    f"Zmniejsz odpisy już zaliczone o {udzial} części odpisu przypadającej na wartość z tej faktury "
                    f"w miesiącu {miesiac} i z każdego następnego odpisu "
                    "nie zaliczaj tej części do kosztów. Program tej korekty nie księguje sam."
                )
            elif koszt_zaksiegowany is None and srodek:
                # Flaga środka bez wpisu w KPiR (spółka prowadząca księgi): program nie wie, czy koszt wszedł
                # jednorazowo, czy przez odpisy, więc pisze o obu i nie podaje kwoty.
                tytul_koszt = f"Zapłata poza MPP za fakturę {numer}: koszt do zmniejszenia"
                opis_kwoty = (
                    "Faktura jest środkiem trwałym albo WNiP, a z tej faktury nie ma wpisu w KPiR, więc program nie wie, "
                    f"czy koszt wszedł jednorazowo, czy przez odpisy. {udzial_zdanie} Koszt już zaliczony (wydatek "
                    f"jednorazowy albo odpisy) zmniejsz o tę część w miesiącu {miesiac}, a gdy nie można, zwiększ "
                    "przychody (art. 22p ust. 2 pkt 2 PIT, art. 15d ust. 2 pkt 2 CIT). Z następnych odpisów i z wydatku, "
                    "którego jeszcze nie zaliczono, tej części nie zaliczaj do kosztów (art. 22p ust. 1 pkt 3 PIT, "
                    "art. 15d ust. 1 pkt 3 CIT). Program nie podaje kwoty korekty."
                )
                naprawa_koszt = (
                    f"Zmniejsz koszt już zaliczony z tej faktury o {udzial} w miesiącu {miesiac}, a z każdego "
                    "następnego odpisu nie zaliczaj tej części do kosztów. Program tej korekty nie księguje sam."
                )
            elif koszt_zaksiegowany is None:
                tytul_koszt = f"Zapłata poza MPP za fakturę {numer}: koszt do zmniejszenia"
                opis_kwoty = (
                    "Program nie zna kosztu zaksięgowanego z tej faktury: czyta go tylko z KPiR, a wpisu tam nie ma. "
                    "Spółka prowadząca księgi nie ma KPiR, więc jej koszt trzeba wziąć z dekretu w księgach. "
                    f"Program nie podaje kwoty korekty. Korekta idzie w miesiącu zapłaty {miesiac}."
                )
                naprawa_koszt = (
                    f"Zmniejsz koszt zaksięgowany z tej faktury o część zapłaconą poza MPP w miesiącu {miesiac}. "
                    "Program tej korekty nie księguje sam."
                )
            else:
                if powod_braku_kwoty is not None:
                    tytul_koszt = f"Zapłata poza MPP za fakturę {numer}: koszt do zmniejszenia"
                    opis_kwoty = (
                        f"Koszt zaksięgowany z tej faktury to {formatuj_kwote(koszt_zaksiegowany)} zł, ale "
                        f"{powod_braku_kwoty}. Program nie przelicza płatności na walutę faktury, więc nie podaje "
                        f"kwoty korekty. Korekta idzie w miesiącu zapłaty {miesiac}. Gdy kosztu nie da się "
                        "zmniejszyć, zwiększ przychody (art. 22p ust. 2 pkt 2 PIT, art. 15d ust. 2 pkt 2 CIT)."
                    )
                    naprawa_koszt = (
                        f"Zmniejsz koszt zaksięgowany z tej faktury o część zapłaconą poza MPP w miesiącu {miesiac}. "
                        "Program tej korekty nie księguje sam."
                    )
                else:
                    waluta = wiersz["waluta"]
                    czesc = koszt_zaksiegowany * min(zaplata_koszt, brutto) / brutto
                    tytul_koszt = (
                        f"Zapłata poza MPP za fakturę {numer}: koszt do zmniejszenia o {formatuj_kwote(czesc)} zł"
                    )
                    opis_kwoty = (
                        f"Koszt zaksięgowany z tej faktury to {formatuj_kwote(koszt_zaksiegowany)} zł, "
                        f"a zapłata poza MPP to {_kwota_z_waluty(min(zaplata_koszt, brutto), waluta)} z "
                        f"{_kwota_z_waluty(brutto, waluta)} brutto, więc wyłączona część kosztu to "
                        f"{formatuj_kwote(czesc)} zł. Koszt nie obejmuje korekt zakupu, które program księguje osobno. "
                        f"Korekta idzie w miesiącu zapłaty {miesiac}. Gdy kosztu nie da się zmniejszyć, zwiększ "
                        "przychody (art. 22p ust. 2 pkt 2 PIT, art. 15d ust. 2 pkt 2 CIT)."
                    )
                    naprawa_koszt = (
                        f"W KPiR albo w księgach zmniejsz koszt o {formatuj_kwote(czesc)} zł w miesiącu {miesiac}. "
                        "Program tej korekty nie księguje sam."
                    )
            zdanie_koszt = (
                f"Faktura {numer} wystawiona przed 1.01.2027 r. zapłacona poza MPP wyłącza z kosztów część kosztu "
                "z tej faktury (art. 22p ust. 1 pkt 3 ustawy o PIT albo art. 15d ust. 1 pkt 3 "
                "ustawy o CIT), w tej części, w jakiej płatność została dokonana z pominięciem MPP. "
                f"{opis_kwoty} "
                "Wyłączenie dotyczy tylko kosztu pozycji z załącznika nr 15 do ustawy o VAT (art. 108a ust. 1a): "
                "gdy faktura ma też pozycje spoza niego, program ich kosztu nie rozdziela."
            )
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"zaplata-poza-mpp-koszt:{wiersz['klucz']}",
                    kategoria="Do decyzji",
                    waga="Średni",
                    tytul=tytul_koszt,
                    zdanie=zdanie_koszt,
                    termin=None,
                    termin_tekst="",
                    zrodlo="Bank",
                    cel_nawigacji="Bank",
                    naprawa=naprawa_koszt
                + " Rozstrzygnięcie: "
                + _polecenia_rozstrzygniecia_mpp(wiersz["pozycja_id"], wiersz["faktura_id"], "koszt_skorygowany"),
                )
            )
    return tuple(pozycje)


# --- źródło 9: rachunek VAT (art. 108b i 108c ustawy o VAT) ---------------


def _okresy_vat_z_zaleglascia(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> tuple[str, ...]:
    """Okresy, za które wpłata VAT jest po terminie i niezapłacona (zaległość `wpłata` z `uslugi.zaleglosci`).
    Próg z art. 108c ust. 2 wpływa na zaległość, więc pozycja nie powstaje za okres bez niej."""
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj)
    return tuple(
        sorted({z.okres for z in wynik.pozycje if z.czego_brak == "wpłata" and z.obowiazek.startswith("VAT")})
    )


def _pozycje_rachunku_vat(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Wniosek o przekazanie środków z rachunku VAT bez postanowienia po terminie z art. 108b ust. 3
    (60 dni od złożenia, pozycja od dnia terminu), oraz okres z zaległym VAT, w którym udział zapłat MPP
    nie sięga 95 % podatku naliczonego (art. 108c ust. 2). Próg nie zależy od zwrotu na rachunek VAT, a pozycja
    powstaje tylko za okres z zaległością. Próg mówi, czy za ten okres działa wyłączenie art. 56b OP."""
    pozycje: list[PozycjaSkrzynki] = []
    for wniosek in uslugi_rachunek_vat.otwarte_wnioski(conn, dzisiaj):
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"rachunek-vat-postanowienie:{wniosek.id}",
                kategoria="Do decyzji",
                waga="Wysoki",
                tytul=(
                    f"Wniosek o przekazanie {formatuj_kwote(wniosek.kwota)} zł z rachunku VAT bez postanowienia"
                ),
                zdanie=(
                    f"Wniosek z {wniosek.data_zlozenia:%d.%m.%Y} nie ma postanowienia naczelnika, a 60 dni "
                    f"od złożenia mija {wniosek.termin:%d.%m.%Y} (art. 108b ust. 3 ustawy o VAT)."
                ),
                termin=wniosek.termin,
                termin_tekst=wniosek.termin.strftime("%d.%m.%Y"),
                zrodlo="VAT",
                # Rejestr wniosków jest na samej Skrzynce, a nie na ekranie VAT i JPK, więc pozycja nie ma celu.
                cel_nawigacji="",
                naprawa=(
                    "Na Skrzynce, w sekcji „Rachunek VAT” (okno: przycisk „Rachunek VAT…”, strona: ta sama "
                    "sekcja na /skrzynka), zapisz postanowienie albo decyzję z dokumentu. "
                    "Program nie wie, czy urząd je wydał."
                ),
            )
        )
    for okres in _okresy_vat_z_zaleglascia(cfg, conn, dzisiaj):
        udzial = uslugi_rachunek_vat.udzial_mpp_okresu(cfg, conn, okres)
        if udzial is None:
            continue
        if udzial.p48_z_danych is not None and udzial.naliczony is not None:
            # Zaległość z tego okresu zostaje, a udziału nie ma, bo deklaracja nie zgadza się z danymi. Pozycja może
            # więc nie znika po cichu, tylko mówi, co zrobić.
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"rachunek-vat-108c:{okres}",
                    kategoria="Do decyzji",
                    waga="Średni",
                    tytul=f"VAT za {okres}: deklaracja nie zgadza się z danymi",
                    zdanie=(
                        f"Deklaracja za {okres} wykazuje podatek naliczony {formatuj_kwote(udzial.naliczony)} zł, a dane "
                        f"programu {formatuj_kwote(udzial.p48_z_danych)} zł. Udziału zapłat MPP nie da się policzyć "
                        "(art. 108c ust. 2 ustawy o VAT), więc wyłączenie z art. 56b Ordynacji podatkowej za ten okres "
                        "nie jest ustalone."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="VAT",
                    cel_nawigacji="VAT i JPK",
                    naprawa=(
                        "Wygeneruj JPK za ten okres ponownie albo złóż korektę deklaracji; po tym program policzy udział."
                    ),
                )
            )
            continue
        if udzial.procent is None and udzial.powod_braku is not None:
            # Zaległość za okres zostaje, a program nie orzeka o progu. Dotąd ten okres znikał z listy bez słowa.
            # Pozycja podaje powód z silnika i drogę naprawy; kwoty nie zgaduje, więc nie pokazuje żadnej.
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"rachunek-vat-108c-brak:{okres}",
                    kategoria="Do decyzji",
                    waga="Średni",
                    tytul=f"VAT za {okres}: nie da się ocenić progu 95 %",
                    zdanie=(
                        f"Zaległość VAT za {okres} zostaje, a o wyłączeniu z art. 56b Ordynacji podatkowej (próg 95 %, art. 108c "
                        f"ust. 2 ustawy o VAT) program nie orzeka. Powód: {udzial.powod_braku}"
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="VAT",
                    cel_nawigacji="VAT i JPK",
                    naprawa=uslugi_rachunek_vat.naprawa_braku_udzialu(udzial),
                )
            )
            continue
        if udzial.procent is None or udzial.spelniony is not False:
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"rachunek-vat-108c:{okres}",
                kategoria="Do decyzji",
                waga="Średni",
                tytul=f"VAT za {okres}: udział zapłat MPP poniżej 95 %",
                zdanie=(
                    f"Zapłaty MPP to {uslugi_rachunek_vat.procent_tekst(udzial.procent)} % podatku naliczonego za {okres} (próg 95 %, art. 108c "
                    "ust. 2 ustawy o VAT). Zaległość VAT z tego okresu nie korzysta z wyłączenia "
                    "art. 56b Ordynacji podatkowej."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="VAT",
                cel_nawigacji="VAT i JPK",
                naprawa="Sprawdź, które faktury zakupu zapłacono w MPP, i zapisz zapłaty w banku.",
            )
        )
    if uslugi_rachunek_vat.brak_wlasnego_rachunku(conn):
        # Art. 108e: rachunek rozliczeniowy jest obowiązkiem przy zaopatrzeniu w towary z załącznika nr 15,
        # więc brak rachunku w kartotece to ostrzeżenie przy każdej fakturze z taką pozycją.
        faktury = conn.execute(
            "SELECT DISTINCT f.id, f.numer FROM faktura_sprzedazy AS f "
            "JOIN pozycja_faktury_sprzedazy AS p ON p.faktura_id = f.id "
            "WHERE p.zalacznik_15 = 1 AND f.status != 'odrzucona' ORDER BY f.id"
        ).fetchall()
        if uslugi_rachunek_vat.wlasny_rachunek_bez_waluty(conn):
            # Rachunek jest w kartotece, tylko bez waluty: program nie zgaduje, że to złotówkowy, więc prosi o walutę.
            zdanie = (
                "Aktywny rachunek własny w kartotece nie ma waluty, a art. 108e ustawy o VAT wymaga rachunku "
                "rozliczeniowego w walucie polskiej: uzupełnij walutę rachunku."
            )
            naprawa = "Uzupełnij walutę rachunku w kartotece rachunków bankowych."
        else:
            zdanie = (
                "Podmiot nie ma aktywnego rachunku własnego w kartotece rachunków, a art. 108e ustawy "
                "o VAT wymaga rachunku rozliczeniowego przy towarach z załącznika nr 15."
            )
            naprawa = "Dodaj rachunek własny w kartotece rachunków bankowych albo zmień pozycję faktury."
        for faktura_id, numer in faktury:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"rachunek-vat-108e:{faktura_id}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul=f"Faktura {numer} z pozycją z załącznika nr 15 bez rachunku rozliczeniowego",
                    zdanie=zdanie,
                    termin=None,
                    termin_tekst="",
                    zrodlo="VAT",
                    cel_nawigacji="Rachunki bankowe",
                    naprawa=naprawa,
                )
            )
    return tuple(pozycje)


# --- źródło 6: automat pobierania KSeF -------------------------------------


def _pozycje_certyfikatu_ksef(cfg: Konfiguracja, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Certyfikat KSeF w środowisku domyślnym wygasa w ciągu `uslugi_diagnostyka.DNI_OSTRZEZENIA_CERTYFIKATU_KSEF`
    dni. Brak certyfikatu w sekretach to brak pozycji, nie zgadywany termin. Config bez sekcji
    `[ksef]` oznacza, że program nie korzysta z KSeF, więc nie ma czego pilnować."""
    try:
        srodowisko = cfg.ksef_srodowisko_domyslne
    except KonfiguracjaError:
        return ()
    stan = uslugi_diagnostyka.stan_sekretow(cfg, srodowisko)
    pozycje: list[PozycjaSkrzynki] = []
    if stan.certyfikat_wygasa_tekst:
        wygasa = date.fromisoformat(stan.certyfikat_wygasa_tekst)
        if stan.certyfikat_srodowisko == "prod":
            # Dla prod program nie składa wniosku, a polecenie `ksef certyfikat-wniosek` tam zawsze odmawia.
            zdanie = (
                f"Certyfikat KSeF środowiska prod wygasa {wygasa.isoformat()}; "
                "nowy certyfikat trzeba złożyć w aplikacji KSeF przed tym dniem."
            )
            naprawa = uslugi_diagnostyka.CERTYFIKAT_PROD_CO_ZROBIC
        else:
            zdanie = (
                f"Certyfikat KSeF środowiska {stan.certyfikat_srodowisko} wygasa "
                f"{wygasa.isoformat()}; wniosek o nowy certyfikat trzeba złożyć przed tym dniem."
            )
            naprawa = "python -m eliczydlo ksef certyfikat-wniosek"
        pozycje.extend(
            _pozycja_wygasania_certyfikatu(
                identyfikator=f"certyfikat-ksef:{stan.certyfikat_srodowisko}",
                tytul=f"Certyfikat KSeF ({stan.certyfikat_srodowisko}) wygasa",
                zdanie=zdanie,
                wygasa=wygasa,
                dzisiaj=dzisiaj,
                naprawa=naprawa,
            )
        )
    if stan.offline_wygasa_tekst:
        # Certyfikat offline podpisuje KOD II. Sam uwierzytelniający go nie pokrywa, bo to inny plik.
        wygasa = date.fromisoformat(stan.offline_wygasa_tekst)
        naprawa = (
            _OFFLINE_PROD_CO_ZROBIC
            if srodowisko == "prod"
            else "python -m eliczydlo ksef certyfikat-wniosek --typ offline"
        )
        pozycje.extend(
            _pozycja_wygasania_certyfikatu(
                identyfikator=f"certyfikat-ksef-offline:{srodowisko}",
                tytul=f"Certyfikat offline KSeF ({srodowisko}) wygasa",
                zdanie=(
                    f"Certyfikat offline środowiska {srodowisko} (KOD II) wygasa {wygasa.isoformat()}; "
                    "bez ważnego certyfikatu faktury offline nie dostaną poprawnego KOD II. "
                    "Wniosek złóż przed tym dniem."
                ),
                wygasa=wygasa,
                dzisiaj=dzisiaj,
                naprawa=naprawa,
            )
        )
    return tuple(pozycje)


#: Certyfikat offline dla prod też nie powstaje przez program (`SRODOWISKA_WNIOSKU` to test i demo).
_OFFLINE_PROD_CO_ZROBIC = (
    "Program nie składa wniosku o certyfikat dla prod, także offline. Nowy certyfikat offline złóż w aplikacji KSeF "
    "i wgraj go do sekretów tego podmiotu jako ksef-offline-prod.p12, bez hasła. Jeżeli aplikacja da osobno klucz (.key) "
    "i certyfikat (.crt), złóż je w jeden plik .p12: openssl pkcs12 -export -inkey plik.key -in plik.crt "
    "-out ksef-offline-prod.p12 -passout pass:"
)


def _pozycja_wygasania_certyfikatu(
    *, identyfikator: str, tytul: str, zdanie: str, wygasa: date, dzisiaj: date, naprawa: str
) -> tuple[PozycjaSkrzynki, ...]:
    """Pozycja o certyfikacie, który wygasa w oknie `DNI_OSTRZEZENIA_CERTYFIKATU_KSEF`; poza oknem brak."""
    dni = (wygasa - dzisiaj).days
    if dni > uslugi_diagnostyka.DNI_OSTRZEZENIA_CERTYFIKATU_KSEF:
        return ()
    return (
        PozycjaSkrzynki(
            identyfikator=identyfikator,
            kategoria="Terminy",
            waga="Wysoki" if dni <= 7 else "Średni",
            tytul=tytul,
            zdanie=zdanie,
            termin=wygasa,
            termin_tekst=_termin_tekst(wygasa, dzisiaj),
            zrodlo="KSeF",
            cel_nawigacji="Centrum systemu",
            naprawa=naprawa,
        ),
    )


#: Certyfikat MF do szyfrowania JPK: pozycja pojawia się tyle dni przed wygaśnięciem.
DNI_OSTRZEZENIA_CERTYFIKATU_MF = 60


def _pozycje_certyfikatu_mf(cfg: Konfiguracja, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Certyfikat MF produkcyjny do JPK z `notAfter` pakietu. Pozycja tylko tam, gdzie program sam wysyła JPK
    (warunek z bramki), od `DNI_OSTRZEZENIA_CERTYFIKATU_MF` dni przed wygaśnięciem. Po wygaśnięciu pozycja zostaje,
    bo odmowa trwa, aż program zostanie zaktualizowany do wersji z nowym certyfikatem."""
    if not jpk_bramka.wysylka_z_programu(cfg):
        return ()
    wygasa = jpk_szyfrowanie.data_wygasniecia_certyfikatu_mf("prod")
    dni = (wygasa - dzisiaj).days
    if dni > DNI_OSTRZEZENIA_CERTYFIKATU_MF:
        return ()
    po_wygasnieciu = dni < 0
    if po_wygasnieciu:
        zdanie = f"Certyfikat MF do szyfrowania JPK wygasł {wygasa.isoformat()}. Wysyłka JPK jest odmawiana."
        naprawa = "Zaktualizuj program do wersji z nowym certyfikatem MF."
    else:
        zdanie = (
            f"Certyfikat MF do szyfrowania JPK wygasa {wygasa.isoformat()}. "
            "Po tym dniu wysyłka JPK jest odmawiana."
        )
        naprawa = "Zaktualizuj program do wersji z nowym certyfikatem MF, zanim certyfikat wygaśnie."
    return (
        PozycjaSkrzynki(
            identyfikator="certyfikat-mf:prod",
            kategoria="Terminy",
            waga="Wysoki" if dni <= 7 else "Średni",
            tytul="Certyfikat MF do JPK wygasł" if po_wygasnieciu else "Certyfikat MF do JPK wygasa",
            zdanie=zdanie,
            termin=wygasa,
            termin_tekst=_termin_tekst(wygasa, dzisiaj),
            zrodlo="JPK",
            cel_nawigacji="VAT i JPK",
            naprawa=naprawa,
        ),
    )


def _pozycje_automatu(
    conn: sqlite3.Connection, *, teraz: datetime
) -> tuple[PozycjaSkrzynki, ...]:
    # Pierwsze pobranie, które właśnie trwa, nie jest milczeniem automatu: karta z poleceniem ręcznego pobrania by to psuła.
    stan = uslugi_harmonogram.stan_automatu(
        conn, teraz=teraz, nazwa_zadania_podmiotu="", zapytaj_system=lambda: None
    )
    if stan.trwa and stan.ostatni_udany_pull is None:
        return ()
    ostrzezenie = uslugi_harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=teraz)
    if ostrzezenie is None:
        return ()
    return (
        PozycjaSkrzynki(
            identyfikator="automat:ksef-pull",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul="Automat pobierania faktur z KSeF milczy",
            zdanie=ostrzezenie,
            termin=None,
            termin_tekst="",
            zrodlo="KSeF",
            cel_nawigacji="Centrum systemu",
            naprawa="python -m eliczydlo ksef pull",
        ),
    )


# --- źródło 7: brakujące elementy rozliczenia rocznego ---------------------


def _pozycje_roczne(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Karta „Brakujące elementy" rozliczenia rocznego OSOBY FIZYCZNEJ —
.

    `dane_rozliczenia_rocznego` liczy PIT-36L i składkę zdrowotną
    przedsiębiorcy; spółce nie odpowiada na żadne pytanie, a od 
    wprost jej odmawia. Warunek stoi więc PRZED wywołaniem, nie po nim:
    inaczej odmowa jednego z siedmiu źródeł wywracałaby całą Skrzynkę
    spółki, a rocznym terminom spółki (CIT-8, sprawozdanie) odpowiada
    źródło `Terminarz`.

    Pytanie zadaje `prowadzi_ksiegi_handlowe`, a nie `cfg.rodzaj_ksiegi`:
    ta druga właściwość ODMAWIA na konfiguracji sprzed pola
    `forma_prawna` (a taka konfiguracja jest jednoosobową działalnością i
    ma dostać swoją listę roczną tak samo jak dotąd)."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    dane = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, rok, dzis=dzisiaj)
    if dane.poza_zakresem or dane.pusty:
        return ()
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"roczne:{rok}:{_skrot(element.tytul)}",
            kategoria="Do decyzji",
            waga="Średni",
            tytul=element.tytul,
            zdanie=element.opis,
            termin=None,
            termin_tekst="",
            zrodlo="Rozliczenie roczne",
            cel_nawigacji="Rozliczenie roczne",
            naprawa=element.etykieta_akcji,
        )
        for element in dane.brakujace
    )


# --- źródło 8: umowy i polisy przed wygaśnięciem ---------------------------


def _pozycje_umow(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Umowy i polisy wygasające za mniej niż próg dni z config.toml
    albo już wygasłe i niezamknięte (`uslugi.umowy.wygasajace`,
    migracja 0048).

    Progu nie ma i w rejestrze jest choć jedna umowa z datą — JEDNA
    pozycja „nie ustawiono progu”, nie lista policzona z wymyślonej
    liczby dni (reguła twarda 5). Pusty rejestr nie daje nic."""
    stan = uslugi_umowy.wygasajace(cfg, conn, dzisiaj)
    sekcja, klucz = uslugi_umowy.KLUCZ_PROGU
    if stan.prog is None:
        if not stan.sa_umowy_z_data:
            return ()
        return (
            PozycjaSkrzynki(
                identyfikator="umowy:brak-progu",
                kategoria="Do decyzji",
                waga="Średni",
                tytul="Nie ustawiono progu ostrzeżenia o wygaśnięciu umów",
                zdanie=(
                    "Nie ustawiono progu ostrzeżenia o wygaśnięciu umów — program "
                    "nie wie, ile dni wcześniej pokazać umowę albo polisę, która wygasa."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="Konfiguracja",
                cel_nawigacji="",
                naprawa=f"Wpisz w config.toml: [{sekcja}] {klucz} = <liczba dni>.",
            ),
        )
    # Umowa już wygasła (dni < 0) zostaje w Skrzynce, dopóki właściciel
    # jej nie zamknie — dzień po terminie pozycja nie znika.
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"umowa-wygasa:{umowa.id}",
            kategoria="Terminy",
            waga="Wysoki",
            tytul=(
                f"{'Polisa' if umowa.rodzaj == 'polisa' else 'Umowa'} "
                f"{'wygasła' if dni < 0 else 'wygasa'}: {umowa.nazwa}"
            ),
            zdanie=(
                f"{umowa.nazwa}"
                + (f" ({umowa.kontrahent})" if umowa.kontrahent else "")
                + (f", nr {umowa.numer}" if umowa.numer else "")
                + (
                    f" obowiązywała do {umowa.data_wygasniecia:%d.%m.%Y}"
                    f" — wygasła {-dni} dni temu i nie jest zamknięta."
                    if dni < 0
                    else f" obowiązuje do {umowa.data_wygasniecia:%d.%m.%Y}"
                    f" — zostało {dni} dni, próg ostrzeżenia {stan.prog} dni."
                )
            ),
            termin=umowa.data_wygasniecia,
            termin_tekst=(
                _termin_tekst(umowa.data_wygasniecia, dzisiaj)
                if umowa.data_wygasniecia is not None
                else ""
            ),
            zrodlo="Umowy",
            cel_nawigacji="",
            naprawa=(
                "Odnów albo wypowiedz; nową umowę zapisz: python -m eliczydlo umowy dodaj, "
                f"a tę zamknij: python -m eliczydlo umowy zamknij --id {umowa.id}"
            ),
        )
        for umowa, dni in stan.umowy
    )


# --- źródło 9: stawki podatkowe na rok następny -----------------------------


#: Klucze rejestru, które liczy OSOBA FIZYCZNA: PIT (w tym ryczałt od
#: przychodów ewidencjonowanych, art. 12 ustawy o PIT, tylko osoba fizyczna),
#: składka zdrowotna (także ryczałtu, art. 81 ust. 2e-2f) i
#: ZUS (ulga na start, minimalne wynagrodzenie i stawki składek społecznych
#: z działalności), FP i FS (stawki z ustawy budżetowej). Moduł `stawki_{rok}` czyta ich część, więc brak
#: jednego z nich zamyka moduł dla osoby fizycznej. Spółka ich nie czyta, więc
#: ich brak nie jest jej sprawą.
_KLUCZE_OSOBY_FIZYCZNEJ = frozenset(
    {
        # PCC od czynności JDG (zakup, pożyczka) czyta usługa `czynnosci_cywilnoprawne`; spółka tego toru nie ma.
        rejestr_regul.PCC_RUCHOMOSCI_STAWKA,
        rejestr_regul.PCC_RUCHOMOSCI_PROG_ZWOLNIENIA,
        rejestr_regul.PCC_POZYCZKA_STAWKA,
        rejestr_regul.PCC_POZYCZKA_PROG_ZWOLNIENIA,
        # Termin deklaracji PCC (art. 10 ust. 1 ustawy o PCC) dotyczy czynności JDG; spółka nie ma toru PCC czynności.
        rejestr_regul.PCC_ZGLOSZENIE_TERMIN_DNI,
        rejestr_regul.PIT_LINIOWY_STAWKA,
        # Dni terminów, które liczy tylko osoba fizyczna: DRA z dniem 20, zaliczka PIT-36L, KPiR (zapis
        # przychodu i wycena spisu).
        rejestr_regul.DRA_DZIEN_POZOSTALI,
        rejestr_regul.ZALICZKA_PIT_DZIEN,
        rejestr_regul.ZAPIS_PRZYCHODU_KPIR_DZIEN,
        rejestr_regul.WYCENA_SPISU_DNI,
        # Zwolnienie z JPK_ST (ewidencji środków trwałych) za lata 2026–2028 dotyczy JDG, nie spółki.
        rejestr_regul.JPK_ST_PIT_ZWOLNIENIE,
        rejestr_regul.AMORT_DEGRESYWNA_WSPOLCZYNNIK,
        rejestr_regul.AMORT_JEDNORAZOWY_LIMIT_EURO,
        rejestr_regul.AMORT_JEDNORAZOWY_PROG_ZL,
        rejestr_regul.WNIP_OKRES_LICENCJA_PROGRAM,
        rejestr_regul.WNIP_OKRES_LICENCJA_FILM_EMISJA,
        rejestr_regul.WNIP_OKRES_PRACE_ROZWOJOWE,
        rejestr_regul.WNIP_OKRES_POZOSTALE,
        rejestr_regul.SAMOCHOD_LIMIT_KAT_A,
        rejestr_regul.SAMOCHOD_LIMIT_KAT_B,
        rejestr_regul.SAMOCHOD_LIMIT_KAT_C,
        rejestr_regul.SAMOCHOD_LIMIT_KAT_C_PRZED_2026,
        rejestr_regul.SAMOCHOD_LIMIT_UBEZPIECZENIE,
        rejestr_regul.SAMOCHOD_UDZIAL_WYLACZONY_46A,
        rejestr_regul.SAMOCHOD_UDZIAL_POZA_MAJATKIEM,
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG,
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_STAWKA,
        # Strata z lat ubiegłych (art. 9 ust. 3 ustawy o PIT) dotyczy wyłącznie
        # osoby fizycznej: spółka odlicza stratę od CIT wg własnych przepisów,
        # których tymi kluczami program nie liczy. `podatki.straty` czyta te
        # trzy klucze prosto z rejestru na 1 grudnia roku odliczenia (zakres
        # roczny, od 1.01.2026 bez końca), więc ich brak musi zamknąć pozycję
        # stawek dla JDG — bez wpisu do tej listy braki zniknęłyby z karty
        # gotowości roku.
        rejestr_regul.PIT_STRATA_UDZIAL_ROCZNY,
        rejestr_regul.PIT_STRATA_LIMIT_JEDNORAZOWY,
        rejestr_regul.PIT_STRATA_LATA,
        # Ulgi i odliczenia zeznania PIT-36 (załącznik PIT/O) dotyczą wyłącznie osoby fizycznej,
        # więc spółka ich nie dostaje.
        rejestr_regul.PIT_IKZE_LIMIT_JDG,
        rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_1_2,
        rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_3,
        rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_4,
        rejestr_regul.PIT_ULGA_DZIECKO_PROG_MALZENSKI,
        rejestr_regul.PIT_ULGA_DZIECKO_PROG_SAMOTNY,
        rejestr_regul.PIT_INTERNET_LIMIT,
        rejestr_regul.PIT_DAROWIZNA_PROCENT,
        rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA,
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
        # Minimalna stawka godzinowa (art. 8a ust. 1 ustawy o minimalnym wynagrodzeniu) z tego samego
        # corocznego rozporządzenia RM co minimalne wynagrodzenie; braki zamykają pozycję stawek.
        rejestr_regul.MINIMALNA_STAWKA_GODZINOWA,
        rejestr_regul.ULGA_NA_START_LIMIT_MIESIECY,
        # Termin wniosku o zmianę danych dotyczy wyłącznie JDG (CEIDG i NIP); spółka zgłasza do KRS.
        rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI,
        # Najkrótsze zawieszenie w CEIDG dotyczy wyłącznie JDG; spółka zawiesza przez KRS.
        rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI,
        rejestr_regul.RYCZALT_STAWKA_PKT_1,
        rejestr_regul.RYCZALT_STAWKA_PKT_2,
        # Kwoty PIT dla osoby fizycznej z przychodów pracowniczych i cywilnoprawnych: ryczałt zlecenia,
        # zwolnienie młodych, samochód służbowy, KUP twórcy, PIT-2 dla wielu płatników i wniosek 31c.
        rejestr_regul.RYCZALT_STAWKA_PKT_2A,
        rejestr_regul.RYCZALT_STAWKA_PKT_2B,
        rejestr_regul.RYCZALT_STAWKA_PKT_3,
        rejestr_regul.RYCZALT_STAWKA_PKT_5,
        rejestr_regul.RYCZALT_STAWKA_PKT_6,
        rejestr_regul.RYCZALT_STAWKA_PKT_7,
        # Stawki punktu 1b i 4 oraz próg punktu 4 art. 12 ust. 1 ustawy o ryczałcie: liczy je tylko ryczałt JDG.
        rejestr_regul.RYCZALT_STAWKA_PKT_1B,
        rejestr_regul.RYCZALT_STAWKA_PKT_4_NISKA,
        rejestr_regul.RYCZALT_STAWKA_PKT_4_WYSOKA,
        rejestr_regul.RYCZALT_STAWKA_PKT_4_POWIAZANY,
        rejestr_regul.RYCZALT_PROG_PKT_4,
        rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL,
        rejestr_regul.RYCZALT_ZDROWOTNA_PROG_NISKI,
        rejestr_regul.RYCZALT_ZDROWOTNA_PROG_WYSOKI,
        rejestr_regul.RYCZALT_ZDROWOTNA_PROCENT_NISKI,
        rejestr_regul.RYCZALT_ZDROWOTNA_PROCENT_SREDNI,
        rejestr_regul.RYCZALT_ZDROWOTNA_PROCENT_WYSOKI,
        # Przeciętne wynagrodzenie IV kw. liczy składkę zdrowotną ryczałtu JDG i składkę wspólnika. Wspólnik
        # wymaga kartoteki JDG, więc to forma osoby fizycznej; klucz roczny nie trafia do kluczy wspólnych,
        # które są bezterminowe.
        rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
        rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE,
        rejestr_regul.ZUS_STAWKA_EMERYTALNA,
        rejestr_regul.ZUS_STAWKA_RENTOWA,
        rejestr_regul.ZUS_NAJWYZSZA_STOPA_WYPADKOWA,
        rejestr_regul.ZUS_STOPA_WYPADKOWA_MIN,
        rejestr_regul.ZUS_STOPA_WYPADKOWA_MAX,
        rejestr_regul.ZUS_PREFERENCYJNE_MINIMUM_UDZIAL,
        rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY,
        # Płace E2a: listy płac liczą z tych kluczy `place.obliczenia` —
        # udziały w składkach (art. 16 ust. 1 (część wspólna po pkt 12) i ust. 1b u.s.u.s.), KUP
        # (art. 22 ustawy o PIT) i stawka FGŚP z ustawy budżetowej (art. 27
        # na podstawie art. 29 ust. 2 ustawy o ochronie roszczeń
        # pracowniczych), więc jej brak na rok następny też musi zajść na
        # grudniową kartę gotowości JDG.
        rejestr_regul.MALY_PODATNIK_PIT_EURO,
    }
)
#: Klucze, które liczy SPÓŁKA: stawki CIT, progi i limity strat CIT oraz progi
#: ustawy o rachunkowości, według których spółka ustala swój status jednostki i
#: obowiązek badania. `podatki.cit` i `uslugi.ksiegi` czytają je wprost z rejestru,
#: nie przez moduł stawek roku. Termin CRBR liczy tylko spółka: JDG nie jest podmiotem z art. 58
#: ustawy o przeciwdziałaniu praniu pieniędzy.
_KLUCZE_SPOLKI = frozenset(
    {
        rejestr_regul.CRBR_TERMIN_DNI_ROBOCZYCH,
        # Najdłuższe zawieszenie wpisane do KRS (art. 23 ust. 2 Prawa przedsiębiorców); spółka zawiesza przez KRS.
        rejestr_regul.ZAWIESZENIE_KRS_MAKS_MIESIECY,
        # Dni terminów spółki: DRA i RCA z dniem 15 (osoba prawna) oraz zaliczka CIT.
        rejestr_regul.DRA_DZIEN_OSOBY_PRAWNEJ,
        rejestr_regul.ZALICZKA_CIT_DZIEN,
        rejestr_regul.CIT_STAWKA_PODSTAWOWA,
        # Zwolnienie z części ksiąg w zakresie ewidencji środków trwałych (JPK_KR_PD) za lata 2026–2028.
        rejestr_regul.KSIEGI_ST_CIT_ZWOLNIENIE,
        rejestr_regul.CIT_STAWKA_OBNIZONA,
        rejestr_regul.CIT_LIMIT_PRZYCHODOW_EURO,
        rejestr_regul.CIT_ART38AE_PROG_PRZYCHODOW_EURO,
        rejestr_regul.CIT_ART38AE_PROG_GRUPY_EURO,
        rejestr_regul.PCC_UMOWA_SPOLKI_STAWKA,
        rejestr_regul.CIT_PROG_NIE_WPLACANIA_ZALICZKI,
        rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY,
        rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY,
        rejestr_regul.CIT_STRATA_LATA,
        rejestr_regul.CIT_EST_STAWKA_MALY,
        rejestr_regul.CIT_EST_STAWKA_POZOSTALY,
        rejestr_regul.PIT_EST_POMNIEJSZENIE_MALY,
        rejestr_regul.PIT_EST_POMNIEJSZENIE_POZOSTALY,
        rejestr_regul.DYWIDENDA_PIT_STAWKA,
        rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA,
        rejestr_regul.ART29_RYCZALT_NIEREZYDENT_STAWKA,
        rejestr_regul.UOR_MIKRO_AKTYWA_ZL,
        rejestr_regul.UOR_MIKRO_PRZYCHODY_ZL,
        rejestr_regul.UOR_MIKRO_ZATRUDNIENIE,
        rejestr_regul.UOR_MALA_AKTYWA_ZL,
        rejestr_regul.UOR_MALA_PRZYCHODY_ZL,
        rejestr_regul.UOR_MALA_ZATRUDNIENIE,
        rejestr_regul.UOR_BADANIE_AKTYWA_EURO,
        rejestr_regul.UOR_BADANIE_PRZYCHODY_EURO,
        rejestr_regul.UOR_BADANIE_ZATRUDNIENIE,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_A,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_B,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C_PRZED_2026,
        rejestr_regul.AMORT_DEGRESYWNA_WSPOLCZYNNIK_CIT,
        rejestr_regul.CIT_SAMOCHOD_UDZIAL_WYLACZONY_51,
        rejestr_regul.CIT_ZLE_DLUGI_DNI,
        rejestr_regul.CIT_ZLE_DLUGI_LAT_OD_FAKTURY,
        rejestr_regul.VAT_KWARTALNY_RYCZALT_SPOLKI_EURO,
    }
)
#: Klucze wspólne obu formom. Limit zwolnienia z VAT (art. 113) obie formy
#: czytają wprost z rejestru (`uslugi.zwolnienie_vat.limit_roku`), nie przez
#: moduł stawek roku. Odsetki za opóźnienie w transakcjach handlowych są stopą
#: dla transakcji obu form; ich zakres to okna półroczne, więc leżą poza
#: gotowością roku (`rejestr_regul._klucze_gotowosci`) i karta ich nie zgłasza.
# Kwota świadczenia rodzicielskiego (art. 17c ust. 5 ustawy o świadczeniach rodzinnych) jest wspólna: płatnikiem
# zasiłku macierzyńskiego może być spółka, a `uslugi.place` czyta ją wprost z rejestru przy podwyższeniu (art. 31 ust. 3a
# ustawy zasiłkowej) dla obu form. Kwota jest bezterminowa, więc brak jej na rok następny się nie zdarza.
_KLUCZE_WSPOLNE = frozenset(
    {
        rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113,
        # Lista płac każdego płatnika (spółka też, gdy ma pracowników) czyta FP, FS, FGŚP, minimalne wynagrodzenie,
        # KUP, skalę i PIT-2 oraz składki ZUS i zdrowotną z `place/obliczenia.py` i `zus/`. Brak któregoś
        # zamyka listę dla obu form, więc klucze są wspólne, a nie tylko osoby fizycznej.
        rejestr_regul.FGSP_STAWKA,
        rejestr_regul.FP_STAWKA,
        rejestr_regul.FS_STAWKA,
        rejestr_regul.KUP_PODSTAWOWE,
        rejestr_regul.KUP_PODWYZSZONE,
        rejestr_regul.KUP_PROCENT_TWORCA,
        rejestr_regul.KUP_PROCENT_ZLECENIA,
        rejestr_regul.MINIMALNE_WYNAGRODZENIE,
        rejestr_regul.PIT2_DZIELNIK_1,
        rejestr_regul.PIT2_DZIELNIK_2,
        rejestr_regul.PIT2_DZIELNIK_3,
        rejestr_regul.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA,
        rejestr_regul.PIT_SKALA_PROG,
        rejestr_regul.PIT_SKALA_STAWKA_I,
        rejestr_regul.PIT_SKALA_STAWKA_II,
        rejestr_regul.RYCZALT_ZLECENIA_PROG,
        rejestr_regul.RYCZALT_ZLECENIA_STAWKA,
        rejestr_regul.SAMOCHOD_PRYWATNY_DO_60KW,
        rejestr_regul.SAMOCHOD_PRYWATNY_POZOSTALE,
        rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA,
        rejestr_regul.WNIOSEK_31C_PROG_DOCHODU,
        rejestr_regul.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ,
        rejestr_regul.ZUS_STAWKA_CHOROBOWA,
        rejestr_regul.ZUS_UDZIAL_EMERYTALNY_PLATNIKA,
        rejestr_regul.ZUS_UDZIAL_EMERYTALNY_UBEZPIECZONEGO,
        rejestr_regul.ZUS_UDZIAL_RENTOWY_PLATNIKA,
        rejestr_regul.ZUS_UDZIAL_RENTOWY_UBEZPIECZONEGO,
        rejestr_regul.ZWOLNIENIE_EMERYT_WIEK_KOBIETA,
        rejestr_regul.ZWOLNIENIE_EMERYT_WIEK_MEZCZYZNA,
        rejestr_regul.ZWOLNIENIE_MLODYCH_LIMIT,
        rejestr_regul.ZWOLNIENIE_MLODYCH_WIEK,
        rejestr_regul.ZWOLNIENIE_POWROT_LAT,
        rejestr_regul.ZWOLNIENIE_RODZINA_DZIECI,
        # Zwolnienie SME (art. 113a i 113b): limit UE i termin informacji po przekroczeniu dotyczą JDG i spółki tak samo.
        rejestr_regul.SME_LIMIT_OBROTU_UE,
        rejestr_regul.SME_DNI_INFORMACJI_PO_PRZEKROCZENIU,
        rejestr_regul.OSS_PROG_SPRZEDAZY_EUR,
        rejestr_regul.OSS_PROG_SPRZEDAZY_PLN,
        rejestr_regul.ZDROWOTNA_WSPOLNIKA_PROCENT_PRZECIETNEGO,
        # Dni terminów wspólne obu formom: płatnik zaliczek PIT-4, PPK, deklaracje i JPK VAT, VAT-UE oraz
        # zawiadomienie o kwartalnych deklaracjach.
        rejestr_regul.PIT4_DZIEN_ZALICZKI,
        rejestr_regul.PPK_WPLATY_DZIEN,
        rejestr_regul.JPK_VAT_DZIEN,
        rejestr_regul.JPK_V7K_EWIDENCJA_DZIEN,
        rejestr_regul.JPK_V7K_KWARTAL_DZIEN,
        # Termin korekty po zawiadomieniu z art. 200 § 3 Ordynacji dotyczy każdego podatnika, JDG i spółki.
        rejestr_regul.KOREKTA_119G_TERMIN_DNI,
        rejestr_regul.VAT_UE_DZIEN,
        rejestr_regul.ZAWIADOMIENIE_KWARTALNE_VAT_DZIEN,
        rejestr_regul.KOREKTA_PROG_UZASADNIENIA,
        # Przedawnienie z art. 70 § 1 Ordynacji podatkowej dotyczy JDG i spółki tak samo, a jego termin
        # decyduje o przechowywaniu dokumentów obu form.
        rejestr_regul.PRZEDAWNIENIE_ZOBOWIAZANIA_LAT,
        rejestr_regul.PRZEDAWNIENIE_SKLADEK_LAT,
        rejestr_regul.ZWROT_NADPLATY_MIESIECY_KOREKTA,
        rejestr_regul.ZWROT_NADPLATY_MIESIECY_ZLOZENIA,
        # Zwrot nadpłaty z wniosku RZS-R jest zwrotem jak dwa klucze wyżej, więc dostaje ich formę wspólną;
        # test parytetu form wymaga, żeby każdy klucz rejestru miał formę.
        rejestr_regul.ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R,
        rejestr_regul.ZAPLATA_DNI_OD_DORECZENIA,
        rejestr_regul.ODSETEKI_HANDLOWE_STOPA,
        rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA,
        rejestr_regul.ODSETKI_OBNIZONE_ULAMEK,
        rejestr_regul.ODSETKI_PODWYZSZONE_ULAMEK,
        # Zryczałtowany podatek 19% od odsetek i dywidend (art. 30a ust. 1 pkt 1–4 u.p.d.o.f.): płatnik
        # PIT-8AR jest zarówno JDG, jak i spółką, więc braki widać tak samo w obu formach.
        rejestr_regul.PIT_ZRYCZALT_30A_STAWKA,
        rejestr_regul.OPLATA_ZA_POLECENIE,
        rejestr_regul.SWIADCZENIE_RODZICIELSKIE_MIESIECZNE,
        # PFRON (art. 21 ust. 1 ustawy o rehabilitacji) i ZFŚS (art. 3 ust. 1 ustawy o ZFŚS) dotyczą każdego
        # pracodawcy zatrudniającego etatowo, bez względu na formę: JDG i spółka liczą je tak samo.
        rejestr_regul.PFRON_STAWKA_WPLATY,
        rejestr_regul.PFRON_PROG_ZATRUDNIENIA,
        rejestr_regul.PFRON_WSKAZNIK_ZATRUDNIENIA,
        rejestr_regul.PFRON_DZIEN_WPLATY,
        rejestr_regul.PRZECIETNE_KWARTALNE_PFRON,
        rejestr_regul.ZFSS_PROG_ETATOW,
        rejestr_regul.ZFSS_PROCENT_ODPISU,
        rejestr_regul.ZFSS_PROCENT_PIERWSZEJ_RATY,
        rejestr_regul.ZFSS_PRZECIETNE_ROK,
        # Sankcje VAT z art. 112b (czynni podatnicy VAT, JDG i spółka tak samo) i koszty egzekucji administracyjnej
        # z art. 64 u.p.e.a. (każdy dłużnik, bez względu na formę): braki widać w obu formach.
        rejestr_regul.SANKCJA_VAT_PELNA,
        rejestr_regul.SANKCJA_VAT_PO_KONTROLI,
        rejestr_regul.SANKCJA_VAT_CELNO_SKARBOWA,
        rejestr_regul.EGZEKUCJA_OPLATA_MANIPULACYJNA,
        rejestr_regul.EGZEKUCJA_OPLATA_DOBROWOLNA,
        rejestr_regul.EGZEKUCJA_OPLATA_DOBROWOLNA_MAKS,
        rejestr_regul.EGZEKUCJA_OPLATA_PRZYMUSOWA,
        rejestr_regul.EGZEKUCJA_OPLATA_PRZYMUSOWA_MAKS,
        rejestr_regul.ZFSS_PRZECIETNE_II_POLROCZE,
        # Wiek ucznia albo studenta z art. 6 ust. 4 ustawy systemowej dotyczy płatnika obu form (kartoteka płacowa).
        rejestr_regul.ZUS_STUDENT_WIEK_DO_LAT,
        # Progi prezentów z art. 7 ust. 4 ustawy o VAT czyta rejestr VAT obu form.
        rejestr_regul.VAT_PREZENT_LIMIT_ROCZNY_EWIDENCJA,
        rejestr_regul.VAT_PREZENT_LIMIT_JEDNOSTKOWY,
        # Próg sprzedaży konsumentom czyta raport kasy rejestru VAT, który prowadzą obie formy.
        rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM,
        # Wpłaty PPK dotyczą pracowników obu form (płatnik JDG i spółka), a stawki są bezterminowe.
        rejestr_regul.PPK_WPLATA_PRACODAWCY_STAWKA,
        rejestr_regul.PPK_WPLATA_UCZESTNIKA_STAWKA,
        # Stawki VAT z art. 146ef ust. 1 ustawy o VAT są takie same dla JDG i spółki.
        rejestr_regul.VAT_STAWKA_PODSTAWOWA,
        rejestr_regul.VAT_STAWKA_OBNIZONA_8,
        rejestr_regul.VAT_STAWKA_OBNIZONA_5,
        # Zryczałtowany zwrot przy nabyciu od rolnika (art. 115 ust. 2 i art. 146ef ust. 1 pkt 3 ustawy o VAT)
        # liczy każdy nabywca, JDG i spółka tak samo, więc jest w liście wspólnej.
        rejestr_regul.VAT_ZWROT_ROLNIK_STAWKA,
        # Okresy korekty z art. 91 ust. 2 ustawy o VAT liczą JDG i spółkę tak samo.
        rejestr_regul.VAT_LATA_KOREKTY_SRODKA,
        rejestr_regul.VAT_LATA_KOREKTY_NIERUCHOMOSCI,
        # 12 miesięcy z art. 91 ust. 7c ustawy o VAT dla środka do 15 000 zł liczy JDG i spółkę tak samo.
        rejestr_regul.VAT_MIESIECY_KOREKTY_7C,
        rejestr_regul.VAT_MIESIECY_KOREKTY_POJAZDU,
        rejestr_regul.VAT_PROG_POJAZDU_UST6,
        rejestr_regul.VAT_MIESIECY_POJAZDU_UST6,
        # Rachunek VAT: wniosek o przekazanie środków i przelewy z niego dotyczą każdego czynnego podatnika.
        rejestr_regul.VAT_RACHUNEK_TERMIN_POSTANOWIENIA_DNI,
        rejestr_regul.VAT_RACHUNEK_PROG_UDZIALU_MPP,
        rejestr_regul.VAT_RACHUNEK_DZIELNIK_OBNIZENIA,
        # Wynagrodzenie płatnika z art. 28 § 1 Ordynacji podatkowej liczy PIT-4R i JDG, i spółki.
        rejestr_regul.PIT_WYNAGRODZENIE_PLATNIKA_STAWKA,
        # Skala z 31.12.2021 liczy zaliczkę z art. 83 ust. 2b dla pracowników i zleceniobiorców obu form. Klucze
        # są historyczne (ostatnia znana wartość z 2021), więc nie są brakiem na żaden rok po nim.
        rejestr_regul.PIT2021_STAWKA_I,
        rejestr_regul.PIT2021_STAWKA_II,
        rejestr_regul.PIT2021_PROG,
        rejestr_regul.PIT2021_KWOTA_ZMNIEJSZAJACA_ROCZNA,
        # Limit dni wynagrodzenia za czas choroby (art. 92 § 1 pkt 1 i § 5 Kodeksu pracy)
        # dotyczy każdego pracodawcy, więc listy płac JDG i spółki czytają go tak samo.
        rejestr_regul.CHOROBOWE_LIMIT_DNI,
        rejestr_regul.CHOROBOWE_LIMIT_DNI_PO_50,
        # Zasiłki z ustawy zasiłkowej i wypadkowej wypłaca płatnik obu form (art. 61 ust. 1 pkt 1 ustawy zasiłkowej),
        # a ich stopy, progi i limity czyta `place.zasilki` dla obu form tak samo.
        rejestr_regul.ZASILEK_CHOROBOWY_STOPA,
        rejestr_regul.ZASILEK_CHOROBOWY_STOPA_100,
        rejestr_regul.ZASILEK_DNI_MIESIACA_ZASILKOWEGO,
        rejestr_regul.ZASILEK_MIESIECY_PODSTAWY,
        rejestr_regul.ZASILEK_ODLICZENIE_OD_PRZYCHODU,
        rejestr_regul.ZASILEK_PROG_LICZBY_UBEZPIECZONYCH,
        rejestr_regul.ZASILEK_WYPADKOWY_STOPA,
        rejestr_regul.ZASILEK_WYNAGRODZENIE_PLATNIKA_STOPA,
        rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100,
        rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_RODZICIELSKI,
        rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_ART_30A,
        rejestr_regul.ZASILEK_OPIEKUNCZY_STOPA,
        rejestr_regul.ZASILEK_TERMIN_WNIOSKU_30A_DNI,
        rejestr_regul.ZASILEK_OPIEKA_LIMIT_GRUPA_A,
        rejestr_regul.ZASILEK_OPIEKA_LIMIT_GRUPA_B,
        rejestr_regul.ZASILEK_OPIEKA_LIMIT_GRUPA_C,
        rejestr_regul.ZASILEK_OPIEKA_LIMIT_LACZNY,
        rejestr_regul.ZASILEK_OPIEKA_LIMIT_BEZ_GRUPY_A,
        rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT,
        # Składka na FEP (art. 36 ust. 1 ustawy o emeryturach pomostowych) dotyczy każdego płatnika z pracownikiem w szczególnych warunkach.
        rejestr_regul.FEP_STAWKA,
        # Dzielnik ekwiwalentu za urlop i cykl PPK dotyczą każdego pracodawcy, JDG i spółki.
        rejestr_regul.EKWIWALENT_DZIELNIK_WSPOLCZYNNIKA,
        rejestr_regul.PPK_CYKL_REZYGNACJI_LAT,
        rejestr_regul.PPK_ROK_POCZATKU_CYKLU,
        # Granica wieku studenta (art. 6 ust. 4 ustawy systemowej) i próg wypadkowy płatnika (art. 28 ustawy wypadkowej)
        # dotyczą płatnika obu form.
        rejestr_regul.STUDENT_WIEK_DO_UKONCZENIA,
        rejestr_regul.WYPADKOWA_PROG_IWA_UBEZPIECZONYCH,
        rejestr_regul.ZUS_UDZIAL_WYPADKOWEJ_DO_DZIEWIECIU,
        # Termin wypłaty wynagrodzenia (art. 85 § 2 KP) dotyczy każdego pracodawcy, JDG i spółki.
        rejestr_regul.WYNAGRODZENIE_TERMIN_WYPLATY_DNIA,
        # Podwyższenie i zmiana stawki amortyzacji z art. 22i ustawy o PIT oraz art. 16i ustawy o CIT:
        # obie formy liczą odpisy z tych współczynników.
        rejestr_regul.AMORT_ZMIANA_STAWKI_OD_ROKU,
        rejestr_regul.AMORT_PODWYZSZENIE_BUDYNKI_POGORSZONE,
        rejestr_regul.AMORT_PODWYZSZENIE_BUDYNKI_ZLE,
        # Klucze VAT (art. 86a, 89a, 90, 91, 103, 106i, 108a ustawy o VAT) i progi transakcji z art. 19 pkt 2
        # Prawa przedsiębiorców oraz terminy ZAW-NR (art. 22p PIT, art. 15d CIT, art. 117ba OP) liczą JDG i spółka
        # tak samo, więc braki widać w obu formach.
        rejestr_regul.VAT_PROG_PROPORCJI_100,
        rejestr_regul.VAT_PROG_PROPORCJI_0,
        rejestr_regul.VAT_PROG_NIEODLICZONEGO_UST10,
        rejestr_regul.VAT_PROG_OBROTU_UST8,
        rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO,
        rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA,
        rejestr_regul.VAT_DNI_ULGI_ZLE_DLUGI,
        rejestr_regul.VAT_DZIEN_DEKLARACJI,
        rejestr_regul.VAT_DNI_FAKTURY_BUDOWLANEJ,
        rejestr_regul.VAT_DNI_KASOWA_NABYWCA_NIECZYNNY,
        rejestr_regul.VAT_PROG_MPP_BRUTTO,
        rejestr_regul.VAT_MPP_NUMER_KSEF_W_KOMUNIKACIE,
        rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI,
        rejestr_regul.BIALA_LISTA_DNI_ZAW_NR,
        rejestr_regul.BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT,
        # Zapłata poza MPP (art. 108a ust. 7 ustawy o VAT i art. 22p ust. 1 pkt 3 PIT, art. 15d ust. 1 pkt 3 CIT)
        # dotyczy JDG i spółki tak samo, więc pozycje z tym przepisem widać w obu formach.
        rejestr_regul.VAT_ZAPLATA_POZA_MPP_STAWKA,
        rejestr_regul.MPP_ZAPLATA_POZA_MPP_WYKLUCZA_KOSZT,
        rejestr_regul.AMORT_PODWYZSZENIE_INTENSYWNE,
        rejestr_regul.AMORT_PODWYZSZENIE_SZYBKI_POSTEP,
        rejestr_regul.MALY_PODATNIK_VAT_EURO,
        rejestr_regul.MALY_PODATNIK_VAT_POSREDNIK_EURO,
    }
)


def _pozycje_stawek(cfg: Konfiguracja, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Rok bieżący, dopóki jego stawki są niekompletne, a od 1 grudnia także rok następny: czy program policzy każdy miesiąc.

    Pierwsza odmowa z braku stawek przychodzi w styczniu (DRA za styczeń)
    albo lutym (zaliczka za styczeń), czyli gdy kwotę już trzeba zapłacić.
    Grudzień jest ostatnim momentem, żeby ją uprzedzić. Pozycja pokazuje
    brak modułu `stawki_{rok}.py` (osoba fizyczna) albo pola rejestru, którego
    na ten rok nie ma (spółka), z aktem, z którego wartość wziąć. Liczy to
    `podatki.stawki` (`gotowosc_roku`, `braki_roku`), to źródło tylko układa zdanie.
    Rok kompletny nie daje nic: skrzynka nie ostrzega „na wszelki
    wypadek".

    Który podatek brakuje w zdaniu, zależy od formy prawnej tym samym
    predykatem co reszta programu. Każda forma czyta swoje stawki inną drogą:
    osoba fizyczna przez moduł `stawki_{rok}` (PIT, składka zdrowotna, ZUS),
    spółka wprost z rejestru (CIT, limit zwolnienia z VAT i kwota świadczenia rodzicielskiego). Brak jednej drogi
    nie zamyka drugiej."""
    lata = (dzisiaj.year, dzisiaj.year + 1) if dzisiaj.month == 12 else (dzisiaj.year,)
    spolka = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    pozycje: list[PozycjaSkrzynki] = []
    for rok in lata:
        if spolka:
            pozycje.extend(_stawki_spolki(rok, dzisiaj))
        else:
            pozycje.extend(_stawki_osoby_fizycznej(rok, dzisiaj))
    return tuple(pozycje)


def _stawki_osoby_fizycznej(rok: int, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    gotowosc = _zawez_do_formy(
        podatki_stawki.gotowosc_roku(rok), _KLUCZE_OSOBY_FIZYCZNEJ | _KLUCZE_WSPOLNE
    )
    if gotowosc.kompletna:
        return ()
    braki = gotowosc.opis_brakow()
    if gotowosc.modul_dostepny:
        tytul = f"Niekompletne stawki podatkowe na {rok} r."
        zdanie = (
            f"Moduł stawek na {rok} r. jest, ale rejestr reguł nie zna "
            f"części wartości: {braki}."
        )
    else:
        tytul = f"Brak stawek podatkowych na {rok} r."
        zdanie = (
            f"Program nie policzy zaliczek PIT, składki zdrowotnej ani DRA "
            f"za {rok} r.: {braki}."
        )
    naprawa = (
        f"Zaktualizuj program do wersji ze stawkami na {rok} r. "
        f"(plik podatki/stawki_{rok}.py i rejestr reguł); stan reguł "
        f"sprawdź: python -m eliczydlo podatki gotowosc --na-dzien {rok}-02-01"
    )
    return (_pozycja_stawek(rok, dzisiaj, tytul, zdanie, naprawa),)


def _stawki_spolki(rok: int, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Spółka czyta CIT i limit zwolnienia z VAT wprost z rejestru, bez modułu
    `stawki_{rok}`. Moduł niesie PIT i składkę zdrowotną, których spółka nie
    płaci, więc ich brak zamykałby go także jej. Zdanie nazywa brakujący klucz,
    nigdy plik modułu."""
    klucze = _KLUCZE_SPOLKI | _KLUCZE_WSPOLNE
    braki = tuple(b for b in podatki_stawki.braki_roku(rok) if b.klucz in klucze)
    if not braki:
        return ()
    tytul = f"Niekompletne stawki na {rok} r. dla spółki"
    zdanie = (
        f"Program nie zna na {rok} r. części wartości, których liczy spółka: "
        f"{podatki_stawki.opis_brakow_roku(rok, braki)}."
    )
    naprawa = (
        f"Zaktualizuj program do wersji z wartościami na {rok} r. (rejestr reguł "
        f"podatki/rejestr_regul.py: CIT, limit zwolnienia z VAT, kwota świadczenia rodzicielskiego, FP, FS i klucze listy płac); stan reguł "
        f"sprawdź: python -m eliczydlo podatki gotowosc --na-dzien {rok}-01-01"
    )
    return (_pozycja_stawek(rok, dzisiaj, tytul, zdanie, naprawa),)


def _zawez_do_formy(
    gotowosc: podatki_stawki.GotowoscRoku, klucze: frozenset[str]
) -> podatki_stawki.GotowoscRoku:
    """Zostawia braki tylko kluczy danej formy. Moduł i jego dostępność
    zostają bez zmian, więc `kompletna` i `opis_brakow` liczą się jak dla
    całego roku, a zdanie nie wymienia podatku, którego ta forma nie płaci."""
    return replace(
        gotowosc, braki=tuple(b for b in gotowosc.braki if b.klucz in klucze)
    )


def _pozycja_stawek(
    rok: int, dzisiaj: date, tytul: str, zdanie: str, naprawa: str
) -> PozycjaSkrzynki:
    # Termin 1 stycznia dotyczy stawek roku następnego. Rok, który już trwa, nie ma terminu: nie ma czego przegapić.
    termin = date(rok, 1, 1) if rok > dzisiaj.year else None
    return PozycjaSkrzynki(
        identyfikator=f"stawki:{rok}",
        kategoria="Do decyzji",
        waga="Wysoki",
        tytul=tytul,
        zdanie=zdanie,
        termin=termin,
        termin_tekst=_termin_tekst(termin, dzisiaj) if termin is not None else "",
        zrodlo="Stawki",
        cel_nawigacji="Ustawienia firmy",
        naprawa=naprawa,
    )


# --- źródło 10: limit zwolnienia z VAT --------------------------------------


#: Progi licznika jako procenty do pokazania w zdaniu pozycji — napis z tej
#: samej stałej, która steruje klasyfikacją (`uslugi.zwolnienie_vat`), więc
#: zdanie nie może się rozjechać z progiem, przy którym pozycja wchodzi.
_PROG_OSTRZEZENIA_PROCENT = int(uslugi_zwolnienie_vat.PROG_OSTRZEZENIA * 100)
_PROG_ALARMU_PROCENT = int(uslugi_zwolnienie_vat.PROG_ALARMU * 100)


@dataclass(frozen=True)
class _ZrodloStatusu:
    """Miejsce, w którym leży status VAT podmiotu, w tekstach pozycji. Firma ma profil podatkowy,
    spółka kartotekę statusu VAT (`profil_vat_spolki`), bo nie prowadzi profilu podatkowego."""

    nazwa_zdanie: str
    nazwa_tytul: str


_ZRODLO_STATUSU_FIRMY = _ZrodloStatusu(
    nazwa_zdanie="Profil podatkowy",
    nazwa_tytul="profil",
)
_ZRODLO_STATUSU_SPOLKI = _ZrodloStatusu(
    nazwa_zdanie="Kartoteka statusu VAT spółki",
    nazwa_tytul="kartoteka VAT spółki",
)

#: Warunek otwierający pozycje „przekroczony" i „utrata": suma licznika
#: pochodzi z pełnego rejestru sprzedaży, a rejestr nie oznacza sprzedaży
#: wyłączonych z limitu (art. 113 ust. 2: dostawy i usługi zwolnione z
#: art. 43 ust. 1 oraz środki trwałe mogą sumę zawyżać). Dopóki podatnik
#: nie potwierdzi w ewidencji, że tych wyłączeń u niego nie ma, teksty nie
#: orzekają o utracie prawa wprost, a polecenie rejestracji jako czynny
#: podatnik jest warunkowe.
_WARUNEK_REJESTRU = (
    "Według rejestru, bez wyłączeń z art. 113 ust. 2 ustawy o VAT "
    "(sprzedaż zwolniona z art. 43 ust. 1 i środki trwałe mogą sumę "
    "zawyżać), "
)

#: Dopisek do pozycji „ostrzeżenie" i „alarm": suma pochodzi z pełnego
#: rejestru sprzedaży, bo rejestr nie oznacza sprzedaży wyłączonych
#: z limitu (art. 113 ust. 2). Pozycje „przekroczony" i „utrata" mówią ten
#: sam warunek na swoim początku (`_WARUNEK_REJESTRU`), więc dopisek tylko
#: tu się nie powtarza.
_UWAGA_DO_SUMY_LIMITU = (
    " Suma pochodzi z pełnego rejestru sprzedaży, bez wyłączeń z art. 113 "
    "ust. 2 ustawy o VAT, więc bywa zawyżona — program ostrzega ostrożnie."
)

#: Skutek przekroczenia na rok NASTĘPNY — jedno źródło dla pozycji
#: „przekroczony": art. 113 ust. 1 ocenia limit osobno w poprzednim i
#: osobno w bieżącym roku podatkowym, więc suma nad limit w tym roku
#: pozbawia zwolnienia roku następnego, a powrót jest możliwy najwcześniej
#: po upływie roku licząc od końca roku, w którym prawo utracono
#: (art. 113 ust. 11).
def _skutek_na_rok_nastepny(rok: int) -> str:
    return (
        f" Skutek sięga roku następnego: art. 113 ust. 1 liczy sprzedaż "
        f"osobno w poprzednim i osobno w bieżącym roku podatkowym, więc w "
        f"{rok + 1} r. zwolnienie nie przysługuje, a ponowne skorzystanie "
        f"z niego jest możliwe najwcześniej od 1 stycznia {rok + 2} r. "
        "(art. 113 ust. 11)."
    )


#: Przypomnienie o przemieszczeniu własnych towarów (art. 113 ust. 1a,
#: od 2027 r.): od tego roku do limitu wlicza się też czynności, których
#: rejestr nie prowadzi (sprzedaż krajowa), więc suma może być zaniżona
#: i właściciel musi doliczyć je sam. Warunek na roku SUMOWANYM
#: (`licznik.rok` albo `licznik.rok_utraty`): za rok 2026 stara treść
#: (art. 5 poz. 1270), więc pozycja 2027 oceniająca rok 2026 zdania nie
#: dostaje.
def _wzmianka_o_przemieszczeniu(rok_sumowany: int) -> str:
    if rok_sumowany < uslugi_zwolnienie_vat.ROK_PRZEMIESZCZENIA_W_LIMICIE:
        return ""
    return (
        " Od 2027 r. do limitu wlicza się też przemieszczenie własnych "
        "towarów do innego państwa UE (art. 113 ust. 1a ustawy o VAT), "
        "którego rejestr nie prowadzi; jeżeli je wykonujesz, dolicz je "
        "do sumy ręcznie."
    )


def _pozycja_utraty_w_roku(
    licznik: uslugi_zwolnienie_vat.LicznikZwolnienia,
    utrata: uslugi_zwolnienie_vat.UtrataWRoku,
    *,
    spolka: bool,
) -> PozycjaSkrzynki:
    """Zwolnienie straciło moc w roku licznika od czynności, która przekroczyła
    limit. Pozycja wskazuje tę czynność (numer, dzień) i trzyma wspólny układ
    pozycji limitu: warunek rejestru na początku, naprawa zaczyna się od
    „Jeżeli po wyłączeniach”, bo suma może zawierać sprzedaż z art. 113 ust. 2.

    `spolka` wybiera, czym jest źródło statusu VAT w zdaniach: profil podatkowy firmy albo
    kartoteka statusu VAT spółki (spółka nie ma profilu, `zapisz_profil_podatkowy` odmawia)."""
    przekroczenie = utrata.przekroczenie
    dzien = przekroczenie.data.isoformat()
    zadeklarowany_od = utrata.zadeklarowany_od
    zrodlo = _ZRODLO_STATUSU_SPOLKI if spolka else _ZRODLO_STATUSU_FIRMY
    if zadeklarowany_od is None:
        vat_r = (
            f" {zrodlo.nazwa_zdanie} nie zawiera VAT od tego dnia, więc VAT-R nie była "
            f"zgłoszona przed {dzien} (art. 96 ust. 5 pkt 2)."
        )
    elif utrata.spozniona:
        vat_r = (
            f" {zrodlo.nazwa_zdanie} zaczyna VAT dopiero od {zadeklarowany_od.isoformat()}, "
            f"czyli po dniu utraty: aktualizację VAT-R trzeba było złożyć przed {dzien}."
        )
    else:
        vat_r = (
            f" {zrodlo.nazwa_zdanie} ma VAT od {zadeklarowany_od.isoformat()}: sprawdź, czy "
            f"aktualizacja VAT-R została złożona przed {dzien} (art. 96 ust. 5 pkt 2)."
        )
    if utrata.spozniona:
        naprawa_vat = (
            "złóż aktualizację VAT-R jak najszybciej (art. 96 ust. 5 pkt 2); "
            f"spóźnienie nie cofa utraty, a od {dzien} wystawiaj faktury z VAT."
        )
    else:
        naprawa_vat = (
            f"od {dzien} wystawiaj faktury z VAT i sprawdź, czy aktualizacja VAT-R "
            "została złożona przed tym dniem (art. 96 ust. 5 pkt 2)."
        )
    return PozycjaSkrzynki(
        identyfikator=f"vat-limit:{licznik.rok}",
        kategoria="Do decyzji",
        waga="Wysoki",
        tytul=(
            f"Sprzedaż roku {licznik.rok} "
            f"{uslugi_zwolnienie_vat.poziom_tekstem('przekroczony')}"
        ),
        zdanie=(
            _WARUNEK_REJESTRU
            + przekroczenie.zdanie()
            + ". Zwolnienie traci moc od tej czynności (art. 113 ust. 5 ustawy o VAT), "
            "więc cała jej podstawa podlega VAT, nie tylko nadwyżka."
            + vat_r
            + _skutek_na_rok_nastepny(licznik.rok)
            + _wzmianka_o_przemieszczeniu(licznik.rok)
        ),
        termin=None,
        termin_tekst="",
        zrodlo="VAT",
        cel_nawigacji="VAT i JPK",
        naprawa="Jeżeli po wyłączeniach z art. 113 ust. 2 limit nadal jest przekroczony, " + naprawa_vat,
    )


def _pozycja_nieustalona(
    rok: int,
    nieustalona: uslugi_zwolnienie_vat.NieustalonaUtrata,
    *,
    spolka: bool,
    status_w_configu: bool,
    rada_spolki: str = "",
) -> PozycjaSkrzynki:
    """Przekroczenie bez pokrycia w profilach albo zbycie składnika fakturą z kilkoma pozycjami:
    program nie wie, czy zwolnienie działało, i nie zgaduje tego. `spolka` wybiera, gdzie leży brakujący wpis:
    profil podatkowy firmy albo kartoteka statusu VAT spółki, której profil nie zastępuje."""
    if nieustalona.powod is not None:
        return PozycjaSkrzynki(
            identyfikator=f"vat-limit:{rok}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul=(
                "Zbycie składnika fakturą z kilkoma pozycjami: nie wiadomo, czy zwolnienie z VAT działa "
                f"w {rok} r."
            ),
            zdanie=_WARUNEK_REJESTRU + nieustalona.zdanie(spolka=spolka, status_w_configu=status_w_configu),
            termin=None,
            termin_tekst="",
            zrodlo="VAT",
            cel_nawigacji="VAT i JPK",
            naprawa=(
                "Ustal, ile z wartości faktury z kilkoma pozycjami to sama sprzedaż składnika majątkowego, "
                "i sprawdź, czy suma bez tej kwoty przekracza limit. Program kwoty składnika nie zna "
                "i nie wyłącza jej z sumy, więc sam tego nie rozstrzygnie."
            ),
        )
    dzien = nieustalona.przekroczenie.data.isoformat()
    if spolka:
        naprawa = rada_spolki
    else:
        naprawa = (
            f"Dopisz w profilu podatkowym okres obejmujący {dzien} ze statusem VAT, "
            "który wtedy obowiązywał."
        )
    return PozycjaSkrzynki(
        identyfikator=f"vat-limit:{rok}",
        kategoria="Do decyzji",
        waga="Wysoki",
        tytul="Nie wiadomo, od kiedy firma jest czynnym podatnikiem VAT",
        zdanie=_WARUNEK_REJESTRU + nieustalona.zdanie(spolka=spolka, status_w_configu=status_w_configu),
        termin=None,
        termin_tekst="",
        zrodlo="VAT",
        cel_nawigacji="VAT i JPK",
        naprawa=naprawa,
    )


def _pozycje_naliczonego_przed_utrata(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[PozycjaSkrzynki, ...]:
    """Zakupy z prawem do odliczenia, których VAT przypada na okres przed dniem utraty
    zwolnienia i nie mają jeszcze decyzji właściciela. Nie wchodzą do P_48 ani do JPK
    (ta sama funkcja co P_48), więc decyzja o ich odliczeniu należy do właściciela.
    Zakup z dowolną decyzją („związany” albo „nie odliczam”) znika z tej listy: „związany” przenosi jego VAT do
    P_48 miesiąca utraty, „nie odliczam” zostawia go poza P_48. Jedna pozycja na miesiąc."""
    wiersze = [
        w
        for w in uslugi_zwolnienie_vat.naliczony_przed_utrata(cfg, conn, rok)
        if w.data_decyzji is None
    ]
    pozycje: list[PozycjaSkrzynki] = []
    for okres in sorted({w.okres for w in wiersze}):
        grupa = [w for w in wiersze if w.okres == okres]
        suma = sum((w.vat for w in grupa), Decimal("0"))
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"vat-naliczony-przed-utrata:{okres}",
                kategoria="Do decyzji",
                waga="Wysoki",
                tytul=f"Naliczony VAT {okres}: zakupy sprzed utraty zwolnienia poza P_48",
                zdanie=(
                    "Zakupy z wpływem przed dniem utraty zwolnienia z VAT ("
                    f"{grupa[0].dzien_utraty.isoformat()}) nie wchodzą do P_48 ani do JPK: "
                    "w ich okresie czynności były zwolnione, a prawo do odliczenia "
                    "przysługuje tylko w zakresie czynności opodatkowanych (art. 86 ust. 1 "
                    "ustawy o VAT). Wyłączone: "
                    + "; ".join(w.zdanie() for w in grupa)
                    + f". Razem {formatuj_kwote(suma)} zł."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="VAT",
                cel_nawigacji="VAT i JPK",
                naprawa=(
                    "Program nie wie, z czym związany jest zakup. Jeśli towar był "
                    "niewykorzystany w dniu utraty i nabyty z zamiarem czynności "
                    "opodatkowanych, oznacz zakup na ekranie „VAT i JPK” (art. 91 ust. 7 "
                    "i 7d ustawy o VAT): jego VAT wejdzie do P_48 miesiąca utraty. Jeśli nie, wybierz "
                    "„Nie odliczam” (`python -m eliczydlo podatki zwiazek-zakupu nie-odliczam --faktura-zakupu ID`): "
                    "VAT zostaje poza P_48, a pozycja znika. Bez decyzji zakup zostaje poza P_48."
                ),
            )
        )
    return tuple(pozycje)


def _pozycje_zw_po_utracie(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[PozycjaSkrzynki, ...]:
    """Faktury z trybem zwolnienia z art. 113, na których sprzedaż wystawiono stawką
    „zw” od dnia utraty zwolnienia (art. 113 ust. 5). Od tego dnia sprzedaż podlega VAT,
    więc faktura wymaga korekty z VAT (art. 106j ust. 1 pkt 1). Program jej nie koryguje."""
    wiersze = uslugi_zwolnienie_vat.zw_po_utracie(cfg, conn, rok)
    if not wiersze:
        return ()
    return (
        PozycjaSkrzynki(
            identyfikator=f"vat-zw-po-utracie:{rok}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul=f"{len(wiersze)} faktur zw po utracie zwolnienia z VAT w {rok} r.",
            zdanie=(
                f"Zwolnienie z VAT straciło moc od {wiersze[0].dzien_utraty.isoformat()} "
                "(art. 113 ust. 5 ustawy o VAT), a poniżej sprzedaż wystawiono stawką „zw”, "
                "czyli bez VAT: "
                + "; ".join(w.zdanie() for w in wiersze)
                + ". Od tej czynności sprzedaż podlega VAT."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="VAT",
            cel_nawigacji="VAT i JPK",
            naprawa=(
                "Program nie wystawi korekty z VAT: `faktury koryguj` zmienia tylko netto i zostawia tryb "
                "zwolniony_113 oraz stawkę „zw” (korekta dziedziczy tryb z korygowanej). Korektę z VAT "
                "(art. 106j ust. 1 pkt 1 ustawy o VAT) trzeba wystawić poza programem; program tej pozycji "
                "sam nie zamyka."
            ),
        ),
    )


#: Dopisek do pozycji SME po terminie. Program zna złożenie tylko z wpisu człowieka (`sme zlozenie`).
_UWAGA_PO_TERMINIE = (
    " Termin minął. Jeśli informacji nie złożono, złóż ją w e-Urzędzie Skarbowym. Jeśli złożono, odnotuj dzień "
    "złożenia (`sme zlozenie` albo ekran SME), a pozycja zniknie."
)


def _pozycja_kasy(identyfikator: str, tytul: str, zdanie: str, naprawa: str) -> PozycjaSkrzynki:
    return PozycjaSkrzynki(
        identyfikator=identyfikator,
        kategoria="Do decyzji",
        waga="Wysoki",
        tytul=tytul,
        zdanie=zdanie,
        termin=None,
        termin_tekst="",
        zrodlo="VAT",
        cel_nawigacji="VAT i JPK",
        naprawa=naprawa,
    )


def _pozycje_kasy_limitu(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> tuple[PozycjaSkrzynki, ...]:
    """Limit zwolnienia z obowiązku prowadzenia kas (DU/2024/1902 § 3 ust. 1 i § 5 ust. 1). Pozycje i ich treść
    liczy `rejestr_vat.raport_kasy.pozycje_limitu`, ta sama funkcja co ostrzeżenie przy zapisie raportu RO."""
    return tuple(
        _pozycja_kasy(p.identyfikator, p.tytul, p.zdanie, p.naprawa)
        for p in rv_raport_kasy.pozycje_limitu(cfg, conn, rok)
    )


def _pozycje_sme(conn: sqlite3.Connection, rok: int, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Zwolnienie SME (art. 113b ustawy o VAT): przekroczenie limitu obrotu UE i informacje
    kwartalne roku, które jeszcze można złożyć. Bez numeru EX nie ma pozycji."""
    zw = uslugi_sme.zwolnienie(conn)
    if zw is None:
        return ()
    pozycje: list[PozycjaSkrzynki] = []
    # Profil bez daty uprzedniego powiadomienia (stary profil): program jej nie zgaduje, więc prosi o nią. Bez niej nie
    # wie, czy są informacje za kwartały przed nadaniem numeru EX (art. 113b ust. 16 ustawy o VAT).
    for numer in uslugi_sme.numery(conn):
        if numer.uprzednie_powiadomienie is None:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"sme-uprzednie-brak:{numer.numer_ex}",
                    kategoria="Do decyzji",
                    waga="Średni",
                    tytul=f"Brak daty uprzedniego powiadomienia dla numeru {numer.numer_ex}",
                    zdanie=(
                        "Bez daty uprzedniego powiadomienia program nie wie, za które kwartały przed nadaniem numeru EX "
                        "składa się informacje kwartalne (art. 113b ust. 16 ustawy o VAT), i ich nie przygotuje."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="VAT",
                    cel_nawigacji="VAT i JPK",
                    naprawa="Wpisz datę poleceniem `sme uprzednie --data RRRR-MM-DD`.",
                )
            )
    # Limit roku bieżącego, tak jak w `zastosuj_zwolnienie`: obrót roku poprzedniego wobec niego. Rok bez
    # limitu w rejestrze nie ma tej pozycji, bo nie ma czego porównać.
    limit = uslugi_sme.limit_roku_znany(rok)
    if limit is not None and uslugi_sme.suma_roku(conn, rok - 1) > limit:
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"sme-utrata:{rok}",
                kategoria="Do decyzji",
                waga="Wysoki",
                tytul=f"Zwolnienie SME nie przysługuje w {rok} r.",
                zdanie=(
                    f"Obrót UE w {rok - 1} r. przekroczył limit {formatuj_kwote(limit)} euro, a zwolnienie "
                    "z art. 113b ustawy o VAT wymaga, by nie przekroczył go ani poprzedni, ani bieżący rok. "
                    "Faktury ze zwolnieniem SME tego roku program nie wystawi."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="VAT",
                cel_nawigacji="VAT i JPK",
                naprawa="Wystawiaj sprzedaż UE z polskim VAT, zgodnie z przepisami, albo wyłącz zwolnienie SME.",
            )
        )
    # Brak kursu EBC waluty w roku bieżącym albo poprzednim: limit jest nieznany, więc faktury SME program nie
    # wystawi (ta sama funkcja co w `zastosuj_zwolnienie`). Pozycja mówi, której faktury brakuje.
    for rok_braku in (rok - 1, rok):
        braki = uslugi_sme.braki_roku(conn, rok_braku)
        if braki:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"sme-brak-kursu:{rok_braku}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul=f"Brak kursu EBC walut w {rok_braku} r.",
                    zdanie=(
                        "Sprzedaż w walucie bez kursu EBC wypada z obrotu UE, więc limit 100 000 euro jest nieznany "
                        f"i faktur SME program nie wystawi. Brak kursu: {', '.join(braki)}."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="VAT",
                    cel_nawigacji="VAT i JPK",
                    naprawa="Wpisz kurs EBC tej waluty poleceniem `sme kurs-waluty` albo na ekranie SME.",
                )
            )
    # Przekroczenie roku poprzedniego pokazuje się, dopóki termin 15 dni roboczych (art. 113b ust. 17) wypada
    # w bieżącym roku albo później. Rok bez limitu w rejestrze nie ma przekroczeń (`przekroczenie` daje `None`).
    for rok_przekroczenia in (rok - 1, rok):
        przekroczenie = uslugi_sme.przekroczenie(conn, rok_przekroczenia)
        if przekroczenie is None:
            continue
        termin = uslugi_sme.termin_przekroczenia(przekroczenie.sprzedaz.dzien)
        if termin.year < rok:
            continue
        kwartal_przekroczenia = _kwartal_daty(przekroczenie.sprzedaz.dzien)
        if uslugi_sme.informacja_zlozona(conn, rok=rok_przekroczenia, kwartal=kwartal_przekroczenia) is not None:
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"sme-przekroczenie:{rok_przekroczenia}",
                kategoria="Terminy",
                waga="Wysoki",
                tytul=f"Obrót UE przekroczył 100 000 euro w {rok_przekroczenia} r.",
                zdanie=(
                    f"Faktura {przekroczenie.sprzedaz.numer} z dnia "
                    f"{przekroczenie.sprzedaz.dzien.strftime('%d.%m.%Y')} przekroczyła limit: obrót "
                    f"{formatuj_kwote(przekroczenie.suma)} euro. Od tej sprzedaży zwolnienie SME traci moc "
                    "(art. 113a ust. 7 w zw. z art. 113b ust. 1), a informację kwartalną składa się w 15 dni "
                    "roboczych od dnia przekroczenia (art. 113b ust. 17)."
                    + (_UWAGA_PO_TERMINIE if termin < dzisiaj else "")
                ),
                termin=termin,
                termin_tekst=termin.strftime("%d.%m.%Y"),
                zrodlo="VAT",
                cel_nawigacji="VAT i JPK",
                naprawa=(
                    f"sme informacja --rok {rok_przekroczenia} --kwartal {kwartal_przekroczenia}"
                ),
            )
        )

    # Informacja kwartalna za kwartał roku poprzedniego (IV kwartał wypada w styczniu) i za kwartały bieżącego
    # roku. Pokazuje się od końca kwartału do końca roku jej terminu, także gdy Skrzynka liczona jest za rok
    # kwartału (IV kwartał 2026 ma termin 31.01.2027 i w styczniu 2027 jest dalej do złożenia). Po terminie
    # zostaje jako przeterminowana, do końca roku terminu. Informacja złożona i odnotowana przez człowieka
    # (`sme zlozenie`) znika ze Skrzynki.
    for rok_kwartalu in (rok - 1, rok):
        for kwartal in (1, 2, 3, 4):
            poczatek, koniec = uslugi_sme.granice_kwartalu(rok_kwartalu, kwartal)
            # Informacja jest za kwartał, w którym korzystano ze zwolnienia w jakimkolwiek państwie (ust. 14). Kwartał
            # przed nadaniem numeru po uprzednim powiadomieniu też (ust. 16), z terminem kwartału nadania.
            korzystano = uslugi_sme.korzystano_w_kwartale(conn, rok=rok_kwartalu, kwartal=kwartal)
            termin_przed = None if korzystano else uslugi_sme.termin_przed_nadaniem(conn, rok=rok_kwartalu, kwartal=kwartal)
            if not korzystano and termin_przed is None:
                continue
            if termin_przed is not None:
                termin_kw = termin_przed
            else:
                termin_kw = uslugi_sme.termin_informacji_kwartalnej(rok_kwartalu, kwartal)
            if koniec >= dzisiaj or termin_kw.year < rok:
                continue
            if uslugi_sme.informacja_zlozona(conn, rok=rok_kwartalu, kwartal=kwartal) is not None:
                continue
            przeterminowana = termin_kw < dzisiaj
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"sme-informacja:{rok_kwartalu}-K{kwartal}",
                    kategoria="Terminy",
                    waga="Wysoki" if przeterminowana else "Średni",
                    tytul=(
                        f"Informacja kwartalna SME za {kwartal}. kwartał {rok_kwartalu} r."
                        if korzystano
                        else f"Informacja kwartalna SME za {kwartal}. kwartał {rok_kwartalu} r. (przed nadaniem numeru EX)"
                    ),
                    zdanie=(
                        (
                            "Składa się ją przez e-Urząd Skarbowy z obrotami per państwo (art. 113b ust. 14 i 15). "
                            "Termin to ostatni dzień miesiąca po kwartale; gdy wypada w sobotę albo dzień wolny, "
                            "upływa tego dnia, bez przesunięcia (art. 113b ust. 14 pkt 1)."
                        )
                        if korzystano
                        else (
                            "Kwartał od uprzedniego powiadomienia do nadania numeru EX. Składa się go razem z informacją "
                            "za kwartał nadania numeru, w jego terminie (art. 113b ust. 16 ustawy o VAT)."
                        )
                    )
                    + (_UWAGA_PO_TERMINIE if przeterminowana else ""),
                    termin=termin_kw,
                    termin_tekst=termin_kw.strftime("%d.%m.%Y"),
                    zrodlo="VAT",
                    cel_nawigacji="VAT i JPK",
                    naprawa=f"sme informacja --rok {rok_kwartalu} --kwartal {kwartal}",
                )
            )
    return tuple(pozycje)


def _kwartal_daty(dzien: date) -> int:
    return (dzien.month - 1) // 3 + 1


def _pozycje_call_off(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Wysyłki do magazynu call-off, których termin przejęcia minął bez przejęcia. Od dnia następnego
    towar jest WDT z art. 13 ust. 3 (art. 13l), więc trzeba go rozliczyć przed JPK za ten okres."""
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"call-off-po-terminie:{w.id}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul=f"Magazyn call-off do {w.nr_vat_nabywcy}: termin przejęcia minął",
            zdanie=(
                f"Nabywca nie przejął towaru z magazynu do {w.termin.isoformat()} (art. 13i ustawy o VAT). "
                f"Od {w.konwersja.isoformat()} pozostała wartość wysyłki jest WDT z art. 13 ust. 3 (art. 13l): "
                f"{w.pozostalo} zł."
            ),
            termin=w.konwersja,
            termin_tekst=w.konwersja.strftime("%d.%m.%Y"),
            zrodlo="VAT",
            cel_nawigacji="VAT i JPK",
            naprawa=(
                f"Jeśli towar wrócił albo warunki ustąły, wpisz to z datą w terminie: `rejestr-vat call-off powrot` "
                "albo `rejestr-vat call-off ustanie`, z `--wartosc` przy części towaru. Resztę rozlicz poleceniem "
                f"`rejestr-vat call-off rozlicz --id {w.id}`: powstanie dokument WEW z WDT. Bez tego JPK i VAT-UE "
                "za ten okres nie powstaną."
            ),
        )
        for w in rv_przemieszczenia.przeterminowane(conn, dzisiaj)
    )


def _pozycje_limitu_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Licznik limitu zwolnienia podmiotowego z VAT (art. 113) — jedna
    pozycja albo nic. Nic ma trzy powody: czynny podatnik VAT bez utraty
    w roku, poziom „cisza" (pod progiem ostrzeżenia licznik nie jest
    jeszcze decyzją, tylko ciekawostką) i odmowa stawek roku
    (`podatki.brak_stawek_dla_roku` płynie do `bledy_zrodel` jak każda inna
    awaria źródła — skrzynka nie przerywa liczenia pozostałych).
    Gdy sprzedaż roku POPRZEDNIEGO już przekroczyła limit, licznik zwraca
    `UtrataPrawaWRoku` i pozycja mówi wprost: w tym roku zwolnienie nie
    przysługuje. Gdy zwolnienie straciło moc W roku, pozycja wskazuje czynność,
    która przekroczyła limit; gdy nie wiadomo, czym firma była w tym dniu,
    pozycja mówi to wprost."""
    licznik = uslugi_zwolnienie_vat.licznik(cfg, conn, rok=rok, dzisiaj=dzisiaj)
    if licznik is None:
        return ()
    if isinstance(licznik, uslugi_zwolnienie_vat.UtrataPrawaWRoku):
        return (
            PozycjaSkrzynki(
                identyfikator=f"vat-utrata:{licznik.rok}",
                kategoria="Do decyzji",
                waga="Wysoki",
                tytul=f"W {licznik.rok} r. zwolnienie z VAT nie przysługuje",
                zdanie=(
                    _WARUNEK_REJESTRU
                    + licznik.zdanie_naruszenia()
                    + f". Prawo do zwolnienia utracono w {licznik.rok_utraty} "
                    "r. (art. 113 ust. 5), a art. 113 ust. 1 liczy sprzedaż "
                    "osobno w poprzednim i osobno w bieżącym roku podatkowym, "
                    f"więc w {licznik.rok} r. zwolnienie nie przysługuje: ceny "
                    "i faktury z naliczonym VAT. Ponowne skorzystanie ze "
                    "zwolnienia jest możliwe najwcześniej od 1 stycznia "
                    f"{licznik.najwczesniejszy_powrot} r. (art. 113 ust. 11)."
                    + _wzmianka_o_przemieszczeniu(licznik.rok_utraty)
                ),
                termin=None,
                termin_tekst="",
                zrodlo="VAT",
                cel_nawigacji="VAT i JPK",
                naprawa=(
                    "Jeżeli po wyłączeniach z art. 113 ust. 2 limit nadal jest "
                    "przekroczony, naliczaj VAT w cenach i fakturach, zgłaszaj "
                    "sprzedaż w JPK_V7M jako czynny podatnik i złóż "
                    "aktualizację VAT-R (art. 96 ust. 5 pkt 2), jeśli nie "
                    "została złożona przed dniem utraty prawa."
                ),
            ),
        )
    if isinstance(licznik, uslugi_zwolnienie_vat.NieustalonaUtrata):
        spolka = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
        dzien = licznik.przekroczenie.data
        rada = uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=dzien, ostatni=dzien) if spolka else ""
        return (
            _pozycja_nieustalona(
                rok,
                licznik,
                spolka=spolka,
                status_w_configu=not cfg.status_vat_do_uzupelnienia,
                rada_spolki=rada,
            ),
        )
    if licznik.utrata is not None:
        return (
            _pozycja_utraty_w_roku(
                licznik,
                licznik.utrata,
                spolka=uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg),
            ),
        )
    if licznik.poziom == "cisza":
        return ()
    tytul = f"Sprzedaż roku {rok} {uslugi_zwolnienie_vat.poziom_tekstem(licznik.poziom)}"
    if licznik.poziom == "ostrzezenie":
        zdanie = (
            f"{licznik.zdanie_naruszenia()}; próg ostrzeżenia "
            f"{_PROG_OSTRZEZENIA_PROCENT}%. Jedna większa faktura może zużyć "
            "resztę limitu, a od czynności, którą przekroczono limit, zwolnienie "
            "traci moc (art. 113 ust. 5 ustawy o VAT)."
            + _UWAGA_DO_SUMY_LIMITU
            + _wzmianka_o_przemieszczeniu(licznik.rok)
        )
        naprawa = (
            "Rozważ rezygnację ze zwolnienia (zgłoszenie przed początkiem "
            "miesiąca, art. 113 ust. 4) albo zwolnienie tempa sprzedaży do "
            "końca roku."
        )
    elif licznik.poziom == "alarm":
        zdanie = (
            f"{licznik.zdanie_naruszenia()}; próg alarmu {_PROG_ALARMU_PROCENT}%. "
            "Od czynności, którą przekroczono limit, zwolnienie traci moc "
            "(art. 113 ust. 5), a aktualizację zgłoszenia rejestracyjnego VAT-R "
            "trzeba złożyć PRZED dniem utraty prawa (art. 96 ust. 5 pkt 2)."
            + _UWAGA_DO_SUMY_LIMITU
            + _wzmianka_o_przemieszczeniu(licznik.rok)
        )
        naprawa = (
            "Zrezygnuj ze zwolnienia przed początkiem miesiąca (art. 113 ust. 4) "
            "albo przygotuj aktualizację VAT-R na dzień PRZED dniem przekroczenia "
            "(art. 96 ust. 5 pkt 2)."
        )
    else:
        if licznik.uzycie == licznik.limit:
            # Równość z limitem prawa nie odbiera (ust. 1 zwalnia, gdy
            # sprzedaż limitu NIE przekroczyła), więc pozycja nie orzeka
            # o utracie ani o roku następnym: limit doszedł, kolejna
            # sprzedaż dopiero go przekroczy.
            return (
                PozycjaSkrzynki(
                    identyfikator=f"vat-limit:{rok}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul=(
                        f"Sprzedaż roku {rok} doszła do limitu zwolnienia z VAT"
                    ),
                    zdanie=(
                        _WARUNEK_REJESTRU
                        + licznik.zdanie_naruszenia()
                        + ". Równość z limitem prawa jeszcze nie odbiera "
                        "(art. 113 ust. 1), ale od czynności, którą "
                        "przekroczono limit, zwolnienie traci moc (art. 113 "
                        "ust. 5 ustawy o VAT): kolejna sprzedaż będzie "
                        "tą czynnością."
                        + _wzmianka_o_przemieszczeniu(licznik.rok)
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="VAT",
                    cel_nawigacji="VAT i JPK",
                    naprawa=(
                        "Rozważ rezygnację ze zwolnienia (zgłoszenie przed "
                        "początkiem miesiąca, art. 113 ust. 4) albo "
                        "zwolnienie tempa sprzedaży do końca roku."
                    ),
                ),
            )
        zdanie = (
            _WARUNEK_REJESTRU
            + licznik.zdanie_naruszenia()
            + ". Zwolnienie traci moc od czynności, którą przekroczono "
            "limit (art. 113 ust. 5 ustawy o VAT); aktualizację "
            "zgłoszenia rejestracyjnego VAT-R składa się przed dniem utraty "
            "prawa (art. 96 ust. 5 pkt 2) — złóż ją, jeśli jeszcze tego nie zrobiono."
            + _skutek_na_rok_nastepny(rok)
            + _wzmianka_o_przemieszczeniu(licznik.rok)
        )
        naprawa = (
            "Jeżeli po wyłączeniach z art. 113 ust. 2 limit nadal jest "
            "przekroczony, złóż aktualizację zgłoszenia rejestracyjnego "
            "VAT-R (art. 96 ust. 5 pkt 2) i od dnia przekroczenia naliczaj "
            "VAT w cenach i fakturach."
        )
    return (
        PozycjaSkrzynki(
            identyfikator=f"vat-limit:{rok}",
            kategoria="Do decyzji",
            waga="Wysoki" if licznik.poziom != "ostrzezenie" else "Średni",
            tytul=tytul,
            zdanie=zdanie,
            termin=None,
            termin_tekst="",
            zrodlo="VAT",
            cel_nawigacji="VAT i JPK",
            naprawa=naprawa,
        ),
    )

# --- źródła 12-17: kontrole końca miesiąca ----------------------------------

#: Grudzień 2026 jest ostatnim miesiącem wyjątków „poza KSeF" i decyzji
#: o podatkach na 2027 r.; roku 2027 program jeszcze nie zna (stawki mają
#: własne źródło wyżej). Stała zamiast `dzisiaj.year + 1` w kilku miejscach,
#: bo każda z tych kontrolek jest o KONKRETNE zmiany prawa 2027, nie o
#: „kolejny rok": w grudniu 2027 mają już być cicho. Wyjątkiem są kary z
#: art. 106ni, które wchodzą 1.01.2028 i są pokazane w grudniu 2027
#: (`_pozycja_kar_ksef`).
ROK_ZMIAN_KSEF = 2026

#: Dzień odczytu źródeł dla zdania o karach KSeF — stała, nie dzisiejsza
#: data: pozycja twierdzi „sprawdzono wtedy", więc data musi być DNEM
#: rzeczywistego sprawdzenia, a nie dniem otwarcia okna.
USLUGI_KONTROLE_SPRAWDZONO = date(2026, 12, 21)


def _pozycja_kar_ksef(dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Kary za faktury poza KSeF (art. 106ni ustawy o VAT) wchodzą 1.01.2028
    (`uslugi_kontrole.KSEF_KARY_OD`), więc pozycja jest w grudniu 2027."""
    kary = uslugi_kontrole.stan_prawny_kar_ksef(
        sprawdzono=USLUGI_KONTROLE_SPRAWDZONO
    )
    data_tekst = uslugi_kontrole.KSEF_KARY_OD.strftime("%d.%m.%Y")
    return (
        PozycjaSkrzynki(
            identyfikator=f"kontrola:kary-ksef:{kary.termin.year}",
            kategoria="Terminy",
            waga="Średni",
            tytul=f"Kary za faktury poza KSeF od {data_tekst} r. — sprawdź stan prawny",
            zdanie=kary.zdanie,
            termin=kary.termin,
            termin_tekst=_termin_tekst(kary.termin, dzisiaj),
            zrodlo="KSeF od 2027",
            cel_nawigacji="",
            naprawa=(
                f"Sprawdź Dz.U. przed {data_tekst} r., czy kary z art. 106ni "
                "ustawy o VAT weszły w życie w tym terminie; program "
                "nowelizacji nie śledzi."
            ),
        ),
    )


def _pozycje_zmian_ksef(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Dwie kontrolki pakietu „1.01.2027" (grudzień 2026): koniec wyjątku
    faktur poza KSeF i numer KSeF w tytule przelewu. Stan prawny kar z
    art. 106ni ustawy o VAT (wejście 1.01.2028) jest w `_pozycja_kar_ksef`,
    w grudniu 2027.

    Obie mają termin, obie cytują potwierdzone numery przepisów (art. 145m
    i 108g ustawy o VAT, Dz.U. 2026 poz. 1263) i obie każą sprawdzić Dz.U.
    przed datą: program nowelizacji nie śledzi (reguła twarda 5)."""
    if dzisiaj.month != 12:
        return ()
    if dzisiaj.year == uslugi_kontrole.KSEF_KARY_OD.year - 1:
        return _pozycja_kar_ksef(dzisiaj)
    if dzisiaj.year != ROK_ZMIAN_KSEF:
        return ()
    pozycje: list[PozycjaSkrzynki] = []
    termin_roku = date(dzisiaj.year, 12, 31)
    nowy_rok = date(dzisiaj.year + 1, 1, 1)

    # Kontrola 5: koniec wyjątku „faktury poza KSeF".
    offline = uslugi_kontrole.faktury_offline24(conn, rok=dzisiaj.year)
    pozycje.append(
        PozycjaSkrzynki(
            identyfikator=f"kontrola:offline24-koniec:{dzisiaj.year}",
            kategoria="Terminy",
            waga="Wysoki" if (termin_roku - dzisiaj).days <= DNI_TERMIN_PILNY else "Średni",
            tytul="Koniec wyjątku faktur poza KSeF 31.12.2026 r.",
            zdanie=(
                "Art. 145m ustawy o VAT (Dz.U. 2026 poz. 1263) pozwala "
                "do 31.12.2026 r. wystawiać faktury "
                "elektroniczne lub papierowe, jeżeli łączna wartość "
                "sprzedaży wraz z kwotą podatku udokumentowana TYMI "
                "fakturami wystawionymi w danym miesiącu jest mniejsza "
                "lub równa 10 000 zł; obowiązek KSeF obejmuje fakturę, "
                f"którą tę wartość przekroczono. Od "
                f"{nowy_rok.strftime('%d.%m.%Y')} r. kończy się też "
                "wyjątek z art. 145n ustawy o VAT (od tego dnia faktury "
                "z kas rejestrujących i paragony z NIP wystawiane "
                "podatnikom muszą być ustrukturyzowane). Przed "
                "1.01.2027 sprawdź Dz.U., program nowelizacji nie "
                "śledzi. W tym roku program wystawił "
                f"{offline.wystawiono} faktur w trybie offline24 (poza KSeF w "
                f"chwili wystawienia), z tego {offline.niedoslane} wciąż bez "
                "dosyłki. Limitu 10 000 zł program nie liczy: przepis "
                "liczy tylko sprzedaż udokumentowaną fakturami poza "
                "KSeF, a program wystawia wyłącznie faktury "
                "ustrukturyzowane; faktur wystawionych poza programem "
                "program nie widzi."
            ),
            termin=termin_roku,
            termin_tekst=_termin_tekst(termin_roku, dzisiaj),
            zrodlo="KSeF od 2027",
            cel_nawigacji="Faktury sprzedaży",
            naprawa=(
                "Faktury wystawiaj przez KSeF online; niedosłane offline24 "
                "domyka polecenie python -m eliczydlo ksef dosylka."
            ),
        )
    )

    # Kontrola 11: numer KSeF w tytule przelewu.
    pozycje.append(
        PozycjaSkrzynki(
            identyfikator=f"kontrola:ksef-w-tytule-przelewu:{nowy_rok.year}",
            kategoria="Terminy",
            waga="Średni",
            tytul="Numer KSeF w tytule przelewu od 1.01.2027 r.",
            zdanie=(
                "Art. 108g ustawy o VAT (Dz.U. 2026 poz. 1263) wprowadza "
                "obowiązek podawania numeru KSeF w tytule przelewu za "
                "fakturę z KSeF — płatności od 1.01.2027 r., wyjątek w "
                "art. 108g ust. 4. Program nie generuje plików przelewów: "
                "przy zapłacie faktur zakupu z KSeF dopisz numer KSeF w "
                "tytule samodzielnie, a przed tą datą sprawdź Dz.U. "
                "(program nowelizacji nie śledzi)."
            ),
            termin=nowy_rok,
            termin_tekst=_termin_tekst(nowy_rok, dzisiaj),
            zrodlo="KSeF od 2027",
            cel_nawigacji="Faktury zakupu",
            naprawa=(
                "Od 1.01.2027 r. wpisuj numer KSeF w tytule przelewu za "
                "każdą fakturę zakupu z numerem KSeF."
            ),
        )
    )
    return tuple(pozycje)


def _pozycje_bialej_listy(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Faktury zakupu powyżej 15 000 zł bez potwierdzonego rachunku w
    wykazie MF — ta sama lista co polecenie `kontrahenci do-zaplaty` i
    kafel „Biała lista VAT", po raz pierwszy w skrzynce: zapłata jest
    krokiem nieodwracalnym (koszt przepada), więc ostrzeżenie musi
    przyjść PRZED przelewem (reguła twarda 8), a nie dopiero przy
    rozliczeniu miesiąca."""
    dni_zaw = int(rejestr_regul.wartosc(rejestr_regul.BIALA_LISTA_DNI_ZAW_NR, date.today()))
    pozycje: list[PozycjaSkrzynki] = []
    for f in uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn):
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"kontrola:biala-lista:{f.faktura_zakupu_id}",
                kategoria="Do decyzji",
                waga="Średni",
                tytul=(
                    f"Zapłata {f.opis_brutto} — rachunek dostawcy "
                    "niesprawdzony na białej liście"
                ),
                zdanie=(
                    f"Faktura zakupu {f.numer_faktury} ({f.sprzedawca_nazwa}, "
                    f"NIP {f.sprzedawca_nip}, {f.opis_brutto} brutto, z "
                    f"{f.data_wystawienia}) nie ma potwierdzenia rachunku w "
                    "wykazie MF. "
                    f"{ZDANIE_SKUTKU_SPOZA_WYKAZU} "
                    f"Zawiadomienie ZAW-NR składa się w {dni_zaw} dni od dnia zlecenia "
                    "przelewu, przy pierwszej zapłacie na ten rachunek "
                    "(art. 117ba § 3 pkt 2 Ordynacji podatkowej, na którą "
                    "odsyła art. 22p ust. 4 pkt 1 ustawy o PIT)."
                ),
                termin=None,
                termin_tekst="",
                zrodlo="Biała lista",
                cel_nawigacji="Faktury zakupu",
                naprawa=(
                    "python -m eliczydlo kontrahenci sprawdz-rachunek "
                    f"--nip {f.sprzedawca_nip} --rachunek <numer rachunku "
                    f"z faktury> --faktura {f.faktura_zakupu_id} --kwota "
                    f"{f.brutto}"
                ),
            )
        )
    return tuple(pozycje)


def _pozycje_zaplat_zakupow(
    conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Ostrzeżenia PRZED zapłatą faktur zakupu (usługa
    `uslugi.kontrahenci.ostrzezenia_przed_zaplata_zakupow`): rachunek
    z dokumentu sprzedawcy ma odmowne sprawdzenie w wykazie MF albo różni
    się od rachunków wcześniejszych płatności temu samemu sprzedawcy. Zapłata
    jest krokiem nieodwracalnym (reguła twarda 8), a przelew na cudzy
    rachunek kosztuje pieniądze niezależnie od progu 15 000 zł, więc ta
    karta nie zna progu — próg kosztu z art. 22p ma swoją kartę
    (`_pozycje_bialej_listy`) dla faktury bez POTWIERDZENIA; ta mówi
    wprost, że sprawdzenie dało wynik ODMOWNY albo że rachunek się
    zmienił."""
    pozycje: list[PozycjaSkrzynki] = []
    for o in uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, dzisiaj):
        wspolne = (
            f"Faktura zakupu {o.numer_faktury} ({o.sprzedawca_nazwa}, "
            f"NIP {o.sprzedawca_nip}, {_kwota_z_waluty(o.brutto, o.waluta)} brutto) jest "
            "nieopłacona, a rachunek z jej dokumentu "
            f"{o.rachunek}"
        )
        if o.rodzaj == "spoza_wykazu":
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"kontrola:zaplata-spoza-wykazu:{o.faktura_zakupu_id}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul="Rachunek dostawcy SPOZA wykazem MF",
                    zdanie=(
                        f"{wspolne} NIE jest w wykazie podatników VAT — "
                        "najświeższe sprawdzenie na białej liście dało wynik "
                        "odmowny. Zapłata na rachunek spoza wykazu grozi "
                        "odpowiedzialnością solidarną (art. 117ba § 1 Ordynacji "
                        "podatkowej), a dla faktury sprzed 1.01.2027 także "
                        "brakiem kosztu (art. 22p ust. 1 ustawy o PIT) przy "
                        "transakcji powyżej 15 000 zł. Zapłata może być też "
                        "przelewem na fałszywy "
                        "rachunek. Zapłać dopiero po wyjaśnieniu rachunku z "
                        "dostawcą."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="Zapłaty zakupów",
                    cel_nawigacji="Faktury zakupu",
                    naprawa=(
                        "python -m eliczydlo kontrahenci sprawdz-rachunek "
                        f"--nip {o.sprzedawca_nip} --rachunek {o.rachunek} "
                        f"--faktura {o.faktura_zakupu_id} --kwota {o.brutto}"
                    ),
                )
            )
        else:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"kontrola:zaplata-inny-rachunek:{o.faktura_zakupu_id}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul="Rachunek dostawcy inny niż przy wcześniejszych płatnościach",
                    zdanie=(
                        f"{wspolne} nie jest żadnym z rachunków, na które "
                        f"szły wcześniejsze płatności temu samemu sprzedawcy: {o.rachunek_poprzedni}. Zmiana rachunku "
                        "bywa prawdziwa (nowe konto), ale to także typowy "
                        "sposób oszustwa na faktury. Potwierdź numer z "
                        "dostawcą inną drogą, niż przyszła faktura."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="Zapłaty zakupów",
                    cel_nawigacji="Faktury zakupu",
                    naprawa=(
                        "Potwierdź rachunek z dostawcą, potem sprawdź go "
                        "w wykazie MF: python -m eliczydlo kontrahenci "
                        f"sprawdz-rachunek --nip {o.sprzedawca_nip} "
                        f"--rachunek {o.rachunek} "
                        f"--faktura {o.faktura_zakupu_id} --kwota {o.brutto}"
                    ),
                )
            )
    return tuple(pozycje)


def _pozycje_kursow_zakupu(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Faktura zakupu w walucie obcej, której brakuje kursu NBP (PIT) albo kursu VAT. Odbiór z KSeF zapisuje kurs,
    a gdy NBP nie odpowiedział, faktura zostaje bez niego. KPiR odmawia jej księgowania, dopóki kurs nie wejdzie do
    faktury, więc pozycja blokuje księgę. Zdejmuje ją `kurs uzupelnij`: kurs z NBP albo wpis człowieka z tabelą.

    Kurs VAT brakuje, gdy dzień tabeli VAT różni się od dnia tabeli PIT. Kandydatami są też faktury z zapisanym kursem PIT,
    ale ich karta zależy od `_kurs_zakupu_do_karty`. Kandydatów filtruje publiczne `ksef_widok.potrzebuje_kursu`."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT f.*, EXISTS (SELECT 1 FROM pominiecie_faktury_zakupu AS m WHERE m.faktura_zakupu_id = f.id) AS pominieta "
            "FROM faktura_zakupu AS f "
            "WHERE f.waluta <> 'PLN' AND (f.kurs_nbp IS NULL OR NOT EXISTS ("
            "SELECT 1 FROM rejestr_vat_zakup AS r WHERE r.faktura_zakupu_id = f.id AND r.anulowany_powod IS NULL)) "
            "ORDER BY f.data_wystawienia, f.id"
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    return tuple(
        _pozycja_kursu_zakupu(w)
        for w in wiersze
        if _kurs_zakupu_do_karty(cfg, conn, w) and ksef_widok.potrzebuje_kursu(conn, w)
    )


def _kurs_zakupu_do_karty(cfg: Konfiguracja, conn: sqlite3.Connection, w: sqlite3.Row) -> bool:
    """Brak kursu PIT daje kartę zawsze. Zapisany kurs PIT daje ją tylko fakturze, która nie jest pominięta ani wycofana,
    i gdy podatnik był czynny w dniu obowiązku albo faktura ma VAT z importu usług. Brak XML, z którego nie wiadomo dnia
    wykonania, zostaje kartą: źródło się nie wywraca."""
    if w["kurs_nbp"] is None:
        return True
    if w["pominieta"] or w["anulowano_data"] is not None:
        return False
    if w["podatek_import_pln"] is not None:
        return True
    try:
        wykonanie = rv_model.data_wykonania_zakupu(conn, int(w["id"]))
    except ZakupXmlError:
        return True
    zaplata = date.fromisoformat(w["data_zaplaty"]) if w["data_zaplaty"] else None
    dni = rv_model.dni_kursu_vat_zakupu(date.fromisoformat(w["data_wystawienia"]), wykonanie, zaplata)
    return podatki_profil.status_vat_biezacy(cfg, conn, dni.obowiazek) == "czynny"


def _pozycja_kursu_zakupu(w: sqlite3.Row) -> PozycjaSkrzynki:
    """Karta faktury zakupu bez kursu PIT albo bez kursu VAT. Zdanie i naprawa mówią, którego kursu brakuje."""
    opis = f"Faktura zakupu {w['numer_faktury']} ({w['sprzedawca_nazwa'] or 'bez nazwy'}, {w['brutto']} {w['waluta']})"
    if w["kurs_nbp"] is None:
        tytul = "Faktura w walucie bez kursu NBP"
        zdanie = (
            f"{opis} nie ma kursu NBP: przy odbiorze z KSeF NBP nie odpowiedział. "
            "KPiR nie zaksięguje tej faktury, dopóki kurs nie wejdzie do faktury."
        )
        naprawa = f"python -m eliczydlo kurs uzupelnij --faktura {w['id']} --z-nbp (albo --kurs K --tabela T z tab NBP)"
    else:
        tytul = "Faktura w walucie bez kursu VAT"
        zdanie = (
            f"{opis} ma kurs NBP (PIT), ale nie ma kursu VAT: dzień tabeli VAT różni się od dnia tabeli PIT. "
            "Bez kursu VAT program nie policzy VAT naliczonego w złotych."
        )
        naprawa = (
            f"python -m eliczydlo kurs uzupelnij --faktura {w['id']} --kurs-vat K --tabela-vat T "
            "(kurs z tabeli NBP z dnia obowiązku)"
        )
    return PozycjaSkrzynki(
        identyfikator=f"kurs:zakup-bez-kursu:{w['id']}",
        kategoria="Zablokowane",
        waga="Wysoki",
        tytul=tytul,
        zdanie=zdanie,
        termin=None,
        termin_tekst="",
        zrodlo="KSeF",
        cel_nawigacji="Faktury zakupu",
        naprawa=naprawa,
    )


def _pozycje_kursow_sprzedazy(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Faktura sprzedaży w walucie obcej bez kursu KPiR: usługa okresowa wystawiona przed końcem okresu. Kurs
    NBP z dnia przed końcem okresu wchodzi do faktury po tym dniu (`kurs uzupelnij --sprzedaz`), a dopiero wtedy
    powstaje wpis w KPiR. Do tego czasu pozycja przypomina, że KPiR czeka."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT id, numer, nabywca_nazwa, waluta, brutto FROM faktura_sprzedazy "
            "WHERE waluta <> 'PLN' AND kurs_pit_nbp IS NULL AND seria <> 'ZAL' "
            "AND status IN ('wyslana', 'przyjeta', 'offline') ORDER BY data_wystawienia, id"
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"kurs:sprzedaz-bez-kursu:{w['id']}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul="Faktura sprzedaży w walucie bez kursu KPiR",
            zdanie=(
                f"Faktura sprzedaży {w['numer']} ({w['nabywca_nazwa'] or 'bez nazwy'}, "
                f"{w['brutto']} {w['waluta']}) nie ma kursu KPiR: to usługa okresowa wystawiona przed końcem okresu. "
                "Kurs NBP z dnia przed końcem okresu wpisuje się po tym dniu, a wpis do KPiR powstanie dopiero z kursem."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Faktury sprzedaży",
            cel_nawigacji="Faktury sprzedaży",
            naprawa=(
                f"python -m eliczydlo kurs uzupelnij --sprzedaz --faktura {w['id']} --z-nbp, "
                f"potem python -m eliczydlo faktury dokoncz-ksiegowanie --faktura {w['id']}"
            ),
        )
        for w in wiersze
    )


def _pozycje_srodkow_do_przyjecia(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Zakup powyżej progu art. 22d ust. 1 PIT, oznaczony jako środek trwały,
    bez powiązanego środka i bez decyzji „to nie środek”. Jego koszt w KPiR
    jest zerowy i powstanie odpisami, więc czeka na człowieka. Pozycja zamyka się
    tylko powiązaniem z tą fakturą (`kpir srodek-trwaly przyjmij --faktura-id`)
    albo decyzją „to nie środek”; wartość środka tego nie rozstrzyga."""
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"kontrola:srodek-do-przyjecia:{z.faktura_zakupu_id}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul=f"Środek trwały {z.wartosc:.2f} zł czeka na przyjęcie do ewidencji",
            zdanie=(
                f"Faktura zakupu {z.numer_faktury} "
                f"({z.sprzedawca_nazwa or 'bez nazwy sprzedawcy'}, z {z.data_wystawienia}) "
                "ma w KPiR koszt zerowy, bo netto plus VAT nieodliczony "
                f"{z.wartosc:.2f} zł przekracza 10 000 zł (art. 22d ust. 1 ustawy o PIT). "
                "Koszt powstanie odpisami z ewidencji. Pozycja zamknie się przyjęciem środka "
                "powiązanego z tą fakturą (wartość środka może być wyższa, bo doliczyć "
                "można transport i montaż) albo decyzją, że to nie był środek trwały."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Środki trwałe",
            cel_nawigacji="Środki trwałe",
            naprawa=(
                "python -m eliczydlo kpir srodek-trwaly przyjmij --nazwa <nazwa> --kst <KST> "
                f"--data <RRRR-MM-DD> --wartosc <wartość z dokumentów, nie mniej niż {z.wartosc:.2f}> "
                f"--stawka <ułamek, np. 0.20> --faktura-id {z.faktura_zakupu_id}; "
                f"albo, jeśli to nie środek: python -m eliczydlo kpir srodek-trwaly nie-srodek "
                f"--faktura-id {z.faktura_zakupu_id} --uzasadnienie <powód>"
            ),
        )
        for z in uslugi_kpir.zakupy_bez_przyjetego_srodka(conn)
    )


def _pozycje_wynagrodzenia_platnika_nieujetego(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Wynagrodzenie płatnika od zasiłków (V.02) za DRA, które nie weszło do ksiąg, bo miesiąc był zamknięty
    albo działalność się skończyła (`przyczyna_braku`), a nikt go jeszcze nie oznaczył jako ujęte ręcznie.
    Pozycja zamyka się ujęciem w księgach (`kpir_wpis_id` albo `dekret_id`) albo oznaczeniem
    `zus dra-rca-kedu-ujeto-recznie`. Bez tego wiersz zostaje w bazie, a Skrzynka go nie pokazuje."""
    wiersze = conn.execute(
        "SELECT okres, kwota, przyczyna_braku FROM wynagrodzenie_platnika_dra "
        "WHERE kpir_wpis_id IS NULL AND dekret_id IS NULL AND ujete_recznie_ts IS NULL ORDER BY okres"
    ).fetchall()
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"kontrola:wynagrodzenie-platnika:{okres}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul=f"Wynagrodzenie płatnika {Decimal(kwota):.2f} zł nie jest w księgach",
            zdanie=f"{przyczyna}. Ujmij je ręcznie w księdze, a potem oznacz tę pozycję jako ujętą ręcznie.",
            termin=None,
            termin_tekst="",
            zrodlo="Wynagrodzenie płatnika",
            cel_nawigacji="DRA i RCA płatnika",
            naprawa=f"python -m eliczydlo zus dra-rca-kedu-ujeto-recznie --okres {okres}",
        )
        for okres, kwota, przyczyna in wiersze
    )


def _pozycje_polityki_rowna_podatkowej(
    conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Polityka zapisana z amortyzacją bilansową równą podatkowej, która
    obowiązuje dziś albo później. Taki wiersz powstał przed zakazem z
    migracji 0170 i zostaje w bazie, ale spółka nie może dalej działać na tej
    polityce. Zmiana wchodzi od pierwszego dnia roku obrotowego, więc pozycja
    czeka na decyzję człowieka, a nie na termin."""
    wiersze = conn.execute(
        "SELECT id, obowiazuje_od FROM polityka_rachunkowosci "
        "WHERE amortyzacja_bilansowa = 'rowna_podatkowej' "
        "AND COALESCE(obowiazuje_do, '9999-12-31') >= ?",
        (dzisiaj.isoformat(),),
    ).fetchall()
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"kontrola:polityka-rowna:{w[0]}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul="Polityka: amortyzacja bilansowa równa podatkowej",
            zdanie=(
                f"Polityka od {w[1]} ma amortyzację bilansową równą podatkowej. "
                "Dla spółki kapitałowej ta wartość jest niedozwolona (UoR art. 32 ust. 7 "
                "i 8 pkt 2), a program nie zapisze jej ponownie. Zmiana polityki obowiązuje "
                "od pierwszego dnia roku obrotowego (UoR art. 8 ust. 2), więc uchwała może "
                "zapaść później."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Polityka rachunkowości",
            cel_nawigacji="Księgi",
            naprawa=(
                "python -m eliczydlo ksiegi polityka ustal --od <pierwszy dzień roku obrotowego> "
                "--uchwala-data <RRRR-MM-DD> --uchwala <oznaczenie uchwały> --zalacznik <1|4|5> "
                "--wariant <porownawczy|kalkulacyjny> --odroczony-podatek <ustalany|pominiety> "
                "--amortyzacja-bilansowa wlasna --prog-istotnosci <kwota> "
                "--leasing <podatkowy|bilansowy> --przeplywy <sporzadzany|pominiety>"
            ),
        )
        for w in wiersze
    )


def _poprzedni_okres(okres: str) -> str:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok, miesiac = (rok - 1, 12) if miesiac == 1 else (rok, miesiac - 1)
    return f"{rok:04d}-{miesiac:02d}"


def _vat_ue_do_zlozenia(conn: sqlite3.Connection, za: str) -> str | None:
    """Informacja za `za`, która czeka na złożenie, albo `None`.

    VAT-UE, gdy nic nie jest złożone, a są WDT albo usługi art. 28b. VAT-UEK, gdy złożona informacja przestała
    zgadzać się z rejestrem (korekta WDT, spóźniony dowód wywozu, wycofana dostawa)."""
    if uslugi_vat_ue.zlozona(conn, za):
        return "VAT-UEK" if uslugi_vat_ue.korekta_wymagana(conn, za) else None
    return "VAT-UE" if uslugi_vat_ue.informacja_wymagana(conn, za) else None


def _kwartaly_viu_do_niezlozone(conn: sqlite3.Connection, dzisiaj: date) -> list[tuple[int, int]]:
    """Zakończone kwartały z każdego okresu rejestracji w OSS, za które złożenie VIU-DO nie jest odnotowane. Bez
    zgłoszenia pusta lista. Każdy okres bierze się osobno, bo po ponownej rejestracji ostatni okres nie obejmuje
    kwartałów poprzedniego."""
    kwartaly: set[tuple[int, int]] = set()
    for poczatek, zakonczenie in oss_sprzedaz.okresy(conn):
        # Kwartał wchodzi, gdy zaczyna się przed zakończeniem identyfikacji: sprzedaż w jego pierwszym dniu
        # mogła już iść w OSS. Kwartały po zakończeniu VIU-DO nie obejmuje.
        kwartaly.update(
            (rok, kwartal)
            for rok, kwartal in _zakonczone_kwartaly_od(poczatek, dzisiaj)
            if zakonczenie is None or date(rok, 3 * kwartal - 2, 1) < zakonczenie
        )
    return sorted(
        (rok, kwartal)
        for rok, kwartal in kwartaly
        if not uslugi_zlozenia.czy_zlozono(
            conn, kanal="inny", rodzaj="VIU-DO", okres=oss_sprzedaz.okres_viu_do(rok, kwartal)
        )
    )


def terminy_zapisow(conn: sqlite3.Connection, dzisiaj: date) -> list[terminarz_model.Termin]:
    """Terminy z zapisów podatnika, których nie ma w `terminy_podmiotu`, a które Skrzynka pokazuje jako pozycje:
    VAT-UE za poprzedni miesiąc (`_pozycje_vat_ue`), VIU-DO za kwartał bez złożenia (`_pozycje_oss`) i raty decyzji
    jeszcze nieopłacone (`_pozycje_rat_decyzji`). Warunki są te same co przy pozycjach, z jedną różnicą: data
    decyzji tu nie blokuje raty. Kalendarz pyta o terminy w kilku dniach okresu, a decyzja wpisana między tymi dniami
    zniknęłaby z listy; o racie decyduje więc tylko to, czy jej termin nie minął i czy jest nieopłacona."""
    wynik: list[terminarz_model.Termin] = []
    za = _poprzedni_okres(f"{dzisiaj:%Y-%m}")
    rodzaj = _vat_ue_do_zlozenia(conn, za)
    if rodzaj is not None:
        termin = terminarz_model.termin_vat_ue(za)
        if termin.data >= dzisiaj:
            opis = (
                f"VAT-UE za {za}: informacja podsumowująca (art. 100 ust. 3 ustawy o VAT)"
                if rodzaj == "VAT-UE"
                else f"VAT-UEK za {za}: korekta złożonej informacji (art. 101 ustawy o VAT)"
            )
            wynik.append(replace(termin, opis=opis))
    for rok, kwartal in _kwartaly_viu_do_niezlozone(conn, dzisiaj):
        termin = terminarz_model.termin_viu_do(rok, kwartal)
        if termin.data >= dzisiaj:
            wynik.append(replace(termin, opis=f"VIU-DO za {kwartal}. kwartał {rok} (art. 130c ust. 2 ustawy o VAT)"))
    for decyzja in uslugi_decyzje.lista(conn):
        nazwa = uslugi_decyzje.NAZWY_ZOBOWIAZAN[decyzja.zobowiazanie]
        for rata in decyzja.raty:
            if rata.pozostalo > 0 and rata.termin >= dzisiaj:
                wynik.append(
                    terminarz_model.Termin(
                        data=rata.termin,
                        opis=f"Rata {rata.nr} z {len(decyzja.raty)}: {nazwa} za {decyzja.okres} (decyzja nr {decyzja.id})",
                        data_ustawowa=rata.termin,
                    )
                )
    return wynik


def _pozycje_vat_ue(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """VAT-UE albo VAT-UEK za każdy zakończony miesiąc (przed `okres`) od początku danych w programie, za który
    informacja czeka na złożenie (`_vat_ue_do_zlozenia`). Jedna pozycja na miesiąc: zaległa informacja albo korekta
    sprzed kilku miesięcy nie znika po zmianie miesiąca, bo żaden inny moduł jej nie pokazuje. Termin z terminarza
    (`terminarz.model.termin_vat_ue`)."""
    wynik: list[PozycjaSkrzynki] = []
    start = cfg.data_rozpoczecia.strftime("%Y-%m")
    za = _poprzedni_okres(okres)
    while za >= start:
        rodzaj = _vat_ue_do_zlozenia(conn, za)
        if rodzaj is not None:
            wynik.append(_pozycja_vat_ue(za, rodzaj, dzisiaj))
        za = _poprzedni_okres(za)
    return tuple(wynik)


def _pozycja_vat_ue(za: str, rodzaj: str, dzisiaj: date) -> PozycjaSkrzynki:
    termin = terminarz_model.termin_vat_ue(za).data
    if rodzaj == "VAT-UE":
        tytul = f"VAT-UE za {za} nie złożony"
        zdanie = (
            f"Za {za} są WDT albo usługi art. 28b na rzecz podatnika UE, a informacja "
            "VAT-UE nie jest odnotowana jako złożona (art. 100 ust. 3 ustawy o VAT)."
        )
    else:
        tytul = f"VAT-UEK za {za}: złożona informacja nie zgadza się z rejestrem"
        zdanie = (
            f"Za {za} rejestr VAT ma inne kwoty niż złożona informacja VAT-UE, więc trzeba złożyć korektę "
            "VAT-UEK (art. 101 ustawy o VAT). Zmianę samej pozycji call-off (grupa 4) składa się poza programem "
            "i odnotowuje na ekranie VAT-UE. Najpierw sprawdź, czy złożenie nie zostało odrzucone przez urząd."
        )
    return PozycjaSkrzynki(
        identyfikator=f"vat-ue:{za}",
        kategoria="Do zatwierdzenia",
        waga="Wysoki",
        tytul=tytul,
        zdanie=zdanie,
        termin=termin,
        termin_tekst=_termin_tekst(termin, dzisiaj),
        zrodlo="VAT-UE",
        cel_nawigacji="VAT i JPK",
        naprawa=(
            f"python -m eliczydlo vat-ue generuj --okres {za} --rodzaj {rodzaj}; "
            f"po złożeniu: python -m eliczydlo vat-ue zloz --okres {za} --zlozono RRRR-MM-DD --sha256 <skrót>"
        ),
    )


def _pozycje_oss(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """VIU-DO za zakończone kwartały od zgłoszenia OSS, których złożenia nie odnotowano. Deklaracja
    zerowa też się składa (art. 130c ust. 1), więc brak sprzedaży nie zdejmuje pozycji. Bez
    zgłoszenia nie ma obowiązku VIU-DO, więc nie ma pozycji (art. 130b ust. 1: zgłoszenie jest
    dobrowolne)."""
    pozycje: list[PozycjaSkrzynki] = []
    for rok, kwartal in _kwartaly_viu_do_niezlozone(conn, dzisiaj):
        termin = terminarz_model.termin_viu_do(rok, kwartal).data
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"viu-do:{rok}-K{kwartal}",
                kategoria="Do zatwierdzenia",
                waga="Wysoki",
                tytul=f"VIU-DO za {kwartal}. kwartał {rok} nie złożony",
                zdanie=(
                    f"Deklaracja VIU-DO za {kwartal}. kwartał {rok} nie jest odnotowana jako złożona "
                    "(art. 130c ust. 2 ustawy o VAT)."
                ),
                termin=termin,
                termin_tekst=_termin_tekst(termin, dzisiaj),
                zrodlo="OSS",
                cel_nawigacji="VAT i JPK",
                naprawa=(
                    f"python -m eliczydlo oss deklaracja --rok {rok} --kwartal {kwartal}; "
                    f"po złożeniu: python -m eliczydlo oss zloz --rok {rok} --kwartal {kwartal} "
                    "--zlozono RRRR-MM-DD"
                ),
            )
        )
    return tuple(pozycje)


def _pozycje_ioss(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """VIOSS-DO za zakończone miesiące od zgłoszenia IOSS, których złożenia nie odnotowano. Deklaracja
    zerowa też się składa (art. 138g ust. 1), więc brak sprzedaży nie zdejmuje pozycji. Bez zgłoszenia
    nie ma obowiązku deklaracji IOSS."""
    zgloszenie = oss_sprzedaz.zgloszenie_ioss(conn)
    if zgloszenie is None:
        return ()
    pozycje: list[PozycjaSkrzynki] = []
    for rok, miesiac in _zakonczone_miesiace_od(zgloszenie.data_zgloszenia, dzisiaj):
        # Po miesiącu zakończenia identyfikacji nie ma deklaracji (art. 138g ust. 1): pozycji nie dokładamy.
        if zgloszenie.data_zakonczenia is not None and oss_model.miesiac_po_zakonczeniu(rok, miesiac, zgloszenie.data_zakonczenia):
            continue
        okres = f"{rok:04d}-{miesiac:02d}"
        if uslugi_zlozenia.czy_zlozono(conn, kanal="inny", rodzaj="VIOSS-DO", okres=okres):
            continue
        termin = terminarz_model.termin_ioss(rok, miesiac).data
        brak_wpisow = (
            not oss_sprzedaz.zestawienia_ioss(conn, rok, miesiac)
            and oss_sprzedaz.brak_sprzedazy_ioss(conn, rok, miesiac) is None
        )
        if brak_wpisow:
            # Bez wpisu i bez potwierdzenia program nie składa deklaracji zerowej, więc pozycja mówi, czego brakuje.
            zdanie = (
                f"Za {miesiac:02d}.{rok} nie ma zestawienia sprzedaży IOSS ani potwierdzenia, że jej nie było. "
                "Program nie składa deklaracji zerowej bez jednego z nich (art. 138g ust. 1 ustawy o VAT)."
            )
            naprawa = (
                f"sprzedaż: python -m eliczydlo oss ioss-zestawienie-dodaj --rok {rok} --miesiac {miesiac} "
                "--kraj KOD --stawka S --netto N --waluta EUR; "
                f"brak sprzedaży: python -m eliczydlo oss ioss-brak-sprzedazy --rok {rok} --miesiac {miesiac} "
                "--potwierdzono RRRR-MM-DD"
            )
        else:
            zdanie = (
                f"Deklaracja IOSS za {miesiac:02d}.{rok} nie jest odnotowana jako złożona "
                "(art. 138g ust. 2 ustawy o VAT)."
            )
            naprawa = (
                f"python -m eliczydlo oss ioss-deklaracja --rok {rok} --miesiac {miesiac}; "
                f"po złożeniu: python -m eliczydlo oss ioss-zloz --rok {rok} --miesiac {miesiac} "
                "--zlozono RRRR-MM-DD"
            )
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"ioss:{okres}",
                kategoria="Do zatwierdzenia",
                waga="Wysoki",
                tytul=f"IOSS za {miesiac:02d}.{rok} nie złożony",
                zdanie=zdanie,
                termin=termin,
                termin_tekst=_termin_tekst(termin, dzisiaj),
                zrodlo="OSS",
                cel_nawigacji="VAT i JPK",
                naprawa=naprawa,
            )
        )
    return tuple(pozycje)


def _zakonczone_miesiace_od(od: date, dzisiaj: date) -> list[tuple[int, int]]:
    """Miesiące, które się skończyły przed `dzisiaj`, a ich koniec nie jest przed `od`."""
    wynik: list[tuple[int, int]] = []
    for rok in range(od.year, dzisiaj.year + 1):
        for miesiac in range(1, 13):
            koniec = oss_model.koniec_miesiaca(rok, miesiac)
            if od <= koniec < dzisiaj:
                wynik.append((rok, miesiac))
    return wynik


def _zakonczone_kwartaly_od(od: date, dzisiaj: date) -> list[tuple[int, int]]:
    """Kwartały, które się skończyły przed `dzisiaj` i których koniec nie jest przed `od`."""
    wynik: list[tuple[int, int]] = []
    for rok in range(od.year, dzisiaj.year + 1):
        for kwartal in (1, 2, 3, 4):
            koniec = oss_model.koniec_kwartalu(rok, kwartal)
            if od <= koniec < dzisiaj:
                wynik.append((rok, kwartal))
    return wynik


def _pozycje_korekt_nabywcy(
    conn: sqlite3.Connection, okres: str, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Korekta nabywcy (art. 89b) w okresie: VAT odliczony od faktury zakupu, której nie
    zapłacono w 90 dni od terminu, wraca w JPK tego okresu (K_46). Zapłata późniejsza daje
    ponowne odliczenie w okresie zapłaty (K_47). Pozycja mówi, co weszło do JPK, a program
    nie zatwierdza jej sam. Termin to wysyłka JPK_V7M za `okres`."""
    wiersze = uslugi_korekty_vat.korekty_nabywcy_okresu(conn, okres)
    if not wiersze:
        return ()
    rok, miesiac = (int(okres[:4]), int(okres[5:7]))
    rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    termin = terminarz_model.przesun_na_dzien_roboczy(date(rok, miesiac, 25))
    pozycje: list[PozycjaSkrzynki] = []
    for w in wiersze:
        zmniejsza = "k_46" in w.kwoty
        kwota = w.kwoty.get("k_46") or w.kwoty.get("k_47")
        opis = (
            "VAT odliczony od niezapłaconej faktury zmniejsza odliczenie (art. 89b ust. 1), "
            "bo minęło 90 dni od terminu płatności."
            if zmniejsza
            else "Zapłacono fakturę po 90 dniach od terminu: VAT wraca do odliczenia (art. 89b ust. 4)."
        )
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"korekta-89b:{okres}:{w.dowod_zakupu}",
                kategoria="Do zatwierdzenia",
                waga="Średni",
                tytul=f"Korekta nabywcy art. 89b za {okres}: {w.dowod_zakupu}",
                zdanie=f"{opis} Kwota {kwota} zł idzie do JPK_V7M za {okres}.",
                termin=termin,
                termin_tekst=_termin_tekst(termin, dzisiaj),
                zrodlo="VAT",
                cel_nawigacji="VAT i JPK",
                naprawa="Sprawdź fakturę zakupu i termin płatności; korekta jest w JPK_V7M za ten okres.",
            )
        )
    return tuple(pozycje)


def _pozycje_wyjasnien_korekt(
    conn: sqlite3.Connection, okres: str, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Do wyjaśnienia w korektach VAT okresu: nadwyżka zapłat ponad brutto, faktura korygująca na minus
    i zapłata z XML o innej dacie niż w ewidencji. Nie zmieniają JPK (program ich sam nie wlicza), więc
    człowiek sprawdza zapis i decyduje, czy go poprawić."""
    wyjasnienia = uslugi_korekty_vat.wyjasnienia_okresu(conn, okres)
    if not wyjasnienia:
        return ()
    rok, miesiac = (int(okres[:4]), int(okres[5:7]))
    rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    termin = terminarz_model.przesun_na_dzien_roboczy(date(rok, miesiac, 25))
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"korekta-wyjasnienie:{okres}:{w.rodzaj}:{w.strona}:{w.faktura_id}:{w.kwota}",
            kategoria="Do decyzji",
            waga="Średni",
            tytul=f"Do wyjaśnienia w korektach za {okres}: {w.dowod}",
            zdanie=f"{w.powod}. Kwota {w.kwota} zł nie wchodzi do JPK_V7M za {okres} sama.",
            termin=termin,
            termin_tekst=_termin_tekst(termin, dzisiaj),
            zrodlo="VAT",
            cel_nawigacji="VAT i JPK",
            naprawa="Sprawdź zapłaty i fakturoę w rejestrze VAT; JPK zmieni się dopiero po poprawieniu wpisu.",
        )
        for w in wyjasnienia
    )


def _terminy_vat26(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Termin VAT-26 za każdy pojazd z obowiązkiem informacji (art. 86a ust. 12): 25. dzień miesiąca po
    pierwszym wydatku, przesunięty na dzień roboczy, a nie później niż wysyłanie JPK."""
    return [
        (
            t.termin,
            f"VAT-26 o pojeździe za zakup {t.dowod} (art. 86a ust. 12 ustawy o VAT)",
        )
        for t in uslugi_korekty_vat.terminy_vat26(conn)
    ]
_TYTUL_WYWOZU = {
    "brak_dowodu": "Brak dowodu wywozu",
    "korekta": "Dowód wywozu po terminie",
    "brak_stawki": "Brak stawki krajowej",
    "potwierdzenie_stawki": "Stawka krajowa do potwierdzenia",
}


def _pozycje_wywozu(conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Dostawy WDT i eksportu bez dowodu, z dowodem po terminie albo bez stawki krajowej.

    Termin to termin deklaracji, do którego dowód jeszcze daje 0 % (art. 42 ust. 12 ustawy o VAT).
    """
    return tuple(
        PozycjaSkrzynki(
            identyfikator=(
                f"wywoz:{b.faktura_sprzedazy_id}:{b.rodzaj_pozycji}"
                if b.numer_przemieszczenia is None
                else f"wywoz:{b.numer_przemieszczenia}:{b.rodzaj_pozycji}"
            )
            + ("" if b.okres_stawki_krajowej is None else f":{b.okres_stawki_krajowej}"),
            kategoria="Do zatwierdzenia",
            waga="Wysoki",
            tytul=_TYTUL_WYWOZU[b.rodzaj_pozycji],
            zdanie=b.komunikat,
            termin=b.termin,
            termin_tekst=_termin_tekst(b.termin, dzisiaj) if b.termin is not None else "",
            zrodlo="JPK",
            cel_nawigacji="VAT i JPK",
            naprawa=b.naprawa,
        )
        for b in (
            *rv_nabycie.brakujace_wywozu(conn, dzisiaj),
            *rv_nabycie.brakujace_wywozu_przemieszczen(conn, dzisiaj),
        )
        if not _korekta_wywozu_zlozona(conn, b)
    ) + _pozycje_korekt_ewidencji_wdt(conn)


def _vat_ue_zlozona_po_wpisie(conn: sqlite3.Connection, okres: str, wpis: str) -> bool:
    """Czy informacja VAT-UE za `okres` ma złożenie, które nie jest odrzucone i jest późniejsze niż wpis dowodu."""
    return any(
        _zlozono_po_wpisie(str(zlozono), wpis)
        for (zlozono,) in conn.execute(
            "SELECT z.zlozono FROM vat_ue_informacja AS i JOIN zlozenie AS z ON z.id = i.zlozenie_id "
            "WHERE i.okres = ? AND z.status <> 'odrzucone'",
            (okres,),
        ).fetchall()
    )


def _korekta_wywozu_zlozona(conn: sqlite3.Connection, b: rv_nabycie.BrakWywozu) -> bool:
    """Czy korekta wywozu jest już w urzędzie. Pozycja `korekta` znika, gdy po wpisie dowodu złożono JPK za okres
    pliku, który ją niesie, a przy VAT-UE także VAT-UE za miesiąc powstania obowiązku. Korekta eksportu wykonywana
    ręcznie znika dopiero przy złożeniu JPK za ten okres, które nie jest pierwszym złożeniem za ten okres. Bez wpisu
    dowodu w dzienniku pozycja zostaje: program nie wie, czy plik go niesie."""
    if b.rodzaj_pozycji != "korekta" or b.okres_korekty is None or b.chwila_wpisu_dowodu is None:
        return False
    wpis = b.chwila_wpisu_dowodu
    zlozenia = [
        str(zlozono)
        for (zlozono,) in conn.execute(
            f"SELECT zlozono FROM v_zlozenie WHERE ({zlozenia_model.WARUNEK_JPK} OR {zlozenia_model.WARUNEK_JPK_V7K}) "
            "AND okres = ? AND status <> 'odrzucone' ORDER BY zlozono",
            (b.okres_korekty,),
        ).fetchall()
    ]
    kandydaci = zlozenia[1:] if b.kolejne_zlozenie else zlozenia
    if not any(_zlozono_po_wpisie(z, wpis) for z in kandydaci):
        return False
    return not b.vat_ue or _vat_ue_zlozona_po_wpisie(conn, b.okres_korekty, wpis)


def _zlozono_po_wpisie(zlozono: str, wpis: str) -> bool:
    """Czy złożenie jest późniejsze niż chwila `wpis`. Wysyłka programu ma chwilę w UTC, więc porównuje się chwile, także
    tego samego dnia. Wpis ręczny ma dzień albo dzień z godziną bez strefy, więc liczy się dopiero dzień po wpisie dowodu."""
    if not zlozono.endswith("Z"):
        return date.fromisoformat(zlozono[:10]) > dzien_w_polsce(wpis)
    return datetime.fromisoformat(zlozono) > datetime.fromisoformat(wpis)


def _korekta_ewidencji_zlozona(conn: sqlite3.Connection, korekta: rv_nabycie.KorektaEwidencjiWdt) -> bool:
    """Czy po wpisie dowodu do programu złożono JPK_V7K za miesiąc obowiązku, czyli czy korekta ewidencji już poszła do urzędu.
    Plik niesie ewidencję tylko swojego miesiąca, więc złożenie za inny miesiąc kwartału nic tu nie zamyka. Porównanie
    idzie z chwilą WPISU dowodu w dzienniku, nie z datą otrzymania: plik wysłany po otrzymaniu, ale przed wpisem, dowodu nie
    niesie. Złożenie wpisane ręcznie z dniem wpisu dowodu nie zamyka pozycji, bo program nie wie, co było pierwsze.
    Bez wpisu w dzienniku pozycja zostaje."""
    wpis = rv_nabycie.chwila_wpisu_dowodu_przemieszczenia(conn, korekta.dowod_sprzedazy)
    if wpis is None:
        return False
    wiersze = conn.execute(
        f"SELECT zlozono FROM v_zlozenie WHERE ({zlozenia_model.WARUNEK_JPK_V7K}) AND okres = ? "
        "AND status <> 'odrzucone'",
        (korekta.okres,),
    ).fetchall()
    return any(_zlozono_po_wpisie(str(zlozono), wpis) for (zlozono,) in wiersze)


def _pozycje_korekt_ewidencji_wdt(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Kwartalnik: WDT z przemieszczenia, dowód po terminie ewidencji za miesiąc obowiązku, przed terminem deklaracji
    kwartału. Pozycja jak korekta faktury z `brakujace_wywozu`; znika po złożeniu JPK_V7K za ten miesiąc po dowodzie."""
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"korekta-ewidencji-wdt:{k.okres}:{k.dowod_sprzedazy}",
            kategoria="Do zatwierdzenia",
            waga="Wysoki",
            tytul=f"Korekta ewidencji JPK_V7K za {k.okres}: {k.dowod_sprzedazy}",
            zdanie=(
                f"WDT {k.dowod_sprzedazy} ({k.wartosc} zł) z {k.okres}: dowód wywozu przyszedł po terminie ewidencji "
                f"za {k.okres}, a przed terminem deklaracji kwartału. Kwota {k.wartosc} zł wchodzi do JPK_V7K za "
                f"{k.okres} korektą."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="JPK",
            cel_nawigacji="VAT i JPK",
            naprawa=(
                f"złóż korektę JPK_V7K za {k.okres} (jeśli plik już poszedł); złóż VAT-UE za {k.okres}, "
                f"a jeśli była już złożona, korektę VAT-UEK za {k.okres}"
            ),
        )
        for k in rv_nabycie.korekty_ewidencji_wdt(conn)
        if not _korekta_ewidencji_zlozona(conn, k)
    )


def _pozycje_ulgi_90_dni(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Rozrachunki ksiąg niezapłacone 90 dni po terminie — kontrolka 12
    (dłużnik: zobowiązanie) i 13 (wierzyciel: należność).

    Zawsze `Do decyzji`, nigdy „zrób to": obie ulgi mają wyjątki
    (podmioty powiązane, decyzje doradcy), których program nie
    rozstrzyga. Tor KPiR nie ma pozycji, bo jego faktury nie mają pola
    terminu płatności — program nie liczy 90 dni z domysłu."""
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    # Ulga z art. 18f CIT liczy się z kandydatów cit (ta sama lista co CLI i ekran CIT). Spółka na ryczałcie
    # od dochodów spółek nie ma tej ulgi w zeznaniu (art. 18aa), więc dla niej CIT nie jest pozycją.
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=dzisiaj)
    ryczalt = profil is not None and profil.status_podatnika == "ryczalt"
    kandydaci = (
        {}
        if ryczalt
        else {k.rozrachunek_id: k for k in uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=dzisiaj)}
    )
    return tuple(_pozycja_ulgi_cit(k, dzisiaj) for k in kandydaci.values())


def _pozycje_vat_90_dni(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Fakt VAT (art. 89a i 89b) dla każdego otwartego rozrachunku niezapłaconego 90 dni po terminie. Osobne źródło:
    ulga CIT ma własne warunki (`_pozycje_ulgi_90_dni`) i może zawieść bez utraty tego faktu. Tor KPiR nie ma rozrachunków."""
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    return tuple(
        _pozycja_vat_90(r, dzisiaj)
        for r in uslugi_kontrole.rozrachunki_po_terminie(conn, dzisiaj)
        if _vat_moze_byc_skorygowany(cfg, conn, r.termin, dzisiaj)
    )


def _vat_moze_byc_skorygowany(cfg: Konfiguracja, conn: sqlite3.Connection, termin: date, dzisiaj: date) -> bool:
    """Korekta VAT dotyczy podatnika czynnego (art. 89a i 89b). Status liczy się w dniu terminu i dziś: gdy w obu dniach
    jest zwolniony albo niezarejestrowany, faktu VAT nie ma. Nieustalony zostaje, bo program nie wie, kim podmiot był."""
    statusy = {
        podatki_profil.status_vat_biezacy(cfg, conn, termin),
        podatki_profil.status_vat_biezacy(cfg, conn, dzisiaj),
    }
    return not statusy <= {"zwolniony", "niezarejestrowany"}


def _pozycja_ulgi_cit(k: uslugi_cit.KandydatZlegoDlugu, dzisiaj: date) -> PozycjaSkrzynki:
    """Ulga z art. 18f CIT czekająca na wpis człowieka. Etap `dzien_90`: zwiększenie albo obniżenie podstawy
    już teraz (zeznanie i zaliczki). Etap `rozliczenie`: po wpłacie korekta odwrotna za rok wpłaty."""
    dluznik = k.rodzaj == "zobowiazanie"
    wspolne = (
        f"{k.opis or 'rozrachunek'} ({k.pozostalo} zł, kontrahent "
        f"NIP {k.kontrahent_nip}) jest niezapłacone {(dzisiaj - k.termin).days} dni po "
        f"terminie ({k.termin.isoformat()})."
    )
    if k.etap == "dzien_90":
        if dluznik:
            zdanie = (
                f"{wspolne} Po 90 dniach od terminu zwiększasz "
                "podstawę opodatkowania w zeznaniu (art. 18f ust. 1 pkt 2 "
                "ustawy o CIT) i w zaliczkach (art. 25 ust. 19 pkt 2), a odliczony "
                "VAT podlega korekcie (art. 89b ustawy o VAT). "
                "Wyjątki (np. podmioty powiązane) i decyzja — po "
                "stronie właściciela."
            )
            naprawa = (
                "Wpisz korektę na ekranie CIT („Ulga na złe długi”) "
                "albo poleceniem `cit zle-dlugi ujmij`, gdy warunki "
                "się potwierdzają; wyjątek możesz też udokumentować. "
                "Korektę VAT pokaż w deklaracji za miesiąc, w którym "
                "uporał się 90. dzień od terminu płatności (art. 89b ustawy o VAT)."
            )
        else:
            zdanie = (
                f"{wspolne} Po 90 dniach możesz obniżyć podstawę "
                "opodatkowania (art. 18f ust. 1 pkt 1 ustawy o CIT, w zaliczkach "
                "art. 25 ust. 19 pkt 1) i skorygować podatek należny o VAT od "
                "wierzytelności (art. 89a ustawy o VAT). Od "
                "1.01.2027 r. dochodzi art. 89a ust. 3a (Dz.U. "
                "2026 poz. 1270): mały podatnik rozliczający się "
                "metodą kasową skoryguje nie wcześniej niż w "
                "rozliczeniu za okres, w którym powstał "
                "obowiązek podatkowy; zasada 90 dni się nie "
                "zmienia. Warunki ulgi sprawdź z doradcą "
                "podatkowym."
            )
            naprawa = (
                "Skoryguj podatek należny i przychód albo "
                "podstawę opodatkowania dopiero po decyzji z "
                "doradcą podatkowym; program pokazuje fakt "
                "niezapłacenia, nie rekomendację."
            )
    else:
        if dluznik:
            zdanie = (
                f"{k.opis or 'rozrachunek'} zostało zapłacone po ujęciu ulgi. Po zapłacie zobowiązania podstawę zmniejsza się "
                "w zeznaniu za rok zapłaty (art. 18f ust. 8 ustawy o CIT), a w zaliczkach art. 25 ust. 24."
            )
        else:
            zdanie = (
                f"{k.opis or 'rozrachunek'} zostało uregulowane po ujęciu ulgi. Po uregulowaniu wierzytelności podstawę zwiększa się "
                "w zeznaniu za rok uregulowania (art. 18f ust. 7 ustawy o CIT), a w zaliczkach art. 25 ust. 23."
            )
        naprawa = "Wpisz korektę odwrotną poleceniem `cit zle-dlugi ujmij` dla wpłaty po 90. dniu."
    return PozycjaSkrzynki(
        identyfikator=f"kontrola:{'dluznik' if dluznik else 'wierzyciel'}-90:{k.rozrachunek_id}",
        kategoria="Do decyzji",
        waga="Wysoki" if dluznik else "Średni",
        tytul=(
            "Zobowiązanie niezapłacone 90 dni po terminie"
            if dluznik
            else "Należność niezapłacona 90 dni po terminie"
        ),
        zdanie=zdanie,
        termin=None,
        termin_tekst="",
        zrodlo="Ulga 90 dni",
        cel_nawigacji="Księgi",
        naprawa=naprawa,
    )


def _pozycja_vat_90(r: ksiegi_rozrachunki.Rozrachunek, dzisiaj: date) -> PozycjaSkrzynki:
    """Korekta VAT od rozrachunku niezapłaconego 90 dni po terminie (art. 89b dla długu, art. 89a dla należności)."""
    dluznik = r.rodzaj == "zobowiazanie"
    dni = r.dni_po_terminie(dzisiaj)
    return PozycjaSkrzynki(
        identyfikator=f"kontrola:vat-{'dluznik' if dluznik else 'wierzyciel'}-90:{r.id}",
        kategoria="Do decyzji",
        waga="Wysoki" if dluznik else "Średni",
        tytul="Korekta VAT: rozrachunek niezapłacony 90 dni po terminie",
        zdanie=(
            f"{r.opis or 'rozrachunek'} ({r.pozostalo} zł, kontrahent NIP {r.kontrahent_nip}) jest niezapłacone "
            f"{dni} dni po terminie ({r.termin.isoformat()}). "
            + (
                "Jeśli VAT odliczono albo wykazano, podlega korekcie (art. 89b ustawy o VAT)."
                if dluznik
                else "Jeśli VAT wykazano w podatku należnym, możesz go skorygować o VAT od wierzytelności (art. 89a ustawy o VAT)."
            )
        ),
        termin=None,
        termin_tekst="",
        zrodlo="Ulga 90 dni",
        cel_nawigacji="Księgi",
        naprawa=(
            "Korektę VAT pokaż w deklaracji za miesiąc, w którym upłynął 90. dzień od terminu płatności."
        ),
    )


def _pozycje_progu_skali(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Zbliżanie do progu skali podatkowej — kontrolka 14.

    Pozycja jest TYLKO z faktami: dochód narastająco, próg z rejestru
    reguł, ile zostało. Progi powiadomienia (80 i 95 procent) to decyzja
    programu, nie przepis — i pozycja to mówi wprost. Prognozy miesiąca
    przekroczenia program NIE liczy: wymagałaby założenia o przyszłych
    dochodach, a to jest otwarta decyzja właściciela (reguła twarda 5)."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    try:
        prog = uslugi_kontrole.prog_skali(
            conn,
            dzisiaj=dzisiaj,
            miesiac_startowy=_okres_z_daty(cfg.data_rozpoczecia),
            od_dzialalnosci=cfg.data_rozpoczecia,
            data_zakonczenia=uslugi_zaleglosci.koniec_podmiotu(cfg, conn),
        )
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        # Bez profilu nie wiadomo, czy próg skali dotyczy firmy. Pozycja mówi to
        # wprost, zamiast znikać z listy.
        return (
            PozycjaSkrzynki(
                identyfikator=f"kontrola:prog-skali:{dzisiaj.year}",
                kategoria="Zablokowane",
                waga="Wysoki",
                tytul="Próg skali: brak profilu podatkowego",
                zdanie=f"Bez profilu podatkowego program nie ocenia progu skali. {blad}",
                termin=None,
                termin_tekst="",
                zrodlo="Próg skali",
                cel_nawigacji="Ustawienia firmy",
                naprawa=(
                    "Załóż profil podatkowy firmy w oknie „Kartoteki > Profile "
                    "podatkowe”, na stronie /profile-podatkowe albo poleceniem "
                    "`python -m eliczydlo podatki profil zapisz`."
                ),
            ),
        )
    if prog is None:
        return ()
    stan = uslugi_kontrole.stan_progu_skali(prog.dochod_po_stracie_narastajaco, prog.prog)
    if stan == "brak":
        return ()
    kwoty = (
        f"Dochód narastająco po odliczeniu straty {prog.dochod_po_stracie_narastajaco} zł, próg skali "
        f"{prog.prog} zł (art. 27 ust. 1 ustawy o PIT, wartość z rejestru "
        f"reguł): do progu zostało {prog.pozostalo} zł. Progi powiadomienia "
        "(80 i 95 procent) to decyzja programu, nie przepis."
    )
    stawka_ii = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_II, dzisiaj)
    stawka_ii_procent = f"{(stawka_ii * 100).normalize():f}"
    if stan == "przekroczony" and prog.miesiac_przekroczenia is not None:
        m = prog.miesiac_przekroczenia
        tytul = "Próg skali podatkowej przekroczony"
        zdanie = (
            f"{kwoty} Próg przekroczony w {m[5:7]}.{m[:4]} r.: w zaliczce "
            "za ten miesiąc i w zeznaniu rocznym nadwyżka ponad "
            f"{prog.prog} zł liczy się stawką {stawka_ii_procent} procent "
            "(art. 27 ust. 1 ustawy o PIT). Program nie prognozuje "
            "miesiąca przekroczenia."
        )
    else:
        tytul = "Zbliżanie do progu skali podatkowej"
        zdanie = f"{kwoty} Program nie prognozuje miesiąca przekroczenia."
    return (
        PozycjaSkrzynki(
            identyfikator=f"kontrola:prog-skali:{dzisiaj.year}",
            kategoria="Do decyzji",
            waga="Wysoki" if stan in ("pilne", "przekroczony") else "Średni",
            tytul=tytul,
            zdanie=zdanie,
            termin=None,
            termin_tekst="",
            zrodlo="Próg skali",
            cel_nawigacji="Podatki i deklaracje",
            naprawa=(
                "python -m eliczydlo podatki zaliczka --miesiac "
                f"{prog.miesiac} — wyliczenie zaliczki; decyzję (tempo "
                "przychodów, zmiana formy) podejmij z doradcą podatkowym."
            ),
        ),
    )


def _pozycje_formy_opodatkowania(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Termin oświadczenia o formie opodatkowania — kontrolka 17.

    Art. 9a ust. 2 ustawy o PIT liczy termin od miesiąca PIERWSZEGO
    przychodu w roku podatkowym, więc miesiąc ten program czyta z ksiąg
    (`uslugi.kontrole.miesiac_pierwszego_przychodu`); bez przychodu w
    księgach terminu nie da się wyznaczyć i kontrolka milczy (reguła
    twarda 5). Pozycja znika z upływem terminu EFEKTYWNEGO (po
    przesunięciu na dzień roboczy), tak jak liczy terminarz. Spółka nie
    dostaje pozycji — jej decyzją jest kartoteka CIT (źródło niżej)."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    profil = podatki_profil.na_dzien_albo_brak(conn, dzisiaj)
    if profil is not None and profil.forma_opodatkowania == "ryczalt":
        return _pozycja_oswiadczenia_ryczaltu(cfg, conn, dzisiaj)
    miesiac = uslugi_kontrole.miesiac_pierwszego_przychodu(conn, rok=dzisiaj.year)
    if miesiac is None:
        return ()
    ustawowy = uslugi_kontrole.termin_wyboru_formy_opodatkowania(miesiac)
    termin = terminarz_model.przesun_na_dzien_roboczy(ustawowy)
    if termin < dzisiaj:
        return ()
    try:
        forma = podatki_deklaracja.forma_na_dzien(conn, dzisiaj)
    except Exception:
        # Profil nieczytelny to dany przypadek tego podmiotu, nie awaria
        # źródła: bez formy pozycja mówi to samo o terminie, tylko bez
        # zdania „obecna forma".
        forma = ""
    dopisek_formy = f" Obecna forma wg profilu: {forma}." if forma else ""
    miesiac_przychodu = (
        f"{uslugi_kontrole.MIESIAC_DOPELNIK[int(miesiac[5:7]) - 1]} {miesiac[:4]} r."
    )
    if _wyjscie_z_ryczaltu(cfg, conn, dzisiaj.year):
        # Wybór ryczałtu z art. 9 ust. 1 ustawy o ryczałcie obowiązuje w kolejnych latach, dopóki nie
        # złożono rezygnacji (art. 9 ust. 1b), więc termin rezygnacji i wyboru liniowego to ten sam termin.
        tytul = "Termin rezygnacji z ryczałtu albo wyboru formy liniowej (art. 9 ust. 1b ustawy o ryczałcie)"
        podstawa = (
            "Art. 9 ust. 1b ustawy o ryczałcie: wybór ryczałtu obowiązuje także w kolejnych latach, "
            "chyba że rezygnację z ryczałtu albo oświadczenie o wyborze formy liniowej (art. 9a ust. 2 "
            "ustawy o PIT) złoży się w terminie z art. 9 ust. 1 ustawy o ryczałcie: do 20. dnia miesiąca "
            "następującego po miesiącu pierwszego przychodu w roku podatkowym, albo do końca roku, gdy "
            "pierwszy przychód przypada w grudniu. "
        )
        zamkniecie = "Program liczy zaliczki wg formy z profilu, a oświadczenie składa się poza programem."
    else:
        tytul = "Termin oświadczenia o wyborze formy liniowej (art. 30c)"
        podstawa = (
            "Art. 9a ust. 2 ustawy o PIT: oświadczenie o wyborze "
            "opodatkowania na zasadach art. 30c (formy liniowej) "
            "składa się do 20. dnia miesiąca następującego po "
            "miesiącu pierwszego przychodu w roku podatkowym, albo "
            "do końca roku podatkowego, gdy pierwszy przychód "
            "przypada w grudniu; w tym samym terminie można też "
            "zrezygnować z liniowego (art. 9a ust. 2a). "
        )
        zamkniecie = "Program liczy zaliczki wg formy z profilu (skala i liniowy), oświadczeń nie składa."
    return (
        PozycjaSkrzynki(
            identyfikator=f"kontrola:forma-opodatkowania:{ustawowy.year}",
            kategoria="Do decyzji",
            waga="Średni",
            tytul=tytul,
            zdanie=(
                podstawa
                + f"Pierwszy przychód z ksiąg: {miesiac_przychodu}, więc termin ustawowy to "
                + f"{ustawowy.strftime('%d.%m.%Y')}"
                + (
                    f", przesunięty na {termin.strftime('%d.%m.%Y')}, bo "
                    "termin ustawowy przypadał w dzień wolny"
                    if termin != ustawowy
                    else ""
                )
                + f". {zamkniecie}{dopisek_formy}"
            ),
            termin=termin,
            termin_tekst=_termin_tekst(termin, dzisiaj),
            zrodlo="Forma opodatkowania",
            cel_nawigacji="Podatki i deklaracje",
            naprawa=(
                "python -m eliczydlo podatki zaliczka --miesiac "
                f"{_okres_z_daty(dzisiaj)} — wyliczenie w bieżącej formie; "
                "oświadczenie złóż w urzędzie poza programem."
            ),
        ),
    )


def _forma_na_koniec_roku(conn: sqlite3.Connection, rok: int) -> str | None:
    """Forma z profilu na 31 grudnia `rok` albo `None`, gdy profilu nie ma."""
    profil = podatki_profil.na_dzien_albo_brak(conn, date(rok, 12, 31))
    return profil.forma_opodatkowania if profil is not None else None


def _wejscie_na_ryczalt(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> bool:
    """Ryczałt zaczyna obowiązywać w `rok`: profil na 1 stycznia to ryczałt, a na koniec roku
    poprzedniego innej formy albo go nie ma. Wybór z art. 9 ust. 1 ustawy o ryczałcie obowiązuje w
    kolejnych latach (art. 9 ust. 1b), więc w następnych latach na ryczałcie oświadczenia już nie ma."""
    return (
        podatki_profil.forma_na_1_stycznia(conn, rok, cfg.data_rozpoczecia) == "ryczalt"
        and _forma_na_koniec_roku(conn, rok - 1) != "ryczalt"
    )


def _wyjscie_z_ryczaltu(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> bool:
    """Ryczałt kończy się w `rok`: profil na 1 stycznia to inna forma, a na koniec roku poprzedniego
    był ryczałt. Wtedy rezygnacja z ryczałtu i wybór formy liniowej mają ten sam termin."""
    forma = podatki_profil.forma_na_1_stycznia(conn, rok, cfg.data_rozpoczecia)
    return forma is not None and forma != "ryczalt" and _forma_na_koniec_roku(conn, rok - 1) == "ryczalt"


def _pozycja_oswiadczenia_ryczaltu(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Termin oświadczenia o wyborze ryczałtu (art. 9 ust. 1 ustawy o ryczałcie), kontrolka 17 dla
    formy ryczałtu. Pozycja jest tylko w roku, w którym ryczałt zaczyna obowiązywać. Pierwszy
    przychód czyta się z ewidencji ryczałtu; bez przychodu w roku termin nie istnieje i pozycji nie
    ma (reguła twarda 5)."""
    if not _wejscie_na_ryczalt(cfg, conn, dzisiaj.year):
        return ()
    miesiac = uslugi_ryczalt.miesiac_pierwszego_przychodu(conn, rok=dzisiaj.year)
    if miesiac is None:
        return ()
    ustawowy = podatki_ryczalt.termin_oswiadczenia_o_ryczalcie(miesiac)
    termin = terminarz_model.przesun_na_dzien_roboczy(ustawowy)
    if termin < dzisiaj:
        return ()
    miesiac_przychodu = (
        f"{uslugi_kontrole.MIESIAC_DOPELNIK[int(miesiac[5:7]) - 1]} {miesiac[:4]} r."
    )
    return (
        PozycjaSkrzynki(
            identyfikator=f"kontrola:forma-opodatkowania:{ustawowy.year}",
            kategoria="Do decyzji",
            waga="Średni",
            tytul="Termin oświadczenia o wyborze ryczałtu (art. 9 ust. 1)",
            zdanie=(
                "Art. 9 ust. 1 ustawy o ryczałcie: oświadczenie o wyborze ryczałtu składa się "
                "do 20. dnia miesiąca następującego po miesiącu pierwszego przychodu w roku "
                "podatkowym, a gdy pierwszy przychód przypadł w grudniu, do końca roku. "
                f"Pierwszy przychód w ewidencji: {miesiac_przychodu}, więc termin ustawowy to "
                f"{ustawowy.strftime('%d.%m.%Y')}"
                + (
                    f", przesunięty na {termin.strftime('%d.%m.%Y')}, bo "
                    "termin ustawowy przypadał w dzień wolny"
                    if termin != ustawowy
                    else ""
                )
                + ". Program liczy ryczałt wg profilu, oświadczenia nie składa."
            ),
            termin=termin,
            termin_tekst=_termin_tekst(termin, dzisiaj),
            zrodlo="Forma opodatkowania",
            cel_nawigacji="Podatki i deklaracje",
            naprawa="oświadczenie złóż w urzędzie skarbowym poza programem.",
        ),
    )


def _naprawa_profilu_cit(conn: sqlite3.Connection, dzien: date) -> str:
    """Polecenie zdjęcia pozycji: kartoteka od początku roku podatkowego, w którym leży pierwszy brakujący dzień.
    Dzień poza okresami nie ma roku, więc najpierw trzeba założyć okres (program nie zgaduje jego granic)."""
    rok_podatkowy = podatki_cit.rok_podatkowy_dla_dnia(conn, dzien)
    if rok_podatkowy is None:
        return (
            f"najpierw załóż okres obrotowy obejmujący {dzien.isoformat()} "
            "(`python -m eliczydlo ksiegi okres otworz`), potem kartotekę CIT"
        )
    od, _ = rok_podatkowy
    return (
        f"python -m eliczydlo cit profil ustal --od {od.isoformat()} "
        "--status <maly|rozpoczynajacy|pozostaly|ryczalt> "
        "--zaliczki <miesieczna|kwartalna> --podstawa '<skąd wiadomo>'"
    )


def _pozycje_profilu_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Kartoteka podatkowa CIT spółki a rok następny — kontrolka 23.

    Grudzień, tylko spółka. Program statusu małego podatnika NIE liczy:
    przyjmuje go od człowieka, bo próg z art. 4a pkt 10 ustawy o CIT
    jest w euro i przeliczany kursem NBP z października, którego program
    nie pobiera (ta sama decyzja, co brak limitu w rejestrze reguł).
    Kontrola pyta o kompletność kartoteki na rok następny i o potwierdzenie statusu na ten rok:
    status z poprzedniego roku nie wystarcza (`uslugi.kontrole.profil_cit_pokrywa_rok`)."""
    if dzisiaj.month != 12:
        return ()
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    rok = dzisiaj.year + 1
    brak = uslugi_kontrole.pierwszy_brak_profilu_cit(conn, rok=rok)
    if brak is None:
        return ()
    dzien, powod = brak
    return (
        PozycjaSkrzynki(
            identyfikator=f"kontrola:profil-cit:{rok}",
            kategoria="Do decyzji",
            waga="Średni",
            tytul=f"Kartoteka podatkowa CIT na {rok} r. niekompletna",
            zdanie=(
                f"{powod[0].upper()}{powod[1:]}. Status małego podatnika "
                "(art. 19 ust. 1 pkt 2 i art. 4a pkt 10 ustawy o CIT: "
                "przychód ze sprzedaży wraz z VAT nieprzekraczający w "
                "poprzednim roku podatkowym 2 mln euro po przeliczeniu po "
                "średnim kursie NBP z pierwszego dnia roboczego "
                "października poprzedniego roku podatkowego, w "
                "zaokrągleniu do 1000 zł) program przyjmuje od człowieka "
                "i nie wybiera stawki sam."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="CIT na nowy rok",
            cel_nawigacji="",
            naprawa=_naprawa_profilu_cit(conn, dzien),
        ),
    )

# --- źródło 19: kalendarz roczny publikacji przepisowych ---------------------


def _pozycje_monitoringu(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Oczekiwane roczne publikacje (rozporządzenie o minimalnym
    wynagrodzeniu, obwieszczenie o kwocie zdrowotnej), których rejestr reguł
    nie zna na rok następny — liczone przez `uslugi.monitoring`, tu tylko
    przełożone na wiersze skrzynki. Pozycja znika, gdy rejestr dostanie
    regułę, albo gdy użytkownik potwierdzi przegląd (`monitoring potwierdz`)
    przed dniem odmowy; rok następny dostaje własny identyfikator, więc
    potwierdzenie nie ucisza go na przyszłość.

    Spółka dostaje tylko publikacje z kluczami czytanymi przez listę płac
    (`monitoring.KluczPublikacji.wspolny`); zakres rozstrzyga usługa `monitoring`,
    tak samo dla skrzynki, CLI i okna, więc skrzynka nie zadaje tego pytania sama."""
    return tuple(
        PozycjaSkrzynki(
            identyfikator=brak.identyfikator,
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul=uslugi_monitoring.tytul_braku(brak),
            zdanie=uslugi_monitoring.zdanie_braku(brak, dzisiaj),
            termin=brak.termin_odmowy,
            termin_tekst=_termin_tekst(brak.termin_odmowy, dzisiaj),
            zrodlo="Kalendarz publikacji",
            # Naprawa jest w repozytorium programu albo w potwierdzeniu
            # przeglądu — żaden ekran instancji jej nie wykona, więc
            # pozycja nie kłamie przyciskiem „Przejdź".
            cel_nawigacji="",
            naprawa=uslugi_monitoring.naprawa_braku(brak, dzisiaj),
        )
        for brak in uslugi_monitoring.braki(conn, cfg=cfg, dzisiaj=dzisiaj)
    )


def _pozycje_podatkow_lokalnych(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Brak wpisu decyzji albo deklaracji za bieżący rok, gdy w poprzednich latach podatek
    był wpisany (`uslugi.podatki_lokalne.braki`). Pozycja znika, gdy wpis za rok powstanie.

    Spółka tego źródła nie dostaje: podatki lokalne w programie są dla JDG, a odmowę
    wpisu wydaje sama usługa."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"podatek-lokalny-brak:{brak.podatek}:{brak.rok}",
            kategoria="Do decyzji",
            waga="Średni",
            tytul=f"Brak wpisu: {uslugi_podatki_lokalne.PODATKI[brak.podatek]} za {brak.rok} r.",
            zdanie=(
                f"W poprzednich latach był wpisany {uslugi_podatki_lokalne.PODATKI[brak.podatek]}, "
                f"za {brak.rok} r. wpisu nie ma. Wpisz decyzję gminy albo deklarację z ratami."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="Podatki lokalne",
            cel_nawigacji="Podatki lokalne",
            naprawa=(
                f"python -m eliczydlo podatki-lokalne zapisz --rok {brak.rok} --podatek {brak.podatek} "
                "--dokument decyzja --rata RRRR-MM-DD;KWOTA"
            ),
        )
        for brak in uslugi_podatki_lokalne.braki(conn, dzisiaj)
    )


# --- salda wyciągów bankowych (migracja 0059) ------------------------------


def _pozycje_korespondencji(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> tuple[PozycjaSkrzynki, ...]:
    """Terminy z rejestrów korespondencji z organem (Ordynacja podatkowa): pełnomocnictwo przed końcem,
    pismo od organu do odebrania albo bez odpowiedzi w terminie, interpretacja milcząca po terminie
    (art. 14o) i informacja MDR do przekazania. Wpisy liczy `podatki.ordynacja` z dat w bazie."""
    pozycje: list[PozycjaSkrzynki] = []
    for p in podatki_ordynacja.lista_pelnomocnictw(conn):
        if p.data_do is None or p.data_odwolania is not None or p.uniewazniono is not None or p.data_do < dzisiaj:
            continue
        if (p.data_do - dzisiaj).days > podatki_ordynacja_terminy.DNI_PRZED_KONCEM_PELNOMOCNICTWA:
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"korespondencja:pelnomocnictwo:{p.id}:koniec",
                kategoria="Terminy",
                waga="Średni",
                tytul="Pełnomocnictwo kończy się",
                zdanie=(
                    f"Pełnomocnictwo dla {p.pelnomocnik} ({p.zakres}) działa do {p.data_do.isoformat()}. "
                    "Po tym dniu pełnomocnik nie może działać za firmę w tej sprawie."
                ),
                termin=p.data_do,
                termin_tekst=_termin_tekst(p.data_do, dzisiaj),
                zrodlo="Korespondencja",
                cel_nawigacji="Korespondencja z urzędem",
                naprawa=(
                    f"Przedłuż albo zgłoś nowe pełnomocnictwo (`python -m eliczydlo ordynacja pelnomocnictwo dodaj`), "
                    f"a stare odwołaj (`... pelnomocnictwo odwolaj --id {p.id} --data RRRR-MM-DD`)."
                ),
            )
        )
    for i in podatki_ordynacja.lista_interpretacji(conn, uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)):
        if i.uniewazniono is not None or i.zamkniecie is not None:
            continue
        if i.stan_wydania == podatki_ordynacja_terminy.NIEZNANE:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"korespondencja:interpretacja:{i.id}:wydanie-nieznane",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul="Brak daty wydania interpretacji",
                    zdanie=(
                        f"Wniosek {i.znak}: doręczono po terminie {i.termin_wydania.isoformat()}, a daty wydania nie "
                        "wpisano. Bez niej nie wiadomo, czy interpretację wydano w terminie (art. 14d § 1 i art. 14o "
                        "§ 1 Ordynacji), więc program o milczeniu nie orzeka."
                    ),
                    termin=i.termin_wydania,
                    termin_tekst=_termin_tekst(i.termin_wydania, dzisiaj),
                    zrodlo="Korespondencja",
                    cel_nawigacji="Korespondencja z urzędem",
                    naprawa="Wpisz datę wydania (`... interpretacja wydanie --id N --data RRRR-MM-DD`).",
                )
            )
            continue
        if i.data_doreczenia is not None or i.stan_wydania == podatki_ordynacja_terminy.WYDANA_W_TERMINIE:
            continue
        if i.stan_wydania == podatki_ordynacja_terminy.BRAK_WYDANIA and dzisiaj > i.termin_wydania:
            # Nie wpisano ani wydania, ani doręczenia: program nie wie, czy organ wydał, więc pyta zamiast zakładać milczenie.
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"korespondencja:interpretacja:{i.id}:wydanie-brak",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul="Czy interpretację wydano?",
                    zdanie=(
                        f"Wniosek {i.znak}: termin wydania {i.termin_wydania.isoformat()} minął, a nie wpisano ani daty "
                        "wydania, ani doręczenia. Program nie zakłada ani wydania, ani milczenia. Gdy organ nie wydał "
                        "interpretacji, od dnia następnego po terminie działa milczenie (art. 14o § 1 Ordynacji)."
                    ),
                    termin=i.termin_wydania,
                    termin_tekst=_termin_tekst(i.termin_wydania, dzisiaj),
                    zrodlo="Korespondencja",
                    cel_nawigacji="Korespondencja z urzędem",
                    naprawa=(
                        "Gdy organ wydał interpretację, wpisz datę wydania (`... interpretacja wydanie --id N --data RRRR-MM-DD`). "
                        "Gdy nie wydał i przyjmujesz milczenie, zamknij wniosek (`... interpretacja zamknij --id N "
                        "--zamkniecie przyjeta_milczaca --data RRRR-MM-DD`)."
                    ),
                )
            )
            continue
        if i.stan_wydania == podatki_ordynacja_terminy.BRAK_WYDANIA:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"korespondencja:interpretacja:{i.id}:wydanie",
                    kategoria="Terminy",
                    waga="Średni",
                    tytul="Interpretacja indywidualna do wydania",
                    zdanie=(
                        f"Wniosek {i.znak} czeka na interpretację. Organ ma czas do {i.termin_wydania.isoformat()} "
                        "(art. 14d § 1 Ordynacji)."
                    ),
                    termin=i.termin_wydania,
                    termin_tekst=_termin_tekst(i.termin_wydania, dzisiaj),
                    zrodlo="Korespondencja",
                    cel_nawigacji="Korespondencja z urzędem",
                    naprawa="Gdy interpretacja przyjdzie, wpisz datę doręczenia (`... interpretacja doreczenie`).",
                )
            )
        else:
            milczaca = i.milczaca_od
            # Wydanie po terminie zawsze ma datę wydania i milczenie od dnia następnego.
            assert milczaca is not None and i.data_wydania is not None
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"korespondencja:interpretacja:{i.id}:milczaca",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul="Interpretacja wydana po terminie (art. 14o)",
                    zdanie=(
                        f"Wniosek {i.znak}: interpretację wydano {i.data_wydania.isoformat()} "
                        f"po terminie {i.termin_wydania.isoformat()}. Od {milczaca.isoformat()} obowiązuje "
                        "interpretacja stwierdzająca prawidłowość stanowiska wnioskodawcy w pełnym zakresie "
                        "(art. 14o § 1 Ordynacji)."
                    ),
                    termin=milczaca,
                    termin_tekst=_termin_tekst(milczaca, dzisiaj),
                    zrodlo="Korespondencja",
                    cel_nawigacji="Korespondencja z urzędem",
                    naprawa=(
                        "Gdy interpretację doręczono, wpisz doręczenie (`... interpretacja doreczenie --id N --data RRRR-MM-DD`)."
                    ),
                )
            )
    pisma = podatki_ordynacja.lista_pism(conn)
    for w in pisma:
        if w.uniewazniono is not None or w.zalatwione is not None:
            continue
        if w.kierunek == "od_organu" and w.sposob in ("awizo", "e_doreczenie", "e_us") and w.data_odebrania is None:
            if w.doreczenie is not None and dzisiaj <= w.doreczenie:
                pozycje.append(
                    PozycjaSkrzynki(
                        identyfikator=f"korespondencja:pismo:{w.id}:odbior",
                        kategoria="Terminy",
                        waga="Wysoki" if (w.doreczenie - dzisiaj).days <= 3 else "Średni",
                        tytul="Pismo z urzędu do odebrania",
                        zdanie=(
                            f"Pismo {w.znak} od {w.organ} ({w.sposob}) zostanie uznane za doręczone "
                            f"{w.doreczenie.isoformat()}, jeśli nie zostanie odebrane wcześniej."
                        ),
                        termin=w.doreczenie,
                        termin_tekst=_termin_tekst(w.doreczenie, dzisiaj),
                        zrodlo="Korespondencja",
                        cel_nawigacji="Korespondencja z urzędem",
                        naprawa="Po odebraniu wpisz datę (`... pismo odbior --id N --data RRRR-MM-DD`).",
                    )
                )
        if w.kierunek != "od_organu" or w.termin_koniec is None:
            continue
        odpowiedzi = [o for o in pisma if o.odpowiedz_na == w.id and o.uniewazniono is None]
        # Zdejmuje pozycję tylko odpowiedź, która zachowała termin (art. 12 § 6). Odpowiedź bez dowodu
        # otrzymania albo spóźniona nie załatwia wezwania, więc pozycja zostaje z innym opisem.
        if any(o.zachowany is True for o in odpowiedzi):
            continue
        niezachowana = any(o.zachowany is False for o in odpowiedzi)
        if niezachowana:
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"korespondencja:pismo:{w.id}:odpowiedz-niezachowana",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul="Odpowiedź nie zachowała terminu",
                    zdanie=(
                        f"Na pismo {w.znak} od {w.organ} wysłano odpowiedź, ale termin do "
                        f"{w.termin_koniec.isoformat()} nie jest zachowany: brak dowodu otrzymania albo nadanie po terminie."
                    ),
                    termin=w.termin_koniec,
                    termin_tekst=_termin_tekst(w.termin_koniec, dzisiaj),
                    zrodlo="Korespondencja",
                    cel_nawigacji="Korespondencja z urzędem",
                    naprawa=(
                        f"Dopisz dowód otrzymania (`python -m eliczydlo ordynacja pismo dowod --id N --data RRRR-MM-DD`) "
                        f"albo wyślij odpowiedź ponownie; gdy sprawa jest załatwiona inaczej, oznacz pismo "
                        f"(`... pismo zalatw --id {w.id}`)."
                    ),
                )
            )
            continue
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"korespondencja:pismo:{w.id}:odpowiedz",
                kategoria="Do decyzji" if dzisiaj > w.termin_koniec else "Terminy",
                waga="Wysoki" if (w.termin_koniec - dzisiaj).days <= 7 else "Średni",
                tytul="Termin na odpowiedź minął" if dzisiaj > w.termin_koniec else "Odpowiedź na pismo organu",
                zdanie=(
                    f"Pismo {w.znak} od {w.organ} wymaga odpowiedzi do {w.termin_koniec.isoformat()} "
                    "(art. 12 Ordynacji). Termin przypadający na sobotę albo dzień wolny przechodzi na następny dzień roboczy."
                ),
                termin=w.termin_koniec,
                termin_tekst=_termin_tekst(w.termin_koniec, dzisiaj),
                zrodlo="Korespondencja",
                cel_nawigacji="Korespondencja z urzędem",
                naprawa=(
                    f"Wyślij odpowiedź i wpisz ją (`python -m eliczydlo ordynacja pismo odpowiedz --na {w.id} ...`); "
                    "termin zachowuje nadanie w placówce, złożenie w urzędzie, konto e-US albo wysłanie elektroniczne "
                    "z dowodem otrzymania. Gdy sprawa załatwiona bez odpowiedzi, oznacz pismo (`... pismo zalatw`)."
                ),
            )
        )
    for m in podatki_ordynacja.lista_mdr(conn):
        if m.przekazano is not None or m.uniewazniono is not None:
            continue
        rodzaj = "informację o schemacie (MDR-1, art. 86b i 86c)" if m.rodzaj == "schemat" else (
            "informację o stosowaniu schematu (MDR-3, art. 86j)"
        )
        if m.termin is None:
            # Korzystający poinformowany po terminie bez daty otrzymania (art. 86c § 5): termin liczy się
            # od tej daty, której program nie zna. Pozycja prosi o nią, zamiast zgadywać termin.
            pozycje.append(
                PozycjaSkrzynki(
                    identyfikator=f"korespondencja:mdr:{m.id}",
                    kategoria="Do decyzji",
                    waga="Wysoki",
                    tytul="Informacja MDR: podaj datę otrzymania informacji o obowiązku",
                    zdanie=(
                        f"Do przekazania jest {rodzaj}. Termin 14 dni (art. 86c § 5 Ordynacji) biegnie od daty, "
                        "w której otrzymano informację o obowiązku, a jej nie wpisano."
                    ),
                    termin=None,
                    termin_tekst="",
                    zrodlo="Korespondencja",
                    cel_nawigacji="Korespondencja z urzędem",
                    naprawa="Wpisz datę otrzymania (`... mdr otrzymano --id N --data RRRR-MM-DD`).",
                )
            )
            continue
        po_terminie = dzisiaj > m.termin
        pozycje.append(
            PozycjaSkrzynki(
                identyfikator=f"korespondencja:mdr:{m.id}",
                kategoria="Do decyzji" if po_terminie else "Terminy",
                waga="Wysoki" if po_terminie or (m.termin - dzisiaj).days <= 7 else "Średni",
                tytul="Termin informacji MDR minął" if po_terminie else "Informacja MDR do przekazania",
                zdanie=f"Do przekazania jest {rodzaj} do {m.termin.isoformat()}.",
                termin=m.termin,
                termin_tekst=_termin_tekst(m.termin, dzisiaj),
                zrodlo="Korespondencja",
                cel_nawigacji="Korespondencja z urzędem",
                naprawa="Po przekazaniu wpisz datę (`... mdr przekaz --id N --data RRRR-MM-DD`).",
            )
        )
    return tuple(pozycje)


def _naprawa_salda(r: RozjazdSalda) -> str:
    """Wskazówka naprawy dla rozjazdu sald. Trzy przypadki, bo każdy ma inną drogę: wyciąg bez poprzednika
    (plik bez waluty na rachunku z kilkoma walutami) nie da się rozstrzygnąć poleceniem (`bank.rozjazd_bez_poprzednika`),
    więc wskazówka mówi o walucie; ucięty poprzednik ma pełny plik; rozjazd kwoty ma brakujący wyciąg albo rozstrzygnięcie."""
    if r.poprzedni_wyciag_id is None:
        return (
            "Zaimportuj wyciąg z plikiem, który niesie walutę (nowszy program zapisuje ją przy imporcie). "
            "Sprawdzenia nie da się rozstrzygnąć poleceniem, dopóki rachunek ma wyciągi w kilku walutach."
        )
    rozstrzygnij = (
        f"`python -m eliczydlo bank salda rozstrzygnij --wyciag {r.wyciag_id} --uzasadnienie \"...\"`."
    )
    if r.roznica is None:
        return (
            "Zaimportuj pełny plik poprzedniego wyciągu (`python -m eliczydlo bank import-mt940`). "
            "Gdy pełnego pliku nie ma, rozstrzygnij go: " + rozstrzygnij
        )
    return (
        "Brakujący wyciąg zaimportuj (`python -m eliczydlo bank import-mt940`). "
        "Gdy rozjazd zostaje po poprawie banku, rozstrzygnij go: " + rozstrzygnij
    )


def _pozycje_salda_wyciagow(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Rozjazd łańcucha sald (`bank.salda.rozjazdy`, migracje 0059 i 0060):
    saldo otwarcia wyciągu nie zbiega się z saldem zamknięcia poprzednika
    tego samego rachunku. To jest BŁĄD DANYCH, nie brak decyzji: brakuje
    wyciągu albo bank poprawił plik. Kategoria „Do decyzji”, bo rozstrzyga
    użytkownik (`bank salda rozstrzygnij`), a program niczego nie przepina.
    Rozstrzygnięta para znika z listy. Waga wysoka, bo każdy dzień
    księgowania na rozjechanym wyciągu pogłębia korektę."""
    rozjazdy = uslugi_bank.rozjazdy_sald(conn)
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"saldo:{r.wyciag_id}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul=(
                "Rozjazd sald wyciągu bankowego"
                if r.roznica is not None
                else "Nie da się sprawdzić sald wyciągu bankowego"
            ),
            zdanie=r.opis,
            termin=None,
            termin_tekst="",
            zrodlo="Bank",
            cel_nawigacji="Bank",
            naprawa=_naprawa_salda(r),
        )
        for r in rozjazdy
    )


def _pozycje_odrzuconych_w_ksiegach(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Faktura sprzedaży odrzucona przez KSeF, której ujęcie nadal stoi w księgach: czynny wpis KPiR
    (suma kolumn 9 i 10 niezerowa), wiersz rejestru VAT albo czynny dekret główny lub pomocniczy. Stan liczy się
    z bazy, bez osobnej tabeli, więc pozycja znika, gdy ujęcia już nie ma. Waga wysoka, bo przychód i VAT
    odrzuconej faktury są w księgach mimo odrzucenia."""
    wiersze = conn.execute(
        """
        SELECT f.id, f.numer
          FROM faktura_sprzedazy AS f
         WHERE f.status = 'odrzucona'
           AND (
               ROUND(COALESCE((
                   SELECT SUM(k.kol9_wartosc_sprzedanych_towarow + k.kol10_pozostale_przychody)
                     FROM kpir_wpis AS k
                    WHERE k.zrodlo_typ = 'faktura_sprzedazy' AND k.zrodlo_id = f.id), 0), 2) <> 0
            OR EXISTS (SELECT 1 FROM rejestr_vat_sprzedaz AS r WHERE r.faktura_sprzedazy_id = f.id)
            OR EXISTS (
                SELECT 1 FROM dekret AS d
                  JOIN dokument AS dk ON dk.id = d.dokument_id
                 WHERE dk.encja_typ = 'faktura_sprzedazy' AND dk.encja_id = f.id
                   AND d.storno_do_dekretu_id IS NULL AND d.status IN ('roboczy', 'zatwierdzony'))
            OR EXISTS (
                SELECT 1 FROM dekret_pomocniczy_faktury AS p
                  JOIN dekret AS d ON d.id = p.dekret_id
                 WHERE p.faktura_id = f.id
                   AND d.storno_do_dekretu_id IS NULL AND d.status IN ('roboczy', 'zatwierdzony'))
           )
         ORDER BY f.id
        """
    ).fetchall()
    return tuple(
        PozycjaSkrzynki(
            identyfikator=f"odrzucona-w-ksiegach:{wiersz[0]}",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul="Faktura odrzucona przez KSeF nadal stoi w księgach",
            zdanie=(
                f"Faktura {wiersz[1]} została odrzucona przez KSeF, a jej ujęcie w KPiR, rejestrze VAT albo dekrecie "
                "nie zostało zdjęte, bo storno się nie udało. Przychód i VAT są w księgach."
            ),
            termin=None,
            termin_tekst="",
            zrodlo="KSeF",
            cel_nawigacji="Faktury sprzedaży",
            naprawa=(
                "Usuń przeszkodę z komunikatu dosyłki (zamknięty miesiąc KPiR, rozliczony rozrachunek, wysłany JPK) "
                "i uzgodnij z biurem zdjęcie ujęcia. Pozycja zniknie, gdy ujęcia nie będzie w księgach."
            ),
        )
        for wiersz in wiersze
    )


def _pozycje_zalegle_pliki(conn: sqlite3.Connection) -> tuple[PozycjaSkrzynki, ...]:
    """Plik, którego zapis nie wyszedł na dysk po commicie wpisu (`plik_oczekujacy`). Dopóki nie zostanie
    zapisany, na dysku leży poprzednia wersja. Pozycja znika po ponowieniu zapisu."""
    sciezki = uslugi_eksport.zalegle_pliki(conn)
    if not sciezki:
        return ()
    lista = ", ".join(str(sciezka) for sciezka in sciezki)
    return (
        PozycjaSkrzynki(
            identyfikator="zalegle-pliki",
            kategoria="Do decyzji",
            waga="Wysoki",
            tytul="Plik nie został zapisany na dysku",
            zdanie=f"Pliki niezapisane na dysku ({len(sciezki)}): {lista}.",
            termin=None,
            termin_tekst="",
            zrodlo="Dziennik",
            cel_nawigacji="Centrum systemu",
            naprawa=(
                "Centrum systemu > Diagnostyka, przycisk „Zapisz zaległe pliki” (albo `eliczydlo plik ponow`). "
                "Zamknij program, który może blokować plik, np. Excel."
            ),
        ),
    )


# --- kod PKD 2025 (od 1.01.2027) -----------------------------------------


#: Identyfikator pozycji potwierdzenia PKD. Strona czyta go, żeby pokazać przycisk.
IDENTYFIKATOR_PKD = "pkd:2025:potwierdzenie"


def _pozycje_pkd(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[PozycjaSkrzynki, ...]:
    """Od 1.01.2027 firma ma kod PKD 2025 (DU/2024/1936 § 2 ust. 1). Pozycja
    czeka na potwierdzenie zapisane w dzienniku; po potwierdzeniu znika. Kod
    zmieniony w konfiguracji wymaga potwierdzenia od nowa."""
    if dzisiaj < date(2027, 1, 1) or uslugi_zdarzenia.pkd_potwierdzony(cfg, conn):
        return ()
    pkd = uslugi_zdarzenia.kod_pkd(cfg)
    if pkd:
        zdanie = (
            f"Od 1.01.2027 obowiązuje PKD 2025. Potwierdź, że firma ma kod {pkd} "
            "z konfiguracji, czyli jest to kod PKD 2025."
        )
    else:
        zdanie = (
            "Od 1.01.2027 obowiązuje PKD 2025, a w konfiguracji nie ma kodu PKD. "
            "Wpisz kod firmy i potwierdź go."
        )
    return (
        PozycjaSkrzynki(
            identyfikator=IDENTYFIKATOR_PKD,
            kategoria="Do decyzji",
            waga="Średni",
            tytul="PKD 2025: potwierdź kod firmy",
            zdanie=zdanie,
            termin=None,
            termin_tekst="",
            zrodlo="Dziennik",
            cel_nawigacji="",
            naprawa="python -m eliczydlo zdarzenia pkd-potwierdz",
        ),
    )


# --- agregat ---------------------------------------------------------------


def _klucz_sortowania(pozycja: PozycjaSkrzynki) -> tuple[int, str, int, str]:
    """Porządek CAŁKOWITY — determinizm dwóch wywołań jest kontraktem
    tego modułu, a `sorted` po kluczu niepełnym zostawiłby kolejność
    pozycji równych zależną od kolejności wejścia (czyli od tego, które
    źródło padło).

    `None` w `termin` idzie na KONIEC, nie na początek: „bez daty" nie
    znaczy „na już". Data pusta jako napis (`""`) posortowałaby się przed
    każdą prawdziwą — stąd osobny stopień `0/1` przed nią."""
    if pozycja.termin is None:
        return (1, "", _PORZADEK_WAGI[pozycja.waga], pozycja.identyfikator)
    return (
        0,
        pozycja.termin.isoformat(),
        _PORZADEK_WAGI[pozycja.waga],
        pozycja.identyfikator,
    )


def _dzis() -> date:
    """Dzień, na który liczy skrzynka, gdy wywołujący go nie podał. Jedyne
    miejsce skrzynki, które czyta zegar systemowy: testy podmieniają tę funkcję."""
    return date.today()


def _teraz() -> datetime:
    """Chwila dla automatu pobierania. Jedyne miejsce skrzynki, które czyta
    zegar systemowy: testy podmieniają tę funkcję."""
    return datetime.now(UTC)


def _rok_zakonczony(rok: int, dzisiaj: date) -> int:
    """Rok, którego rozliczenia rocznego braki są już pytaniem: bieżący rok dopiero po 31.12.

    Braki remanentu końcowego i zamknięcia grudnia dotyczą roku, który się skończył, więc dla roku
    bieżącego lub przyszłego program pokazuje rok poprzedni."""
    return rok if rok < dzisiaj.year else dzisiaj.year - 1


def skrzynka_pracy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    dzisiaj: date | None = None,
    okres: str | None = None,
    rok: int | None = None,
    certyfikat_sprawdzony: bool = True,
) -> Skrzynka:
    """Wszystko, co czeka na — jedno wywołanie.

    NIC nie mutuje: ani bazy, ani plików, ani konfiguracji. Dowód jest w
    `test_uslugi_skrzynka.py` (`conn.total_changes` przed i po), nie w
    tym zdaniu.

    `okres` domyślnie jest miesiącem `dzisiaj`, `rok` — jego rokiem.
    Oba są jawne, bo ekran ma u góry przełącznik okresu i skrzynka musi
    umieć pokazać miesiąc inny niż
    bieżący, nie ruszając zegara systemowego.

    `certyfikat_sprawdzony=False` to liczenie na kopii bez połączenia z serwerem: certyfikat KSeF
    leży w sekretach serwera, więc źródło „Certyfikat KSeF” się nie liczy, a jego brak trafia do
    `bledy_zrodel` z powodem. Nie ma wtedy ani pozycji certyfikatu, ani zapewnienia, że go nie ma.
    Ta sama kopia nie ma XML faktur zakupu, więc korekta art. 89b też nie jest liczona i trafia do
    `bledy_zrodel` jako niepoliczona, a nie znika po cichu.

    Awaria pojedynczego źródła zostaje w `bledy_zrodel` i nie przerywa
    pozostałych — patrz docstring modułu."""
    dzisiaj = dzisiaj or _dzis()
    okres_jawny = okres is not None
    okres = okres or _okres_z_daty(dzisiaj)
    rok = rok if rok is not None else dzisiaj.year
    teraz = _teraz()

    pozycje: list[PozycjaSkrzynki] = []
    bledy: list[tuple[str, str]] = []
    zrodla_certyfikatu: tuple[tuple[str, Callable[[], tuple[PozycjaSkrzynki, ...]]], ...] = ()
    zrodla_korekt_nabywcy: tuple[tuple[str, Callable[[], tuple[PozycjaSkrzynki, ...]]], ...] = ()
    if certyfikat_sprawdzony:
        zrodla_certyfikatu = (("Certyfikat KSeF", lambda: _pozycje_certyfikatu_ksef(cfg, dzisiaj)),)
        zrodla_korekt_nabywcy = (("Korekta art. 89b", lambda: _pozycje_korekt_nabywcy(conn, okres, dzisiaj)),)
    else:
        bledy.append(("Certyfikat KSeF", POWOD_CERTYFIKAT_NIESPRAWDZONY))
        bledy.append(("Korekta art. 89b", POWOD_KOREKTA_NIESPRAWDZONA))

    zrodla: tuple[tuple[str, Callable[[], tuple[PozycjaSkrzynki, ...]]], ...] = (
        ("Rozliczenie miesiąca", lambda: _pozycje_rozliczenia_wstecz(cfg, conn, okres, jawny=okres_jawny)),
        ("Zamknięcia", lambda: _pozycje_zamkniec(cfg, conn, rok, _okres_z_daty(dzisiaj))),
        ("Terminarz", lambda: _pozycje_terminow(cfg, conn, dzisiaj)),
        ("Likwidacja", lambda: _pozycje_likwidacji_bez_terminu(cfg, conn)),
        ("Zamknięcie okresu przed likwidacją", lambda: _pozycje_zamkniecia_przed_likwidacja(conn, dzisiaj)),
        ("Dosyłki offline24", lambda: _pozycje_offline_niedoslane(conn, dzisiaj)),
        # Bez certyfikatu skrzynka liczy się z kopii laptopa; zaległości VAT bez XML zakupu idą wtedy do nie_sprawdzono.
        ("Zaległości", lambda: _pozycje_zaleglosci(cfg, conn, dzisiaj, z_kopii=not certyfikat_sprawdzony)),
        ("Raty decyzji", lambda: _pozycje_rat_decyzji(conn, dzisiaj)),
        ("Nadpłaty", lambda: _pozycje_nadplat(conn, dzisiaj)),
        ("KSeF", lambda: _pozycje_ksef(conn)),
        ("Certyfikat MF", lambda: _pozycje_certyfikatu_mf(cfg, dzisiaj)),
        *zrodla_certyfikatu,
        ("Dziennik", lambda: _pozycje_nieudanych(conn)),
        ("Zaległe pliki", lambda: _pozycje_zalegle_pliki(conn)),
        ("Automat KSeF", lambda: _pozycje_automatu(conn, teraz=teraz)),
        ("Zapłata poza MPP", lambda: _pozycje_zaplat_poza_mpp(conn)),
        ("Rachunek VAT", lambda: _pozycje_rachunku_vat(cfg, conn, dzisiaj)),
        ("Rozliczenie roczne", lambda: _pozycje_roczne(cfg, conn, _rok_zakonczony(rok, dzisiaj), dzisiaj)),
        ("Umowy i polisy", lambda: _pozycje_umow(cfg, conn, dzisiaj)),
        ("Stawki na nowy rok", lambda: _pozycje_stawek(cfg, dzisiaj)),
        ("Limit zwolnienia VAT", lambda: _pozycje_limitu_vat(cfg, conn, rok, dzisiaj)),
        ("Zwolnienie SME", lambda: _pozycje_sme(conn, rok, dzisiaj)),
        ("Limit kas", lambda: _pozycje_kasy_limitu(cfg, conn, rok)),
        ("Naliczony VAT przed utratą", lambda: _pozycje_naliczonego_przed_utrata(cfg, conn, rok)),
        ("Faktury zw po utracie", lambda: _pozycje_zw_po_utracie(cfg, conn, rok)),
        ("KSeF od 2027", lambda: _pozycje_zmian_ksef(conn, dzisiaj)),
        ("Biała lista", lambda: _pozycje_bialej_listy(conn)),
        ("Zapłaty zakupów", lambda: _pozycje_zaplat_zakupow(conn, dzisiaj)),
        ("Kursy zakupu", lambda: _pozycje_kursow_zakupu(cfg, conn)),
        ("Kursy sprzedaży", lambda: _pozycje_kursow_sprzedazy(conn)),
        ("Środki trwałe", lambda: _pozycje_srodkow_do_przyjecia(conn)),
        ("Wynagrodzenie płatnika", lambda: _pozycje_wynagrodzenia_platnika_nieujetego(conn)),
        ("Polityka rachunkowości", lambda: _pozycje_polityki_rowna_podatkowej(conn, dzisiaj)),
        ("VAT-UE", lambda: _pozycje_vat_ue(cfg, conn, okres, dzisiaj)),
        ("OSS", lambda: _pozycje_oss(conn, dzisiaj)),
        ("IOSS", lambda: _pozycje_ioss(conn, dzisiaj)),
        *zrodla_korekt_nabywcy,
        ("Wyjaśnienia korekt VAT", lambda: _pozycje_wyjasnien_korekt(conn, okres, dzisiaj)),
        ("Wywóz towarów UE", lambda: _pozycje_wywozu(conn, dzisiaj)),
        ("Call-off po terminie", lambda: _pozycje_call_off(conn, dzisiaj)),
        ("Ulga 90 dni", lambda: _pozycje_ulgi_90_dni(cfg, conn, dzisiaj)),
        ("Korekta VAT 90 dni", lambda: _pozycje_vat_90_dni(cfg, conn, dzisiaj)),
        ("Próg skali", lambda: _pozycje_progu_skali(cfg, conn, dzisiaj)),
        ("Forma opodatkowania", lambda: _pozycje_formy_opodatkowania(cfg, conn, dzisiaj)),
        ("CIT na nowy rok", lambda: _pozycje_profilu_cit(cfg, conn, dzisiaj)),
        ("Kalendarz publikacji", lambda: _pozycje_monitoringu(cfg, conn, dzisiaj)),
        ("Podatki lokalne", lambda: _pozycje_podatkow_lokalnych(cfg, conn, dzisiaj)),
        ("Salda wyciągów", lambda: _pozycje_salda_wyciagow(conn)),
        ("Odrzucone faktury w księgach", lambda: _pozycje_odrzuconych_w_ksiegach(conn)),
        ("Korespondencja z urzędem", lambda: _pozycje_korespondencji(cfg, conn, dzisiaj)),
        ("Wypłaty wspólników", lambda: _pozycje_wplat_wspolnikow(cfg, conn, dzisiaj)),
        ("PKD 2025", lambda: _pozycje_pkd(cfg, conn, dzisiaj)),
        ("Przekształcenie", lambda: _pozycje_przeksztalcenia(cfg, conn, dzisiaj)),
    )

    with odczyt.jeden_odczyt(conn):
        for nazwa, policz in zrodla:
            try:
                pozycje.extend(policz())
            except Exception as blad:  # noqa: BLE001 — izolacja awarii per źródło
                bledy.append((nazwa, str(blad)))

    pozycje.sort(key=_klucz_sortowania)
    posortowane = tuple(pozycje)

    liczniki: list[tuple[str, int]] = [("Wszystkie", len(posortowane))]
    for kategoria in KATEGORIE:
        liczniki.append(
            (kategoria, sum(1 for p in posortowane if p.kategoria == kategoria))
        )

    return Skrzynka(
        okres=okres,
        rok=rok,
        pozycje=posortowane,
        liczniki=tuple(liczniki),
        bledy_zrodel=tuple(bledy),
    )
