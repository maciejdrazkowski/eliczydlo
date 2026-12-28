"""Główne okno — nawigacja po ekranach programu (patrz `_EKRANY` niżej
dla aktualnej listy — ten docstring celowo NIE powtarza liczby, żeby nie
stać się nieaktualnym zdaniem przy następnym ekranie), pasek
środowiska widoczny stale, routing wyników z
`watek_bazy.WatekBazy` do właściwego ekranu.

Wątek interfejsu (ten moduł) NIGDY nie dotyka bazy — każde pobranie
danych to `self._watek.wykonaj(id_polecenia, funkcja, ...)` (kolejka do
wątku roboczego), wynik wraca sygnałem `wynik_gotowy`/`blad`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, NamedTuple, Sequence, cast

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from eliczydlo import __version__
from eliczydlo.core.config import FORMY_PRAWNE, Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.bledy import OknoError
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import pokaz_blad_domenowy
from eliczydlo.gui.logowanie import znajdz_katalog_logow
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.pasek_srodowiska import OPIS_SRODOWISKA, SRODOWISKO_TEST, tytul_okna
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import NawigacjaBoczna, pokaz_o_programie
from eliczydlo.gui.screens.bank import EkranBank
from eliczydlo.gui.screens.centrum_backup import EkranCentrumBackup
from eliczydlo.gui.screens.centrum_diagnostyka import EkranCentrumDiagnostyka
from eliczydlo.gui.screens.centrum_podmioty import EkranCentrumPodmioty
from eliczydlo.gui.screens.centrum_ustawienia_firmy import EkranCentrumUstawieniaFirmy
from eliczydlo.gui.screens.cit import EkranCit
from eliczydlo.gui.screens.estonski import EkranEstonski
from eliczydlo.gui.screens.jpk_kr_pd import EkranJpkKrPd
from eliczydlo.gui.screens.podatki_lokalne import EkranPodatkiLokalne
from eliczydlo.gui.screens.wspolnicy_spolki import EkranWspolnicySpolki
from eliczydlo.gui.screens.czynnosci_cywilnoprawne import EkranCzynnosciCywilnoprawne
from eliczydlo.gui.screens.deklaracje_place import EkranDeklaracjePlace
from eliczydlo.gui.screens.dra_rca_platnika import EkranDraRcaPlatnika
from eliczydlo.gui.screens.dokumenty import EkranDokumenty
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.screens.faktury_korekty import EkranFakturyKorekty
from eliczydlo.gui.screens.faktury_zaliczkowe import EkranFakturyZaliczkowej
from eliczydlo.gui.screens.historia import EkranHistoria
from eliczydlo.gui.screens.import_historii import EkranImportHistorii
from eliczydlo.gui.screens.kartoteka_placowa import EkranKartotekaPlacowa
from eliczydlo.gui.screens.kontrahenci import EkranKontrahenci
from eliczydlo.gui.screens.kontrola_miesiaca import EkranKontrolaMiesiaca
from eliczydlo.gui.screens.ile_odlozyc import EkranIleOdlozyc
from eliczydlo.gui.screens.ksiega import EkranKsiega
from eliczydlo.gui.screens.ksiegi_dziennik import EkranDziennik
from eliczydlo.gui.screens.ksiegi_obroty_salda import EkranObrotySalda
from eliczydlo.gui.screens.ksiegi_plan_kont import EkranPlanKont
from eliczydlo.gui.screens.ksiegi_polityka import EkranPolityka
from eliczydlo.gui.screens.lista_plac import EkranListaPlac
from eliczydlo.gui.screens.oss import EkranOss
from eliczydlo.gui.screens.pit11_danina import EkranPit11Danina
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.screens.korespondencja_urzedu import EkranKorespondencjiUrzedu
from eliczydlo.gui.screens.profile_podatkowe import EkranProfilePodatkowe
from eliczydlo.gui.screens.postepowania_podatkowe import EkranPostepowanPodatkowych
from eliczydlo.gui.screens.profile_ubezpieczeniowe import EkranProfileUbezpieczeniowe
from eliczydlo.gui.screens.platnosci_miesiaca import EkranPlatnosciMiesiaca
from eliczydlo.gui.screens.podsumowanie_miesiaca import EkranPodsumowanieMiesiaca
from eliczydlo.gui.screens.pulpit import KROKI as KROKI_PULPITU
from eliczydlo.gui.screens.pulpit import EkranPulpit
from eliczydlo.gui.screens.rachunki_bankowe import EkranRachunkiBankowe
from eliczydlo.gui.screens.prognoza_gotowki import EkranPrognozaGotowki
from eliczydlo.gui.screens.remanenty import EkranRemanenty
from eliczydlo.gui.screens.rozliczenie_roczne import EkranRozliczenieRoczne
from eliczydlo.gui.screens.ryczalt import EkranRyczalt
from eliczydlo.gui.screens.skrzynka import EkranSkrzynka
from eliczydlo.gui.screens.sprawozdanie import EkranSprawozdanie
from eliczydlo.gui.screens.srodki_trwale import EkranSrodkiTrwale
from eliczydlo.gui.screens.ustawienia import EkranUstawienia
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk
from eliczydlo.gui.screens.sme import EkranSme
from eliczydlo.gui.screens.vat_ue import EkranVatUe
from eliczydlo.gui.screens.wyliczenia_miesiaca import EkranWyliczeniaMiesiaca
from eliczydlo.gui.screens.wysylki_miesiaca import EkranWysylkiMiesiaca
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
from eliczydlo.gui.screens.zamkniecie_krok7 import EkranZamkniecieKrok7
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.stan_kopii import StanKopii, napis_pigulki
from eliczydlo.gui.szkielet import NaglowekProgramu, PasekPowrotu, PasStanu
from eliczydlo.podatki.momenty import czas_w_polsce
from eliczydlo.uslugi import okres as uslugi_okres
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import WatekZdalny
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi.aktualizacje import WynikSprawdzenia
from eliczydlo.uslugi.backup import ZrzutLokalny

#: Rodzaje ksiąg, które program zna — te same dwa napisy, które oddaje
#: `Konfiguracja.rodzaj_ksiegi` (mapa `core.config.RODZAJ_KSIEGI`).
#:
#: Pierwsza oś nawigacji to RODZAJ KSIĘGI: ekran istnieje albo nie istnieje
#: dlatego, że podmiot prowadzi KPiR albo księgi handlowe. Druga oś to FORMA
#: PRAWNA (pole `formy`), i jest potrzebna tylko tam, gdzie rodzaj księgi nie
#: wystarcza: spółka cywilna prowadzi KPiR jak JDG, ale jej PIT płacą wspólnicy.
#: Ekrany PIT-u osoby fizycznej mają `formy=TYLKO_JDG`, ekran wspólników
#: `formy=TYLKO_SPOLKA_CYWILNA`. Obie osie czyta ten sam filtr, `grupy_nawigacji`.
KPIR = "kpir"
KSIEGI_HANDLOWE = "ksiegi_handlowe"

#: Domyślna przynależność pozycji nawigacji — widoczna dla obu rodzajów
# ksiąg. Większość pozycji jest właśnie taka (:
#: „13 pozycji przechodzi bez zmian"), więc to jest DOMYŚLNIK pola
#: `ksiegi`, a wyliczać trzeba wyłącznie wyjątki. Odwrotnie — z
#: wymienianiem rodzaju ksiąg przy każdej pozycji — lista wyjątków
#: utonęłaby w liście powtórzeń i nikt by jej nie przeczytał.
OBIE_KSIEGI: tuple[str, ...] = (KPIR, KSIEGI_HANDLOWE)

#: Wyłącznie KPiR — pozycja prowadzi do ekranu, którego treść jest
#: pojęciem KPiR albo PIT-u osoby fizycznej.
TYLKO_KPIR: tuple[str, ...] = (KPIR,)

#: Wyłącznie księgi handlowe — pozycja prowadzi do ekranu ksiąg (plan
#: kont, dziennik, obroty i salda).
TYLKO_KSIEGI_HANDLOWE: tuple[str, ...] = (KSIEGI_HANDLOWE,)

#: Formy prawne, które program zna, w kolejności z `core.config.FORMY_PRAWNE`.
FORMY_WSZYSTKIE: tuple[str, ...] = FORMY_PRAWNE

#: Wyłącznie JDG — ekran PIT-u osoby fizycznej. Spółka cywilna nie płaci tego podatku.
TYLKO_JDG: tuple[str, ...] = ("jdg",)

#: Wyłącznie spółka cywilna — ekran wspólników i ich zaliczek.
TYLKO_SPOLKA_CYWILNA: tuple[str, ...] = ("sp_cywilna",)


class Pozycja(NamedTuple):
    """Liść nawigacji — pozycja prowadząca do jednego ekranu."""

    etykieta: str
    ikona: str
    #: Klucz ekranu w `OknoGlowne.__init__`. Stały i niewidoczny, w
    #: przeciwieństwie do etykiety.
    klucz: str
    #: Rodzaje ksiąg, dla których ta pozycja ISTNIEJE. Nie „jest
    #: aktywna" i nie „jest widoczna": ekran, którego dana forma prawna
    #: nie ma, w ogóle nie powstaje (patrz `OknoGlowne.__init__`), więc
    #: nie ma czego wyszarzyć.
    ksiegi: tuple[str, ...] = OBIE_KSIEGI
    #: Formy prawne, dla których pozycja ISTNIEJE (oś druga, obok `ksiegi`).
    #: Domyślnie wszystkie, więc pozycja bez pola jest jednakowa dla każdej formy.
    formy: tuple[str, ...] = FORMY_WSZYSTKIE


class Grupa(NamedTuple):
    """Grupa nawigacji: albo sama jest ekranem (`klucz` niepusty, `dzieci`
    puste — `Pulpit`, `Bank`), albo jest rozwijalnym nagłówkiem nad
    liśćmi (`klucz` pusty)."""

    etykieta: str
    ikona: str
    klucz: str
    dzieci: tuple[Pozycja, ...] = ()
    #: Znaczące wyłącznie dla grupy BEZLIŚCIOWEJ. Grupa z liśćmi znika
    #: wtedy i tylko wtedy, gdy znikną wszystkie jej liście — bo to
    #: liście są ekranami, a grupa jest napisem nad nimi.
    ksiegi: tuple[str, ...] = OBIE_KSIEGI


#: Nawigacja boczna — PEŁNA tablica, wszystkie formy naraz. Nawigację
#: konkretnego okna daje `grupy_nawigacji(rodzaj_ksiegi, forma_prawna)` niżej; ta stała
#: jest źródłem, nie tym, co widać.
#:
#: ## Dlaczego drzewo, a nie płaska lista
#:
#: Ekrany mają hierarchię („Rozliczenie — Dokumenty",
#: „Kartoteki — Profile podatkowe", „Centrum — Backup"). Płaska lista
#: zapisywałaby ją w jedynym miejscu, gdzie się zmieści, czyli w
#: etykiecie. Pasek boczny rysuje ją wprost: dziewięć
#: pozycji, część rozwijalna, `Centrum systemu` przypięte na dole —
#: dlatego etykiety liści nie powtarzają nazwy grupy.
#:
#: ## Skrzynka pracy i Historia
#:
#: Obie wchodzą jako grupy BEZLIŚCIOWE (same są ekranem, wzorem
#: `Pulpit` i `Bank`): Skrzynka
#: zaraz pod Pulpitem, Historia na końcu listy górnej, nad separatorem
#: `Centrum systemu`.
#:
#: Czego przy tych dwóch pozycjach NIE MA: licznika pozycji na pozycji
#: `Skrzynka pracy`. Liczba czekających spraw zmienia się z DATĄ (część
#: pozycji skrzynki to terminy ustawowe liczone od `date.today`), a
#: pasek boczny jest widoczny na KAŻDYM kadrze `scripts/zrzuty_gui.py` —
#: licznik w nawigacji uczyniłby niedeterministycznym każdy zrzut
#: programu, także te trzynaście, które dziś deterministyczne są. Cena
#: jest wyższa niż zysk; liczniki stoją na zakładkach samego ekranu
#: Skrzynki, gdzie kosztują tylko jeden kadr.
#:
#: Kolejność liści (od góry, grupa po grupie) jest jednocześnie
#: kolejnością stron w `QStackedWidget` — buduje je jedna pętla niżej,
#: więc nie da się ich rozjechać.
#:
# ## Rodzaj księgi
#:
#: Dawniej ta lista była STAŁĄ, więc podmiot prowadzący księgi
#: handlowe dostawał w nawigacji `KPiR`, `Remanenty`, `Podatki`
#: (PIT-36L i składka zdrowotna przedsiębiorcy), `Rozliczenie roczne`,
#: `Profile podatkowe` (formy PIT) i `Profile ubezpieczeniowe` (ZUS
#: przedsiębiorcy) — sześć pozycji, z których żadna nie ma dla spółki
#: sensu, a każda wyglądała na działającą funkcję programu.
#:
#: Pole `ksiegi` przy pozycji mówi, dla których rodzajów ksiąg ona
#: ISTNIEJE. Nie „jest widoczna": ekran nieprzynależny formie w ogóle nie
#: powstaje, a asercja przy budowie okna wywraca start programu, gdy
#: nawigacja prowadzi do ekranu, którego nie zbudowano. To jest ta sama
#: zapadka, co dla kroków Pulpitu i celów Skrzynki — i ta sama zasada, z
#: powodu której komentarz wyżej odmówił dodania pozycji-obietnicy.
#:
#: Czego tu NIE ma i dlaczego:
#:
# * `Sprawozdanie` (bilans + RZiS) — usługa jeszcze nie istnieje. Pozycja
#:   nawigacji przed usługą jest obietnicą funkcji, której nie ma.
#: * treść CIT na `Wyliczeniach` i osobny ekran podatkowy spółki —
#: Do tego czasu `Wyliczenia` zostają w nawigacji obu form,
#:   bo tak rozstrzyga macierz („Rozliczenie miesiąca przechodzi jako
#:   szkielet"), i pokazują treść PIT — to jest ODŁOŻONE, nie zrobione.
_GRUPY: tuple[Grupa, ...] = (
    Grupa("Pulpit", "pulpit", "pulpit"),
    Grupa("Skrzynka pracy", "skrzynka", "skrzynka"),
    Grupa(
        "Dokumenty",
        "dokumenty",
        "",
        (
            Pozycja("Dokumenty miesiąca", "dokumenty", "dokumenty"),
            Pozycja("Faktury sprzedaży", "wysylki", "faktury_sprzedaz"),
            Pozycja("Faktury zakupu", "platnosci", "faktury_zakup"),
            Pozycja("Faktura zaliczkowa i rozliczeniowa", "platnosci", "faktury_zaliczkowe"),
            Pozycja("Korekta faktury", "platnosci", "faktury_korekty"),
        ),
    ),
    Grupa("Bank", "bank", "bank"),
    Grupa("Prognoza gotówki", "bank", "prognoza_gotowki"),
    Grupa(
        "Rozliczenie miesiąca",
        "rozliczenie",
        "",
        (
            Pozycja("Kontrola", "kontrola", "kontrola"),
            Pozycja("Wyliczenia", "wyliczenia", "wyliczenia"),
            Pozycja("Wysyłki", "wysylki", "wysylki"),
            Pozycja("Płatności", "platnosci", "platnosci"),
            # Podsumowanie miesiąca PO kroku 7: składa liczby z kroków
            # 1–7 w tekst prostym językiem, więc czyta się je po ich
            # zebraniu. Ekran jest tylko do odczytu (PDF i e-mail to jego
            # jedyne akcje) — pieczęcią miesiąca jest krok 7 wyżej.
            Pozycja("Podsumowanie", "rozliczenie", "podsumowanie_miesiaca", formy=TYLKO_JDG),
            # Krok 7 procesu — OSOBNY ekran od `Księgowość > Zamknięcia`
            # („Czego ten widok NIE
            # robi”): tamten jest katalogiem historii zamknięć całego
            # roku, ten jest bramą JEDNEGO miesiąca. Wcześniej siódmy
            # chevron Pulpitu prowadził do zakładki `Zamknięcia`, bo
            # własnego ekranu nie było.
            Pozycja("Zamknięcie", "zamkniecie", "zamkniecie_krok7"),
        ),
    ),
    Grupa(
        "Księgowość",
        "eliczydlo",
        "",
        (
            Pozycja("KPiR", "eliczydlo", "ksiega", TYLKO_KPIR),
            Pozycja("Środki trwałe", "bank", "srodki_trwale"),
            # Remanent jest pojęciem KPiR: powstaje jednym zapisem razem z
            # wpisem KPiR (`gui/screens/remanenty.py`), a korekta
            # remanentowa liczy dochód z art. 24 ust. 2 ustawy o PIT.
            # Macierz tej pozycji nie mierzyła — dołożył ją już
            # po napisaniu macierzy — więc obowiązuje jej ZASADA, nie
            # tabela: ekran przed usługą jest obietnicą funkcji, której
            # nie ma. Inwentaryzacja spółki wchodzi z zamknięciem roku
            # i będzie osobnym ekranem, nie tym.
            Pozycja("Remanenty", "eliczydlo", "remanenty", TYLKO_KPIR),
            Pozycja("Plan kont", "eliczydlo", "plan_kont", TYLKO_KSIEGI_HANDLOWE),
            Pozycja("Dziennik", "eliczydlo", "dziennik", TYLKO_KSIEGI_HANDLOWE),
            Pozycja(
                "Obroty i salda",
                "wyliczenia",
                "obroty_salda",
                TYLKO_KSIEGI_HANDLOWE,
            ),
            # Ekran nazywa się od tego, co program robi —
            # bilans i rachunek zysków i strat — a nie „e-Sprawozdanie":
            # tamtego, w strukturze logicznej MF, program nie wytwarza
            # (patrz `screens.sprawozdanie`).
            Pozycja(
                "Sprawozdanie finansowe",
                "eliczydlo",
                "sprawozdanie",
                TYLKO_KSIEGI_HANDLOWE,
            ),
            Pozycja(
                "Polityka rachunkowości",
                "eliczydlo",
                "polityka",
                TYLKO_KSIEGI_HANDLOWE,
            ),
            Pozycja("Zamknięcia", "zamkniecie", "zamkniecia"),
        ),
    ),
    Grupa(
        "Podatki i deklaracje",
        "podatki",
        "",
        (
            # Ekran zaliczki PIT-36L, składki zdrowotnej przedsiębiorcy i
            # PIT-36L rocznego — czyli podatku dochodowego OSOBY
            # FIZYCZNEJ. Spółka płaci CIT i dostanie własny ekran w
            # do tego czasu nie ma w nawigacji żadnego, bo pozycja
            # prowadząca do PIT-u byłaby gorsza niż jej brak.
            Pozycja("Podatki", "podatki", "podatki", formy=TYLKO_JDG),
            Pozycja("Ryczałt", "podatki", "ryczalt", formy=TYLKO_JDG),
            # Podatek dochodowy od osób prawnych — odpowiednik pozycji
            # „Podatki" powyżej, tylko dla spółki.
            Pozycja("Podatek CIT", "podatki", "cit", TYLKO_KSIEGI_HANDLOWE),
            Pozycja("Estoński CIT", "podatki", "estonski", TYLKO_KSIEGI_HANDLOWE),
            Pozycja("JPK_KR_PD", "podatki", "jpk_kr_pd", TYLKO_KSIEGI_HANDLOWE),
            # Podatki lokalne i PCC płacą JDG i spółka cywilna (obie prowadzą KPiR), bo spółka
            # nieposiadająca osobowości prawnej jest ich podatnikiem. Spółka z o.o. ich jeszcze nie ma.
            Pozycja("Podatki lokalne", "podatki", "podatki_lokalne", TYLKO_KPIR),
            Pozycja("Czynności cywilnoprawne (PCC)", "podatki", "czynnosci_cywilnoprawne", TYLKO_KPIR),
            Pozycja("VAT i JPK", "wyliczenia", "vat_jpk"),
            # Rezerwa przy wpłatach i zestawienie „należne a wpłacone"
            # — dla OBU form prawnych: JDG liczy PIT i składkę, spółka
            # CIT; VAT wspólny.
            Pozycja("Ile odłożyć", "podatki", "ile_odlozyc"),
            Pozycja("VAT-UE", "wyliczenia", "vat_ue"),
            Pozycja("Zwolnienie SME", "wyliczenia", "sme"),
            Pozycja("OSS", "wyliczenia", "oss"),
            Pozycja(
                "Rozliczenie roczne",
                "kalendarz",
                "rozliczenie_roczne",
                formy=TYLKO_JDG,
            ),
            # Informacje od płatnika (PIT-11, PIT-11A, PIT-40A) i danina
            # solidarnościowa liczona z nich razem z działalnością: obie
            # czytają ten sam składnik skali, więc są na jednym ekranie.
            Pozycja(
                "PIT-11 i danina",
                "podatki",
                "pit11_danina",
                formy=TYLKO_JDG,
            ),
        ),
    ),
    Grupa(
        "Kartoteki",
        "kartoteki",
        "",
        (
            Pozycja("Kontrahenci", "kartoteki", "kontrahenci"),
            Pozycja("Korespondencja z urzędem", "kartoteki", "korespondencja_urzedu"),
            Pozycja("Rachunki bankowe", "bank", "rachunki_bankowe"),
            # Wspólnicy i ich zaliczki PIT: ekran tylko dla spółki cywilnej. JDG i spółka z o.o. go nie widzą.
            Pozycja("Wspólnicy spółki cywilnej", "kartoteki", "wspolnicy_spolki", formy=TYLKO_SPOLKA_CYWILNA),
            # Formy opodatkowania PIT (skala, liniowy, ryczałt) i ZUS
            # przedsiębiorcy — obie kartoteki opisują OSOBĘ prowadzącą
            # działalność, nie podmiot. Spółka nie ma czego w nich wpisać.
            Pozycja(
                "Profile podatkowe", "podatki", "profile_podatkowe", formy=TYLKO_JDG
            ),
            # Kontrole i postępowania dotyczą każdej formy (art. 81b Ordynacji), więc nie są na ekranie profili (JDG).
            Pozycja("Postępowania podatkowe", "podatki", "postepowania_podatkowe"),
            Pozycja(
                "Profile ubezpieczeniowe",
                "kartoteki",
                "profile_ubezpieczeniowe",
                formy=TYLKO_JDG,
            ),
            Pozycja("Osoby i umowy", "kartoteki", "kartoteka_placowa"),
            Pozycja("Import historii", "historia", "import_historii"),
        ),
    ),
    Grupa(
        "Płace",
        "wyliczenia",
        "",
        (
            Pozycja("Lista płac", "wyliczenia", "lista_plac"),
            # Tor obu ksiąg: spółka też składa DRA i RCA za miesiąc z osobami zgłoszonymi.
            # Na Podatkach (tor KPiR) zostaje panel JDG; ten ekran go nie zawęża.
            Pozycja("DRA i RCA płatnika", "wyliczenia", "dra_rca_platnika"),
            Pozycja("PIT-4R i PIT-11", "wyliczenia", "deklaracje_place"),
        ),
    ),
    Grupa("Historia", "historia", "historia"),
)

#: `PozycjaSkrzynki.cel_nawigacji` (ETYKIETA z warstwy usług) -> klucz
#: ekranu w `_GRUPY`. Tłumaczenie jest TUTAJ, bo klucze ekranów zna
#: wyłącznie to okno: `uslugi.skrzynka` nazywa cel tak, jak nazywa go
#: `rozliczenie.Problem.cel_nawigacji` od dawna („Dokumenty", „Wysyłki"),
#: i nie ma prawa wiedzieć, że strona nazywa się `faktury_zakup`.
#:
#: Asercja przy budowie okna pilnuje tylko tego, że klucze istnieją. Że każda
#: etykieta, którą wpisują usługi, ma tu wpis, pilnuje
#: `test_etykiety_celow_z_uslug_maja_klucz` (test_gui_smoke). Brakujący wpis daje
#: przycisk „Przejdź do ekranu: …”, który po kliknięciu nic nie robi.
#:
#: Etykiety „Dziennik” i „Księgi” wychodzą tylko z problemów ksiąg handlowych
#: (`rozliczenie._problemy_ksiag`), więc żyją we wpisach dla tej formy. „Księgi”
#: to „Otwórz okres” i „Pokaż obroty”; ekran „Obroty i salda” pokazuje brak okresu
#: i obroty. „Księgi rachunkowe” (przekształcenie, otwarcie okresu) prowadzi na
#: „Zamknięcia”, gdzie stoi przycisk „Otwórz okres”.
#:
#: Dwa wpisy wymagają zdania osobno:
#:
#: * `Ustawienia firmy` -> `centrum_ustawienia_firmy`, a nie
#:   `ustawienia`: brak pola w `config.toml` (jedyne źródło tego celu)
#:   naprawia się na ekranie danych firmy, nie na ekranie roku
#:   podatkowego i środowiska KSeF.
#: * `Centrum systemu` -> `centrum_diagnostyka`: cel przychodzi wyłącznie
#:   z pozycji o milczącym automacie pobierania KSeF, a stan automatu
#:   pokazuje właśnie Diagnostyka (`uslugi.diagnostyka.StanSystemu
#:   .automat_blad`). Grupa `Centrum systemu` sama ekranem nie jest, więc
#:   „gdziekolwiek w Centrum" nie jest tu możliwą odpowiedzią.
#:
# ## Rodzaj księgi 
#:
#: Dwa cele prowadzą do ekranów, których podmiot na księgach handlowych
#: nie ma, więc słownik przestał być jeden. `Rozliczenie roczne` znika
#: całkowicie — źródło, które ten cel wystawia (`uslugi.skrzynka
#: ._pozycje_roczne`), liczy rozliczenie PIT osoby fizycznej, a na
#: spółce degraduje się jawnie do pasa z powodem nad tabelą Skrzynki.
#: `Podatki i deklaracje` (terminy skarbowe z terminarza — te SĄ wspólne
#: dla obu form) przesuwa się na `VAT i JPK`, bo to ekran VAT, który spółka ma;
#: pozycje CIT idą na `Podatek CIT`, a przycisk „Przejdź do ekranu”, który po
#: naciśnięciu nic nie robi, jest dokładnie tym defektem, przed którym
#: broni asercja niżej.
_CELE_SKRZYNKI: dict[str, str] = {
    "Bank": "bank",
    "Centrum systemu": "centrum_diagnostyka",
    "Dokumenty": "dokumenty",
    "DRA i RCA płatnika": "podatki",
    "Korespondencja z urzędem": "korespondencja_urzedu",
    "Rachunki bankowe": "rachunki_bankowe",
    "Faktury sprzedaży": "faktury_sprzedaz",
    "Faktury zakupu": "faktury_zakup",
    "Faktura zaliczkowa i rozliczeniowa": "faktury_zaliczkowe",
    "Historia": "historia",
    "Kartoteka płacowa": "kartoteka_placowa",
    "Osoby i umowy": "kartoteka_placowa",
    "Wypłaty wspólników i z umów": "deklaracje_place",
    "Podatki i deklaracje": "podatki",
    "Podatki lokalne": "podatki_lokalne",
    "Profile podatkowe": "profile_podatkowe",
    "Rozliczenie miesiąca": "zamkniecie_krok7",
    "VAT i JPK": "vat_jpk",
    "Rozliczenie roczne": "rozliczenie_roczne",
    "Księgi rachunkowe": "zamkniecia",
    "Środki trwałe": "srodki_trwale",
    "Ustawienia firmy": "centrum_ustawienia_firmy",
    "Wysyłki": "wysylki",
    "Wypłaty wspólników i z umów": "deklaracje_place",
    "Zamknięcia": "zamkniecia",
}

#: Nadpisania `_CELE_SKRZYNKI` dla ksiąg handlowych. `None` znaczy „ten
#: cel dla tej formy nie prowadzi nigdzie" — wiersz Skrzynki zostaje
#: (jest prawdziwy), ale bez przycisku nawigacji, bo `EkranSkrzynka`
#: wyłącza go przy pustym `cel_nawigacji`.
_CELE_SKRZYNKI_KSIEGI_HANDLOWE: dict[str, str | None] = {
    "Podatki i deklaracje": "vat_jpk",
    "Rozliczenie roczne": None,
    "Faktura zaliczkowa i rozliczeniowa": "faktury_zaliczkowe",
    "Dziennik": "dziennik",
    "Księgi": "obroty_salda",
    "Podatek CIT": "cit",
    "DRA i RCA płatnika": "dra_rca_platnika",
    "Podatki lokalne": None,
    "Profile podatkowe": None,
}

#: Nadpisania `_CELE_SKRZYNKI` dla spółki cywilnej. Prowadzi KPiR, więc `Faktura zaliczkowa`
#: zostaje, ale PIT-owe ekrany (`Podatki`, `Rozliczenie roczne`) są tylko dla JDG. DRA i RCA płatnika
#: spółka ma na Płacach (`dra_rca_platnika`), a panel na Podatkach zostaje dla JDG.
_CELE_SKRZYNKI_SPOLKA_CYWILNA: dict[str, str | None] = {
    "Podatki i deklaracje": "vat_jpk",
    "Rozliczenie roczne": None,
    "DRA i RCA płatnika": "dra_rca_platnika",
    "Profile podatkowe": None,
}


def cele_skrzynki(rodzaj_ksiegi: str, forma_prawna: str) -> dict[str, str]:
    """`PozycjaSkrzynki.cel_nawigacji` -> klucz ekranu, dla podmiotu o wskazanej formie prawnej.

    Rodzaj księgi wybiera nadpisania dla ksiąg handlowych, forma wybiera nadpisania dla
    spółki cywilnej (ta prowadzi KPiR, ale PIT-owe ekrany nie są jej)."""
    if forma_prawna == uslugi_spolka.FORMA_SPOLKI_CYWILNEJ:
        nadpisania: dict[str, str | None] = _CELE_SKRZYNKI_SPOLKA_CYWILNA
    elif rodzaj_ksiegi == KSIEGI_HANDLOWE:
        nadpisania = _CELE_SKRZYNKI_KSIEGI_HANDLOWE
    else:
        nadpisania = {}
    cele = dict(_CELE_SKRZYNKI)
    for etykieta, klucz in nadpisania.items():
        if klucz is None:
            cele.pop(etykieta, None)
        else:
            cele[etykieta] = klucz
    return cele

#: Przypięte na dole paska bocznego, za separatorem — tak jak na każdej
#: makiecie. `Ustawienia` (rok podatkowy, środowisko KSeF) trafiają tu, bo
#: to jest ustawienie SYSTEMU, nie dane księgowe; na płaskiej liście stały
#: dotąd między kartotekami a Centrum, bez żadnego powodu poza kolejnością
#: dopisywania.
_GRUPY_DOLNE: tuple[Grupa, ...] = (
    Grupa(
        "Centrum systemu",
        "centrum",
        "",
        (
            Pozycja("Podmioty", "kartoteki", "centrum_podmioty"),
            Pozycja("Ustawienia firmy", "centrum", "centrum_ustawienia_firmy"),
            Pozycja("Backup", "zamkniecie", "centrum_backup"),
            Pozycja("Diagnostyka", "kontrola", "centrum_diagnostyka"),
            Pozycja("Ustawienia", "centrum", "ustawienia"),
        ),
    ),
)


def grupy_nawigacji(
    rodzaj_ksiegi: str, forma_prawna: str, grupy: tuple[Grupa, ...] | None = None
) -> tuple[Grupa, ...]:
    """Nawigacja podmiotu o wskazanym rodzaju księgi i formie prawnej — czyli to,
    czym `_GRUPY` przestało być: stałą.

    Pozycja zostaje, gdy jej `ksiegi` obejmują rodzaj księgi ORAZ jej `formy` obejmują
    formę prawną. Grupa BEZLIŚCIOWA (sama jest ekranem) odpada, gdy jej `ksiegi` nie
    obejmują tego rodzaju. Grupa Z LIŚCIAMI odpada wtedy i tylko wtedy, gdy
    odpadły wszystkie jej liście — nagłówek bez ani jednego ekranu pod
    spodem byłby pozycją prowadzącą donikąd, czyli dokładnie tym, czego
    ten plik od początku odmawia.

    Funkcja jest czysta i publiczna, żeby test mógł zapytać o nawigację
    każdej formy bez budowania okna."""
    wynik: list[Grupa] = []
    for grupa in _GRUPY if grupy is None else grupy:
        if rodzaj_ksiegi not in grupa.ksiegi:
            continue
        dzieci = tuple(
            pozycja
            for pozycja in grupa.dzieci
            if rodzaj_ksiegi in pozycja.ksiegi and forma_prawna in pozycja.formy
        )
        if not grupa.klucz and not dzieci:
            continue
        wynik.append(grupa._replace(dzieci=dzieci))
    return tuple(wynik)


def klucze_ekranow(grupy: tuple[Grupa, ...]) -> tuple[str, ...]:
    """Klucze ekranów w kolejności nawigacji — grupa-ekran przed swoimi
    liśćmi, tak jak układa je `OknoGlowne._rozloz`."""
    klucze: list[str] = []
    for grupa in grupy:
        if grupa.klucz:
            klucze.append(grupa.klucz)
        klucze.extend(pozycja.klucz for pozycja in grupa.dzieci)
    return tuple(klucze)

#: Klucz pozycji menu pod awatarem, która NIE prowadzi do ekranu. Musi
#: być rozłączny z kluczami ekranów w `_GRUPY` — pilnuje tego asercja przy
#: budowie okna (ta sama, która sprawdza pozostałe pozycje menu).
_KLUCZ_O_PROGRAMIE = "o_programie"

#: Druga pozycja menu pod awatarem, która NIE prowadzi do ekranu:
#: sprawdzenie GitHub Releases o nową wersję. Rozłączny z kluczami
#: ekranów, jak `_KLUCZ_O_PROGRAMIE`; pilnuje tego asercja przy budowie
#: okna.
_KLUCZ_AKTUALIZACJA = "sprawdz_aktualizacje"

#: Menu pod awatarem. `None` znaczy
#: separator.
#:
#: Trzy pozycje, wszystkie prowadzące do czegoś, co ISTNIEJE: dwie do
#: ekranów wpiętych w nawigację, trzecia do okna z faktami o programie.
#: Czego tu nie ma — `Wyloguj`, `Zmień użytkownika`, `Mój profil` — i
#: dlaczego, mówi docstring `powloka.MenuUzytkownika`: program nie ma
#: kont, więc te pozycje nie miałyby czego zrobić.
_MENU_UZYTKOWNIKA: tuple[tuple[str, str] | None, ...] = (
    ("ustawienia", "Ustawienia"),
    ("centrum_diagnostyka", "Diagnostyka"),
    None,
    (_KLUCZ_O_PROGRAMIE, "O programie…"),
    (_KLUCZ_AKTUALIZACJA, "Sprawdź nową wersję…"),
)

#: Id poleceń wysyłanych do `WatekBazy` — routing wyniku w
#: `_wynik_gotowy`/`_blad`.
_POL_PULPIT = "pulpit"
_POL_KSIEGA = "ksiega"
_POL_EKSPORT = "eksport_ksiega"
_POL_PRZYCHOD = "przychod_ksiega"
_POL_WYDRUK = "ksiega_wydruk"
_POL_EKSPORT_ZAMKNIEC = "ksiega_eksport_zamkniec"
_POL_NATURA = "ksiega_natura"
_POL_KOREKTA_VAT = "ksiega_korekta_vat"
_POL_AKTUALIZACJA = "aktualizacja_sprawdz"
_POL_AKTUALIZACJA_KOPIA = "aktualizacja_kopia"
#: Okno zdalne: nowa wersja najpierw wchodzi na serwer, dopiero potem nowe okno instaluje się obok starego.
_ZDANIE_SERWER_PRZED_OKNEM = (
    "Najpierw wdróż tę wersję na serwerze, a nowe okno zainstaluj obok starego (docs/INSTALACJA-SERWERA.md)."
)
#: Okno zdalne przed kopią: kolejność w tekście to kopia, potem serwer, potem nowe okno.
_ZDANIE_PO_KOPII_SERWER = (
    "Po zrobieniu kopii wdróż tę wersję na serwerze, a nowe okno zainstaluj obok starego (docs/INSTALACJA-SERWERA.md)."
)
#: Sprawdzenie przy starcie (`[aktualizacja] sprawdzaj_przy_starcie`) ma
#: własne id, bo jego skutek na ekranie jest inny niż ręcznego: pasek
#: statusu zamiast okna komunikatu.
_POL_AKTUALIZACJA_START = "aktualizacja_przy_starcie"


def _osoba_z_konfiguracji(cfg: Konfiguracja, zapasowo: str) -> str:
    """Kogo pokazuje awatar: imię i nazwisko podatnika z `config.toml`.

    Zapasowo nazwa firmy — nie pusty napis. Przy jednoosobowej
    działalności firma i człowiek to i tak ta sama osoba, więc inicjały z
    nazwy firmy są przybliżeniem, a nie zmyśleniem; brak sekcji
    `podatnik` w konfiguracji nie ma prawa zostawić w pasku pustego
    kółka."""
    podatnik = cfg.dane_surowe.get("podatnik", {})
    czlony = [
        str(podatnik.get(pole, "")).strip() for pole in ("imie", "nazwisko")
    ]
    osoba = " ".join(czlon for czlon in czlony if czlon)
    return osoba or zapasowo


#: Opis środowiska testowego na pasie stanu.
_TEKST_PROBNY = OPIS_SRODOWISKA[SRODOWISKO_TEST]


class OknoGlowne(QMainWindow):
    #: (entity_id) — właściciel wybrał w nagłówku INNY podmiot niż
    #: otwarty. Okno samo bazy nie przełącza: wymiana kontekstu (config,
    #: wątek, stan, okno) należy do `gui.przelaczanie.PrzelacznikPodmiotu`,
    #: bo okno nie może przeżyć własnej wymiany. Emitowane PO podbiciu
    #: rewizji powłoki, więc odpowiedzi zlecone dla poprzedniej firmy są
    #: już wtedy unieważnione.
    zadano_przelaczenie_podmiotu = Signal(str)
    #: (cel, komunikat) — ekran zapisał `config.toml` i prosi o przeładowanie: okno wczyta config od nowa,
    #: zbuduje się na nim od zera i pokaże ekran `cel` z komunikatem. Podpina to `gui.przelaczanie.PrzelacznikPodmiotu`.
    zadano_przeladowanie_configu = Signal(str, str)

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent=None,
        *,
        podmioty: Sequence[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan

        self._nazwa_firmy = cfg.dane_surowe.get("firma", {}).get("nazwa", "Księgowość")
        self.setWindowTitle(tytul_okna(self._nazwa_firmy, stan.ksef_srodowisko))
        self.resize(1100, 700)

        # Powłoka — kontekst budowany TUTAJ, a nie przyjmowany
        # argumentem, bo sygnatura `OknoGlowne(cfg, watek, stan)` jest
        # używana przez `zrzuty_gui.py` i cztery pliki testów.
        self.kontekst_powloki = KontekstPowloki(cfg.firma_nip, self)
        self._okres = uslugi_okres.miesiac_startowy(cfg, date.today())
        self._okres_startowy = self._okres
        self._do_odswiezenia: set[Any] = set()
        self._tekst_kopii = ""
        self._tekst_bledu = ""
        self._tekst_srodowiska = ""
        self._chwila_pulpitu: datetime | None = None
        self._stan_kopii: StanKopii | None = None
        self._naglowek = NaglowekProgramu(
            self._nazwa_firmy,
            # Lista podmiotów pochodzi z rejestru (`uslugi.rejestr_podmiotow`)
            # i wchodzi tu gotowa, bo okno nie ma prawa decydować, jakie
            # firmy istnieją — patrz `gui.przelaczanie.pozycje_podmiotow`,
            # które gwarantuje, że podmiot TEGO okna jest pierwszy.
            # `None` (test, `zrzuty_gui.py`) znaczy „wiadomo tylko o
            # firmie z otwartego config.toml" i daje listę jednoelementową
            # — to samo, co okno pokazywało przed.
            tuple(podmioty)
            if podmioty
            else ((cfg.firma_nip, f"NIP {cfg.firma_nip}"),),
            stan.ksef_srodowisko,
        )
        self._naglowek.firma_wybrana.connect(self._podmiot_wybrany_w_naglowku)
        self._naglowek.okres_zmieniony.connect(self._zmien_okres)
        self._naglowek.ustaw_okres(self._okres)
        self.kontekst_powloki.podmiot_zmieniony.connect(self._podmiot_zmieniony)
        self.kontekst_powloki.dane_zapisane.connect(self.odswiez_po_zapisie)

        self._pas_stanu = PasStanu()
        self._tekst_srodowiska = _TEKST_PROBNY if stan.ksef_srodowisko == "test" else ""
        self._odswiez_pas_stanu()
        self._pasek_powrotu = PasekPowrotu()
        self._pasek_powrotu.powrot.connect(self._zmien_okres)

        # Odświeżenie kopii w pasie stanu istnieje tylko przy kopii z serwera (`WatekZdalny`).
        self._pas_stanu.pokaz_odswiez(isinstance(watek, WatekZdalny))

        # Rodzaj księgi rozstrzyga, KTÓRE ekrany w ogóle powstają (
        # Odczytany raz i zapamiętany, bo pytany jest
        # w kilku miejscach konstruktora, a `Konfiguracja.rodzaj_ksiegi`
        # ODMAWIA dla configu bez `forma_prawna` — jedno miejsce odmowy
        # daje jeden komunikat zamiast kilku takich samych.
        self._rodzaj_ksiegi = cfg.rodzaj_ksiegi
        kpir = self._rodzaj_ksiegi == KPIR
        ksiegi_handlowe = self._rodzaj_ksiegi == KSIEGI_HANDLOWE
        # Ekrany PIT-u osoby fizycznej i ekran wspólników pytają predykatów z usług, nie porównują formy.
        jdg = uslugi_kpir.placi_pit_osoby_fizycznej(cfg)
        spolka_cywilna = uslugi_spolka.jest_spolka_cywilna(cfg)
        forma_prawna = cfg.forma_prawna

        # Forma prawna do paska górnego (brama 6: „JDG i spółka pokazują
        # właściwą nawigację i formę prawną"). Ustawiana TUTAJ, a nie w
        # konstruktorze `NaglowekProgramu` kilkanaście linii wyżej,
        # świadomie: `cfg.forma_prawna` ODMAWIA dla configu bez tego pola,
        # a jedynym miejscem tej odmowy ma zostać `cfg.rodzaj_ksiegi`
        # linijkę wyżej — inaczej ten sam brak dawałby dwa różne
        # komunikaty, zależnie od tego, co zdążyło się zbudować pierwsze.
        self._naglowek.ustaw_forme_prawna(cfg.forma_prawna)

        self._stos_ekranow = QStackedWidget()
        self._ekran_pulpit = EkranPulpit()
        # `None` znaczy „tej formy prawnej ten ekran nie dotyczy" — nie
        # „jeszcze nie zbudowany". Kolejność budowania została DOKŁADNIE
        # ta sama, co przed część ekranów zleca pobranie już we
        # własnym konstruktorze, więc przestawienie ich zmieniałoby
        # kolejność zleceń w kolejce wątku roboczego.
        self._ekran_ksiega = EkranKsiega() if kpir else None
        # Eksport księgi zapisuje serwer (tryb zdalny): panel pobiera plik do katalogu podręcznego.
        self._panel_eksportu_ksiegi: PanelPlikowSerwera | None = None
        if self._ekran_ksiega is not None:
            self._panel_eksportu_ksiegi = PanelPlikowSerwera(
                watek, self._ekran_ksiega, nazwa_rodzaju="eksport księgi"
            )
            self._panel_eksportu_ksiegi.setObjectName("ksiega_eksport_serwera")
            self._ekran_ksiega.dodaj_do_paska(self._panel_eksportu_ksiegi)
        self._ekran_zamkniecia = EkranZamkniecia(cfg, watek, stan)
        self._ekran_dokumenty = EkranDokumenty(cfg, watek)
        self._ekran_bank = EkranBank(cfg, watek)
        self._ekran_kontrola_miesiaca = EkranKontrolaMiesiaca(cfg, watek)
        self._ekran_wyliczenia_miesiaca = EkranWyliczeniaMiesiaca(cfg, watek)
        self._ekran_wysylki_miesiaca = EkranWysylkiMiesiaca(cfg, watek, stan)
        self._ekran_platnosci_miesiaca = EkranPlatnosciMiesiaca(cfg, watek)
        self._ekran_podsumowanie_miesiaca = (
            EkranPodsumowanieMiesiaca(cfg, watek) if jdg else None
        )
        self._ekran_zamkniecie_krok7 = EkranZamkniecieKrok7(cfg, watek)
        self._ekran_remanenty = EkranRemanenty(cfg, watek) if kpir else None
        self._ekran_rozliczenie_roczne = (
            EkranRozliczenieRoczne(cfg, watek) if jdg else None
        )
        self._ekran_pit11_danina = EkranPit11Danina(cfg, watek) if jdg else None
        self._ekran_faktury = EkranFakturySprzedazy(cfg, watek, stan)
        self._ekran_faktury_zakupu = EkranFakturyZakupu(cfg, watek, stan)
        self._ekran_faktury_zaliczkowe = EkranFakturyZaliczkowej(cfg, watek, stan)
        self._ekran_faktury_korekty = EkranFakturyKorekty(cfg, watek, stan)
        self._ekran_kontrahenci = EkranKontrahenci(cfg, watek, stan)
        self._ekran_import_historii = EkranImportHistorii(cfg, watek)
        self._ekran_srodki_trwale = EkranSrodkiTrwale(cfg, watek)
        self._ekran_ile_odlozyc = EkranIleOdlozyc(cfg, watek)
        self._ekran_podatki = EkranPodatki(cfg, watek, stan) if jdg else None
        self._ekran_ryczalt = EkranRyczalt(cfg, watek, stan) if jdg else None
        self._ekran_rachunki_bankowe = EkranRachunkiBankowe(cfg, watek)
        self._ekran_prognoza_gotowki = EkranPrognozaGotowki(cfg, watek)
        self._ekran_profile_podatkowe = (
            EkranProfilePodatkowe(cfg, watek) if jdg else None
        )
        self._ekran_postepowania_podatkowe = EkranPostepowanPodatkowych(cfg, watek)
        self._ekran_korespondencja_urzedu = EkranKorespondencjiUrzedu(cfg, watek)
        self._ekran_profile_ubezpieczeniowe = (
            EkranProfileUbezpieczeniowe(cfg, watek) if jdg else None
        )
        self._ekran_wspolnicy_spolki = (
            EkranWspolnicySpolki(cfg, watek) if spolka_cywilna else None
        )
        self._ekran_kartoteka_placowa = EkranKartotekaPlacowa(cfg, watek)
        self._ekran_lista_plac = EkranListaPlac(cfg, watek)
        self._ekran_deklaracje_place = EkranDeklaracjePlace(cfg, watek)
        self._ekran_dra_rca_platnika = EkranDraRcaPlatnika(cfg, watek)
        self._ekran_vat_jpk = EkranVatJpk(cfg, watek, stan)
        self._ekran_vat_ue = EkranVatUe(cfg, watek)
        self._ekran_sme = EkranSme(cfg, watek)
        self._ekran_oss = EkranOss(cfg, watek)
        self._ekran_ustawienia = EkranUstawienia(cfg, watek, stan)
        self._ekran_centrum_podmioty = EkranCentrumPodmioty(cfg, watek)
        self._ekran_centrum_ustawienia_firmy = EkranCentrumUstawieniaFirmy(cfg, watek)
        self._ekran_centrum_ustawienia_firmy.przeladowanie_zadane.connect(self.zadano_przeladowanie_configu)
        self._ekran_centrum_backup = EkranCentrumBackup(cfg, watek)
        self._ekran_centrum_diagnostyka = EkranCentrumDiagnostyka(cfg, watek)
        self._ekran_skrzynka = EkranSkrzynka(cfg, watek)
        self._ekran_historia = EkranHistoria(cfg, watek)
        # Ekrany ksiąg handlowych. Budowane na KOŃCU, a nie w
        # grupie `Księgowość`, do której należą w nawigacji: nawigacja i
        # kolejność budowania to dwie różne rzeczy (patrz `_rozloz`), a
        # dopisanie ich tutaj zostawia kolejność zleceń podmiotu na KPiR
        # bit w bit taką, jaka była — czyli i jego kadry zrzutów też.
        self._ekran_plan_kont = EkranPlanKont(cfg, watek) if ksiegi_handlowe else None
        self._ekran_dziennik = EkranDziennik(cfg, watek) if ksiegi_handlowe else None
        self._ekran_obroty_salda = (
            EkranObrotySalda(cfg, watek) if ksiegi_handlowe else None
        )
        self._ekran_sprawozdanie = (
            EkranSprawozdanie(cfg, watek) if ksiegi_handlowe else None
        )
        self._ekran_polityka = (
            EkranPolityka(cfg, watek) if ksiegi_handlowe else None
        )
        self._ekran_cit = EkranCit(cfg, watek) if ksiegi_handlowe else None
        self._ekran_estonski = EkranEstonski(cfg, watek) if ksiegi_handlowe else None
        self._ekran_jpk_kr_pd = EkranJpkKrPd(cfg, watek) if ksiegi_handlowe else None
        self._ekran_podatki_lokalne = EkranPodatkiLokalne(cfg, watek) if kpir else None
        self._ekran_czynnosci_cywilnoprawne = EkranCzynnosciCywilnoprawne(cfg, watek) if kpir else None

        # Klucz -> widget. Zastępuje dwudziestotrzygałęziowy łańcuch
        # `if nazwa == "..."`, który stał tu wcześniej: łańcuch dopasowywał
        # ekran po ETYKIECIE widocznej w nawigacji, więc zmiana napisu
        # („Rozliczenie — Dokumenty" -> „Dokumenty miesiąca", czyli
        # dokładnie to, co robi ta przebudowa) wywracała go asercją. Klucz
        # jest stały i niewidoczny, etykieta jest zmienna i widoczna — to
        # są dwie różne rzeczy i teraz mają dwa różne miejsca.
        #
        # Od wartością bywa `None` — ekran, którego ta forma prawna
        # nie ma. Słownik `ekrany` niżej takie wpisy odsiewa, więc klucz
        # NIEZBUDOWANEGO ekranu nie istnieje: nawigacja prowadząca do
        # niego wywraca budowę okna asercją, zamiast dawać pustą stronę.
        wszystkie: dict[str, QWidget | None] = {
            "pulpit": self._ekran_pulpit,
            "ksiega": self._ekran_ksiega,
            "zamkniecia": self._ekran_zamkniecia,
            "dokumenty": self._ekran_dokumenty,
            "bank": self._ekran_bank,
            "prognoza_gotowki": self._ekran_prognoza_gotowki,
            "kontrola": self._ekran_kontrola_miesiaca,
            "wyliczenia": self._ekran_wyliczenia_miesiaca,
            "wysylki": self._ekran_wysylki_miesiaca,
            "platnosci": self._ekran_platnosci_miesiaca,
            "podsumowanie_miesiaca": self._ekran_podsumowanie_miesiaca,
            "zamkniecie_krok7": self._ekran_zamkniecie_krok7,
            "remanenty": self._ekran_remanenty,
            "rozliczenie_roczne": self._ekran_rozliczenie_roczne,
            "pit11_danina": self._ekran_pit11_danina,
            "faktury_sprzedaz": self._ekran_faktury,
            "faktury_zakup": self._ekran_faktury_zakupu,
            "faktury_zaliczkowe": self._ekran_faktury_zaliczkowe,
            "faktury_korekty": self._ekran_faktury_korekty,
            "kontrahenci": self._ekran_kontrahenci,
            "import_historii": self._ekran_import_historii,
            "srodki_trwale": self._ekran_srodki_trwale,
            "podatki": self._ekran_podatki,
            "ryczalt": self._ekran_ryczalt,
            "ile_odlozyc": self._ekran_ile_odlozyc,
            "rachunki_bankowe": self._ekran_rachunki_bankowe,
            "profile_podatkowe": self._ekran_profile_podatkowe,
            "postepowania_podatkowe": self._ekran_postepowania_podatkowe,
            "profile_ubezpieczeniowe": self._ekran_profile_ubezpieczeniowe,
            "korespondencja_urzedu": self._ekran_korespondencja_urzedu,
            "kartoteka_placowa": self._ekran_kartoteka_placowa,
            "lista_plac": self._ekran_lista_plac,
            "deklaracje_place": self._ekran_deklaracje_place,
            "dra_rca_platnika": self._ekran_dra_rca_platnika,
            "vat_jpk": self._ekran_vat_jpk,
            "vat_ue": self._ekran_vat_ue,
            "sme": self._ekran_sme,
            "oss": self._ekran_oss,
            "ustawienia": self._ekran_ustawienia,
            "centrum_podmioty": self._ekran_centrum_podmioty,
            "centrum_ustawienia_firmy": self._ekran_centrum_ustawienia_firmy,
            "centrum_backup": self._ekran_centrum_backup,
            "centrum_diagnostyka": self._ekran_centrum_diagnostyka,
            "skrzynka": self._ekran_skrzynka,
            "historia": self._ekran_historia,
            "plan_kont": self._ekran_plan_kont,
            "dziennik": self._ekran_dziennik,
            "obroty_salda": self._ekran_obroty_salda,
            "sprawozdanie": self._ekran_sprawozdanie,
            "polityka": self._ekran_polityka,
            "cit": self._ekran_cit,
            "estonski": self._ekran_estonski,
            "jpk_kr_pd": self._ekran_jpk_kr_pd,
            "podatki_lokalne": self._ekran_podatki_lokalne,
            "wspolnicy_spolki": self._ekran_wspolnicy_spolki,
            "czynnosci_cywilnoprawne": self._ekran_czynnosci_cywilnoprawne,
        }
        ekrany: dict[str, QWidget] = {
            klucz: widget
            for klucz, widget in wszystkie.items()
            if widget is not None
        }

        #: klucz ekranu -> numer strony w stosie, czyli zarazem numer
        #: liścia w nawigacji (jedna pętla buduje oba, patrz `_rozloz`).
        #: Potrzebny, bo pasek procesu na Pulpicie prowadzi do ekranów po
        #: KLUCZU — ekran nie ma prawa wiedzieć, którym numerem jest
        #: „Kontrola", bo numer zmienia się przy każdej zmianie nawigacji,
        #: a klucz nie.
        self._numer_ekranu: dict[str, int] = {}

        def _rozloz(
            grupy: tuple[Grupa, ...],
        ) -> list[tuple[str, str, list[tuple[str, str]]]]:
            """Rozkłada strukturę nawigacji na dwie rzeczy naraz: opis dla
            paska bocznego (etykiety i ikony) ORAZ strony stosu ekranów, w
            tej samej kolejności. Jedna pętla, żeby numer liścia w pasku i
            indeks strony w stosie nie mogły się rozjechać."""
            opis: list[tuple[str, str, list[tuple[str, str]]]] = []
            for grupa in grupy:
                dzieci_opis: list[tuple[str, str]] = []
                if grupa.klucz:
                    self._numer_ekranu[grupa.klucz] = self._stos_ekranow.count()
                    self._stos_ekranow.addWidget(ekrany[grupa.klucz])
                for pozycja in grupa.dzieci:
                    dzieci_opis.append((pozycja.etykieta, pozycja.ikona))
                    self._numer_ekranu[pozycja.klucz] = self._stos_ekranow.count()
                    self._stos_ekranow.addWidget(ekrany[pozycja.klucz])
                opis.append((grupa.etykieta, grupa.ikona, dzieci_opis))
            return opis

        self._rozeslij_okres()
        grupy_gorne = grupy_nawigacji(self._rodzaj_ksiegi, forma_prawna)
        grupy_dolne = grupy_nawigacji(self._rodzaj_ksiegi, forma_prawna, _GRUPY_DOLNE)

        # ZAPADKA wprost: „pozycja nawigacji dla ekranu
        # nieistniejącego w danej formie prawnej ma wywalać test, nie
        # prowadzić do zaślepki". Sprawdzana PRZED `_rozloz`, bo tam
        # rozjazd dałby `KeyError` bez zdania o tym, czego brakuje i
        # dlaczego — a to jest różnica między awarią, którą da się
        # przeczytać, a śladem stosu.
        klucze_nawigacji = klucze_ekranow(grupy_gorne + grupy_dolne)
        bez_widgetu = sorted(k for k in klucze_nawigacji if k not in ekrany)
        assert not bez_widgetu, (
            f"nawigacja podmiotu na księgach {self._rodzaj_ksiegi!r} i formie {forma_prawna!r} prowadzi do "
            f"ekranów, których to okno nie zbudowało: {bez_widgetu} — porównaj "
            "pola `ksiegi` i `formy` w `_GRUPY` z warunkami budowy ekranów wyżej"
        )
        # I w drugą stronę: ekran zbudowany, ale nieosiągalny z nawigacji,
        # jest kodem, który tylko wygląda na działający.
        bez_pozycji = sorted(set(ekrany) - set(klucze_nawigacji))
        assert not bez_pozycji, (
            f"okno zbudowało ekrany spoza nawigacji podmiotu na księgach "
            f"{self._rodzaj_ksiegi!r}: {bez_pozycji} — nie da się do nich wejść"
        )

        opis_gorny = _rozloz(grupy_gorne)
        opis_dolny = _rozloz(grupy_dolne)

        liczba_ekranow = sum(
            max(1, len(grupa.dzieci)) for grupa in grupy_gorne + grupy_dolne
        )
        assert self._stos_ekranow.count() == liczba_ekranow == len(ekrany), (
            "rozjazd nawigacji ze stosem ekranów: "
            f"{self._stos_ekranow.count()} stron, {liczba_ekranow} liści, "
            f"{len(ekrany)} zbudowanych ekranów — każdy ekran ma być w "
            "nawigacji dokładnie raz"
        )
        # Siedem kroków paska procesu na Pulpicie to siedem TYCH SAMYCH
        # ekranów. Sprawdzone tutaj, przy budowie okna, a nie przy
        # kliknięciu: literówka w kluczu daje wtedy krok, który po prostu
        # nic nie robi, i nikt się o tym nie dowie.
        brakujace = [k for _, k, _, _ in KROKI_PULPITU if k not in self._numer_ekranu]
        assert not brakujace, (
            f"kroki procesu na Pulpicie prowadzą do nieistniejących ekranów: "
            f"{brakujace} — porównaj `screens.pulpit.KROKI` z `_GRUPY`"
        )
        # Ta sama zapadka dla celów nawigacji ze Skrzynki pracy — patrz
        # `_CELE_SKRZYNKI`. Sprawdzana przy BUDOWIE okna, nie przy
        # kliknięciu: literówka w kluczu daje inaczej przycisk, który po
        # naciśnięciu nie robi nic, i nikt się o tym nie dowie.
        self._cele_skrzynki = cele_skrzynki(self._rodzaj_ksiegi, forma_prawna)
        self._ekran_skrzynka.ustaw_cele_otwieralne(frozenset(self._cele_skrzynki))
        cele_bez_ekranu = sorted(
            klucz
            for klucz in self._cele_skrzynki.values()
            if klucz not in self._numer_ekranu
        )
        assert not cele_bez_ekranu, (
            "Skrzynka pracy odsyła do nieistniejących ekranów: "
            f"{cele_bez_ekranu} (księgi: {self._rodzaj_ksiegi!r}) — porównaj "
            "`cele_skrzynki` z `grupy_nawigacji`"
        )

        # Menu pod awatarem. Wpięte TUTAJ, a nie
        # przy budowie nagłówka, bo dopiero teraz istnieje `_numer_ekranu`
        # — a bez niego asercja niżej nie miałaby czego sprawdzić.
        self._naglowek.ustaw_osobe(_osoba_z_konfiguracji(cfg, self._nazwa_firmy))
        self._naglowek.menu_uzytkownika.ustaw_pozycje(_MENU_UZYTKOWNIKA)
        self._naglowek.menu_uzytkownika.pozycja_wybrana.connect(
            self._wybrano_w_menu_uzytkownika
        )
        # Ta sama zapadka, co przy krokach procesu na Pulpicie: pozycja
        # menu prowadząca do nieistniejącego ekranu ma wywrócić budowę
        # okna, a nie po cichu nic nie robić po kliknięciu.
        bez_ekranu = [
            klucz
            for klucz in self._naglowek.menu_uzytkownika.klucze()
            if (
                klucz not in (_KLUCZ_O_PROGRAMIE, _KLUCZ_AKTUALIZACJA)
                and klucz not in self._numer_ekranu
            )
        ]
        assert not bez_ekranu, (
            f"menu pod awatarem prowadzi do nieistniejących ekranów: {bez_ekranu} — "
            "porównaj `_MENU_UZYTKOWNIKA` z `_GRUPY`"
        )

        self._nawigacja = NawigacjaBoczna(opis_gorny, opis_dolny)
        self._nawigacja.currentRowChanged.connect(self._przelacz_ekran_nawigacji)
        self._nawigacja.setCurrentRow(0)

        # `QHBoxLayout` zamiast `QSplitter`: pasek boczny ma
        # STAŁĄ szerokość (`styl.SZEROKOSC_NAWIGACJI`),
        # a nie krawędź do przeciągania. Splitter dawał się zresztą
        # zwinąć do zera i zostawiał okno bez nawigacji.
        srodek = QWidget()
        uklad_srodka = QHBoxLayout(srodek)
        uklad_srodka.setContentsMargins(0, 0, 0, 0)
        uklad_srodka.setSpacing(0)
        uklad_srodka.addWidget(self._nawigacja)
        uklad_srodka.addWidget(self._stos_ekranow, 1)

        centralny = QWidget()
        uklad = QVBoxLayout(centralny)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.setSpacing(0)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._pas_stanu)
        uklad.addWidget(self._pasek_powrotu)
        uklad.addWidget(srodek, 1)
        self.setCentralWidget(centralny)


        self._ekran_pulpit.krok_wybrany.connect(self._pokaz_ekran)
        self._ekran_skrzynka.zadano_ekran.connect(self._pokaz_ekran_z_skrzynki)
        self._ekran_ustawienia.srodowisko_zmienione.connect(self._srodowisko_zmienione)
        if self._ekran_ksiega is not None:
            self._ekran_ksiega.przycisk_eksport.clicked.connect(self._eksportuj_ksiege)
            self._ekran_ksiega.natura_zadana.connect(self._ustaw_natura_ksiegi)
            self._ekran_ksiega.przychod_zadany.connect(self._zaksieguj_przychod)
            self._ekran_ksiega.przycisk_wydruk.clicked.connect(self._drukuj_ksiege)
            self._ekran_ksiega.przycisk_eksport_zamkniec.clicked.connect(self._eksportuj_zamkniecia)
            self._ekran_ksiega.korekta_vat_zadana.connect(self._korekta_vat_ksiegi)
            # Lustro linii dla `_ekran_pulpit` wyżej — ten sam sygnał, ten
            # sam odbiorca. CTA pustej księgi („Przejdź do pierwszego
            # kroku") emituje KLUCZ ekranu, a `_pokaz_ekran` przyjmuje go
            # bez pytania; nieznany klucz jest po prostu cichy. Bez tej
            # linii przycisk był no-opem: sygnał leciał donikąd.
            self._ekran_ksiega.krok_wybrany.connect(self._pokaz_ekran)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        if isinstance(self._watek, WatekZdalny):
            self._pokaz_stan_kopii(self._watek.aktualny_stan_kopii)
            self._watek.stan_kopii.connect(self._pokaz_stan_kopii)
            self._ekran_pulpit.ustaw_stan_kopii(self._watek.aktualny_stan_kopii)
            self._watek.stan_kopii.connect(self._ekran_pulpit.ustaw_stan_kopii)
            self._watek.kopia_odswiezona.connect(self._kopia_odswiezona)
            self._pas_stanu.odswiez_zadano.connect(self._watek.odswiez_kopie)
            # Wiek kopii przelicza się co minutę: „5 min temu” starzeje się bez żadnego zdarzenia.
            zdalny = self._watek
            self._zegar_kopii = QTimer(self)
            self._zegar_kopii.timeout.connect(lambda: self._pokaz_stan_kopii(zdalny.aktualny_stan_kopii))
            self._zegar_kopii.start(60_000)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_PULPIT, self._blad)
        router.zarejestruj(_POL_KSIEGA, self._blad)
        router.zarejestruj(_POL_EKSPORT, self._blad)
        router.zarejestruj(_POL_PRZYCHOD, self._blad)
        router.zarejestruj(_POL_WYDRUK, self._blad)
        router.zarejestruj(_POL_EKSPORT_ZAMKNIEC, self._blad)
        router.zarejestruj(_POL_NATURA, self._blad)
        router.zarejestruj(_POL_KOREKTA_VAT, self._blad)
        router.zarejestruj(_POL_AKTUALIZACJA, self._blad)
        router.zarejestruj(_POL_AKTUALIZACJA_KOPIA, self._blad)
        router.zarejestruj(_POL_AKTUALIZACJA_START, self._blad_sprawdzenia_startowego)
        # `OknoGlowne` żyje przez cały czas działania aplikacji — jest
        # naturalnym odbiorcą ostatniej instancji dla `id_polecenia` bez
        # zarejestrowanego właściciela (patrz `router_bledow.py`,
        # `gui/README.md`).
        router.ustaw_domyslnego(self._blad)

        #: okno ma OSTATNIE słowo w sprawie tego,
        # czyją powłoką wątek stempluje koperty — stąd to wywołanie stoi
        # PO zbudowaniu wszystkich ekranów, a nie zaraz po zbudowaniu
        # powłoki wyżej.
        #
        # Zmierzone, wprost, bo wcześniejszy opis tego miejsca
        # był nieprawdziwy w obie strony. Wątek dostaje powłokę leniwie, z
        # `dialogi.PowlokaEkranu._zwiaz`, a ta ustawia `self._okno or
        # self._wlasny`. Kilka ekranów (`rachunki_bankowe`,
        # `profile_podatkowe`, `profile_ubezpieczeniowe`, `vat_jpk`) zleca
        # pobranie JUŻ WE WŁASNYM KONSTRUKTORZE — czyli zanim
        # `_stos_ekranow.addWidget` wpięło je pod okno. `znajdz_powloke`
        # zwraca wtedy `None`, więc wątek dostawał kontekst PRYWATNY
        # ekranu: kopię zbudowaną z `cfg.firma_nip`, której nagłówek nigdy
        # nie przełącza. Zlecenia własne okna (Pulpit, księga, eksport)
        # szły potem właśnie z tą kopią.
        #
        # Dopóki podmiot był jeden, dawało to ten sam NIP i nie było tego
        # widać — dokładnie ta sama niewidzialność, którą dawał fallback
        # z. Przy przełączniku podmiotu powłoka okna jest jedyną, która
        # o przełączeniu wie, więc to ona ma być w wątku.
        self._watek.ustaw_powloke(self.kontekst_powloki)

        self._odswiez_dane()

        # Sprawdzenie nowej wersji przy starcie: WYŁĄCZNIE, gdy użytkownik
        # włączył flagę (domyślnie okno w ogóle nie łączy się z siecią).
        # Właściwość
        # `aktualizacja_sprawdzaj_przy_starcie` odmawia dla wartości nie-bool,
        # więc zły klucz w configu wywraca start komunikatem o configu, a nie
        # cichym pominięciem sprawdzenia (program nie zgaduje).
        if cfg.aktualizacja_sprawdzaj_przy_starcie:
            self._sprawdz_aktualizacje(przy_starcie=True)

    # --- pobieranie danych (wątek roboczy) ---

    def _przelacz_ekran_nawigacji(self, indeks: int) -> None:
        # Zwolnienie SME, korespondencja, kartoteka płacowa, Księga, Kontrahenci, Podsumowanie miesiąca i postępowania
        # czytają dane wprost z bazy. Zapis w innym ekranie (np. faktura SME) albo w innym kliencie (kopia z serwera)
        # zmienia ich listy, więc przy wejściu czytają je od nowa, a nie z chwili budowy okna. Umowy kartoteki idą też
        # do panelu ZUS na tym samym ekranie.
        self._stos_ekranow.setCurrentIndex(indeks)
        ekran = self._stos_ekranow.widget(indeks)
        if ekran in self._do_odswiezenia:
            # Oznaczony ekran czyta przy wejściu raz, przez `_doczytaj`; drugi odczyt niżej dublowałby zapytanie.
            self._doczytaj(ekran)
            return
        if ekran is self._ekran_sme:
            self._ekran_sme.odswiez()
        elif ekran is self._ekran_korespondencja_urzedu:
            self._ekran_korespondencja_urzedu.odswiez()
        elif ekran is self._ekran_kartoteka_placowa:
            self._ekran_kartoteka_placowa.odswiez()
        elif ekran is self._ekran_postepowania_podatkowe:
            self._ekran_postepowania_podatkowe.odswiez()
        elif ekran is self._ekran_kontrahenci:
            self._ekran_kontrahenci.odswiez()
        elif ekran is self._ekran_ksiega:
            self._czytaj_ksiege()
        elif self._ekran_podsumowanie_miesiaca is not None and ekran is self._ekran_podsumowanie_miesiaca:
            self._ekran_podsumowanie_miesiaca.odswiez()

    def _kopia_odswiezona(self) -> None:
        """Kopia z serwera zastąpiła dane tego samego podmiotu. Ekrany się nie czyścą; każdy, który ma co
        czytać z kopii, robi to przez `PowlokaEkranu` (`na_odswiezenie_kopii`). Sygnał idzie przed odczytem pulpitu."""
        self.kontekst_powloki.kopia_odswiezona.emit()
        self._odswiez_dane()

    def _czytaj_ksiege(self) -> None:
        """Odczyt wierszy KPiR dla Księgi. Wołany z odświeżenia danych i przy wejściu na ekran Księgi.
        Rok bierze się z nagłówka, tak jak reszta ekranów miesięcznych."""
        if self._ekran_ksiega is not None:
            self._zlec_ksiege(int(self._okres[:4]))

    def _odswiez_dane(self) -> None:
        rok = int(self._okres[:4])
        # Data danych dotyczy zestawu, którego okno już nie pokazuje po zmianie miesiąca.
        self._chwila_pulpitu = None
        for ekran in self._ekrany_miesieczne():
            self._do_odswiezenia.add(ekran)
        self._doczytaj(self._stos_ekranow.currentWidget())
        self._naglowek.status.pracuje(f"Wczytywanie danych za rok {rok}…")
        # `kontekst_powloki.wyslij` zamiast `watek.wykonaj` — zapamiętuje
        # rewizję, w której zlecenie powstało, żeby odpowiedź sprzed
        # przełączenia podmiotu nie wpadła do świeżo przełączonego ekranu
        # (patrz `gui/kontekst_powloki.py`).
        self.kontekst_powloki.wyslij(
            self._watek, _POL_PULPIT, polecenia.pobierz_dane_pulpitu, rok
        )
        # Odczyt KPiR zlecany wyłącznie wtedy, gdy jest ekran, który go
        # pokaże. Bez tego warunku okno spółki wołałoby `kpir.widok
        # .wiersze_roku` na bazie, która wprawdzie MA tabelę `kpir_wpis`
        # ale nie
        # ma prawa mieć w niej ani jednego wiersza; zlecenie kosztowałoby
        # turę kolejki, żeby nikomu niczego nie pokazać.
        self._czytaj_ksiege()
        self._ekran_zamkniecia.odswiez()
        # Rok remanentów bierze się z nagłówka, nie z zegara: ekran dostaje go przy każdym odświeżeniu.
        # To samo odświeżenie wczytuje sekcję zakończenia działalności, która czyta stan z configu i bazy. Bez niego
        # zostaje napis „Wczytywanie stanu…” i wyszarzone przyciski, aż właściciel naciśnie „Pokaż” (C120#3).
        if self._ekran_remanenty is not None:
            self._ekran_remanenty.ustaw_rok(rok)
            self._ekran_remanenty.odswiez()
        self._ekran_kontrahenci.odswiez()
        self._ekran_srodki_trwale.odswiez()
        if self._ekran_pit11_danina is not None:
            self._ekran_pit11_danina.odswiez()
        # Po zapisie w innym ekranie (faktura SME, kurs) i po pobraniu kopii z serwera te ekrany czytają dane od nowa.
        self._ekran_sme.odswiez()
        self._ekran_korespondencja_urzedu.odswiez()
        self._ekran_postepowania_podatkowe.odswiez()
        if self._ekran_podatki is not None:
            self._ekran_podatki.odswiez()
        if self._ekran_ryczalt is not None:
            self._ekran_ryczalt.odswiez()
        # Ekrany ksiąg handlowych — istnieją wyłącznie na spółce, więc na
        # KPiR nie kosztują ani jednego zlecenia. Osobne warunki, a
        # nie pętla po krotce: `odswiez` jest tu metodą NIEZWIĄZANYCH
        # klas, a ich wspólnym typem bazowym jest `QWidget`, który jej nie
        # ma — pętla przechodziłaby w runtime i czerwieniła mypy.
        # Ukryty ekran sprawozdania doczyta dane przy wejściu (`showEvent`), więc zmiana danych nie zleca odczytu,
        # którego nikt nie zobaczy, a odmowa nie pojawia się przed wejściem na ekran.
        if self._ekran_sprawozdanie is not None and self._ekran_sprawozdanie.isVisible():
            self._ekran_sprawozdanie.odswiez()
        if self._ekran_plan_kont is not None:
            self._ekran_plan_kont.odswiez()
        if self._ekran_dziennik is not None:
            self._ekran_dziennik.odswiez()
        if self._ekran_obroty_salda is not None:
            self._ekran_obroty_salda.odswiez()
        if self._ekran_polityka is not None:
            self._ekran_polityka.odswiez()
        self._ekran_centrum_podmioty.odswiez()
        self._ekran_centrum_ustawienia_firmy.odswiez()
        self._ekran_centrum_backup.odswiez()
        # Skrzynka pracy i Historia SĄ tu odświeżane — obie czytają
        # wyłącznie lokalną bazę i `config.toml`. `uslugi.skrzynka` woła
        # `harmonogram.ostrzezenie_dla_pulpitu`, czyli ten sam odczyt
        # dziennika, którym zasila się Pulpit, a NIE `zapytaj_schtasks` z
        # limitem 20 s — to jest dokładnie ta różnica, która wyklucza
        # stąd Diagnostykę (patrz komentarz niżej).
        self._ekran_skrzynka.odswiez()
        self._ekran_historia.odswiez()
        # `Centrum — Diagnostyka` CELOWO nie jest tu odświeżana:
        # `uslugi.diagnostyka.stan_systemu` domyślnie pyta Harmonogram
        # Windows (`pytaj_system=True`, timeout 20 s w `zapytaj_schtasks`,
        #: "ekran wchodzi się rzadko, stąd domyślne
        # True") — wołanie tego przy KAŻDYM starcie programu i KAŻDEJ
        # zmianie podmiotu zamroziłoby na 20 s jedyny wątek kolejki
        # (ten sam powód, dla którego `uslugi.harmonogram
        # .ostrzezenie_dla_pulpitu` na Pulpicie celowo systemu NIE pyta).
        # Ekran ładuje się na żądanie: przyciskiem "Uruchom pełny test"
        # albo "Odśwież" po wejściu na zakładkę.

    def _ustaw_natura_ksiegi(self, wpis_id: int, kwota: str) -> None:
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Zapisywanie wynagrodzenia w naturze…")
        self.kontekst_powloki.wyslij(
            self._watek,
            _POL_NATURA,
            polecenia.ustaw_wynagrodzenie_natura,
            wpis_id=wpis_id,
            kwota=kwota,
        )

    def _korekta_vat_ksiegi(self, rok: int) -> None:
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Zapisywanie korekty VAT po utracie zwolnienia…")
        self.kontekst_powloki.wyslij(
            self._watek,
            _POL_KOREKTA_VAT,
            polecenia.korekta_vat_po_utracie,
            rok=rok,
        )

    def _zaksieguj_przychod(self, dane: dict[str, Any]) -> None:
        # Przychód bez faktury wysyła tylko ekran KPiR z własnego dialogu. Warunek zostaje,
        # bo metoda jest publiczną powierzchnią okna dla testów.
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Księgowanie przychodu…")
        # `opis` z dialogu idzie do koperty jako opis zlecenia (`wyslij`), a do polecenia jako `opis_wpisu`.
        przychod = dict(dane)
        opis = przychod.pop("opis")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_PRZYCHOD, polecenia.zaksieguj_przychod, opis=opis, opis_wpisu=opis, **przychod
        )

    def _drukuj_ksiege(self) -> None:
        # Warunek jak przy eksporcie: metoda jest publiczną powierzchnią okna dla testów.
        if self._ekran_ksiega is None:
            return
        rok = int(self._okres[:4])
        self._naglowek.status.pracuje(f"Drukowanie księgi za rok {rok}…")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_WYDRUK, polecenia.drukuj_ksiege, rok=rok, opis=f"Wydruk KPiR za rok {rok}"
        )

    def _pokaz_plik_ksiegi(self, sciezka: object) -> None:
        # Plik z serwera (tryb zdalny) pobiera panel eksportu księgi; lokalnie panel tylko wskazuje plik.
        if self._panel_eksportu_ksiegi is not None:
            self._panel_eksportu_ksiegi.ustaw_pliki([str(sciezka)])

    def _eksportuj_zamkniecia(self) -> None:
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Eksportowanie zamknięć miesięcy…")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_EKSPORT_ZAMKNIEC, polecenia.eksportuj_zamkniecia, opis="Eksport zamknięć KPiR"
        )

    def _eksportuj_ksiege(self) -> None:
        # Nieosiągalne bez ekranu KPiR (to jego przycisk wywołuje tę
        # metodę), ale warunek zostaje: metoda jest publiczną powierzchnią
        # okna dla testów i `zrzuty_gui.py`, a eksport KPiR z podmiotu na
        # księgach handlowych zapisałby plik z pustą księgą, której ten
        # podmiot w ogóle nie prowadzi.
        if self._ekran_ksiega is None:
            return
        rok = int(self._okres[:4])
        # Rok zapamiętany przy zleceniu: komunikat o pustej księdze mówi o roku, za który zapytano.
        self._rok_eksportu_ksiegi = rok
        self._naglowek.status.pracuje(f"Eksportowanie księgi za rok {rok}…")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_EKSPORT, polecenia.eksportuj_ksiege, rok
        )

    # --- nawigacja z wnętrza ekranu ---

    def pokaz_po_przeladowaniu(self, cel: str, komunikat: str) -> None:
        """Po przeładowaniu configu (`PrzelacznikPodmiotu.przeladuj_config`): otwiera ekran `cel` i pokazuje,
        co zrobiono, albo że wynik zapisu jest nieznany. Komunikat to okno, a nie cicha zmiana ekranu: właściciel ma go zobaczyć."""
        self._pokaz_ekran(cel)
        QMessageBox.information(self, "Dane firmy", komunikat)

    def _pokaz_ekran(self, klucz: str) -> None:
        """Przełącza na ekran o danym KLUCZU — dla pasków i kart, które
        prowadzą gdzie indziej (dziś: siedem kroków procesu na Pulpicie).

        Nieznany klucz jest cichy, i to jest decyzja, nie niedopatrzenie:
        krok prowadzący do ekranu, którego nie ma, ma nie zrobić nic, a
        nie wywrócić okno. Rozjazd między `screens.pulpit.KROKI` a
        `_GRUPY` łapie asercja przy budowie nawigacji, czyli na starcie
        programu i w każdym teście, który buduje okno — a nie dopiero
        wtedy, gdy właściciel kliknie."""
        numer = self._numer_ekranu.get(klucz)
        if numer is not None:
            self._nawigacja.setCurrentRow(numer)

    def _pokaz_ekran_z_skrzynki(self, cel: str) -> None:
        """Wiersz Skrzynki pracy prowadzi do ekranu naprawy.

        Ładunkiem sygnału jest ETYKIETA celu z warstwy usług, nie klucz
        ekranu — tłumaczy ją `_CELE_SKRZYNKI`. Nieznana etykieta jest
        cicha z tego samego powodu, dla którego cichy jest nieznany klucz
        w `_pokaz_ekran`: zapadka na rozjazd stoi przy budowie okna, a nie
        pod palcem właściciela."""
        klucz = self._cele_skrzynki.get(cel)
        if klucz is not None:
            self._pokaz_ekran(klucz)

    # --- menu pod awatarem ---

    def _wybrano_w_menu_uzytkownika(self, klucz: str) -> None:
        """Jedna pozycja menu otwiera okno, pozostałe przełączają ekran.

        Rozdzielenie jest tutaj, a nie w `powloka.MenuUzytkownika`, bo to
        `OknoGlowne` wie, co jest ekranem — widżet paska górnego zna
        wyłącznie napisy i klucze."""
        if klucz == _KLUCZ_O_PROGRAMIE:
            pokaz_o_programie(self, self._fakty_o_programie())
            return
        if klucz == _KLUCZ_AKTUALIZACJA:
            self._sprawdz_aktualizacje(przy_starcie=False)
            return
        self._pokaz_ekran(klucz)

    def _fakty_o_programie(self) -> list[tuple[str, str]]:
        """Treść okna „O programie" — WYŁĄCZNIE to, co program o sobie
        wie na pewno.

        Nie ma tu autora, licencji ani adresu strony: żadnej z tych
        rzeczy program nie zna z własnego stanu, a wpisane na sztywno
        stałyby się kolejnym napisem, który nikt nie odświeża. Jest za to
        zdanie o braku kont — bo awatar w pasku górnym wygląda jak
        awatar zalogowanego użytkownika i to zdanie jest jedynym
        miejscem, gdzie program prostuje to wprost (patrz
        `powloka.MenuUzytkownika`)."""
        sciezka_config = self._cfg.sciezka_config
        return [
            ("Wersja", __version__),
            ("Podmiot", f"{self._nazwa_firmy} — NIP {self._cfg.firma_nip}"),
            ("Rok podatkowy", str(int(self._okres[:4]))),
            ("Środowisko KSeF", self._stan.ksef_srodowisko),
            ("Katalog danych", str(self._cfg.katalog_glowny)),
            (
                "Plik konfiguracji",
                str(sciezka_config) if sciezka_config else "NIE WIADOMO",
            ),
            ("Katalog logów", str(znajdz_katalog_logow())),
            (
                "Konta użytkowników",
                "brak — program jednostanowiskowy, awatar oznacza właściciela "
                "działalności, nie zalogowaną osobę",
            ),
        ]


    # --- aktualizacja programu (menu pod awatarem, start z flagą) ---

    def _sprawdz_aktualizacje(self, *, przy_starcie: bool) -> None:
        """Zleca sprawdzenie GitHub Releases przez wątek bazy.

        Sieć idzie przez `WatekBazy` jak każde polecenie: wątek
        interfejsu nie łączy się z niczym sam. Różne id polecenia
        (`_POL_AKTUALIZACJA` vs `_POL_AKTUALIZACJA_START`) biorą się z
        różnych SKUTKÓW na ekranie: ręczne sprawdzenie pokazuje wynik w
        oknie komunikatu, startowe tylko w pasku statusu.
        """
        id_polecenia = (
            _POL_AKTUALIZACJA_START if przy_starcie else _POL_AKTUALIZACJA
        )
        if not przy_starcie:
            self._naglowek.status.pracuje("Sprawdzanie nowej wersji…")
        self.kontekst_powloki.wyslij(
            self._watek,
            id_polecenia,
            polecenia.sprawdz_aktualizacje_programu,
            wersja_okna=__version__,
            opis="Sprawdzenie nowej wersji programu (GitHub Releases)",
        )

    def _wersja_do_komunikatu(self, lokalna: str) -> str:
        """Czyja wersja jest w komunikacie. W trybie zdalnym zlecenie wykonuje serwer, ale
        porównuje się wersję tego okna, więc komunikat mówi to wprost."""
        if self._watek.tryb_zdalny:
            return f"okna na tym komputerze: {lokalna}"
        return lokalna

    def _pokaz_wynik_aktualizacji(
        self, wynik: WynikSprawdzenia, *, przy_starcie: bool
    ) -> None:
        """Wynik sprawdzenia: okno komunikatu po ręcznym zleceniu, pasek
        statusu po startowym. Sprawdzenie niczego nie zmienia, więc
        porażka (sieć, odpowiedź bez numeru) jest komunikatem, nie
        wyjątkiem — szczegół zostawia wpis `aktualizacja_sprawdz` w
        dzienniku.
        """
        if wynik.blad is not None or wynik.najnowsza is None:
            powod = wynik.blad or "odpowiedź GitHuba nie zawiera numeru wersji"
            if przy_starcie:
                self._naglowek.status.blad(
                    "Sprawdzenie nowej wersji się nie powiodło."
                )
            else:
                QMessageBox.warning(
                    self,
                    "Sprawdzanie nowej wersji",
                    f"Nie udało się sprawdzić: {powod}",
                )
                self._naglowek.status.gotowe("Sprawdzanie zakończone.")
            return
        if not wynik.jest_nowa:
            self._naglowek.status.gotowe(
                f"Program jest aktualny (wersja {self._wersja_do_komunikatu(wynik.lokalna)})."
            )
            if not przy_starcie:
                QMessageBox.information(
                    self,
                    "Sprawdzanie nowej wersji",
                    f"Program jest aktualny (wersja {self._wersja_do_komunikatu(wynik.lokalna)}).",
                )
            return
        if przy_starcie:
            # Bez okna komunikatu na starcie: program dopiero się otwiera,
            # a modal kazałby go odklikać, zanim cokolwiek widać. Pasek
            # statusu nie wygasa (stan błędu), więc informacja zostaje.
            tekst = f"Dostępna nowa wersja {wynik.najnowsza} — menu użytkownika → Sprawdź nową wersję."
            if self._watek.tryb_zdalny:
                tekst += f" {_ZDANIE_PO_KOPII_SERWER}"
            self._naglowek.status.blad(tekst)
            return
        okno = QMessageBox(self)
        okno.setWindowTitle("Nowa wersja programu")
        serwer = f"{_ZDANIE_PO_KOPII_SERWER}\n" if self._watek.tryb_zdalny else ""
        okno.setText(
            f"Dostępna nowa wersja: {wynik.najnowsza} (bieżąca: {self._wersja_do_komunikatu(wynik.lokalna)}).\n\n"
            "Zanim zainstalujesz nową wersję, zrób kopię bazy.\n"
            f"{serwer}"
            f"{wynik.adres or ''}"
        )
        przycisk_kopii = okno.addButton(
            "Zrób kopię przed aktualizacją", QMessageBox.ButtonRole.AcceptRole
        )
        okno.addButton("Zamknij", QMessageBox.ButtonRole.RejectRole)
        okno.exec()
        if okno.clickedButton() is przycisk_kopii:
            self._zrob_kopie_przed_aktualizacja(wynik.najnowsza)

    def _zrob_kopie_przed_aktualizacja(self, wersja_docelowa: str) -> None:
        """Zlecenie kopii PRZED aktualizacją — ta sama funkcja co
        `aktualizacja kopia` w konsoli (reguła 4); wersja docelowa pochodzi
        z wyniku sprawdzenia, którego przycisk otworzył ten przepływ.
        """
        self._naglowek.status.pracuje(
            f"Kopia bazy przed aktualizacją do {wersja_docelowa}…"
        )
        self.kontekst_powloki.wyslij(
            self._watek,
            _POL_AKTUALIZACJA_KOPIA,
            polecenia.zrob_kopie_przed_aktualizacja,
            wersja_docelowa,
            opis=f"Kopia bazy przed aktualizacją do {wersja_docelowa}",
        )


    # --- routing wyników ---

    def _chwila_danych_pulpitu(self) -> datetime | None:
        """Chwila, na którą datuje się dane Pulpitu. Lokalna baza czyta na bieżąco, więc chwila to
        teraz (czas polski). Okno zdalne czyta Pulpit z kopii ksiąg, więc dane są z chwili pobrania."""
        if not isinstance(self._watek, WatekZdalny):
            return czas_w_polsce(datetime.now(UTC).isoformat())
        pobrano = self._watek.aktualny_stan_kopii.pobrano
        assert pobrano is not None, "okno zdalne ma kopię z datą, zanim odczyta Pulpit"
        return czas_w_polsce(pobrano.isoformat())

    def _dopisz_chwile_danych(self) -> None:
        """Podpowiedź statusu niesie datę danych Pulpitu. Data leży w polu okna, więc
        kolejny komunikat „gotowe” (np. z księgi) nie ją kasuje."""
        if self._chwila_pulpitu is None:
            return
        self._naglowek.status.ustaw_podpowiedz_spoczynku(f"Dane z {self._chwila_pulpitu:%d.%m.%Y, %H:%M}")

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi: wynik zlecony PRZED przełączeniem
        # podmiotu opisuje księgę kogoś innego niż ta, którą okno pokazuje
        # teraz, więc nie wolno go wpuścić na ekran. Sprawdzenie jest
        # pierwszą instrukcją metody, przed jakimkolwiek `setText`.
        if not self.kontekst_powloki.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PULPIT:
            self._ekran_pulpit.pokaz_dane(wynik)  # type: ignore[arg-type]
            self._naglowek.status.gotowe("Pulpit zaktualizowany.")
            self._chwila_pulpitu = self._chwila_danych_pulpitu()
            self._dopisz_chwile_danych()
            self._tekst_bledu = ""
            self._odswiez_pas_stanu()
        elif id_polecenia == _POL_KSIEGA and self._ekran_ksiega is not None:
            self._ekran_ksiega.ustaw_wiersze(self._rok_ksiegi, wynik)  # type: ignore[arg-type]
            self._naglowek.status.gotowe("Księga zaktualizowana.")
            self._dopisz_chwile_danych()
        elif id_polecenia == _POL_PRZYCHOD:
            if isinstance(wynik, uslugi_kpir.WynikZaksiegowaniaPrzychodu):
                zdanie = f"Zaksięgowano przychód jako wpis KPiR id={wynik.wpis_id}."
                if wynik.ostrzezenie is not None:
                    zdanie = f"{zdanie}\n{wynik.ostrzezenie}"
                QMessageBox.information(self, "Przychód zaksięgowany", zdanie)
            self._naglowek.status.gotowe("Przychód zaksięgowany w KPiR.")
            self._zlec_ksiege(int(self._okres[:4])
            )
        elif id_polecenia == _POL_WYDRUK:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do wydruku",
                    f"Księga za rok {int(self._okres[:4])} nie ma wpisów, więc nie ma czego drukować.",
                )
                self._naglowek.status.gotowe("Brak wpisów do wydruku.")
            else:
                self._pokaz_plik_ksiegi(wynik)
                QMessageBox.information(
                    self,
                    "Wydruk zapisany",
                    f"Zapisano: {opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)}",
                )
                self._naglowek.status.gotowe("Wydruk KPiR zapisany.")
        elif id_polecenia == _POL_EKSPORT_ZAMKNIEC:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do eksportu",
                    "Brak zamknięć miesięcy w bazie — nic do wyeksportowania.",
                )
                self._naglowek.status.gotowe("Brak zamknięć do eksportu.")
            else:
                self._pokaz_plik_ksiegi(wynik)
                QMessageBox.information(
                    self,
                    "Eksport zamknięć zapisany",
                    f"Zapisano: {opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)}",
                )
                self._naglowek.status.gotowe("Eksport zamknięć zakończony.")
        elif id_polecenia == _POL_NATURA:
            self._naglowek.status.gotowe("Wynagrodzenie w naturze zapisane.")
            self._zlec_ksiege(int(self._okres[:4])
            )
        elif id_polecenia == _POL_KOREKTA_VAT:
            if isinstance(wynik, uslugi_kpir.WynikKorektyVatPoUtracie):
                # Wpis korekty idzie do miesiąca po utracie zwolnienia, a przy utracie w grudniu
                # do stycznia następnego roku, więc księga roku bieżącego go nie pokaże. Miesiąc
                # i kwoty muszą być więc widoczne od razu, jak przy przychodzie ręcznym.
                QMessageBox.information(
                    self,
                    "Korekta kosztu o VAT zapisana",
                    f"Korekta kosztu o VAT zapisana za {wynik.miesiac}: VAT {formatuj_kwote(wynik.kwota_vat)} zł, "
                    f"koszty zmniejszone o {formatuj_kwote(wynik.redukcja)} zł, przychód {formatuj_kwote(wynik.przychod)} zł.",
                )
            self._naglowek.status.gotowe("Korekta kosztu o VAT zapisana w KPiR.")
            self._zlec_ksiege(int(self._okres[:4])
            )
        elif id_polecenia == _POL_EKSPORT:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Eksport księgi",
                    f"Brak wpisów w księdze za rok {self._rok_eksportu_ksiegi}, plik nie powstał",
                )
                self._naglowek.status.gotowe("Brak wpisów w księdze.")
            else:
                if self._panel_eksportu_ksiegi is not None:
                    self._panel_eksportu_ksiegi.ustaw_pliki([str(wynik)])
                QMessageBox.information(
                    self,
                    "Eksport zakończony",
                    f"Zapisano: {opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)}",
                )
                self._naglowek.status.gotowe("Eksport zakończony.")
        elif id_polecenia in (_POL_AKTUALIZACJA, _POL_AKTUALIZACJA_START):
            self._pokaz_wynik_aktualizacji(
                cast(WynikSprawdzenia, wynik),
                przy_starcie=id_polecenia == _POL_AKTUALIZACJA_START,
            )
        elif id_polecenia == _POL_AKTUALIZACJA_KOPIA:
            zrzut = cast(ZrzutLokalny, wynik)
            serwer = f"{_ZDANIE_SERWER_PRZED_OKNEM}\n" if self._watek.tryb_zdalny else ""
            QMessageBox.information(
                self,
                "Kopia przed aktualizacją",
                f"Zrobiono kopię bazy: {zrzut.nazwa_pliku} "
                f"(SHA-256 {zrzut.sha256}).\n"
                f"{serwer}"
                "Możesz uruchomić instalator nowej wersji.",
            )
            self._naglowek.status.gotowe("Kopia przed aktualizacją zrobiona.")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Błąd zaległego zlecenia RÓWNIEŻ jest przemilczany, i to z tego
        # samego powodu: okno komunikatu „nie udało się wczytać księgi"
        # tuż po przełączeniu podmiotu wskazywałoby palcem na podmiot,
        # który z tą awarią nie ma nic wspólnego.
        if not self.kontekst_powloki.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PULPIT and isinstance(wyjatek, OknoError) and wyjatek.kod == "okno.brak_polaczenia":
            # Bez połączenia pulpit liczy się z kopii laptopa: zaległości VAT bez XML zakupu idą do `nie_sprawdzono`.
            # Bez okna błędu i bez stanu 5, bo brak połączenia to nie awaria odczytu.
            self.kontekst_powloki.wyslij(
                self._watek, _POL_PULPIT, polecenia.pobierz_dane_pulpitu_z_kopii, int(self._okres[:4])
            )
            return
        if id_polecenia == _POL_PULPIT:
            # Stan 5: bez
            # tego wywołania Pulpit zostawał z treścią sprzed błędu (albo
            # pusty, przy pierwszym otwarciu okna) po zamknięciu okna
            # komunikatu — nie do odróżnienia od „sprawdzone, zero
            # zaległości" (patrz `EkranPulpit.pokaz_blad`).
            self._ekran_pulpit.pokaz_blad(wyjatek)
            self._tekst_bledu = "Nie udało się wczytać danych."
            self._odswiez_pas_stanu()
        elif id_polecenia == _POL_KSIEGA:
            # Stan 5, ta sama luka co wyżej i ten sam wzorzec naprawy
            #: bez tego wywołania
            # nieudany odczyt księgi zostawiał tabelę sprzed błędu albo
            # pustą — nie do odróżnienia od roku bez wpisów. Eksport
            # (`_POL_EKSPORT`) świadomie NIE jest tu wymieniony: to
            # operacja zapisu pliku, nie odczyt danych ekranu, i jej
            # niepowodzenie nie czyni pokazanej tabeli nieprawdziwą.
            if self._ekran_ksiega is not None:
                self._ekran_ksiega.pokaz_blad(wyjatek)
        self._naglowek.status.blad("Błąd — patrz okno komunikatu.")
        pokaz_blad_domenowy(self, wyjatek)

    def _blad_sprawdzenia_startowego(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Błąd sprawdzenia wersji przy starcie nie otwiera okna błędu: program dopiero się
        otwiera (patrz `_pokaz_wynik_aktualizacji`). Brak połączenia z serwerem w trybie zdalnym
        kończy się tak samo i zostaje w pasku statusu, z pierwszą linią powodu."""
        if not self.kontekst_powloki.przyjmij(id_polecenia):
            return
        powod = str(wyjatek).strip().split("\n", 1)[0] or type(wyjatek).__name__
        self._naglowek.status.blad(f"Sprawdzenie nowej wersji się nie powiodło: {powod}")

    # --- reakcja na zmiany w Ustawieniach ---

    def _zmien_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka obowiązuje cały program. Ekrany miesięczne dostają go
        przez `ustaw_okres` i czytają dane za niego. Widoczny ekran odczytuje od razu,
        ukryty dostaje znacznik i czyta dopiero przy wejściu (`_doczytaj`)."""
        rok_przed = int(self._okres[:4])
        self._okres = okres
        self._naglowek.ustaw_okres(okres)
        self._pasek_powrotu.ustaw(okres, self._okres_startowy)
        self._rozeslij_okres()
        if int(okres[:4]) != rok_przed:
            # Pulpit i Księga biorą rok z okna: bez odczytu zostałyby na starym roku.
            self._odswiez_dane()
            return
        for ekran in self._ekrany_miesieczne():
            self._do_odswiezenia.add(ekran)
        self._doczytaj(self._stos_ekranow.currentWidget())

    def _zlec_ksiege(self, rok: int) -> None:
        """Odczyt KPiR za `rok`. Rok zapamiętany tutaj, bo odpowiedź ma opisywać rok zlecenia."""
        self._rok_ksiegi = rok
        self.kontekst_powloki.wyslij(self._watek, _POL_KSIEGA, polecenia.pobierz_wiersze_ksiegi, rok)

    def _rozeslij_okres(self) -> None:
        """Miesiąc z nagłówka wchodzi do wszystkich ekranów miesięcznych. Samo wpisanie,
        bez odczytu: odczyt zleca `odswiez` na widocznym ekranie albo przy wejściu.
        SME nie jest na liście miesięcznej (czyta rok, nie miesiąc), ale jego rok też idzie za nagłówkiem."""
        for ekran in (*self._ekrany_miesieczne(), self._ekran_sme):
            ustaw = getattr(ekran, "ustaw_okres", None)
            if ustaw is not None:
                ustaw(self._okres)

    def _ekrany_miesieczne(self) -> tuple[Any, ...]:
        """Ekrany, które czytają dane za miesiąc z nagłówka. SME czyta rok, więc jest poza listą:
        odwieża się przy wejściu i w `_odswiez_dane`, czyli też przy zmianie roku."""
        kandydaci = (
            self._ekran_bank,
            self._ekran_podatki,
            self._ekran_ryczalt,
            self._ekran_zamkniecia,
            self._ekran_faktury,
            self._ekran_faktury_zakupu,
            self._ekran_vat_jpk,
            self._ekran_ustawienia,
            self._ekran_dokumenty,
            self._ekran_kontrola_miesiaca,
            self._ekran_wyliczenia_miesiaca,
            self._ekran_wysylki_miesiaca,
            self._ekran_podatki_lokalne,
            self._ekran_platnosci_miesiaca,
            self._ekran_podsumowanie_miesiaca,
            self._ekran_zamkniecie_krok7,
            self._ekran_remanenty,
            self._ekran_ile_odlozyc,
            self._ekran_lista_plac,
            self._ekran_dra_rca_platnika,
            self._ekran_vat_ue,
            self._ekran_skrzynka,
            self._ekran_wspolnicy_spolki,
            self._ekran_cit,
        )
        return tuple(ekran for ekran in kandydaci if ekran is not None)

    def odswiez_po_zapisie(self) -> None:
        """Po zapisie danych: widoczny ekran i Pulpit czytają od nowa, reszta ekranów miesięcznych
        jest oznaczona do odczytu i doczyta się przy wejściu."""
        self._odswiez_dane()

    def _doczytaj(self, ekran: Any) -> None:
        """Ekran oznaczony jako nieaktualny czyta dane dopiero, gdy go pokazano."""
        if ekran in self._do_odswiezenia:
            self._do_odswiezenia.discard(ekran)
            odswiez = getattr(ekran, "odswiez", None)
            if odswiez is not None:
                odswiez()

    def tekst_kopii(self) -> str:
        """Napis o wieku kopii z serwera, tak jak stoi w pasie stanu (dla testów i zrzutów)."""
        return self._tekst_kopii

    def odswiez_kopie_z_pasa(self) -> None:
        """Klik w „Odśwież kopię” na pasie stanu (dla testów)."""
        self._pas_stanu.przycisk_odswiez.click()

    def _pokaz_stan_kopii(self, stan: StanKopii) -> None:
        """Wiek kopii z serwera w pasie stanu. Przyczyna i stan pobierania idą do przycisku i podpowiedzi."""
        _, self._tekst_kopii = napis_pigulki(stan, datetime.now(UTC))
        self._stan_kopii = stan
        self._odswiez_pas_stanu()

    def _odswiez_pas_stanu(self) -> None:
        """Błąd odczytu idzie jako „blad”; inaczej wiek kopii i KSeF próbny w jednym
        pasie „uwaga”. Pusty pas się chowa."""
        if self._tekst_bledu:
            self._pas_stanu.ustaw(self._tekst_bledu, "blad")
            return
        czesci = [czesc for czesc in (self._tekst_kopii, self._tekst_srodowiska) if czesc]
        if self._stan_kopii is not None:
            self._pas_stanu.ustaw_kopie(self._stan_kopii, "  ·  ".join(czesci))
            return
        self._pas_stanu.ustaw("  ·  ".join(czesci), "uwaga")

    def _srodowisko_zmienione(self, srodowisko: str) -> None:
        self._tekst_srodowiska = _TEKST_PROBNY if srodowisko == "test" else ""
        self._odswiez_pas_stanu()
        # Plakietka w pasku górnym i pasek na całą szerokość pokazują to
        # samo dwa razy — celowo (patrz docstring `pasek_srodowiska.py`).
        # Skoro tak, to muszą się zmieniać RAZEM: rozjazd, w którym pasek
        # mówi PRODUKCJA, a plakietka TEST, byłby gorszy niż brak jednego
        # z nich.
        self._naglowek.ustaw_srodowisko(srodowisko)
        self.setWindowTitle(tytul_okna(self._nazwa_firmy, srodowisko))

    # --- reakcja na zmianę podmiotu ---

    def pokaz_ostrzezenie_startowe(self, tekst: str) -> None:
        """Napis w pasku statusu nagłówka, gdy okno wstaje z niepełną
        wiedzą — dziś jedyny przypadek to nieczytelny rejestr podmiotów
        (`gui.przelaczanie.pozycje_podmiotow`). Nie okno komunikatu:
        program jest sprawny, tylko lista firm w nagłówku jest krótsza
        niż powinna, a modal na starcie kazałby to odklikać, zanim
        cokolwiek widać. Ostrzeżenie jest przypięte: odpowiedzi „gotowe” z wątku go nie zasłaniają."""
        self._naglowek.status.przypnij(tekst)

    def _podmiot_wybrany_w_naglowku(self, entity_id: str) -> None:
        """Użytkownik wskazał podmiot na liście w nagłówku.

        Okno NIE zmienia kontekstu powłoki przed decyzją. Gdyby zmieniło,
        wymiana kontekstu zlecałaby odczyty na starym wątku (`_podmiot_zmieniony`),
        a licznik zleceń w toku odmawiałby potem własnego przełączenia. Decyzję
        podejmuje `gui.przelaczanie.PrzelacznikPodmiotu`: przy zleceniu w toku
        odmawia, przy zgodzie zamyka to okno i otwiera nowe. Wskazanie tej samej
        firmy nie robi nic.

        Samego przełączenia okno NIE wykonuje: wymiana obejmuje to okno,
        więc musi ją prowadzić ktoś, kto przeżyje jego rozbiórkę
        (`gui.przelaczanie.PrzelacznikPodmiotu`)."""
        if entity_id == self.kontekst_powloki.entity_id:
            return
        self.zadano_przelaczenie_podmiotu.emit(entity_id)

    def przywroc_podmiot(self, entity_id: str) -> None:
        """Przestawia listę w nagłówku z powrotem na firmę, którą okno otworzyło.

        Wołane przez `gui.przelaczanie.PrzelacznikPodmiotu`, gdy przełączenie
        zostało odmówione. Kontekst powłoki przy odmowie się nie zmienia
        (patrz `_podmiot_wybrany_w_naglowku`), więc cofa się tylko pozycja,
        którą użytkownik wskazał.

        Lista w nagłówku przestawiana jest bez emisji `podmiot_wybrany`, bo
        inaczej cofnięcie uruchomiłoby ponowną próbę przełączenia."""
        self._naglowek.wybor_podmiotu.ustaw_podmiot(entity_id)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Wywoływane PO podbiciu rewizji przez `KontekstPowloki`, więc w
        chwili wejścia tutaj wszystkie zlecenia w locie są już nieaktualne
        i ich odpowiedzi zostaną odrzucone w `_wynik_gotowy`/`_blad`.
        Kolejność ma znaczenie: gdyby odświeżenie szło przed podbiciem,
        nowe zlecenia dostałyby starą rewizję i unieważniłyby same
        siebie."""
        self._naglowek.status.pracuje(f"Przełączanie na podmiot {entity_id}…")
        # Po zmianie firmy ekrany miesięczne (także CIT) dostają miesiąc ponownie:
        # ich pola i wyniki liczone dla poprzedniej firmy są już nieaktualne.
        self._rozeslij_okres()
        self._odswiez_dane()
