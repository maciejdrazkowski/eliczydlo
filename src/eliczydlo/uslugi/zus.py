"""Usługa pliku KEDU z deklaracją ZUS DRA.

Jedna funkcja dla trzech powłok: dziś woła ją CLI `zus dra-kedu`; okno i
strona (ścieżka F-D) mają wołać `dra_kedu` tak samo. Program tworzy plik i niczego nie wysyła: import do ePłatnika
i wysyłkę robi właściciel. Przyjęcie pliku KEDU 5.7 przez ePłatnik nie
jest jeszcze sprawdzone na prawdziwym imporcie."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from eliczydlo.bledy import KonfiguracjaError, KpirError, NieprawidloweDaneError, PodatkiError
from eliczydlo import __version__
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.pliki import oznacz_plik_nieaktualny
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import obliczenia as place_obliczenia
from eliczydlo.place import zasilek_zus as place_zasilek_zus
from eliczydlo.place import zasilki as place_zasilki
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import deklaracja, rejestr_regul
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import skladka_roczna
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.zlozenia.model import klucz_rodzaju
from eliczydlo.uslugi.okres_dzialalnosci import (
    koniec_jdg,
    sprawdz_okres_w_zakresie_dzialalnosci,
    zakonczenie_przed_okresem,
)
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zus import kedu
from eliczydlo.zus import kedu_platnika
from eliczydlo.zus.kedu import DaneDRA

SYMBOL_PROGRAMU = "eliczydlo"

#: Kanał i rodzaj wpisu rejestru złożeń dla zaimportowanego pliku DRA —
#: te same, które właściciel podaje w CLI `zlozenia dodaj --kanal zus_dra
# --rodzaj "ZUS DRA" --plik-zlozony …`.
KANAL_ZLOZENIA = "zus_dra"
RODZAJ_ZLOZENIA = "ZUS DRA"

#: Zdanie pod wynikiem i pod odmową w konsoli, oknie i na stronie.
#: Braki ZUA i ZZA, o których program mówi przy każdym pliku. Drugiego imienia (blok IV p1) kartoteka nie ma.
ZDANIE_ZPA_KRS = (
    "Spółka wpisana do KRS nie zgłasza płatnika do ZUS (ZPA). Dane uzupełniające (nazwę skróconą, datę powstania obowiązku składek, rachunki, adres do korespondencji) zgłasza się do naczelnika urzędu skarbowego (NIP-8) w terminie z art. 43 ust. 1 u.s.u.s. (art. 43 ust. 5c). Program tego zgłoszenia nie tworzy."
)
ZDANIE_BRAKI_ZUA = (
    "ZUA i ZZA nie niosą drugiego imienia (blok IV p1): kartoteka ma jedno imię. "
    "Uzupełnij je w e-Płatniku przed importem."
)
ZDANIE_IMPORT_EPLATNIKA = (
    "Program pliku nie wysyła: import do ePłatnika i wysyłkę robi "
    "właściciel. Przyjęcie KEDU 5.7 przez ePłatnik nie jest jeszcze sprawdzone."
)


@dataclass(frozen=True)
class Naleznosc:
    """Kwota do wpłaty ZUS z DRA i zdanie o tym, czego w tej kwocie nie ma. `uwaga` jest pusta, gdy kwota niesie
    pełną dopłatę roczną, a zawiera zdanie dla użytkownika, gdy roczne rozliczenie na ryczałcie nie wchodzi w kwotę."""

    kwota: Decimal
    uwaga: str = ""


@dataclass(frozen=True)
class PlikDraKedu:
    """Wynik `dra_kedu`: zapisany plik, jego SHA-256 i kwoty z deklaracji."""

    okres: str
    sciezka: Path
    sha256: str
    xml: bytes
    forma: str
    dochod_podstawy: Decimal
    podstawa: Decimal
    skladka: Decimal
    #: Przychód narastająco w roku, tylko przy ryczałcie (blok XI p13).
    przychod_roku: Decimal | None = None
    #: Cała kwota do zapłaty z IX.02 DRA: składka zdrowotna plus składki
    #: społeczne i FP/FS, jeśli miesiąc je niesie. Równa `skladka` przy
    #: zbiegu tytułów i uldze na start.
    do_zaplaty: Decimal = Decimal("0.00")
    #: Sześć cyfr bez spacji (np. '051000'), z okresu ubezpieczenia płatnika.
    kod_tytulu: str = ""
    #: Roczne rozliczenie składki zdrowotnej (blok XII), tylko w kwietniu; 0 poza kwietniem.
    doplata_roczna: Decimal = Decimal("0.00")
    #: Nadpłata z rocznego rozliczenia (blok XII p20/p29); nie pomniejsza VI.02 ani IX.02 (przypis 8 poradnika).
    zwrot_roczny: Decimal = Decimal("0.00")
    #: Numer deklaracji (I.p2.p1): 1 pierwotna, 2 i dalej korekty.
    numer: int = 1
    #: Składka zdrowotna wspólnika w VI.02 (0,00, gdy okres wspólnika nie obejmuje miesiąca); ponad `skladka`.
    skladka_wspolnika: Decimal = Decimal("0.00")
    #: Blok ZUSDRA2 (DRA cz. II) w tym pliku; `None`, gdy DRA za ten miesiąc go nie niesie.
    dra_cz2: kedu.DaneDraCz2 | None = None
    #: Ostrzeżenie do wydruku, gdy korekty nie da się porównać z złożoną deklaracją (brak jej pliku); `None` w pozostałych przypadkach.
    ostrzezenie: str | None = None
    #: Zdanie przy kwocie, gdy roczne rozliczenie na ryczałcie nie weszło do wyceny (`do_pliku=False`); pusty w pozostałych.
    uwaga_roczna: str = ""


def sciezka_pliku(cfg: Konfiguracja, okres: str, numer: int = 1) -> Path:
    """Miejsce pliku DRA za `okres` o numerze `numer` (01 pierwotna, 02 i dalej korekty); okres spoza
    RRRR-MM to odmowa, zanim trafi do ścieżki (strona podaje go z formularza)."""
    kedu.sprawdz_format_okresu(okres)
    return cfg.sciezka("biezace") / okres[:4] / "zus" / f"{okres}-dra-{numer:02d}-kedu.xml"


def pliki_dra_za_okres(cfg: Konfiguracja, okres: str) -> tuple[Path, ...]:
    """Wszystkie możliwe pliki DRA za `okres`: DRA płatnika i DRA właściciela ze wszystkimi numerami
    (`{okres}-dra-NN-kedu.xml`). Zwraca ścieżki, także nieistniejące; wołający sprawdza, które leżą na dysku."""
    wlasciciel = sorted(sciezka_pliku(cfg, okres).parent.glob(f"{okres}-dra-[0-9][0-9]-kedu.xml"))
    return (sciezka_pliku_platnika(cfg, okres), *wlasciciel)


def regula_dra_terminu(cfg: Konfiguracja) -> tuple[str, str]:
    """Reguła DNIA deklaracji rozliczeniowej podmiotu: klucz rejestru z dniem 15 dla płatnika
    z osobowością prawną, z dniem 20 dla pozostałych: art. 47 ust. 1 pkt 3
    i pkt 4 ustawy o systemie ubezpieczeń społecznych (rejestr `podatki.rejestr_regul`,
    komentarz przy kluczach i przy stałych w `terminarz.model`).

    Dzień wynika z OSOBOWOŚCI PRAWNEJ płatnika, nie z tego, jaką księgę
    prowadzi: działalność gospodarcza prowadząca pełne księgi rachunkowe
    nadal składa do 20., spółka z o.o. — do 15. Dlatego pytanie idzie o
    formę prawną podmiotu (`cfg.forma_prawna` odmawia, gdy jej nie zna),
    a nie o predykat toru księgowego: tor rozstrzyga, KTÓRE terminy
    podmiot dostaje, forma — KTÓREGO dnia.
    """
    if cfg.forma_prawna == "sp_zoo":
        return terminarz_model.REGULA_DRA_OSOBY_PRAWNEJ
    return terminarz_model.REGULA_DRA


def termin_przesylania(cfg: Konfiguracja) -> str:
    """I.p1 DRA: 3 (do 15. dnia) dla płatnika z osobowością prawną, 6 (do 20. dnia) dla pozostałych.
    Ta sama reguła co `regula_dra_terminu`, bo dzień terminu i kod I.p1 to jedna informacja."""
    if regula_dra_terminu(cfg) == terminarz_model.REGULA_DRA_OSOBY_PRAWNEJ:
        return kedu.TERMIN_DO_15
    return kedu.TERMIN_DO_20


def termin_dra(cfg: Konfiguracja, okres: str) -> date:
    """Termin DRA za `okres` z reguły formy prawnej (art. 47 ust. 1 u.s.u.s.), po
    przesunięciu na dzień roboczy, tak jak w `terminarz`. Jedno miejsce: krok 6,
    zaległości i ekran płac biorą termin stąd."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    for okres_terminu, termin in terminarz_model.wystapienia(
        date(rok, miesiac, 1), date(rok + 1, 2, 28), regula_dra_terminu(cfg)
    ):
        if okres_terminu == okres:
            return termin.data
    raise NieprawidloweDaneError(f"Nie da się ustalić terminu DRA za {okres}.", kod="place.termin")


def dra_za_okres(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy za `okres` jest DRA z należnością: płatnik ma kogo zgłosić w tym miesiącu i albo jest JDG,
    której właściciel płaci składki za siebie w każdym miesiącu (art. 46 ust. 1 u.s.u.s.), także bez wypłaty,
    albo jest zatwierdzona lista z wypłatą w tym miesiącu, albo spółka potwierdziła brak wypłat przy umowie w tym
    miesiącu. Spółka bez takiej listy i bez potwierdzenia składek do zapłaty nie ma. DRA może mimo to być do złożenia, gdy
    osoby są cały miesiąc na zasiłku z ZUS (sama RSA, zero do zapłaty). O tym, czy DRA trzeba złożyć, mówi
    `place.kartoteka.czy_platnik_skladek`: z niego idą termin w Skrzynce, kalendarz i zaległość złożenia."""
    if not place_kartoteka.czy_platnik_skladek(conn, okres):
        return False
    if cfg.forma_prawna == "jdg":
        return True
    # Spółka z potwierdzonym brakiem wypłat ma DRA z zerowymi blokami osób z umową (`potwierdz_brak_wyplat`).
    if brak_wyplat_potwierdzony(conn, okres):
        return True
    return any(
        lista.data_wyplaty.strftime("%Y-%m") == okres
        and lista.status == place_lista.STATUS_ZATWIERDZONA
        for lista in place_lista.lista_list(conn)
    )


def _okres_wspolnika_w_miesiacu(conn: sqlite3.Connection, okres: str) -> podatki_wspolnik.OkresWspolnika | None:
    """Okres wspólnika nachodzący na `okres`. Zawieszenie JDG zwalnia z deklaracji tylko płatnika składek wyłącznie za
    siebie (art. 36a ust. 3 u.s.u.s.), a tytuł wspólnika trwa niezależnie (art. 8 ust. 6 pkt 4), więc jego składka zdrowotna idzie
    do DRA także wtedy."""
    return podatki_wspolnik.okres_nachodzacy_na_miesiac(conn, date(int(okres[:4]), int(okres[5:7]), 1))


def _koniec_w_miesiacu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> date | None:
    """Dzień końca działalności, gdy wypada w `okres` albo gdy po nim w `okres` trwa okres wspólnika, inaczej `None`.
    W miesiącu końca okres ubezpieczenia zamknięty w tym dniu nie jest dziurą w kartotece, więc składki liczą się za dni
    podlegania. Po końcu wybór tytułu nie rozstrzyga i liczą się składki wspólnika. Rozjazd dat końca to odmowa."""
    try:
        koniec = koniec_jdg(cfg, conn)
    except KpirError as blad:
        raise NieprawidloweDaneError(str(blad), kod="zus.koniec_dzialalnosci_rozjazd") from blad
    if koniec is None or okres < koniec.strftime("%Y-%m"):
        return None
    if koniec.strftime("%Y-%m") == okres:
        return koniec
    pierwszy = date(int(okres[:4]), int(okres[5:7]), 1)
    return koniec if podatki_wspolnik.okres_nachodzacy_na_miesiac(conn, pierwszy) is not None else None


def wakacje_wlasciciela(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy za `okres` właściciel JDG ma wakacje składkowe z budżetem (art. 17a). Wtedy DRA niesie dwa raporty RCA
    właściciela (z budżetem i za siebie), więc idzie przez `dra_rca_kedu_platnika`, a nie przez deklarację właściciela."""
    if cfg.forma_prawna != "jdg":
        return False
    # Po zakończeniu działalności kartoteka może nie mieć okresu ubezpieczenia, a DRA za osoby dalej się składa.
    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, okres, data_zakonczenia=cfg.data_zakonczenia)
    return tryb.budzet_suma != 0


#: Odmowa zapisu, gdy dane DRA zmieniły się od podglądu, który użytkownik widział. Wcześniejszy plik tej odmowy nie rusza.
KOD_PODGLAD_NIEAKTUALNY = "zus.dra_podglad_nieaktualny"


def _zmieniono_od_podgladu(e: BaseException) -> bool:
    return isinstance(e, NieprawidloweDaneError) and e.kod == KOD_PODGLAD_NIEAKTUALNY


def dra_kedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzis: date,
    korekta: bool = False,
    zapisz: bool = True,
    oczekiwany_sha256: str | None = None,
) -> PlikDraKedu | PlikDraRcaKedu:
    """Plik KEDU 5.7 z deklaracją ZUS DRA nr 01 za `okres` ('RRRR-MM'),
    zwalidowany XSD przed zapisem (AGENTS.md, reguła twarda 8). W styczniu albo
    w pierwszym miesiącu Małego ZUS Plus w roku ten sam plik niesie blok ZUSDRA2
    (DRA cz. II, `_dra_cz2`).

    Kwoty: składka zdrowotna z `deklaracja.skladka_za_miesiac_wg_profilu`
    (jedno źródło), podstawa = dochód miesiąca poprzedzającego, nie mniej
    niż `PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ` z rejestru reguł; składki
    społeczne, ich podstawy i FP/FS z `tryb_skladek_w_miesiacu` (zerowe
    przy zbiegu i uldze na start, pełne przy 05 10/05 12 bez zbiegu,
    preferencyjne i MZP według kodu). Płatnik: `[firma] nip`, `regon`,
    `[podatnik] imie`, `nazwisko`, `data_urodzenia`, PESEL z kartoteki
    ubezpieczonych (rola 'wlasciciel'), kod tytułu z okresu ubezpieczenia
    obowiązującego pierwszego dnia `okres`. Nagłówek KEDU
    `program/producent`: `[zus] producent_programu` z configu instancji,
    bez wpisu w configu domena projektu (`eliczydlo.pl`) — ograniczenia
    pola i wartość domyślną opisuje `core.config.zus_producent_programu`.

    Odmawia bez zapisu pliku: format okresu, okres przed startem działalności
    (`KonfiguracjaError`), brak reguł na okres
    (`podatki.brak_reguly` z nazwą reguły), brak danych płatnika
    (`zus.dra_kedu`, `KonfiguracjaError`, `podatki.brak_okresu_ubezpieczenia`),
    kod tytułu poza zakresem generatora
    (`podatki.zakres_skladek_nieobslugiwany`), zbieg z okresem wspólnika bez wybranego tytułu
    (`podatki.wspolnik_tytul_nieustalony`), osoby zgłaszane przez
    płatnika w tym miesiącu (`zus.dra_kedu_osoby` — deklaracja
    właściciela nie opisuje obowiązków wobec nich; DRA z osobami, także
    właściciela JDG z pracownikami, robi `dra_rca_kedu_platnika`), wakacje składkowe z budżetem
    (art. 17a) idą przez `dra_rca_kedu_platnika` z dwoma raportami RCA; korekta takiej DRA to odmowa
    `zus.dra_wakacje_korekta`), niezgodność
    z XSD. Po odmowie wcześniejszy plik tego okresu dostaje
    nazwę `….nieaktualny`, żeby stare kwoty nie leżały pod nazwą bieżącej
    deklaracji.

    Plik złożony (wiersz `zlozenie` z kanałem `zus_dra`, okresem i
    `sha256_pliku`) jest nietykalny. Po złożeniu zmiana danych idzie korektą
    (`korekta=True`): nowy plik ma numer o jeden wyższy niż ostatnia złożona
    deklaracja (I.p2.p1: 02, 03, …), a jego nazwa niesie ten numer. Korekta bez
    złożonej deklaracji to odmowa; korekta bez zmiany danych też. Gdy złożona deklaracja nie ma pliku na dysku (wpis bez pliku), korekta nie
    jest porównywana z nią: plik powstaje z ostrzeżeniem w wydruku. Bez `korekta`
    przy złożonej deklaracji przechodzi tylko plik zgodny z jej skrótem. Wcześniejszy
    `….nieaktualny` nie jest nadpisywany (kolejny dostaje `.2`, `.3`, …). Strata w miesiącu poprzedzającym: w XI dochód 0,00,
    podstawa minimalna, składka minimalna (`kedu.dochod_do_bloku_xi`, FAQ
    ZUS); zero daje już `podatki.deklaracja.dochod_podstawy_skladki`.

    `zapisz=False` liczy i odmawia tak samo, ale nie rusza plików (`podglad_dra`). `oczekiwany_sha256` odmawia zapisu
    (`zus.dra_podglad_nieaktualny`), gdy plik wyszedłby inny niż pokazany podgląd."""
    kedu.sprawdz_format_okresu(okres)
    uslugi_kpir.wymagaj_kpir(cfg)
    zlozone = _numery_zlozone(conn, okres)
    ostatnia = max(zlozone) if zlozone else None
    if korekta and ostatnia is None:
        raise NieprawidloweDaneError(
            f"DRA za {okres} nie jest złożona, więc nie ma czego korygować. Złóż najpierw "
            "deklarację nr 01 (bez korekty).", kod="zus.dra_korekta_bez_zlozenia"
        )
    numer = ostatnia + 1 if korekta and ostatnia is not None else (ostatnia or 1)
    sciezka = sciezka_pliku(cfg, okres, numer)
    try:
        # Wewnątrz try: odmowa przechodzi przez tę samą ścieżkę co każda
        # inna, więc wcześniejszy plik tego okresu schodzi na nazwę
        # `….nieaktualny` (komentarz niżej) i nie zostaje pod nazwą
        # bieżącej deklaracji.
        zawieszony = podatki_profil.zawieszony_caly_okres(conn, *place_kartoteka.granice_miesiaca(okres))
        wspolnik = _okres_wspolnika_w_miesiacu(conn, okres)
        if zawieszony and wspolnik is None:
            raise NieprawidloweDaneError(
                f"Za {okres} działalność jest zawieszona w całym miesiącu: DRA właściciela "
                "nie powstaje, bo w zawieszeniu nie opłaca się składek za siebie "
                "(art. 36a ust. 3 ustawy o systemie ubezpieczeń społecznych).",
                kod="zus.zawieszenie",
            )
        if (
            zawieszony
            and wspolnik is not None
            and podatki_wspolnik.tytul_skladek_na_miesiac(conn, wspolnik.id, place_kartoteka.granice_miesiaca(okres)[0])
            == podatki_wspolnik.TYTUL_JDG
        ):
            # Zdrowotna wspólnika zostaje w DRA, ale przy tytule jdg tryb składek nie podaje kodu tytułu dla zawieszonego
            # miesiąca (składki JDG zerowe), a program nie zgaduje kodu do pliku.
            raise NieprawidloweDaneError(
                f"Za {okres} działalność jest zawieszona w całym miesiącu, a okres wspólnika ma tytuł składek jdg: "
                "DRA z samą składką zdrowotną wspólnika wymaga kodu tytułu, którego program nie ustala dla "
                "zawieszonego miesiąca. Złóż DRA w ePłatniku.",
                kod="zus.zawieszenie_jdg_tytul",
            )
        if place_kartoteka.czy_platnik_skladek(conn, okres):
            raise NieprawidloweDaneError(
                f"Kartoteka płacowa ma osoby zgłaszane przez płatnika w miesiącu "
                f"{okres}, a ten generator buduje wyłącznie deklarację "
                "właściciela z tytułu 05 10/05 12 (i zbiegu). Jedna deklaracja "
                "opisałaby tylko jego, choć obowiązek raportowy obejmuje też te "
                "osoby (art. 46 i 47 ustawy o systemie ubezpieczeń społecznych). "
                "DRA z osobami zgłoszonymi (z RCA), także z właścicielem JDG, robi "
                "`zus dra-rca-kedu`; ta deklaracja za ten miesiąc nie powstanie.",
                kod="zus.dra_kedu_osoby",
            )
        if place_kartoteka.czy_platnik_skladek(conn, okres, z_roboczymi=True):
            raise NieprawidloweDaneError(
                f"Za wypłaty w {okres} jest lista robocza z osobami zgłaszanymi przez płatnika. Zatwierdź ją "
                "i złóż DRA z osobami (`zus dra-rca-kedu`); ta deklaracja za ten miesiąc nie powstanie.",
                kod="zus.dra_rca_lista_robocza",
            )
        # Te same sprawdzenia co na początku `_zbuduj_dra` (okres, reguły, płatnik) idą przed rozpoznaniem
        # wakacji: zły okres albo brak danych płatnika odmawia tym samym wyjątkiem i komunikatem w każdym miesiącu.
        _sprawdz_wejscie_dra(cfg, conn, okres)
        if wakacje_wlasciciela(cfg, conn, okres):
            if korekta:
                raise NieprawidloweDaneError(
                    f"Za {okres} są wakacje składkowe: DRA z dwoma raportami RCA idzie przez deklarację z osobami, "
                    "a korekty takiej deklaracji program nie numeruje. Plik nie powstał.",
                    kod="zus.dra_wakacje_korekta",
                )
            return dra_rca_kedu_platnika(
                cfg, conn, okres, dzis=dzis, zapisz=zapisz, oczekiwany_sha256=oczekiwany_sha256
            )
        wynik = _dra_kedu_zapisz(
            cfg,
            conn,
            okres,
            dzis,
            sciezka=sciezka,
            numer=numer,
            ostatnia=ostatnia,
            korekta=korekta,
            zapisz=zapisz,
            oczekiwany_sha256=oczekiwany_sha256,
        )
    except BaseException as e:
        # Podgląd nie ma pliku do oznaczenia, a odmowa ze starym skrótem zostawia plik, który już leży na dysku.
        if zapisz and not _zmieniono_od_podgladu(e):
            _oznacz_nieaktualny(e, conn, okres, sciezka)
        raise
    if zapisz:
        # Poza `try`: nowy plik już leży na dysku, więc błąd zmiany nazwy starego pliku nie może go oznaczyć jako nieaktualny.
        _przenies_druga_droge_nieaktualny(cfg, conn, okres, zapisano_platnika=False)
    return wynik


def podglad_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzis: date,
    korekta: bool = False,
    stanowiska_fep_tekst: str = "",
) -> PlikDraKedu | PlikDraRcaKedu:
    """DRA za `okres` bez zapisu pliku: te same kwoty i te same odmowy co zapis, ale nic nie ląduje na dysku.
    Zapis z `oczekiwany_sha256` tego podglądu daje ten sam plik; gdy dane się zmieniły, odmawia.

    Korekta idzie zawsze przez `dra_kedu`, bo `dra_rca_kedu_platnika` nie ma korekty: odmowy `zus.dra_kedu_osoby`
    i `zus.dra_wakacje_korekta` są wtedy właściwą odpowiedzią. Bez korekty DRA z osobami (`wymog_dra_rca`) idzie przez
    `dra_rca_kedu_platnika`, reszta przez `dra_kedu`."""
    return _droga_dra(
        cfg, conn, okres, dzis=dzis, korekta=korekta, stanowiska_fep_tekst=stanowiska_fep_tekst,
        zapisz=False, oczekiwany_sha256=None,
    )


def _droga_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzis: date,
    korekta: bool,
    stanowiska_fep_tekst: str,
    zapisz: bool,
    oczekiwany_sha256: str | None,
) -> PlikDraKedu | PlikDraRcaKedu:
    """Wybór drogi DRA: właściciel (`dra_kedu`) albo płatnik z osobami (`dra_rca_kedu_platnika`). Podgląd i zapis
    z oczekiwanym skrótem idą tym samym warunkiem, więc zapisuje się dokładnie to, co pokazano."""
    if korekta:
        return dra_kedu(
            cfg, conn, okres, dzis=dzis, korekta=True, zapisz=zapisz, oczekiwany_sha256=oczekiwany_sha256
        )
    if wymog_dra_rca(conn, okres, wakacje=wakacje_wlasciciela(cfg, conn, okres)).wymagana:
        return dra_rca_kedu_platnika(
            cfg, conn, okres, dzis=dzis, stanowiska_fep_tekst=stanowiska_fep_tekst,
            zapisz=zapisz, oczekiwany_sha256=oczekiwany_sha256,
        )
    return dra_kedu(cfg, conn, okres, dzis=dzis, zapisz=zapisz, oczekiwany_sha256=oczekiwany_sha256)


def zapisz_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzis: date,
    korekta: bool = False,
    stanowiska_fep_tekst: str = "",
    oczekiwany_sha256: str | None = None,
) -> PlikDraKedu | PlikDraRcaKedu:
    """Zapis DRA dla okna, strony i CLI. Bez `oczekiwany_sha256` zostaje dzisiejsza odmowa `dra_kedu` (DRA z osobami
    nie idzie bez podglądu). Z skrótem podglądu idzie ta sama droga co `podglad_dra`."""
    if oczekiwany_sha256 is None:
        return dra_kedu(cfg, conn, okres, dzis=dzis, korekta=korekta)
    return _droga_dra(
        cfg, conn, okres, dzis=dzis, korekta=korekta, stanowiska_fep_tekst=stanowiska_fep_tekst,
        zapisz=True, oczekiwany_sha256=oczekiwany_sha256,
    )


def _wiersz_zapisu(sciezka: Path, zapisano: bool) -> str:
    return f"Zapisano: {sciezka}" if zapisano else "Podgląd: pliku jeszcze nie zapisano."


def skladki_zus_wlasciciela_do_zaplaty(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date) -> Decimal:
    """Kwota z `naleznosc_skladek_wlasciciela` bez zdania o dopłacie rocznej."""
    return naleznosc_skladek_wlasciciela(cfg, conn, okres, dzis).kwota


def naleznosc_skladek_wlasciciela(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date) -> Naleznosc:
    """Kwota ZUS za `okres` z DRA jedynego właściciela (bez osób w kartotece płacowej): IX.02 minus składka
    zdrowotna JDG, która ma w płatnościach własną pozycję. Zawiera składki społeczne i FP/FS z trybu, składkę
    zdrowotną wspólnika i dopłatę roczną, gdy roczne rozliczenie wchodzi do DRA. Na ryczałcie bez rocznego kwota jest
    miesięczna, a `uwaga` mówi, czego w niej nie ma. Te same dane co plik KEDU, bez zapisu pliku; odmowa wychodzi wyjątkiem."""
    if place_kartoteka.czy_platnik_skladek(conn, okres):
        raise NieprawidloweDaneError(
            f"Kartoteka płacowa ma osoby zgłaszane przez płatnika w miesiącu {okres}. Ta kwota dotyczy wyłącznie "
            "właściciela, więc płatności z DRA płatnika biorą ją z `dra-rca-kedu`.",
            kod="zus.dra_kedu_osoby",
        )
    _sprawdz_wejscie_dra(cfg, conn, okres)
    if wakacje_wlasciciela(cfg, conn, okres):
        # DRA z dwoma raportami RCA idzie przez `dra_rca_kedu_platnika` (`dra_kedu`), więc kwota do zapłaty idzie z tych samych danych.
        return naleznosc_dra(cfg, conn, okres, dzis)
    wynik = _zbuduj_dra(cfg, conn, okres, dzis, sciezka=sciezka_pliku(cfg, okres), numer=1, do_pliku=False)
    return Naleznosc(kwota=wynik.do_zaplaty - wynik.skladka, uwaga=wynik.uwaga_roczna)


def _skroty_zlozone(conn: sqlite3.Connection, okres: str) -> set[str]:
    # Odrzucone złożenie nie jest złożone: jego plik nie blokuje poprawionego.
    return {
        z.sha256_pliku
        for z in uslugi_zlozenia.lista(conn, kanal="zus_dra", okres=okres)
        if z.sha256_pliku and z.status != "odrzucone"
    }


def _skroty_odrzucone(conn: sqlite3.Connection, okres: str) -> set[str]:
    return {
        z.sha256_pliku
        for z in uslugi_zlozenia.lista(conn, kanal="zus_dra", okres=okres)
        if z.sha256_pliku and z.status == "odrzucone"
    }


def _odloz_odrzucony(conn: sqlite3.Connection, okres: str, sciezka: Path) -> None:
    """Plik, którego skrót stoi we wpisie odrzuconym, schodzi na `….odrzucony` przed nadpisaniem: to dowód, co poszło
    do ZUS. Kolejny odrzucony plik dostaje wolną nazwę z numerem, więc żaden nie zostaje nadpisany."""
    if not sciezka.is_file():
        return
    if hashlib.sha256(sciezka.read_bytes()).hexdigest() not in _skroty_odrzucone(conn, okres):
        return
    cel = sciezka.with_name(sciezka.name + ".odrzucony")
    numer = 2
    while cel.exists():
        cel = sciezka.with_name(f"{sciezka.name}.odrzucony.{numer}")
        numer += 1
    os.replace(sciezka, cel)


def _plik_jest_zlozony(conn: sqlite3.Connection, okres: str, sciezka: Path) -> bool:
    """Plik na dysku ma skrót zapisany w rejestrze złożeń dla tego okresu."""
    skroty = _skroty_zlozone(conn, okres)
    if not skroty or not sciezka.is_file():
        return False
    with sciezka.open("rb") as strumien:
        return hashlib.file_digest(strumien, "sha256").hexdigest() in skroty


def _data_wypelnienia_zlozonej(conn: sqlite3.Connection, okres: str, sciezka: Path) -> date | None:
    """Data wypełnienia (XIII p1) z pliku, który jest złożony; `None`, gdy plik na dysku nie jest złożony.
    Datę zgadywać nie wolno, więc złożony plik bez czytelnej daty to odmowa."""
    if not _plik_jest_zlozony(conn, okres, sciezka):
        return None
    data = kedu.data_wypelnienia_z_xml(sciezka.read_bytes())
    if data is None:
        raise NieprawidloweDaneError(
            f"Złożony plik {sciezka.name} nie ma czytelnej daty wypełnienia, więc nie da się porównać z nim danych. "
            "Plik zostaje bez zmian.",
            kod="zus.dra_zlozona_bez_daty",
        )
    return data


def _platnik(conn: sqlite3.Connection) -> podatki_ubezpieczenie.Ubezpieczony:
    wlasciciele = [
        u
        for u in podatki_ubezpieczenie.lista_ubezpieczonych(conn, tylko_aktywni=True)
        if u.rola == "wlasciciel"
    ]
    if not wlasciciele:
        raise NieprawidloweDaneError(
            "Brak PESEL płatnika: kartoteka ubezpieczonych nie ma aktywnej osoby "
            "w roli 'wlasciciel'. Dodaj ją w profilu ubezpieczeniowym.", kod="zus.dra_kedu"
        )
    if len(wlasciciele) > 1:
        raise NieprawidloweDaneError(
            "Kartoteka ubezpieczonych ma więcej niż jedną aktywną osobę w roli "
            "'wlasciciel' — program nie wie, czyj PESEL wpisać do DRA.", kod="zus.dra_kedu"
        )
    return wlasciciele[0]


def _dane_podatnika(cfg: Konfiguracja) -> tuple[str, str, date]:
    """Imię, nazwisko i data urodzenia z `[podatnik]`: DRA identyfikuje płatnika
    osobą fizyczną, więc bez nich nie ma bloku II. Komunikaty nie zawierają
    wartości, bo to dane osobowe."""
    imie = cfg.podatnik_imie.strip()
    nazwisko = cfg.podatnik_nazwisko.strip()
    try:
        data_urodzenia = date.fromisoformat(str(cfg.podatnik_data_urodzenia))
    except ValueError:
        # Bez wartości w komunikacie: to dana osobowa, a komunikat idzie na stronę.
        raise KonfiguracjaError(
            "config.toml [podatnik] data_urodzenia: zły format RRRR-MM-DD.",
            kod="konfiguracja.podatnik_data_urodzenia_format",
        ) from None
    return imie, nazwisko, data_urodzenia


def _zdrowotna_ryczalt(
    conn: sqlite3.Connection, okres: str
) -> tuple[deklaracja.SkladkaZaMiesiacWgProfilu, Decimal, Decimal]:
    """Składka zdrowotna ryczałtu za `okres` z ewidencji (art. 81 ust. 2f): ta sama usługa co
    okno i strona, `uslugi.ryczalt.skladka_zdrowotna_miesiaca`. Zwraca wynik, podstawę wymiaru
    (procent przeciętnego wynagrodzenia, nie dochód) i podstawę progu narastająco w roku (przychód bez
    najmu prywatnego, pomniejszony o składki społeczne). W bloku XI DRA
    podstawa idzie do p16, przychód do p13, składka do p17 (forma ryczałtu nie ma wiersza dochodu,
    więc `dochod_podstawy` zostaje zerem)."""
    wynik = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac=okres)
    return (
        deklaracja.SkladkaZaMiesiacWgProfilu(
            forma="ryczalt",
            miesiac_podstawy=okres,
            dochod_podstawy=Decimal("0"),
            skladka=wynik.skladka,
            stopa=wynik.stopa,
            stopa_klucz=rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA,
        ),
        wynik.podstawa,
        wynik.przychod_do_progu,
    )


def _zdrowotna_wlasciciela(
    conn: sqlite3.Connection,
    okres: str,
    podstawa_minimalna: Decimal,
    od_dzialalnosci: date,
) -> tuple[deklaracja.SkladkaZaMiesiacWgProfilu, Decimal, Decimal | None]:
    """Składka zdrowotna właściciela za `okres` i jej podstawa (dochód, nie mniej
    niż podstawa minimalna). Ta sama dla `dra_kedu` i dla właściciela w DRA
    płatnika, żeby obie deklaracje niosły te same kwoty. Ryczałt liczy składkę z
    przychodów ewidencji (`_zdrowotna_ryczalt`), a nie z dochodu."""
    pierwszy_dzien = date(int(okres[:4]), int(okres[5:7]), 1)
    if deklaracja.forma_w_okresie(conn, okres, od_dzialalnosci) == "ryczalt":
        wynik_ryczaltu, podstawa_ryczaltu, przychod_ryczaltu = _zdrowotna_ryczalt(conn, okres)
        # Ta sama zasada co dla liniowego, bez minimum: podstawa ryczałtu to już 60 % i więcej
        # przeciętnego wynagrodzenia (art. 81 ust. 2f), a nie podstawa minimalna.
        oczekiwana_ryczaltu = (podstawa_ryczaltu * wynik_ryczaltu.stopa).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if wynik_ryczaltu.skladka != oczekiwana_ryczaltu:
            raise NieprawidloweDaneError(
                f"Składka ryczałtu {wynik_ryczaltu.skladka} zł nie zgadza się z podstawą "
                f"{podstawa_ryczaltu} zł × {wynik_ryczaltu.stopa} (oczekiwano {oczekiwana_ryczaltu} zł).",
                kod="zus.dra_kedu",
            )
        return wynik_ryczaltu, podstawa_ryczaltu, przychod_ryczaltu
    wynik = deklaracja.skladka_za_miesiac_wg_profilu(conn, okres, od_dzialalnosci=od_dzialalnosci)
    podstawa = max(wynik.dochod_podstawy, podstawa_minimalna)
    # Sprawdzenie niezależne od `deklaracja`: składka = stopa × podstawa, nie
    # mniej niż minimum, HALF_UP do grosza. Rozjazd podstawy i składki
    # ma zaczerwienić, nie trafić do pliku.
    oczekiwana = max(
        (podstawa * wynik.stopa).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        rejestr_regul.wartosc(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, pierwszy_dzien),
    )
    if wynik.skladka != oczekiwana:
        raise NieprawidloweDaneError(
            f"Składka {wynik.skladka} zł z modułu deklaracji nie zgadza się z "
            f"podstawą {podstawa} zł × {wynik.stopa} (oczekiwano {oczekiwana} zł).", kod="zus.dra_kedu"
        )
    return wynik, podstawa, None


def _numery_zlozone(conn: sqlite3.Connection, okres: str) -> tuple[int, ...]:
    """Numery DRA za `okres` z rejestru złożeń bez odrzuconych. Wpis bez numeru (rêczny, bez pliku) to
    deklaracja pierwotna, bo korektę zawsze generuje program z plikiem."""
    return tuple(
        z.numer_dokumentu or 1
        for z in uslugi_zlozenia.lista(conn, kanal=KANAL_ZLOZENIA, okres=okres)
        if klucz_rodzaju(z.rodzaj) == klucz_rodzaju(RODZAJ_ZLOZENIA) and z.status != "odrzucone"
    )


def numer_pliku_do_zlozenia(cfg: Konfiguracja, okres: str, oczekiwany_sha256: str) -> int:
    """Numer pliku DRA, który właściciel widział na wydruku: ten, którego skrót zgadza się z wydrukiem.
    Gdy żaden plik na dysku nie ma tego skrótu, bierze najwyższy istniejący: odnotowanie odmawia wtedy
    zmienionym plikiem. Bez żadnego pliku wraca 1."""
    istniejace = [n for n in range(1, 100) if sciezka_pliku(cfg, okres, n).is_file()]
    for numer in istniejace:
        with sciezka_pliku(cfg, okres, numer).open("rb") as strumien:
            if hashlib.file_digest(strumien, "sha256").hexdigest() == oczekiwany_sha256.lower():
                return numer
    return istniejace[-1] if istniejace else 1


def _pierwszy_miesiac_mzp(conn: sqlite3.Connection, ubezpieczony_id: int, okres: str) -> bool:
    """Czy `okres` to styczeń albo pierwszy miesiąc Małego ZUS Plus w roku, czyli dzień przed
    nim nie należy do okresu z kodem 05 90/05 92. Art. 18c ust. 9 pkt 2 u.s.u.s.: DRA cz. II
    składa się za styczeń albo za pierwszy miesiąc rozpoczęcia lub wznowienia działalności.
    Wznowienie po zawieszeniu to osobny przypadek: okres MZP w kartotece nie musi być zamknięty na
    czas zawieszenia, więc dzień przed miesiącem wypada w nim mimo przerwy."""
    if okres.endswith("-01"):
        return True
    dzien_wczesniej = date(int(okres[:4]), int(okres[5:7]), 1) - timedelta(days=1)
    if not any(
        o.kod_tytulu[:4] in podatki_skladki_spoleczne.KOD_MALY_ZUS_PLUS
        and o.obowiazuje_od <= dzien_wczesniej
        and (o.obowiazuje_do is None or o.obowiazuje_do >= dzien_wczesniej)
        for o in podatki_ubezpieczenie.okresy_osoby(conn, ubezpieczony_id)
    ):
        return True
    # Gdy każdy wcześniejszy miesiąc roku był zawieszony w całości, nie było DRA w tym roku, więc ten
    # miesiąc jest pierwszym z DRA i niesie cz. II.
    return all(
        podatki_skladki_spoleczne.miesiac_zawieszony_caly(conn, f"{okres[:4]}-{miesiac:02d}")
        for miesiac in range(1, int(okres[5:7]))
    )


def _dra_cz2(
    conn: sqlite3.Connection,
    okres: str,
    platnik: podatki_ubezpieczenie.Ubezpieczony,
    tryb: podatki_skladki_spoleczne.SkladkiSpoleczne,
) -> kedu.DaneDraCz2 | None:
    """Blok cz. II za `okres`, albo None, gdy ten miesiąc go nie niesie. Ten sam blok idzie do
    ZUSDRA2 płatnika bez osób (`dra_kedu`) i do ZUSRCA2 płatnika z osobami (`dra_rca_kedu_platnika`,
    art. 18c ust. 9 pkt 1 u.s.u.s.: imienny raport miesięczny, gdy są osoby w RCA).

    Niesie go DRA (albo RCA) za styczeń albo za pierwszy miesiąc Małego ZUS Plus w roku, z kodem 05 90/05 92
    (art. 18c ust. 9 u.s.u.s. w zw. z art. 46 ust. 4 pkt 3a). Dane biorą się z programu, nie
    z domysłu: przychód i dochód za rok poprzedni z zamkniętego roku KPiR, forma opodatkowania z
    profilu obowiązującego 31 grudnia tego roku, podstawa z `tryb` (wyliczona i zatwierdzona przez
    właściciela). Odmowa, gdy forma zmieniała się w roku (program nie rozbija kwot na formy)
    i gdy rok nie jest zamknięty w KPiR. Ryczałt odmawia (`podatki.forma_opodatkowania_nieobslugiwana`):
    blok ZUSDRA2 nie ma dla niego przychodu i dochodu w tej postaci, a składka ryczałtu w bloku XI
    pliku DRA nie zmienia tej odmowy. Karta nie dochodzi tutaj."""
    if tryb.kod_tytulu[:4] not in podatki_skladki_spoleczne.KOD_MALY_ZUS_PLUS:
        return None
    if not _pierwszy_miesiac_mzp(conn, platnik.id, okres):
        return None
    rok_dochodu = int(okres[:4]) - 1
    poczatek, koniec = date(rok_dochodu, 1, 1), date(rok_dochodu, 12, 31)
    forma = podatki_profil.obowiazujacy(conn, koniec).forma_opodatkowania
    formy = {
        p.forma_opodatkowania
        for p in podatki_profil.lista(conn)
        if p.obowiazuje_od <= koniec and (p.obowiazuje_do is None or p.obowiazuje_do >= poczatek)
    }
    if forma == "ryczalt":
        raise PodatkiError(
            f"DRA za {okres} nie powstaje: blok ZUSDRA2 (DRA cz. II) dla ryczałtu nie jest jeszcze obsługiwany. "
            "Program nie wpisuje przychodu i dochodu do tego bloku z domysłu, więc tej deklaracji nie zbuduje. "
            "Złóż DRA za ten miesiąc w ePłatniku.",
            kod="podatki.forma_opodatkowania_nieobslugiwana",
        )
    if len(formy) > 1:
        raise NieprawidloweDaneError(
            f"W {rok_dochodu} roku obowiązywało więcej niż jedna forma opodatkowania "
            f"({', '.join(sorted(formy))}). DRA cz. II za {okres} niesie jedną formę i przychód "
            "oraz dochód za cały rok, a program nie rozbija tych kwot na formy.",
            kod="zus.dra_cz2_zmiana_formy",
        )
    if not kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok_dochodu):
        raise NieprawidloweDaneError(
            f"Rok {rok_dochodu} nie jest zamknięty w KPiR, a blok cz. II za {okres} niesie przychód i "
            "dochód z tego roku. Zamknij rok (`kpir zamknij-rok`); program nie zgaduje tych kwot.",
            kod="zus.dra_cz2_rok_niezamkniety",
        )
    return kedu.DaneDraCz2(
        przychod=kpir_zamkniecie_roku.suma_przychodu_rok(conn, rok_dochodu),
        dochod=kpir_zamkniecie_roku.dochod_zapieczetowany(conn, rok_dochodu),
        podstawa=tryb.podstawa,
        forma=forma,
    )


def _sprawdz_wejscie_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[str, str, date, podatki_ubezpieczenie.Ubezpieczony, Decimal]:
    """Sprawdzenia DRA, które idą przed trybem składek i przed rozpoznaniem wakacji: zakres okresu w działalności,
    reguła podstawy minimalnej na miesiąc, dane podatnika i PESEL płatnika. Zwraca imię, nazwisko, datę urodzenia,
    płatnika i podstawę minimalną. Komunikaty nie zawierają danych osobowych."""
    sprawdz_okres_w_zakresie_dzialalnosci(cfg, okres)
    pierwszy_dzien = date(int(okres[:4]), int(okres[5:7]), 1)
    # Reguły przed modułem stawek: brak przepisów na okres ma wyjść jako
    # `podatki.brak_reguly` z nazwą reguły, nie jako brak pliku stawek.
    podstawa_minimalna = rejestr_regul.wartosc(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, pierwszy_dzien
    )

    imie, nazwisko, data_urodzenia = _dane_podatnika(cfg)
    platnik = _platnik(conn)
    if not platnik.pesel:
        raise NieprawidloweDaneError("Brak PESEL płatnika w kartotece ubezpieczonych.", kod="zus.dra_kedu")
    kedu.sprawdz_pesel(platnik.pesel, data_urodzenia)
    return imie, nazwisko, data_urodzenia, platnik, podstawa_minimalna


def _zbuduj_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    dzis: date,
    *,
    sciezka: Path,
    numer: int,
    data_wypelnienia: date | None = None,
    ostrzezenie: str | None = None,
    do_pliku: bool = True,
) -> PlikDraKedu:
    """Deklaracja DRA o numerze `numer` z bieżących danych, bez zapisu pliku (plik zapisuje `_dra_kedu_zapisz`).
    `data_wypelnienia` to None dla dnia `dzis`; porównanie z już złożonym plikiem podaje jego datę (XIII p1).
    `do_pliku=False` to wycena kwoty bez pliku: odmowa rocznego na ryczałcie nie zatrzymuje jej, a zdanie idzie do `uwaga_roczna`."""
    imie, nazwisko, data_urodzenia, platnik, podstawa_minimalna = _sprawdz_wejscie_dra(cfg, conn, okres)
    pierwszy_dzien = date(int(okres[:4]), int(okres[5:7]), 1)
    # Tryb składek z kartoteki: jeden rozsądek dla DRA, PIT i okna — kod
    # tytułu okresu rozstrzyga, czy DRA ma same zdrowotne (zbieg z etatem
    # 05 10/05 12 z zakresem wyłącznie zdrowotnym, ulga na start 05 40),
    # czy pełne społeczne (pełny ZUS 05 10/05 12 z podstawą, preferencyjna
    # 05 70/05 72, Mały ZUS Plus 05 90/05 92). Brak okresu i 05 11
    # (współpracujący) odmawiają w środku, zanim cokolwiek trafi do pliku.
    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(
        conn, okres, data_zakonczenia=_koniec_w_miesiacu(cfg, conn, okres)
    )
    if tryb.budzet_suma != 0:
        # Wakacje składkowe: obok DRA są dwa imienne raporty RCA (z budżetu i ubezpieczonego, art. 47 ust. 2fa
        # ustawy o systemie ubezpieczeń społecznych). Tej funkcji nie wolno zbudować pliku bez nich, więc `dra_kedu`
        # kieruje takie miesiące do `dra_rca_kedu_platnika`, a ta odmowa zostaje na wypadek innego wywołania.
        raise NieprawidloweDaneError(
            f"Za {okres} są wakacje składkowe (składki z budżetu, art. 16 ust. 4a). Obok DRA składa się dwa "
            "imienne raporty miesięczne RCA: z informacją o składkach finansowanych przez budżet państwa "
            "i z informacją o składkach właściciela. Ta deklaracja ich nie niesie, więc plik nie powstał. "
            "Za ten miesiąc robi go `dra_rca_kedu_platnika`.",
            kod="zus.dra_wakacje_rca",
        )
    # Przed składką: odmowa DRA cz. II dla ryczałtu nie może zależeć od tego, czy składkę da się policzyć.
    dra_cz2 = _dra_cz2(conn, okres, platnik, tryb)
    # JDG zawieszona w całym miesiącu nie płaci składki za siebie (art. 36a ust. 3 u.s.u.s.): zdrowotna z JDG jest zerowa
    # i nie wchodzi w wymiar, więc `_zdrowotna_wlasciciela` (z minimum) się tu nie wywołuje.
    zawieszony = podatki_profil.zawieszony_caly_okres(conn, *place_kartoteka.granice_miesiaca(okres))
    if zawieszony:
        forma = deklaracja.forma_w_okresie(conn, okres, cfg.data_rozpoczecia)
        dochod_podstawy = _ZERO
        podstawa = _ZERO
        skladka = _ZERO
        przychod_roku = None
    else:
        wynik, podstawa, przychod_roku = _zdrowotna_wlasciciela(conn, okres, podstawa_minimalna, cfg.data_rozpoczecia)
        forma, dochod_podstawy, skladka = wynik.forma, wynik.dochod_podstawy, wynik.skladka
    # Składka zdrowotna wspólnika jest odrębna od JDG i idzie do DRA przy każdym wyborze tytułu
    # (wspólnik z tytułem JDG płaci tylko zdrowotną). Składka jest miesięczna i niepodzielna, więc okres nachodzący na miesiąc daje pełną kwotę.
    wspolnik_skladka = podatki_wspolnik.skladka_zdrowotna_za_miesiac(conn, pierwszy_dzien)
    zdrowotna_wspolnika = (
        None
        if wspolnik_skladka is None
        else kedu.ZdrowotnaWspolnika(podstawa=wspolnik_skladka.podstawa, skladka=wspolnik_skladka.skladka)
    )
    # Kwiecień niesie roczne rozliczenie w bloku XII (poradnik ZUS DRA); ta sama kwota co III.F w RCA.
    roczna, uwaga_roczna = (
        _roczna_dla_dra(cfg, conn, okres, dzis, do_pliku=do_pliku) if okres.endswith("-04") else (None, "")
    )
    doplata_roczna = roczna.doplata if roczna is not None else _ZERO
    zwrot_roczny = roczna.zwrot if roczna is not None else _ZERO

    dane = DaneDRA(
        okres=okres,
        nip=cfg.firma_nip,
        regon=cfg.firma_regon,
        pesel=platnik.pesel,
        nazwisko=nazwisko,
        imie=imie,
        data_urodzenia=data_urodzenia,
        nazwa_skrocona=cfg.zus_nazwa_skrocona_platnika,
        kod_tytulu=tryb.kod_tytulu,
        forma=forma,
        # Strata nie jest zerowana: `kedu` odmówi z nazwaną stratą, bo
        # Załącznik 1 nie mówi, jak ją wpisać w XI.
        dochod_podstawy=dochod_podstawy,
        podstawa=podstawa,
        skladka=skladka,
        fp_fs=tryb.fp_fs_kwota,
        # Składki społeczne i podstawy bloku X — pełny ZUS (05 10/05 12
        # bez zbiegu, 05 70/05 72, 05 90/05 92) daje kwoty niezerowe;
        # przy zbiegu i uldze na start tryb ma je zerowe i te same
        # defaults generatora wystarczają.
        podstawa_er=tryb.podstawa_er,
        podstawa_spol=tryb.podstawa,
        podstawa_chorobowej_spol=tryb.podstawa_chorobowej,
        emerytalne=tryb.emerytalne,
        rentowe=tryb.rentowe,
        chorobowe=tryb.chorobowe,
        wypadkowe=tryb.wypadkowe,
        budzet_emerytalne=tryb.budzet_emerytalne,
        budzet_rentowe=tryb.budzet_rentowe,
        budzet_chorobowe=tryb.budzet_chorobowe,
        budzet_wypadkowe=tryb.budzet_wypadkowe,
        data_wypelnienia=dzis if data_wypelnienia is None else data_wypelnienia,
        producent=cfg.zus_producent_programu,
        symbol=SYMBOL_PROGRAMU,
        wersja=__version__,
        termin_przesylania=termin_przesylania(cfg),
        roczna=roczna,
        przychod_roku=przychod_roku,
        numer=numer,
        zdrowotna_wspolnika=zdrowotna_wspolnika,
        dra_cz2=dra_cz2,
        jdg_zawieszona=zawieszony,
    )
    xml = kedu.buduj_xml(dane, katalog_xsd=cfg.sciezka("xsd"))
    skrot = hashlib.sha256(xml).hexdigest()
    skladka_wspolnika = zdrowotna_wspolnika.skladka if zdrowotna_wspolnika is not None else _ZERO
    return PlikDraKedu(
        okres=okres,
        sciezka=sciezka,
        sha256=skrot,
        xml=xml,
        forma=forma,
        dochod_podstawy=dane.dochod_podstawy,
        przychod_roku=przychod_roku,
        podstawa=podstawa,
        skladka=skladka,
        do_zaplaty=tryb.suma_do_zaplaty + skladka + doplata_roczna + skladka_wspolnika,
        kod_tytulu=tryb.kod_tytulu,
        doplata_roczna=doplata_roczna,
        zwrot_roczny=zwrot_roczny,
        numer=numer,
        skladka_wspolnika=skladka_wspolnika,
        dra_cz2=dra_cz2,
        ostrzezenie=ostrzezenie,
        uwaga_roczna=uwaga_roczna,
    )


def _dra_kedu_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    dzis: date,
    *,
    sciezka: Path,
    numer: int,
    ostatnia: int | None,
    korekta: bool,
    zapisz: bool,
    oczekiwany_sha256: str | None,
) -> PlikDraKedu:
    """Zapis DRA z jej numerem. Po złożonej deklaracji zmiana danych idzie korektą, a złożony plik zostaje.

    Korekta porównuje najpierw dane z ostatnią złożoną deklaracją (ten sam numer, bez przyrostu): zgodne
    bajty to odmowa, bo nic się nie zmieniło i nowy numer byłby pustą korektą. Zwykłe wywołanie przy złożonej
    deklaracji przepuszcza tylko plik zgodny z jej skrótem."""
    # Data wypełnienia (XIII p1) jest w bajtach DRA, więc skrót zapisu z dnia dzisiejszego zawsze różni się od
    # złożonego pliku z innego dnia. Porównanie idzie z datą złożonego pliku, a nie z `dzis`.
    # Bez pliku złożonej deklaracji zwykłe generowanie bierze dzisiejszą datę wypełnienia: wynik i tak idzie do
    # porównania z rejestrem, a jego odmowa niesie „już złożona” z podpowiedzią korekty. Korekta bez pliku nie ma
    # czego porównać, więc idzie z ostrzeżeniem w wydruku zamiast odmowy.
    data_zlozonej = None
    ostrzezenie: str | None = None
    if ostatnia is not None:
        data_zlozonej = _data_wypelnienia_zlozonej(conn, okres, sciezka_pliku(cfg, okres, ostatnia))
        if data_zlozonej is None and korekta:
            # Bez pliku złożonej deklaracji nie ma czego porównać ani z jaką datą liczyć. Korekta idzie z danych dzisiejszych,
            # a wydruk mówi, że nie była porównana z tym, co poszło do ZUS.
            ostrzezenie = (
                f"Nie ma na dysku pliku złożonej deklaracji nr {ostatnia:02d} za {okres} (SHA-256 nie zgadza się z rejestrem "
                "albo pliku brak), więc korekta nie została porównana z tą deklaracją. Porównaj ją z wydrukiem z ePlatnika przed importem."
            )
    if korekta and ostatnia is not None and data_zlozonej is not None:
        porownanie = _zbuduj_dra(
            cfg, conn, okres, dzis, sciezka=sciezka_pliku(cfg, okres, ostatnia), numer=ostatnia, data_wypelnienia=data_zlozonej
        )
        if porownanie.sha256 in _skroty_zlozone(conn, okres):
            raise NieprawidloweDaneError(
                f"Dane DRA za {okres} nie zmieniły się od złożonej deklaracji nr {ostatnia:02d}: korekta "
                "nie jest potrzebna. Plik złożony zostaje bez zmian.", kod="zus.dra_korekta_bez_zmian"
            )
    wynik = _zbuduj_dra(
        cfg, conn, okres, dzis, sciezka=sciezka, numer=numer, data_wypelnienia=None if korekta else data_zlozonej,
        ostrzezenie=ostrzezenie,
    )
    if ostatnia is not None and not korekta and wynik.sha256 not in _skroty_zlozone(conn, okres):
        raise NieprawidloweDaneError(
            f"DRA za {okres} jest już złożona (nr {ostatnia:02d}), a z obecnych danych wychodzi inny plik. "
            "Zmiany po złożeniu zgłasza się korektą (`zus dra-kedu --korekta`); złożony plik zostaje bez zmian.",
            kod="zus.dra_zlozona_inna",
        )
    if oczekiwany_sha256 is not None and wynik.sha256 != oczekiwany_sha256.lower():
        raise NieprawidloweDaneError(
            f"Dane DRA za {okres} zmieniły się od podglądu albo podgląd jest z innego dnia. Nic nie zapisano. "
            "Pokaż podgląd jeszcze raz.",
            kod=KOD_PODGLAD_NIEAKTUALNY,
        )
    if zapisz:
        _odloz_odrzucony(conn, okres, sciezka)
        _zapisz_atomowo(sciezka, wynik.xml)
    return wynik


def _kod_z_spacjami(kod: str) -> str:
    return f"{kod[:2]} {kod[2:4]} {kod[4:]}" if len(kod) == 6 else kod


def _wiersz_dochodu(dochod_podstawy: Decimal) -> str:
    tekst = f"Dochód miesiąca poprzedzającego: {dochod_podstawy:.2f} zł"
    if dochod_podstawy == 0:
        # Dochód jest narastający (art. 81 ust. 2c): strata nie wychodzi ujemna, tylko daje 0.
        tekst += " (przy stracie narastająco od początku roku wykazuje się 0 zł, FAQ ZUS)"
    return tekst


def opis_wyniku(wynik: PlikDraKedu | PlikDraRcaKedu, *, zapisano: bool = True) -> str:
    """Tekst po zapisie — ten sam dla konsoli, okna i strony. Przy podglądzie (`zapisano=False`) zamiast ścieżki
    jest zdanie, że pliku jeszcze nie ma."""
    if isinstance(wynik, PlikDraRcaKedu):
        return opis_wyniku_platnika(wynik, zapisano=zapisano)
    return "\n".join(
        (
            f"ZUS DRA {wynik.numer:02d} za {wynik.okres} (KEDU 5.7){', korekta' if wynik.numer > 1 else ''}, "
            f"kod tytułu {_kod_z_spacjami(wynik.kod_tytulu)}, forma: {wynik.forma}",
            (
                f"Przychód narastająco w roku: {wynik.przychod_roku:.2f} zł"
                if wynik.przychod_roku is not None
                else _wiersz_dochodu(wynik.dochod_podstawy)
            ),
            f"Podstawa składki zdrowotnej: {wynik.podstawa:.2f} zł",
            f"Do zapłaty (IX.02): {wynik.do_zaplaty:.2f} zł, w tym składka "
            f"zdrowotna {wynik.skladka:.2f} zł"
            + (f", zdrowotna wspólnika {wynik.skladka_wspolnika:.2f} zł" if wynik.skladka_wspolnika else ""),
            *_wiersze_rocznego(wynik.doplata_roczna, wynik.zwrot_roczny),
            *_wiersz_cz2(wynik.dra_cz2, wynik.okres, dokument="DRA", pkt=2),
            *((wynik.ostrzezenie,) if wynik.ostrzezenie else ()),
            _wiersz_zapisu(wynik.sciezka, zapisano),
            f"SHA-256: {wynik.sha256}",
            ZDANIE_IMPORT_EPLATNIKA,
        )
    )


def _wiersz_cz2(cz2: kedu.DaneDraCz2 | None, okres: str, *, dokument: str, pkt: int) -> tuple[str, ...]:
    """Blok cz. II w wydruku (ZUSDRA2 albo ZUSRCA2): kwoty, z których program go zbudował. `pkt` to
    art. 18c ust. 9 pkt 2 dla DRA (deklaracja rozliczeniowa) albo pkt 1 dla RCA (imienny raport miesięczny)."""
    if cz2 is None:
        return ()
    rok_dochodu = int(okres[:4]) - 1
    return (
        f"{dokument} cz. II (ZUS{dokument}2, art. 18c ust. 9 pkt {pkt}): przychód za {rok_dochodu} {cz2.przychod:.2f} zł, "
        f"dochód za {rok_dochodu} {cz2.dochod:.2f} zł, forma {cz2.forma}, podstawa na {okres[:4]} "
        f"{cz2.podstawa:.2f} zł",
    )


def _wiersze_rocznego(doplata: Decimal, zwrot: Decimal) -> tuple[str, ...]:
    """Blok XII w wydruku: dopłata wchodzi do VI.07 i IX.02, nadpłata nie pomniejsza ich (przypis 8 poradnika)."""
    if doplata == _ZERO and zwrot == _ZERO:
        return ()
    return (
        f"Roczne rozliczenie (XII): dopłata {doplata:.2f} zł, nadpłata {zwrot:.2f} zł "
        "(nadpłata: ZUS zaliczy ją z urzędu albo zwróci po wniosku płatnika)",
    )


# --- DRA płatnika z osobami zgłoszonymi (KEDU 5.7: ZUSDRA + ZUSRCA) ---
#
# Obok pliku właściciela z `dra_kedu`, nie zamiast niego: płatnik (spółka
# albo JDG) z osobami w kartotece składa tę deklarację, a `dra_kedu` ją odmawia.

_ZERO = Decimal("0.00")
_OKRES_MIESIAC = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def sciezka_pliku_platnika(cfg: Konfiguracja, okres: str) -> Path:
    kedu.sprawdz_format_okresu(okres)
    return cfg.sciezka("biezace") / okres[:4] / "zus" / f"{okres}-dra-platnika-kedu.xml"


def sprawdz_dra_wlasciciela(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> None:
    """Odmowa odnotowania DRA właściciela za `okres` (okno, strona, `zlozenia dodaj`), gdy płatnik ma
    w tym miesiącu osoby zgłoszone albo plik DRA płatnika już leży na dysku.

    Taki miesiąc składa jedna DRA płatnika (art. 47 ust. 1 ustawy o systemie ubezpieczeń społecznych,
    Dz.U. 2026 poz. 1474); właściciel JDG z pracownikami jest w niej blokiem III. Wpis ręczny nie
    sprawdza pliku i nie ujmuje wynagrodzenia płatnika (V.02), więc nie może stać obok. Reguła nie
    zależy od formy prawnej: kto ma osoby zgłoszone, składa DRA płatnika. Bez osób i bez pliku zostaje
    DRA właściciela, który opłaca składki wyłącznie za siebie (art. 47 ust. 2 tej ustawy).

    Dotyczy też kwietnia: płatnik z osobami składa za kwiecień DRA z blokiem III.F (roczne rozliczenie),
    więc ręczny wpis za kwiecień z osobami jest odmową tak samo jak w innych miesiącach. Kwiecień bez
    osób zostaje jak w innych miesiącach: DRA właściciela z blokiem XII (`zus dra-kedu`) albo ręczny wpis."""
    kedu.sprawdz_format_okresu(okres)
    if not (
        place_kartoteka.czy_platnik_skladek(conn, okres)
        or sciezka_pliku_platnika(cfg, okres).is_file()
    ):
        return
    raise NieprawidloweDaneError(
        f"Za {okres} DRA składa płatnik z osobami zgłoszonymi (także właściciel JDG z pracownikami): "
        f"`zus dra-rca-kedu --okres {okres}`, a po imporcie `zus dra-rca-kedu-zlozenie --okres {okres} "
        "--zlozono <data> --sha256 <SHA-256 z wydruku>`. Ręczny wpis tego nie robi: nie sprawdza pliku "
        "i nie ujmuje wynagrodzenia płatnika (V.02).",
        kod="zus.dra_platnika_inna_droga",
    )


def _wakacje_rozpoznane(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """`wakacje_wlasciciela` dla kontroli ręcznego wpisu. Brak danych o składkach (brak właściciela, profilu,
    okresu, rozjazd kartoteki) to nie wakacje: kontrola nie zna wtedy drogi, więc wpis idzie jak dotąd, bez wyjątku."""
    try:
        return wakacje_wlasciciela(cfg, conn, okres)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError):
        return False


def _zdanie_dra_wakacje(okres: str) -> str:
    return (
        f"Za {okres} właściciel ma wakacje składkowe (art. 17a): DRA z dwoma raportami RCA składa się drogą płatnika, "
        "a ręczny wpis „ZUS DRA” nie sprawdza pliku i nie ujmuje wynagrodzenia płatnika (V.02). "
        f"Plik: `zus dra-rca-kedu --okres {okres}`. Po imporcie odnotuj złożenie poleceniem "
        f"`zus dra-rca-kedu-zlozenie --okres {okres} --zlozono RRRR-MM-DD "
        "--sha256 <SHA-256 z wydruku zus dra-rca-kedu>`. "
        "W oknie: ekran Podatki, grupa „DRA i RCA płatnika (KEDU 5.7) z osobami zgłoszonymi”, "
        "przycisk „Odnotuj złożenie tego pliku”."
    )


#: Kody odmowy, przy których DRA płatnika nie powstaje w programie, bo składa ją płatnik w ePłatniku (ryczałt z rocznym
#: rozliczeniem, składka wspólnika, wakacje bez raportów RCA). Ręczny wpis za taki miesiąc przechodzi.
_KODY_DRA_POZA_PROGRAMEM = (
    "zus.dra_roczne_ryczalt",
    "zus.dra_roczne_zmiana_na_ryczalt",
    "zus.dra_rca_wspolnik",
    "zus.dra_wakacje_rca",
)

#: Zdanie, które wpis ręczny za miesiąc z `dra_poza_programem` niesie do człowieka.
ZDANIE_V02_RECZNIE = (
    "DRA za ten miesiąc składa płatnik w ePłatniku, więc program jej nie zbuduje. "
    "Wynagrodzenie płatnika (V.02) trzeba ująć w niej ręcznie."
)


#: Kody braków danych, przy których ręczny wpis DRA przechodzi: brak okresu ubezpieczenia (brak właściciela,
#: dziury w pokryciu) i brak listy płac. Lista płac w spółce bez osób nie jest wymagana, a z osobami wymaga
#: `sprawdz_dra_wlasciciela`, który odmawia z poleceniem zbudowania pliku.
_KODY_BRAKU_DANYCH_DRA = ("podatki.brak_okresu_ubezpieczenia", "zus.dra_rca_brak_listy")


def _brak_danych_dra(blad: NieprawidloweDaneError | KonfiguracjaError | PodatkiError) -> bool:
    """Czy błąd oznacza tylko brak danych, a nie zły wpis. Program nie wie wtedy, czy DRA idzie inną drogą, a ręczny
    wpis odnotowuje dokument, który już jest złożony. Odmowa z kodem spoza listy zostaje odmową. `PodatkiError` bez kodu
    liczy się jako brak danych, bo tak zakłada istniejący test braku właściciela (`test_zlozenie_dra_bez_rozpoznanych...`);
    to ustępstwo, a nie dowód, że każdy taki błąd jest brakiem danych."""
    if blad.kod in _KODY_BRAKU_DANYCH_DRA:
        return True
    return isinstance(blad, PodatkiError) and not blad.kod


def dra_poza_programem(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str | None:
    """Kod odmowy, która zatrzymuje plik DRA płatnika w programie (`_KODY_DRA_POZA_PROGRAMEM`), albo `None`.
    `None` też wtedy, gdy brakuje danych (`_brak_danych_dra`). Każda inna odmowa zostaje odmową."""
    try:
        _dane_platnika(cfg, conn, okres, date.today(), do_pliku=True)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        if blad.kod in _KODY_DRA_POZA_PROGRAMEM:
            return blad.kod
        if _brak_danych_dra(blad):
            return None
        # Każda inna odmowa zostaje odmową z jej powodem, a nie cichym przejściem do ręcznego wpisu.
        raise
    return None


def sprawdz_reczne_zlozenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kanal: str, rodzaj: str, okres: str | None
) -> str:
    """`zlozenia dodaj --rodzaj 'ZUS DRA'` i ten sam wpis z okna i strony. Najpierw wakacje składkowe
    właściciela (art. 17a): wtedy DRA składa płatnik, a ręczny wpis odmawia z poleceniem tej drogi. Potem
    `sprawdz_dra_wlasciciela`. Zły okres przepuszczamy, bo rejestr złożeń odrzuca go sam.

    Zwraca zdanie dla wołającego (pusty napis, gdy nic do powiedzenia). Miesiąc, który program nie zbuduje
    (`dra_poza_programem`), przechodzi bez odmowy i wtedy zdanie mówi, że V.02 trzeba ująć ręcznie."""
    if kanal != KANAL_ZLOZENIA or klucz_rodzaju(rodzaj) != klucz_rodzaju(RODZAJ_ZLOZENIA) or okres is None:
        return ""
    try:
        kedu.sprawdz_format_okresu(okres)
    except NieprawidloweDaneError:
        return ""
    # Odmowa spoza listy nie przerywa od razu: najpierw kontrole, które mówią, że DRA idzie inną drogą (wakacje,
    # płatnik z pracownikami). Dopiero gdy żadna z nich nie odmawia, zostaje zgłoszony powód z `dra_poza_programem`.
    odmowa: Exception | None
    try:
        poza_programem = dra_poza_programem(cfg, conn, okres)
        odmowa = None
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        poza_programem = None
        odmowa = blad
    if poza_programem is not None:
        return ZDANIE_V02_RECZNIE
    if _wakacje_rozpoznane(cfg, conn, okres):
        raise NieprawidloweDaneError(_zdanie_dra_wakacje(okres), kod="zus.dra_wakacje_inna_droga")
    sprawdz_dra_wlasciciela(cfg, conn, okres)
    if odmowa is not None:
        raise odmowa
    return ""


@dataclass(frozen=True)
class WymogDraRca:
    """Predykat DRA płatnika z osobami zgłoszonymi za `okres`. `zdanie` to tekst
    dla okna, strony i CLI; przy braku osób mówi, dlaczego DRA nie jest wymagana."""

    okres: str
    wymagana: bool
    zdanie: str


def wymog_dra_rca(conn: sqlite3.Connection, okres: str, *, wakacje: bool = False) -> WymogDraRca:
    """Wymagana DRA z osobami zgłoszonymi, gdy umowa z kodem tytułu nachodzi na
    `okres` (`place_kartoteka.czy_platnik_skladek`, ta sama reguła, którą `dra_kedu`
    odmawia przy osobach). Bez takiej umowy nie ma kogo zgłaszać: nieodpłatne
    powołanie i właściciel JDG bez pracowników nie liczą się w RCA. Lista robocza z wypłatą w `okres`
    też czyni DRA wymaganą: wtedy `dra_rca_kedu_platnika` odmawia z powodem "lista robocza"."""
    kedu.sprawdz_format_okresu(okres)
    if wakacje:
        return WymogDraRca(
            okres=okres,
            wymagana=True,
            zdanie=(
                f"DRA i RCA płatnika za {okres} jest wymagana: w tym miesiącu właściciel ma wakacje składkowe, "
                "a DRA niesie dwa raporty RCA (z budżetem i za siebie)."
            ),
        )
    if place_kartoteka.czy_platnik_skladek(conn, okres, z_roboczymi=True):
        return WymogDraRca(
            okres=okres,
            wymagana=True,
            zdanie=f"DRA i RCA płatnika za {okres} jest wymagana: w tym miesiącu płatnik ma osoby zgłoszone.",
        )
    return WymogDraRca(
        okres=okres,
        wymagana=False,
        zdanie=(
            f"DRA i RCA płatnika za {okres} nie jest wymagana: brak osób zgłoszonych, "
            "bo żadna umowa z kodem tytułu nie obejmuje tego miesiąca i nie ma w nim zatwierdzonej listy "
            "z wypłatą z kodem tytułu."
        ),
    )


def miesiac_naleznosci_dla_dra(okres: str) -> str:
    """Miesiąc należności, za który DRA za `okres` (miesiąc wypłaty) niesie listy i zasiłki wypłacone przez płatnika:
    poprzedni kalendarzowy. Zasiłku z ZUS to nie dotyczy, bo idzie za miesiąc choroby (`miesiac_zasilku_dla_dra`).
    Nie sprawdza kwietnia: DRA kwietnia niesie blok XII (roczne rozliczenie), a miesiąc dla marca ma być policzony."""
    if not _OKRES_MIESIAC.fullmatch(okres):
        raise NieprawidloweDaneError(f"Okres {okres!r} nie ma postaci RRRR-MM.", kod="zus.dra_kedu")
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    if miesiac == 1:
        return f"{rok - 1:04d}-12"
    return f"{rok:04d}-{miesiac - 1:02d}"


def miesiac_zasilku_dla_dra(okres: str) -> str:
    """Podpowiedź miesiąca w formularzu zasiłku przy DRA za `okres`: ten sam miesiąc, bo zasiłek z ZUS idzie do RSA za
    miesiąc choroby. To tylko podpowiedź; zapis przyjmuje każdy miesiąc, także należności listy przy zasiłku płatnika."""
    if not _OKRES_MIESIAC.fullmatch(okres):
        raise NieprawidloweDaneError(f"Okres {okres!r} nie ma postaci RRRR-MM.", kod="zus.dra_kedu")
    return okres


@dataclass(frozen=True)
class PlikDraRcaKedu:
    """Wynik `dra_rca_kedu_platnika`: zapisany plik, jego SHA-256 i sumy z
    bloków DRA. Bez PESEL-u; nazwiska są tylko w `korekty_rsa` i `do_sprawdzenia`, bo dotyczą wskazanej osoby."""

    okres: str
    sciezka: Path
    sha256: str
    xml: bytes
    liczba_osob: int
    #: IV.37: składki społeczne ubezpieczonych i płatnika razem.
    skladki_spoleczne: Decimal
    #: VI.07: składka zdrowotna, suma wszystkich osób.
    zdrowotna: Decimal
    #: VII.03: FP i FS łącznie z FGŚP.
    fp_fs_fgsp: Decimal
    #: VIII.03: składka na FEP z zatwierdzonych list za wypłaty w okresie (art. 36 ust. 1 ustawy o emeryturach
    #: pomostowych); wchodzi do IX.02.
    fep: Decimal
    #: VIII.01: liczba pracowników, za których płatnik opłaca składkę na FEP.
    liczba_pracownikow_fep: int
    #: VIII.02: liczba stanowisk w szczególnych warunkach albo o szczególnym charakterze, podana przy budowie pliku.
    liczba_stanowisk_fep: int | None
    #: V.05: suma wypłaconych przez płatnika zasiłków do potrącenia (0 bez zasiłków).
    zasilki_do_potracenia: Decimal
    #: IX.02 z pliku KEDU: IV.37 + VI.07 + VII.03 − V.05 (`kedu_platnika.kwota_do_zaplaty`).
    ix02: Decimal
    #: Składka zdrowotna właściciela JDG, która jest w VI.07 i w IX.02, ale ma własną pozycję i wpłatę.
    zdrowotna_wlasciciela: Decimal
    #: Składki społeczne właściciela JDG, które są w IX.02, ale płacone osobnym przelewem (`skladki_spoleczne_wlasciciela_w_dra`).
    skladki_spoleczne_wlasciciela: Decimal
    #: Kwota do wpłaty z DRA: IX.02 bez `zdrowotna_wlasciciela` i `skladki_spoleczne_wlasciciela` (`kwota_dra_do_zaplaty`),
    #: ta sama co pozycja DRA.
    do_zaplaty: Decimal
    #: Dopłata z rocznego rozliczenia właściciela (III.F p19), już zawarta w VI.07 i IX.02; 0 poza kwietniem.
    doplata_roczna: Decimal = _ZERO
    #: Nadpłata z rocznego rozliczenia (III.F p20). Nie pomniejsza VI.07 ani IX.02: poradnik ZUS DRA (przypis 8)
    #: każe ją zaliczyć z urzędu na poczet składek albo zwrócić po wniosku płatnika.
    zwrot_roczny: Decimal = _ZERO
    #: ZUSRCA2 (RCA cz. II) w tym pliku; `None`, gdy właściciel w tym miesiącu go nie niesie.
    cz2: kedu.DaneDraCz2 | None = None
    #: Osoby z umową w okresie bez pozycji na zatwierdzonej liście: zerowy blok RCA. Liczba bez nazwisk, żeby płatnik
    #: zauważył brakującą listę przed złożeniem.
    osob_bez_wyplaty: int = 0
    #: Złożone DRA, których RSA wymaga korekty w ePłatniku (`korekty_rsa`), dla zasiłków do okresu tej DRA.
    korekty_rsa: tuple[str, ...] = ()
    #: Zasiłki płatnika w tej DRA, które mogła już ponieść inna złożona DRA bez pliku w programie (`zasilek_do_sprawdzenia`).
    #: Zasiłki przypisane do wcześniejszej złożonej DRA, która nie ma ich w pliku albo nie ma pliku, do tej DRA nie wchodzą:
    #: ich zdania tu są ostrzeżeniem (`zdania_zasilkow_w_zlozonej_wczesniejszej`).
    do_sprawdzenia: tuple[str, ...] = ()


@dataclass
class _ZbiorOsoby:
    """Suma pozycji jednej osoby i jednego kodu tytułu w deklaracji. Podstawy
    bierze się tylko z tych składek, które zakres umowy obejmuje."""

    nazwisko: str
    imie: str
    pesel: str
    kod: str
    wymiar: tuple[int, int] | None
    podstawa_er: Decimal = _ZERO
    #: Podstawa E i R ograniczona rocznym limitem w którejś pozycji zbioru: RCA III.B p2.
    przekroczenie_limitu: bool = False
    podstawa_chorobowa: Decimal = _ZERO
    podstawa_wypadkowa: Decimal = _ZERO
    emerytalne_ub: Decimal = _ZERO
    rentowe_ub: Decimal = _ZERO
    chorobowe_ub: Decimal = _ZERO
    emerytalne_pl: Decimal = _ZERO
    rentowe_pl: Decimal = _ZERO
    wypadkowe_pl: Decimal = _ZERO
    wypadkowe_ub: Decimal = _ZERO
    podstawa_zdrowotna: Decimal = _ZERO
    zdrowotna: Decimal = _ZERO
    #: Roczne rozliczenie składki zdrowotnej właściciela (III.F), tylko w kwietniu.
    roczna: kedu.RocznaSkladkaWlasciciela | None = None
    #: III.E: forma i składka zdrowotna właściciela JDG z pracownikami; None dla pracownika.
    zdrowotna_e: kedu_platnika.ZdrowotnaWlascicielaRca | None = None
    #: Wakacje składkowe (art. 17a) tylko u właściciela: składki z budżetu (III.B p15–p18), podstawy raportu
    #: wakacyjnego i jego kod (05 14, 05 74, 05 94). Poza wakacjami zero i pusty kod.
    budzet_emerytalne: Decimal = _ZERO
    budzet_rentowe: Decimal = _ZERO
    budzet_chorobowe: Decimal = _ZERO
    budzet_wypadkowe: Decimal = _ZERO
    budzet_podstawa_er: Decimal = _ZERO
    budzet_podstawa_chorobowa: Decimal = _ZERO
    budzet_podstawa_wypadkowa: Decimal = _ZERO
    kod_budzetowy: str = ""
    #: Wakacje: E i R obcięte rocznym limitem 30-krotności, więc raport z budżetem niesie III.B p2 (art. 19 ust. 3 u.s.u.s.).
    budzet_przekroczenie_limitu: bool = False
    #: Osoba z umową w miesiącu DRA bez pozycji i bez nieobecności: zerowy blok RCA bez III.C, bo nie ma składki
    #: do wykazania. Dla pracownika z pozycją False.
    zerowy: bool = False


def _dane_pozycji_w_chwili_liczenia(
    pozycja: place_lista.PozycjaListy, umowa: place_kartoteka.UmowaPlacowa
) -> tuple[str, tuple[str, ...], str | None]:
    """Rodzaj umowy, zakres składek i wymiar etatu, jakie pozycja miała przy liczeniu (migracja 0343, 0517).
    Wartość NULL w pozycji (wiersz sprzed zapisu albo bez wymiaru przy liczeniu) bierze się z bieżącej karty."""
    rodzaj = pozycja.rodzaj_umowy or umowa.rodzaj
    zakres = umowa.zakres if pozycja.zakres is None else pozycja.zakres
    wymiar = umowa.wymiar_etatu if pozycja.wymiar_etatu is None else pozycja.wymiar_etatu
    return rodzaj, zakres, wymiar


def _wymiar_dra(
    umowa: place_kartoteka.UmowaPlacowa, rodzaj: str, wymiar_etatu: str | None
) -> tuple[int, int] | None:
    """Wymiar etatu do III.B p3 (licznik, mianownik). Umowa o pracę bez wymiaru to odmowa: DRA
    nie wpisuje pełnego etatu z góry, bo to byłoby zgadywanie."""
    if rodzaj != "umowa_o_prace":
        return None
    if wymiar_etatu is None:
        raise NieprawidloweDaneError(
            f"{umowa.imie} {umowa.nazwisko}: umowa o pracę nie ma wymiaru etatu ani przy liczeniu listy, ani w kartotece, "
            "a DRA łączy go z III.B p3. Uzupełnij wymiar (np. 1/1 albo 1/2) w kartotece.",
            kod="zus.dra_wymiar",
        )
    licznik, mianownik = wymiar_etatu.split("/")
    return int(licznik), int(mianownik)


def _dodaj_pozycje(
    zbior: _ZbiorOsoby,
    pozycja: place_lista.PozycjaListy,
    zakres: tuple[str, ...],
    podstawa_chorobowa: Decimal,
) -> None:
    # Podstawa E i R po limicie rocznym; chorobowe i wypadkowe mają podstawę bez limitu.
    if "emerytalne" in zakres or "rentowe" in zakres:
        zbior.podstawa_er += pozycja.podstawa_er
        # Limit obcina podstawę E i R poniżej społecznej, także do zera (gdy roczny limit się wyczerpał).
        # Bez E i R w zakresie podstawa E i R to zero z definicji, więc to nie jest przekroczenie.
        if pozycja.podstawa_er < pozycja.podstawa_spoeczna:
            zbior.przekroczenie_limitu = True
    if "chorobowe" in zakres:
        zbior.podstawa_chorobowa += podstawa_chorobowa
    if "wypadkowe" in zakres:
        zbior.podstawa_wypadkowa += pozycja.podstawa_spoeczna
    zbior.emerytalne_ub += pozycja.emerytalne_ubezpieczonego
    zbior.rentowe_ub += pozycja.rentowe_ubezpieczonego
    zbior.chorobowe_ub += pozycja.chorobowe_ubezpieczonego
    zbior.emerytalne_pl += pozycja.emerytalne_platnika
    zbior.rentowe_pl += pozycja.rentowe_platnika
    zbior.wypadkowe_pl += pozycja.wypadkowe_platnika
    zbior.podstawa_zdrowotna += pozycja.podstawa_zdrowotnej
    zbior.zdrowotna += pozycja.zdrowotna


#: Pozycja zatwierdzonej listy z DRA: lista, pozycja, umowa i kod tytułu (już nie `None`).
_WejscieRca = tuple[place_lista.ListaPlac, place_lista.PozycjaListy, place_kartoteka.UmowaPlacowa, str]


def _podstawa_chorobowa(
    lista: place_lista.ListaPlac,
    pozycja: place_lista.PozycjaListy,
    umowa: place_kartoteka.UmowaPlacowa,
    suma_dobrowolnych: Decimal,
) -> Decimal | None:
    """Podstawa, od której RCA (III.B p5) bierze składkę chorobową pozycji.

    Zapisana przy liczeniu wygrywa. Pozycja sprzed migracji 0476 (NULL) dostaje pełną podstawę społeczną, gdy suma
    dobrowolnych podstaw osoby w miesiącu nie przekracza limitu: wtedy każda jej pozycja mieściła się w nim w całości.
    Gdy przekracza, a to jedyna taka pozycja osoby, podstawą jest limit, o ile zgadza się z nim zapisana składka.
    Przy kilku pozycjach nie wiadomo, jak je przycięto, więc wynik to None i RCA odmawia. Obowiązkowa składka nie ma
    limitu.
    """
    if pozycja.podstawa_chorobowa is not None:
        return pozycja.podstawa_chorobowa
    rodzaj, zakres, _wymiar = _dane_pozycji_w_chwili_liczenia(pozycja, umowa)
    if not place_obliczenia.dobrowolne_chorobowe(rodzaj, zakres):
        return pozycja.podstawa_spoeczna
    pierwszy = place_kartoteka.granice_miesiaca(lista.miesiac_naleznosci)[0]
    # Limit z miesiąca wypłaty, tak jak przy zapisie (`_limit_chorobowej` w uslugi/place.py), a stawka z miesiąca
    # należności, tak jak składka. Suma `suma_dobrowolnych` też idzie po wypłacie: patrz `_zbierz_osoby`.
    limit = place_obliczenia.limit_chorobowej_250(lista.data_wyplaty.replace(day=1))
    if suma_dobrowolnych > limit:
        if suma_dobrowolnych != pozycja.podstawa_spoeczna:
            return None
        return place_obliczenia.podstawa_chorobowa_po_limicie(
            pozycja.podstawa_spoeczna, pozycja.chorobowe_ubezpieczonego, limit, pierwszy
        )
    return pozycja.podstawa_spoeczna


def _zbierz_osoby(
    conn: sqlite3.Connection, zatwierdzone: list[place_lista.ListaPlac]
) -> tuple[dict[tuple[str, str], _ZbiorOsoby], Decimal, Decimal]:
    """Pozycje zatwierdzonych list: osoby po (PESEL, kod tytułu) oraz FP+FS
    i FGŚP łącznie. PESEL idzie z kartoteki; komunikaty go nie zawierają."""
    zbiory: dict[tuple[str, str], _ZbiorOsoby] = {}
    fp_fs = _ZERO
    fgsp = _ZERO
    przed_0268: list[str] = []
    wejscia: list[_WejscieRca] = []
    for lista in zatwierdzone:
        pierwszy = place_kartoteka.granice_miesiaca(lista.miesiac_naleznosci)[0]
        for pozycja in place_lista.pozycje_listy(conn, lista.id):
            umowa = place_kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
            if umowa is None:
                raise NieprawidloweDaneError(
                    f"Pozycja {pozycja.id} wskazuje nieistniejącą umowę.",
                    kod="zus.dra_rca_brak_umowy",
                )
            if place_kartoteka.przychod_ppk_po_ustaniu_umowy(
                umowa.obowiazuje_do,
                pierwszy,
                brutto=pozycja.brutto,
                natura=pozycja.natura,
                ppk_przychod=pozycja.ppk_przychod,
            ):
                # Sam przychód PPK z przekazania po ustaniu umowy nie czyni płatnikiem i nie wchodzi do DRA ani RCA.
                continue
            if pozycja.kod_tytulu is not None and umowa.kod_tytulu is None:
                # Student do 26 lat: od migracji 0268 jego umowa nie ma kodu, a pozycja zatwierdzona wcześniej
                # niesie składki ze starego zakresu. Zatwierdzonej listy program nie przelicza, więc takiej pozycji
                # nie wpisuje po cichu: zbiera je wszystkie i odmawia, wymieniając każdą.
                przed_0268.append(
                    f"{umowa.imie} {umowa.nazwisko}, lista nr {lista.numer or lista.id}, "
                    f"pozycja nr {pozycja.id} (zdrowotna {pozycja.zdrowotna} zł)"
                )
                continue
            if pozycja.kod_tytulu is None and umowa.kod_tytulu is None:
                # Umowa bez tytułu ubezpieczenia (dzieło, zlecenie studenta do 26 lat): jej pozycja jest tylko w PIT-4R i PIT-11, nie w DRA ani RCA.
                continue
            if pozycja.kod_tytulu is None:
                raise NieprawidloweDaneError(
                    f"Pozycja {pozycja.id} listy nr {lista.numer or lista.id} nie ma kodu "
                    "tytułu: zatwierdzenie go nie wpisało.",
                    kod="zus.dra_rca_brak_kodu",
                )
            wejscia.append((lista, pozycja, umowa, pozycja.kod_tytulu))
    # Limit dobrowolnego chorobowego jest na osobę i miesiąc, więc suma idzie po wszystkich pozycjach osoby z DRA.
    dobrowolne: dict[int, Decimal] = {}
    for _lista, pozycja, umowa, _kod in wejscia:
        rodzaj, zakres, _wymiar = _dane_pozycji_w_chwili_liczenia(pozycja, umowa)
        if place_obliczenia.dobrowolne_chorobowe(rodzaj, zakres):
            dobrowolne[umowa.ubezpieczony_id] = dobrowolne.get(umowa.ubezpieczony_id, _ZERO) + pozycja.podstawa_spoeczna
    bez_podstawy: list[str] = []
    bez_podstawy_ids: list[int] = []
    for lista, pozycja, umowa, kod_tytulu in wejscia:
        pesel = place_kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id)
        kod = place_kartoteka.kod_tytulu_dla_osoby(
            conn, umowa.ubezpieczony_id, kod_tytulu, lista.miesiac_naleznosci
        )
        klucz = (pesel, kod)
        zbior = zbiory.get(klucz)
        rodzaj, zakres, wymiar_pozycji = _dane_pozycji_w_chwili_liczenia(pozycja, umowa)
        wymiar = _wymiar_dra(umowa, rodzaj, wymiar_pozycji)
        if zbior is None:
            zbior = zbiory[klucz] = _ZbiorOsoby(
                nazwisko=umowa.nazwisko,
                imie=umowa.imie,
                pesel=pesel,
                kod=kod,
                wymiar=wymiar,
            )
        elif zbior.wymiar != wymiar:
            raise NieprawidloweDaneError(
                f"{umowa.imie} {umowa.nazwisko} ma w tym miesiącu dwa różne wymiary etatu w umowach "
                "o pracę. DRA wpisuje jeden wymiar na osobę, a program nie wybiera między nimi.",
                kod="zus.dra_wymiar",
            )
        podstawa_chorobowa = _podstawa_chorobowa(
            lista, pozycja, umowa, dobrowolne.get(umowa.ubezpieczony_id, _ZERO)
        )
        if podstawa_chorobowa is None:
            bez_podstawy.append(
                f"{umowa.imie} {umowa.nazwisko}, lista nr {lista.numer or lista.id}, pozycja nr {pozycja.id}"
            )
            bez_podstawy_ids.append(pozycja.id)
            continue
        _dodaj_pozycje(zbior, pozycja, zakres, podstawa_chorobowa)
        fp_fs += pozycja.fp_fs
        fgsp += pozycja.fgsp
    if bez_podstawy:
        polecenia = "; ".join(f"`place lista podstawa-chorobowa --id {p} --podstawa KWOTA`" for p in bez_podstawy_ids)
        raise NieprawidloweDaneError(
            "Pozycje sprzed migracji 0476 nie mają zapisanej przyciętej podstawy chorobowej, a osoba przekracza "
            "limit 250 % dobrowolnego chorobowego w miesiącu wypłaty, więc program nie wie, od czego policzono składkę: "
            + "; ".join(bez_podstawy) + ". Zatwierdzonej listy program nie przelicza. Wpisz podstawę, którą policzył płatnik, "
            f"poleceniem {polecenia} (KWOTA w złotych; program sprawdzi ją ze składką zapisaną przy pozycji). "
            "Ten sam wpis jest w oknie Lista płac (przycisk „Podstawa chorobowa pozycji…”) i na stronie Lista płac "
            "przy zatwierdzonej liście. "
            "Do tego czasu DRA i RCA za ten miesiąc się nie przygotują.",
            kod="zus.dra_rca_podstawa_chorobowa",
        )
    if przed_0268:
        raise NieprawidloweDaneError(
            "Zatwierdzona lista ma pozycje studenta do 26 lat policzone przed migracją 0268, ze składkami "
            "ze starego zakresu: " + "; ".join(przed_0268) + ". Student do 26 lat na zleceniu nie podlega "
            "ubezpieczeniom, więc DRA i RCA nie wpisują tych składek. Zatwierdzonej listy program nie przelicza. "
            "Co zrobić: ustal z płatnikiem, czy składki są błędem; jeśli tak, skoryguj listę i deklaracje poza "
            "programem. Do tego czasu DRA i RCA za ten miesiąc się nie przygotują.",
            kod="zus.dra_rca_student",
        )
    return zbiory, fp_fs, fgsp


def _dodaj_osoby_bez_wyplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    zbiory: dict[tuple[str, str], _ZbiorOsoby],
    zatwierdzone: list[place_lista.ListaPlac],
) -> None:
    """Osoba z umową z obowiązkiem w `okres` i bez pozycji na zatwierdzonych listach dostaje blok RCA z zerowymi
    podstawami i składkami. Imienny raport dotyczy osoby podlegającej ubezpieczeniom w miesiącu kalendarzowym
    (art. 4 pkt 6 i art. 41 ust. 1 u.s.u.s.), a osoba z umową od 1 grudnia podlega w grudniu (poradnik ZUS RCA,
    przykład 3: zatrudnienie 27 lipca, płaca z pensją za sierpień, zerowy raport za lipiec). Nieobecność z listy ma
    zawsze pozycję tej umowy, więc taka osoba jest już w `zbiory`.
    Zasiłek przez cały czas umowy w `okres` zdejmuje blok, gdy tę przerwę niesie RSA tej samej DRA. Zasiłek płatnika za
    `okres` wypłacony w innym miesiącu idzie do DRA tamtego miesiąca (`okres_dra_zasilku_platnika`), więc bloku nie
    zdejmuje. Zasiłek za wcześniejszy miesiąc też go nie zdejmuje: przerwa z listopada nie mówi nic o grudniu. Jeden blok na osobę i tytuł, czyli cztery
    pierwsze znaki kodu: dwie umowy z tym samym tytułem to jeden blok, a wypłata z kodem sprzed zmiany prawa do emerytury
    albo stopnia niepełnosprawności (piąty i szósty znak) to dalej ten sam tytuł. Zera idą z definicji, nic się nie liczy."""
    absencje = {n.umowa_id for lista in zatwierdzone for n in place_lista.nieobecnosci_listy(conn, lista.id)}
    for umowa in _umowy_z_obowiazkiem(conn, okres):
        if umowa.kod_tytulu is None or umowa.id in absencje:
            continue
        w_rsa_tej_dra = tuple(
            z
            for z in place_zasilek_zus.dla_umowy_w_miesiacu(conn, umowa.id, okres)
            if z.kwota is None or okres_dra_zasilku_platnika(cfg, conn, z) == okres
        )
        if _zasilki_przez_caly_czas_umowy(w_rsa_tej_dra, umowa, okres):
            continue
        pesel = place_kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id)
        kod = place_kartoteka.kod_tytulu_dla_osoby(conn, umowa.ubezpieczony_id, umowa.kod_tytulu, okres)
        if any(p == pesel and k[:4] == kod[:4] for p, k in zbiory):
            continue
        zbiory[(pesel, kod)] = _ZbiorOsoby(
            nazwisko=umowa.nazwisko,
            imie=umowa.imie,
            pesel=pesel,
            kod=kod,
            wymiar=_wymiar_dra(umowa, umowa.rodzaj, umowa.wymiar_etatu),
            zerowy=True,
        )


#: Kod raportu z budżetem za wakacje składkowe dla kodu zwykłego właściciela (poradnik ZUS RCA i zwolnienie.txt,
#: 05 14 / 05 74 / 05 94). Inny kod nie ma tu wpisu, więc wakacje dla niego odmawiają zamiast zgadywać.
_KOD_WAKACYJNY = {"051000": "051400", "057000": "057400", "059000": "059400"}


def _tozsamosc_platnika_jdg(
    cfg: Konfiguracja, platnik: podatki_ubezpieczenie.Ubezpieczony
) -> kedu_platnika.PlatnikOsoba:
    """Płatnik JDG jako osoba fizyczna w bloku II DRA i RCA: PESEL z kartoteki, nazwisko, imię i data urodzenia
    z `[podatnik]`. Zostaje też w miesiącu zawieszenia, bo zawieszenie zdejmuje składki właściciela, a nie płatnika."""
    if not platnik.pesel:
        raise NieprawidloweDaneError(
            "Brak PESEL płatnika w kartotece ubezpieczonych.", kod="zus.dra_kedu"
        )
    imie, nazwisko, data_urodzenia = _dane_podatnika(cfg)
    kedu.sprawdz_pesel(platnik.pesel, data_urodzenia)
    return kedu_platnika.PlatnikOsoba(
        pesel=platnik.pesel, nazwisko=nazwisko, imie=imie, data_urodzenia=data_urodzenia
    )


def _platnik_jdg(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date, *, do_pliku: bool = True
) -> tuple[kedu_platnika.PlatnikOsoba, _ZbiorOsoby, Decimal, Decimal, kedu.DaneDraCz2 | None, str]:
    """Właściciel JDG z pracownikami (E3d) jako płatnik składek za siebie. Jego
    blok III niesie składki z `tryb_skladek_w_miesiacu` i zdrowotną z
    `deklaracja.skladka_za_miesiac_wg_profilu`, czyli te same kwoty, które
    `dra_kedu` wpisuje do własnej deklaracji. Zwraca tożsamość płatnika (II,
    osoba fizyczna), blok właściciela, FP+FS i FGŚ z `tryb` (FGŚ przy
    samozatrudnieniu to 0,00) oraz blok cz. II właściciela na Małym ZUS Plus
    (`None` poza styczniem i pierwszym miesiącem tej formy). Ostatni element to zdanie o rocznym, gdy roczne nie wchodzi
    do wyceny (`do_pliku=False`); przy `do_pliku=True` odmowa rocznego wychodzi wyjątkiem."""
    uslugi_kpir.wymagaj_kpir(cfg)
    sprawdz_okres_w_zakresie_dzialalnosci(cfg, okres)
    imie, nazwisko, _ = _dane_podatnika(cfg)
    platnik = _platnik(conn)
    tozsamosc = _tozsamosc_platnika_jdg(cfg, platnik)
    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(
        conn, okres, data_zakonczenia=_koniec_w_miesiacu(cfg, conn, okres)
    )
    pierwszy_dzien = date(int(okres[:4]), int(okres[5:7]), 1)
    # Zdrowotna wspólnika idzie do DRA właściciela (`_zbuduj_dra`), a RCA płatnika jej nie niesie. Bez odmowy
    # plik miałby zaniżone IX.02 i składka zniknęłaby z płatności, więc program odmawia.
    if podatki_wspolnik.skladka_zdrowotna_za_miesiac(conn, pierwszy_dzien) is not None:
        raise NieprawidloweDaneError(
            f"Za {okres} jest okres wspólnika jednoosobowej spółki z o.o. Składki wspólnika nie są jeszcze wpisane "
            "w DRA płatnika (dra-rca-kedu), więc program nie zbuduje tej deklaracji bez nich. Plik nie powstał.",
            kod="zus.dra_rca_wspolnik",
        )
    minimalna = rejestr_regul.wartosc(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, pierwszy_dzien
    )
    wynik, podstawa, przychod = _zdrowotna_wlasciciela(
        conn, okres, minimalna, cfg.data_rozpoczecia
    )
    kod_wakacyjny = ""
    if tryb.budzet_suma != 0:
        if tryb.kod_tytulu not in _KOD_WAKACYJNY:
            raise NieprawidloweDaneError(
                f"Za {okres} są wakacje składkowe przy kodzie {tryb.kod_tytulu}. Kod wakacyjny raportu RCA program "
                "zna tylko dla kodów 05 10, 05 70 i 05 90 (05 14, 05 74, 05 94). Dla innych nie zgaduje, więc "
                "raportów nie zbuduje. Plik nie powstał.",
                kod="zus.dra_wakacje_rca",
            )
        kod_wakacyjny = _KOD_WAKACYJNY[tryb.kod_tytulu]
    wlasciciel = _ZbiorOsoby(
        nazwisko=nazwisko,
        imie=imie,
        pesel=platnik.pesel,
        kod=tryb.kod_tytulu,
        wymiar=None,
        podstawa_er=tryb.podstawa_er,
        podstawa_chorobowa=tryb.podstawa_chorobowej,
        podstawa_wypadkowa=tryb.podstawa,
        emerytalne_ub=tryb.emerytalne - tryb.budzet_emerytalne,
        rentowe_ub=tryb.rentowe - tryb.budzet_rentowe,
        chorobowe_ub=tryb.chorobowe - tryb.budzet_chorobowe,
        # Wypadkową właściciela finansuje sam (art. 16 ust. 4 pkt 1 u.s.u.s.), więc idzie do
        # III.B p10 i IV.23, a nie do p14 (płatnik) jak wypadkowa pracownika.
        wypadkowe_ub=tryb.wypadkowe - tryb.budzet_wypadkowe,
        podstawa_zdrowotna=podstawa,
        zdrowotna=wynik.skladka,
        zdrowotna_e=_blok_e_wlasciciela(wynik, podstawa, przychod),
    )
    if kod_wakacyjny:
        # Raport właściciela niesie składki za siebie, raport wakacyjny resztę z budżetu (III.B p15–p18).
        # Podstawa idzie do raportu tylko tam, gdzie jest składka z tej kieszeni.
        wlasciciel.budzet_emerytalne = tryb.budzet_emerytalne
        wlasciciel.budzet_rentowe = tryb.budzet_rentowe
        wlasciciel.budzet_chorobowe = tryb.budzet_chorobowe
        wlasciciel.budzet_wypadkowe = tryb.budzet_wypadkowe
        wlasciciel.budzet_podstawa_er = tryb.podstawa_er if tryb.budzet_emerytalne or tryb.budzet_rentowe else _ZERO
        wlasciciel.budzet_podstawa_chorobowa = tryb.podstawa_chorobowej if tryb.budzet_chorobowe else _ZERO
        wlasciciel.budzet_podstawa_wypadkowa = tryb.podstawa if tryb.budzet_wypadkowe else _ZERO
        wlasciciel.kod_budzetowy = kod_wakacyjny
        wlasciciel.budzet_przekroczenie_limitu = tryb.przekroczenie_limitu
        wlasciciel.podstawa_er = (
            tryb.podstawa_er if (tryb.emerytalne - tryb.budzet_emerytalne) or (tryb.rentowe - tryb.budzet_rentowe) else _ZERO
        )
        wlasciciel.podstawa_chorobowa = (
            tryb.podstawa_chorobowej if tryb.chorobowe - tryb.budzet_chorobowe else _ZERO
        )
        wlasciciel.podstawa_wypadkowa = tryb.podstawa if tryb.wypadkowe - tryb.budzet_wypadkowe else _ZERO
    if not kod_wakacyjny:
        # Bez wakacji właściciel niesie III.B p2 za siebie, gdy roczny limit obciął jego E i R (pole 02 ZUS RCA).
        # Raport wakacyjny niesie p2 w swoim bloku (`budzet_przekroczenie_limitu`), a raport za siebie obok niego nie.
        wlasciciel.przekroczenie_limitu = tryb.przekroczenie_limitu
    uwaga_roczna = ""
    if okres.endswith("-04"):
        wlasciciel.roczna, uwaga_roczna = _roczna_dla_dra(cfg, conn, okres, dzis, do_pliku=do_pliku)
    cz2 = _dra_cz2(conn, okres, platnik, tryb)
    return tozsamosc, wlasciciel, tryb.fp_fs_kwota, tryb.fgsp, cz2, uwaga_roczna


def _blok_e_wlasciciela(
    wynik: deklaracja.SkladkaZaMiesiacWgProfilu, podstawa: Decimal, przychod: Decimal | None
) -> kedu_platnika.ZdrowotnaWlascicielaRca:
    """III.E RCA właściciela. Skala i liniowy niosą dochód miesiąca poprzedzającego, ryczałt przychód
    narastająco: ta sama liczba, którą nosi blok XI DRA (`_zdrowotna_ryczalt`), bo to ten sam rok i ta sama ewidencja."""
    if wynik.forma == "ryczalt":
        return kedu_platnika.ZdrowotnaWlascicielaRca(
            forma=wynik.forma,
            dochod=None,
            podstawa=podstawa,
            skladka=wynik.skladka,
            przychod=przychod,
        )
    return kedu_platnika.ZdrowotnaWlascicielaRca(
        forma=wynik.forma,
        dochod=kedu.dochod_do_bloku_xi(wynik.dochod_podstawy),
        podstawa=podstawa,
        skladka=wynik.skladka,
    )


def _formy_roku_skladkowego(cfg: Konfiguracja, conn: sqlite3.Connection, rok_skladkowy: int) -> dict[str, str] | None:
    """Forma opodatkowania każdego miesiąca roku składkowego, w którym była działalność (od `cfg.data_rozpoczecia` do
    końca działalności z configu). Słownik pusty, gdy działalności w tym roku nie było; `None`, gdy któryś miesiąc nie ma
    profilu, bo wtedy program nie wie, czy rozliczenie jest."""
    poczatek = cfg.data_rozpoczecia.strftime("%Y-%m")
    try:
        koniec_dzialalnosci = kpir_zamkniecie_roku.koniec_dzialalnosci(conn, cfg.data_zakonczenia)
    except KpirError as blad:
        # Rozjazd daty końca to odmowa tej pozycji, z kodem jak pozostałe odmowy DRA w tym pliku (plik nie powstaje).
        raise NieprawidloweDaneError(str(blad), kod="zus.dra_rca_roczne_koniec") from blad
    koniec = koniec_dzialalnosci.strftime("%Y-%m") if koniec_dzialalnosci is not None else "9999-12"
    miesiace = [m for m in skladka_roczna.miesiace_roku_skladkowego(rok_skladkowy) if poczatek <= m <= koniec]
    formy: dict[str, str] = {}
    for miesiac in miesiace:
        # Ten sam dzień co `deklaracja.forma_w_okresie`: w miesiącu startu profil bierze się od dnia startu.
        dzien = podatki_profil.dzien_profilu_w_okresie(miesiac, cfg.data_rozpoczecia)
        profil = podatki_profil.na_dzien_albo_brak(conn, dzien)
        if profil is None:
            return None
        formy[miesiac] = profil.forma_opodatkowania
    return formy


def _brak_rocznego_rozliczenia(cfg: Konfiguracja, conn: sqlite3.Connection, rok_skladkowy: int) -> bool:
    """Czy rok składkowy nie ma rocznego rozliczenia składki zdrowotnej (blok XII): nie było w nim działalności albo
    cały był na karcie podatkowej. Ryczałt ma roczne rozliczenie (art. 81 ust. 2e, 2j i 2ka ustawy o świadczeniach),
    więc rok na ryczałcie nie jest tu zwolniony. Brak obowiązku to `True`, a nie odmowa. Miesiąc bez profilu zostaje
    przy rozliczeniu."""
    formy = _formy_roku_skladkowego(cfg, conn, rok_skladkowy)
    return formy is not None and set(formy.values()) <= {"karta"}


def _kod_jdg_z_dzialalnosci_w_roku(conn: sqlite3.Connection, rok_skladkowy: int) -> None:
    """Roczne rozliczenie liczy zdrowotną z działalności, więc kod tytułu bierze z okresów JDG właściciela
    nachodzących na rok składkowy, a nie z trybu składek miesiąca DRA. Tryb w miesiącu wspólnika (05 43 00)
    mówi o składkach wspólnika, nie o zdrowotnej z działalności, więc nie może o tym rozstrzygać. Wymagany jest
    co najmniej jeden okres JDG z kodem z działalności (art. 81 ust. 2e ustawy o świadczeniach). Brak takiego okresu odmawia."""
    poczatek, koniec = skladka_roczna.granice_roku_skladkowego(rok_skladkowy)
    okresy = [
        o
        for o in podatki_ubezpieczenie.okresy_osoby(conn, _platnik(conn).id)
        if o.obowiazuje_od <= koniec and (o.obowiazuje_do is None or o.obowiazuje_do >= poczatek)
    ]
    zdrowotna_z_dzialalnosci = (
        *podatki_skladki_spoleczne.KOD_STANDARADOWE,
        podatki_skladki_spoleczne.KOD_ULGA_NA_START,
        *podatki_skladki_spoleczne.KOD_PREFERENCYJNE,
        *podatki_skladki_spoleczne.KOD_MALY_ZUS_PLUS,
    )
    if any(o.kod_tytulu.replace(" ", "")[:4] in zdrowotna_z_dzialalnosci for o in okresy):
        return
    raise NieprawidloweDaneError(
        f"Roczne rozliczenie składki za rok {rok_skladkowy}/{rok_skladkowy + 1} nie ma okresu JDG z zdrowotną z "
        "działalności w kartotece, więc program nie wie, czyj kod tytułu wpisać. Plik nie powstał.",
        kod="zus.dra_rca_roczne_kod",
    )


def _zdanie_o_rocznym_na_ryczalcie(okres: str) -> str:
    """Droga do rocznego rozliczenia, gdy rok kalendarzowy przed kwietniem był na ryczałcie. Ten sam tekst idzie do
    odmowy pliku i do zdania przy kwocie, która tego rozliczenia nie zawiera, więc obie drogi są zgodne."""
    rok = int(okres[:4]) - 1
    return (
        f"rok kalendarzowy {rok} był na ryczałcie, a jego roczne rozliczenie składki zdrowotnej (art. 81 ust. 2e, 2j "
        "i 2ka ustawy o świadczeniach) liczy `ryczalt zdrowotna-roczna --rok "
        f"{rok} --miesiace N` (N to miesiące podlegania ubezpieczeniu w roku; okno i strona: Ryczałt). Tę składkę i "
        "dopłatę wykazuje blok XII DRA za kwiecień, a DRA składa się w ePłatniku albo PUE ZUS, bo program bloku XII "
        "do pliku nie wpisuje."
    )


def _roczne_rozliczenie_wlasciciela(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date
) -> kedu.RocznaSkladkaWlasciciela | None:
    """Roczne rozliczenie składki zdrowotnej właściciela za rok składkowy zaczoęty w roku poprzedzającym
    kwiecień. Wykazuje je DRA właściciela w bloku XII (poradnik ZUS DRA: „w ZUS DRA (blok XII), jeżeli prowadzisz
    działalność gospodarczą jednoosobowo”) albo RCA III.F płatnika z osobami („w ZUS RCA (blok III.F), jeżeli
    opłacasz składki za inne osoby”). Liczy je ta sama usługa co `podatki skladka-roczna` i okno (jedno źródło
    kwot). Kod tytułu nie zmienia obowiązku: zdrowotna z działalności (05 10, 05 12, 05 40, 05 70, 05 90)
    wykazuje się tym samym rozliczeniem. Kod sprawdza się na okresach JDG w roku (`_kod_jdg_z_dzialalnosci_w_roku`),
    nie na kodzie miesiąca DRA, bo ten przy zbiegu ze wspólnikiem to 05 43. Bez działalności w roku, którego
    dotyczy rozliczenie, nie ma czego rozliczać: zwraca `None`, a DRA idzie bez bloku XII."""
    if _brak_rocznego_rozliczenia(cfg, conn, int(okres[:4]) - 1):
        return None
    # Działalność dopiero od następnego roku (start 1.01 albo w połowie stycznia): za rok kalendarzowy, którego
    # dotyczy rozliczenie roczne, nie było działalności ani dnia, przy każdej formie, więc DRA idzie bez bloku XII.
    if cfg.data_rozpoczecia > date(int(okres[:4]) - 1, 12, 31):
        return None
    formy = _formy_roku_skladkowego(cfg, conn, int(okres[:4]) - 1)
    # Sam styczeń na ryczałcie (zmiana formy od nowego roku) nie czyni roku ryczałtowym: ma niżej własną odmowę.
    styczen = f"{okres[:4]}-01"
    if formy is not None and "ryczalt" in {f for m, f in formy.items() if m != styczen}:
        raise NieprawidloweDaneError(
            f"DRA za {okres} nie powstaje: {_zdanie_o_rocznym_na_ryczalcie(okres)} Plik nie powstał.",
            kod="zus.dra_roczne_ryczalt",
        )
    _kod_jdg_z_dzialalnosci_w_roku(conn, int(okres[:4]) - 1)
    from eliczydlo.uslugi import podatki as uslugi_podatki

    rozliczenie = uslugi_podatki.rozliczenie_roczne_skladki(
        cfg, conn, rok_skladkowy=int(okres[:4]) - 1, dzis=dzis
    )
    if rozliczenie.styczen_na_ryczalcie:
        # Wydruk pokazuje ten wynik z zastrzeżeniem, a plik do ZUS zastrzeżenia nie niesie: przy minimum rocznym
        # z 12 miesięcy i sumie z 11 wyszłaby dopłata, której przepis nie rozstrzyga.
        raise NieprawidloweDaneError(
            f"Rok składkowy {rozliczenie.rok_skladkowy} kończy się styczniem na ryczałcie. Przepisy nie mówią, w którym "
            "rozliczeniu ująć składkę za ten styczeń, więc program nie wpisze rocznej składki do pliku. "
            "CO ZROBIĆ: ustal kwotę z ZUS na podstawie wydruku `podatki skladka-roczna` i złóż rozliczenie w PUE ZUS. "
            "Plik nie powstał.",
            kod="zus.dra_roczne_zmiana_na_ryczalt",
        )
    return kedu.RocznaSkladkaWlasciciela(
        rok=rozliczenie.rok_skladkowy,
        dochod=rozliczenie.roczna_podstawa,
        # Poradnik ZUS DRA (rozdział o rocznej podstawie): podstawa ustalona z dochodu nie może być
        # niższa od minimalnej rocznej podstawy, więc w III.F p16 idzie większa z dwóch.
        podstawa=max(rozliczenie.roczna_podstawa, rozliczenie.minimalna_roczna_podstawa),
        skladka_roczna=rozliczenie.skladka_roczna,
        suma_miesiecznych=rozliczenie.suma_skladek_naleznych,
        zbycie_wliczone=rozliczenie.zbycie_wliczone,
        forma=rozliczenie.forma_roku,
    )


_KODY_ROCZNEJ_NA_RYCZALCIE = ("zus.dra_roczne_ryczalt", "zus.dra_roczne_zmiana_na_ryczalt")


def _roczna_dla_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date, *, do_pliku: bool
) -> tuple[kedu.RocznaSkladkaWlasciciela | None, str]:
    """Roczne rozliczenie właściciela w DRA za kwiecień i zdanie o tym, czego w kwocie nie ma. Plik (`do_pliku`) odmawia
    każdą odmową rocznego. Kwota zostaje miesięczna przy odmowie rocznego na ryczałcie: należność nie staje, a zdanie mówi,
    że dopłaty rocznej w niej nie ma. Pozostałe odmowy idą wyjątkiem w obu trybach."""
    try:
        return _roczne_rozliczenie_wlasciciela(cfg, conn, okres, dzis), ""
    except NieprawidloweDaneError as blad:
        if do_pliku or blad.kod not in _KODY_ROCZNEJ_NA_RYCZALCIE:
            raise
        return None, _uwaga_bez_rocznego(blad.kod, okres)


def _uwaga_bez_rocznego(kod: str, okres: str) -> str:
    """Zdanie przy kwocie DRA, gdy roczne rozliczenie na ryczałcie nie wchodzi w kwotę. Droga ta sama co w odmowie pliku."""
    rok = int(okres[:4]) - 1
    poczatek = f"Dopłata roczna za rok składkowy {rok}/{rok + 1} nie jest ujęta w tej kwocie: "
    if kod == "zus.dra_roczne_zmiana_na_ryczalt":
        return poczatek + (
            f"styczeń {rok + 1} był na ryczałcie, a przepisy nie mówią, w którym rozliczeniu ująć składkę za ten "
            "styczeń. CO ZROBIĆ: ustal kwotę z ZUS na podstawie wydruku `podatki skladka-roczna` i złóż rozliczenie w PUE ZUS."
        )
    return poczatek + _zdanie_o_rocznym_na_ryczalcie(okres)


def _pokrywa_zasilek(zasilki: tuple[place_zasilek_zus.ZasilekZus, ...], od: date, do: date) -> bool:
    """Czy zasiłki pokrywają każdy dzień `od`–`do` bez luki. Zasiłki jednej umowy w jednym
    miesiącu mogą sąsiadować (1–15 i 16–30), więc liczy się ciągłość, nie pojedynczy wpis."""
    nastepny = od
    for zasilek in sorted(zasilki, key=lambda z: z.okres_od):
        if zasilek.okres_od > nastepny:
            return False
        nastepny = max(nastepny, zasilek.okres_do + timedelta(days=1))
    return nastepny > do


def _caly_aktywny_czas_na_zasilku(
    conn: sqlite3.Connection, umowa: place_kartoteka.UmowaPlacowa, miesiac: str
) -> bool:
    """Każdy dzień umowy w `miesiac` jest zasiłkiem ZUS wpisanym w ZUSRSA. Taka osoba nie
    ma wynagrodzenia na liście, więc nie ma pozycji RCA: wchodzi tylko do RSA. Dzień poza
    zasiłkiem to nadal luka, a DRA by ją pominęła po cichu."""
    return _zasilki_przez_caly_czas_umowy(
        place_zasilek_zus.dla_umowy_w_miesiacu(conn, umowa.id, miesiac), umowa, miesiac
    )


def _zasilki_przez_caly_czas_umowy(
    zasilki: tuple[place_zasilek_zus.ZasilekZus, ...], umowa: place_kartoteka.UmowaPlacowa, miesiac: str
) -> bool:
    """Czy `zasilki` pokrywają każdy dzień umowy w `miesiac`."""
    pierwszy, ostatni = place_kartoteka.granice_miesiaca(miesiac)
    return _pokrywa_zasilek(
        zasilki, max(umowa.obowiazuje_od, pierwszy), min(umowa.obowiazuje_do or ostatni, ostatni)
    )


def _sprawdz_umowy_bez_pozycji(
    conn: sqlite3.Connection, miesiac: str, zatwierdzone: list[place_lista.ListaPlac]
) -> None:
    """Umowa z kodem tytułu i zakresem składek, nachodząca na miesiąc należności,
    musi mieć pozycję na zatwierdzonej liście albo być w całości zasiłkiem ZUS (wtedy
    wchodzi do RSA). Bez tego DRA pominęłaby osobę po cichu. Umowy bez obowiązku
    (nieodpłatne powołanie, pusty zakres) wolno pominąć: kartoteka nie daje im składek."""
    ujete = {
        pozycja.umowa_id
        for lista in zatwierdzone
        for pozycja in place_lista.pozycje_listy(conn, lista.id)
    }
    for umowa in place_kartoteka.umowy_w_miesiacu(conn, miesiac):
        if umowa.kod_tytulu is None or not umowa.zakres or umowa.id in ujete:
            continue
        if _caly_aktywny_czas_na_zasilku(conn, umowa, miesiac):
            continue
        raise NieprawidloweDaneError(
            f"{umowa.imie} {umowa.nazwisko}: umowa ({umowa.rodzaj}) od "
            f"{umowa.obowiazuje_od.isoformat()} z kodem tytułu {umowa.kod_tytulu} "
            f"obejmuje miesiąc {miesiac}, a nie ma jej na zatwierdzonych listach płac. "
            "DRA pominęłaby tę osobę po cichu: dopisz ją do listy albo popraw umowę "
            "w kartotece.",
            kod="zus.dra_rca_brak_pozycji_umowy",
        )


def _umowy_z_obowiazkiem(conn: sqlite3.Connection, miesiac: str) -> list[place_kartoteka.UmowaPlacowa]:
    """Umowy z kodem tytułu i zakresem składek nachodzące na `miesiac`: te same, które
    `_sprawdz_umowy_bez_pozycji` wymaga na liście albo w zasiłku."""
    return [
        umowa
        for umowa in place_kartoteka.umowy_w_miesiacu(conn, miesiac)
        if umowa.kod_tytulu is not None and umowa.zakres
    ]


def _osoby_do_rca(
    conn: sqlite3.Connection, miesiace: tuple[str, ...], zatwierdzone: list[place_lista.ListaPlac]
) -> tuple[dict[tuple[str, str], _ZbiorOsoby], Decimal, Decimal]:
    """Jedna reguła, kto wchodzi do RCA, dla płatnika z listą i bez listy: tylko osoba z pozycją
    na zatwierdzonej liście. Umowa za `miesiac`, której każdy dzień pokrywa zasiłek ZUS, nie ma
    pozycji, więc nie wchodzi do RCA: jej okres niesie RSA. Luka w zasiłku odmawia wcześniej,
    w `_sprawdz_umowy_bez_pozycji`. Bez listy zbiór jest pusty, a sumy zerowe."""
    # Każdy miesiąc należności sprawdza swoje umowy na swoich listach: umowa z dwóch miesięcy
    # musi mieć pozycję za każdy z nich, a lista za inny miesiąc nie zamyka cudzej umowy. Pozycję szuka się
    # na zatwierdzonych listach tego miesiąca bez względu na datę wypłaty: listy jednego miesiąca często idą w różne
    # terminy, a DRA za wcześniejszy termin nie może odrzucać osoby, której pozycja jest w przyszłej wypłacie.
    for miesiac in miesiace:
        _sprawdz_umowy_bez_pozycji(conn, miesiac, _zatwierdzone_za_miesiac(conn, miesiac))
    return _zbierz_osoby(conn, zatwierdzone)


def _nieobecnosci_rsa(
    conn: sqlite3.Connection, zatwierdzone: list[place_lista.ListaPlac]
) -> tuple[kedu_platnika.NieobecnoscRsa, ...]:
    """Nieobecności zatwierdzonych list na blok ZUSRSA. Osoba z nazwiska i PESEL-u z
    kartoteki, kod tytułu z pozycji tej umowy na tej liście (ten sam, co w RCA)."""
    wynik: list[kedu_platnika.NieobecnoscRsa] = []
    for lista in zatwierdzone:
        kody: dict[int, str | None] = {}
        for p in place_lista.pozycje_listy(conn, lista.id):
            kod_pozycji = p.kod_tytulu
            umowa_pozycji = place_kartoteka.pobierz_umowe(conn, p.umowa_id)
            if kod_pozycji is not None and umowa_pozycji is not None:
                kod_pozycji = place_kartoteka.kod_tytulu_dla_osoby(
                    conn, umowa_pozycji.ubezpieczony_id, kod_pozycji, lista.miesiac_naleznosci
                )
            kody[p.umowa_id] = kod_pozycji
        for n in place_lista.nieobecnosci_listy(conn, lista.id):
            umowa = place_kartoteka.pobierz_umowe(conn, n.umowa_id)
            if umowa is None:
                raise NieprawidloweDaneError(
                    f"Nieobecność {n.id} wskazuje nieistniejącą umowę.",
                    kod="zus.dra_rca_brak_umowy",
                )
            kod = kody.get(n.umowa_id)
            if kod is None:
                raise NieprawidloweDaneError(
                    f"Nieobecność {n.id} nie ma pozycji umowy na liście: RSA nie ma kodu tytułu.",
                    kod="zus.dra_rca_brak_kodu",
                )
            wynik.append(
                kedu_platnika.NieobecnoscRsa(
                    nazwisko=umowa.nazwisko,
                    imie=umowa.imie,
                    pesel=place_kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id),
                    kod_tytulu=kod,
                    kod_swiadczenia=n.kod_swiadczenia,
                    okres_od=n.okres_od,
                    okres_do=n.okres_do,
                    liczba_dni=n.liczba_dni,
                    kwota=n.kwota,
                )
            )
    return tuple(sorted(wynik, key=lambda n: (n.nazwisko, n.imie, n.pesel, n.okres_od)))


def _nieobecnosci_zus_rsa(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, miesiace: tuple[str, ...]
) -> tuple[kedu_platnika.NieobecnoscRsa, ...]:
    """Zasiłki w RSA tej DRA. Zasiłek wypłacany przez ZUS (bez dni i kwoty, III.B p5 i p6 są opcjonalne w XSD) idzie za
    `okres`, czyli za miesiąc choroby, bez względu na to, kiedy ZUS go wypłacił. Zasiłek wypłacony przez płatnika idzie
    do DRA miesiąca wypłaty listy z jego pozycją (`zasilki_platnika_w_dra`), a wyrównania za miesiące należności `miesiace`. Kod tytułu z umowy, ta sama osoba co w RCA.

    Wyrównanie do 100 % (art. 31 ust. 4) idzie na listę płac, więc DRA miesiąca wypłaty ma je w sumach. Wiersza RSA
    z tym wyrównaniem program nie zbuduje: źródła podają kod 315 (rozporządzenie o wzorach, DU/2026/518, załącznik
    nr 24, pkt 3 „Rodzaj świadczenia i przerwy”), ale nie podają okresu ani liczby dni wyrównania. Bez wiersza sumy
    i RSA rozjechałyby się, więc plik nie powstaje."""
    for miesiac in miesiace:
        for umowa_id, kwota in place_zasilek_zus.wyrownania_w_miesiacu(conn, miesiac):
            raise NieprawidloweDaneError(
                f"Za {miesiac} jest wyrównanie do 100 % (art. 31 ust. 4) umowy nr {umowa_id} w kwocie {kwota} zł. "
                "Program nie zbuduje wiersza RSA dla tego wyrównania: źródła podają kod 315 (rozporządzenie o wzorach "
                "zgłoszeń, DU/2026/518, załącznik nr 24, pkt 3 „Rodzaj świadczenia i przerwy”), a okresu i liczby dni "
                f"wyrównania nie podają. Plik DRA za miesiąc wypłaty listy za {miesiac} nie powstaje. Złóż DRA za ten "
                "miesiąc w ePłatniku z kwotami z listy płac albo, gdy lista nie ma jeszcze pozycji tej umowy, cofnij "
                "wniosek (`place zasilek-zus wniosek-wyrownania-usun`, numer z `place nieobecnosci`).",
                kod="zus.wyrownanie_rsa",
            )
    wynik: list[kedu_platnika.NieobecnoscRsa] = []
    z_zus = place_zasilek_zus.z_zus_do_miesiaca(conn, od=okres, do=okres)
    for zasilek in z_zus + zasilki_platnika_w_dra(cfg, conn, okres):
        umowa = place_kartoteka.pobierz_umowe(conn, zasilek.umowa_id)
        if umowa is None or umowa.kod_tytulu is None:
            raise NieprawidloweDaneError(
                f"Zasiłek {zasilek.id} wskazuje umowę bez kodu tytułu: RSA nie ma czego zgłosić.",
                kod="zus.dra_rca_brak_kodu",
            )
        wynik.append(
            kedu_platnika.NieobecnoscRsa(
                nazwisko=umowa.nazwisko,
                imie=umowa.imie,
                pesel=place_kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id),
                kod_tytulu=place_kartoteka.kod_tytulu_dla_osoby(
                    conn, umowa.ubezpieczony_id, umowa.kod_tytulu, zasilek.miesiac_naleznosci
                ),
                kod_swiadczenia=zasilek.kod_swiadczenia,
                okres_od=zasilek.okres_od,
                okres_do=zasilek.okres_do,
                liczba_dni=zasilek.liczba_dni,
                kwota=zasilek.kwota,
            )
        )
    return tuple(wynik)


def _miesiac_po(okres: str) -> str:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return f"{rok + 1:04d}-01" if miesiac == 12 else f"{rok:04d}-{miesiac + 1:02d}"


def okresy_dra_za_naleznosci(conn: sqlite3.Connection, miesiac: str) -> set[str]:
    """DRA, do których mogą iść zasiłki wypłacone przez płatnika i wyrównania za `miesiac` należności: miesiące wypłaty list za
    ten miesiąc oraz miesiąc następny, czyli zwykły termin wypłaty z dołu, zanim lista powstanie."""
    okresy = {
        lista.data_wyplaty.strftime("%Y-%m")
        for lista in place_lista.lista_list(conn)
        if lista.miesiac_naleznosci == miesiac
    }
    okresy.add(_miesiac_po(miesiac))
    return okresy


def okres_dra_zasilku_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus
) -> str | None:
    """Jedyna DRA, która niesie zasiłek wypłacony przez płatnika. Najpierw złożona DRA, której plik ma ten zasiłek: złożonej
    deklaracji program nie zmienia, więc późniejsza lista zasiłku z niej nie zabiera. Potem miesiąc wypłaty listy, na
    której pozycja tej umowy ma ten zasiłek; zatwierdzona lista jest przed roboczą, bo kolejna pozycja tej umowy zasiłku
    już nie wypłaca. `None`, gdy takiej pozycji nie ma: program nie zgaduje, którą listą zasiłek się wypłaci."""
    for okres in sorted(okresy_dra_za_naleznosci(conn, zasilek.miesiac_naleznosci)):
        if zasilek_w_zlozonej_dra(cfg, conn, zasilek, okres):
            return okres
    z_zasilkiem = [
        lista
        for lista in place_lista.lista_list(conn)
        if lista.miesiac_naleznosci == zasilek.miesiac_naleznosci
        and any(p.umowa_id == zasilek.umowa_id and p.zasilek_platnika > 0 for p in place_lista.pozycje_listy(conn, lista.id))
    ]
    zatwierdzone = [lista for lista in z_zasilkiem if lista.status == place_lista.STATUS_ZATWIERDZONA]
    wyplaty = [lista.data_wyplaty for lista in zatwierdzone or z_zasilkiem]
    return min(wyplaty).strftime("%Y-%m") if wyplaty else None


def _zasilki_platnika_przy_dra(conn: sqlite3.Connection, okres: str) -> tuple[place_zasilek_zus.ZasilekZus, ...]:
    """Zasiłki wypłacane przez płatnika za miesiące, które rozlicza DRA za `okres`: miesiące należności list z wypłatą
    w `okres` i miesiąc poprzedni."""
    miesiace = {
        lista.miesiac_naleznosci
        for lista in place_lista.lista_list(conn)
        if lista.data_wyplaty.strftime("%Y-%m") == okres
    } | {miesiac_naleznosci_dla_dra(okres)}
    return tuple(
        zasilek
        for miesiac in sorted(miesiace)
        for zasilek in place_zasilek_zus.dla_miesiaca(conn, miesiac)
        if zasilek.kwota is not None
    )


def zasilki_platnika_w_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[place_zasilek_zus.ZasilekZus, ...]:
    """Zasiłki wypłacone przez płatnika, które niesie DRA za `okres`: wiersze RSA i blok V. Każdy jest w jednej DRA, także
    wtedy, gdy listy za ten sam miesiąc mają wypłaty w różnych miesiącach (`okres_dra_zasilku_platnika`)."""
    return tuple(z for z in _zasilki_platnika_przy_dra(conn, okres) if okres_dra_zasilku_platnika(cfg, conn, z) == okres)


def stan_zasilku_w_zlozonej(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus, okres: str
) -> str | None:
    """Czego program nie wie o zasiłku w złożonej DRA za `okres`. `None`, gdy DRA nie jest złożona albo jej plik zasiłek
    niesie. `nieobecny`, gdy na pewno go w niej nie ma: plik tego nie niesie albo zasiłek dopisano po złożeniu, więc złożony
    plik nie mógł go nieść. `nieznany`, gdy DRA jest złożona, pliku nie ma na dysku, a zasiłek był w programie przed złożeniem."""
    if not _dra_zlozona(conn, okres):
        return None
    niesie = zasilek_w_zlozonej_dra(cfg, conn, zasilek, okres)
    if niesie is True:
        return None
    if niesie is False or zasilek_dopisany_po_zlozeniu(conn, zasilek, okres):
        return "nieobecny"
    return "nieznany"


def zasilki_wczesniejszej_zlozonej(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[tuple[place_zasilek_zus.ZasilekZus, str, str], ...]:
    """Zasiłki płatnika za miesiące rozliczane w DRA za `okres`, które `okres_dra_zasilku_platnika` przypisuje do wcześniejszej
    DRA (`inna` przed `okres`, porównanie RRRR-MM), a ta DRA jest złożona bez pliku albo bez tego zasiłku w pliku. Zwraca
    trójki (zasiłek, DRA, stan z `stan_zasilku_w_zlozonej`). Do DRA za `okres` taki zasiłek nie wchodzi."""
    wynik: list[tuple[place_zasilek_zus.ZasilekZus, str, str]] = []
    for zasilek in _zasilki_platnika_przy_dra(conn, okres):
        inna = okres_dra_zasilku_platnika(cfg, conn, zasilek)
        if inna is None or inna >= okres:
            continue
        stan = stan_zasilku_w_zlozonej(cfg, conn, zasilek, inna)
        if stan is not None:
            wynik.append((zasilek, inna, stan))
    return tuple(wynik)


def zdanie_zlozonej_wczesniejszej(inna: str, stan: str, okres: str | None = None) -> str:
    """Zdanie o zasiłku płatnika w złożonej DRA za `inna` (`stan_zasilku_w_zlozonej`). `okres` to późniejsza DRA, do której
    zasiłek przypisano w programie: dopisek „Do DRA za … go nie dopisuj” jest tylko przy jej wpisie. Przy wpisie DRA `inna`
    zasiłek jest wpisem tej deklaracji, więc dopisku nie ma. Korekty złożonej w ePłatniku program nie widzi, bo jego plik
    zostaje pierwotny, więc zdanie mówi, kiedy je pominąć."""
    dopisek = "" if okres is None else f" Do DRA za {okres} go nie dopisuj."
    dopisek += " Program nie wie, czy korekta została złożona w ePłatniku: jeśli tak, pomiń ten komunikat."
    if stan == "nieobecny":
        return f"DRA za {inna} jest złożona i nie ma tego zasiłku: skoryguj DRA i RSA za {inna}.{dopisek}"
    return (
        f"DRA za {inna} jest złożona, a programowi brakuje jej pliku, więc nie wie, czy niesie ten zasiłek. "
        f"Sprawdź w ePłatniku RSA za {inna}; jeśli go tam nie ma, skoryguj DRA i RSA za {inna}.{dopisek}"
    )


def zdanie_zlozonej_tej_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus, okres: str
) -> tuple[str, ...]:
    """Zdanie przy wpisie wykazu DRA za `okres` o zasiłku, który ta DRA niesie (`zasilki_platnika_w_dra`), gdy sama DRA jest
    złożona bez pliku albo bez tego zasiłku. Bez dopisku o późniejszej DRA, bo to ta sama deklaracja."""
    stan = stan_zasilku_w_zlozonej(cfg, conn, zasilek, okres)
    return () if stan is None else (zdanie_zlozonej_wczesniejszej(okres, stan),)


def zdania_zasilkow_w_zlozonej_wczesniejszej(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[str, ...]:
    """Zdania do `do_sprawdzenia` DRA za `okres` o zasiłkach z `zasilki_wczesniejszej_zlozonej`."""
    zdania: list[str] = []
    for zasilek, inna, stan in zasilki_wczesniejszej_zlozonej(cfg, conn, okres):
        umowa = place_kartoteka.pobierz_umowe(conn, zasilek.umowa_id)
        osoba = f"umowa nr {zasilek.umowa_id}" if umowa is None else f"{umowa.imie} {umowa.nazwisko}"
        zdania.append(
            f"{osoba}, zasiłek od {zasilek.okres_od.isoformat()} do {zasilek.okres_do.isoformat()}: "
            f"{zdanie_zlozonej_wczesniejszej(inna, stan, okres)}"
        )
    return tuple(zdania)


def zasilki_platnika_bez_pozycji(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[place_zasilek_zus.ZasilekZus, ...]:
    """Zasiłki płatnika za miesiące rozliczane w DRA za `okres`, których nie ma na żadnej liście ani w złożonej DRA."""
    kandydaci = place_zasilek_zus.bez_pozycji_na_liscie(conn, _zasilki_platnika_przy_dra(conn, okres))
    return tuple(z for z in kandydaci if okres_dra_zasilku_platnika(cfg, conn, z) is None)


def zasilki_platnika_bez_pozycji_wczesniej(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[place_zasilek_zus.ZasilekZus, ...]:
    """Zasiłki płatnika za miesiące sprzed `miesiac_naleznosci_dla_dra(okres)`, których nie ma na żadnej liście. DRA za
    późniejszy okres ich nie rozlicza, więc bez tej funkcji wpis znikałby z panelu, a zasiłek dalej czeka na pozycję.
    Zasiłki z `_zasilki_platnika_przy_dra` tego okresu pomija, bo `zasilki_platnika_bez_pozycji` pokazuje je sam; odsiew
    z pozycją idzie w SQL, przed czytaniem plików."""
    w_okresie = {z.id for z in _zasilki_platnika_przy_dra(conn, okres)}
    kandydaci = place_zasilek_zus.bez_pozycji_na_liscie(
        conn, place_zasilek_zus.platnika_przed_miesiacem(conn, miesiac_naleznosci_dla_dra(okres))
    )
    return tuple(z for z in kandydaci if z.id not in w_okresie and okres_dra_zasilku_platnika(cfg, conn, z) is None)


def _sprawdz_zasilki_bez_pozycji(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, bez_listy: bool) -> None:
    """Zasiłek płatnika bez pozycji na liście zatrzymuje DRA: nie wiadomo, w którym miesiącu się wypłaci, więc nie wiadomo,
    która DRA go potrąca."""
    zasilki = zasilki_platnika_bez_pozycji(cfg, conn, okres)
    if not zasilki:
        return
    opisy = []
    for zasilek in zasilki:
        umowa = place_kartoteka.pobierz_umowe(conn, zasilek.umowa_id)
        osoba = f"umowa nr {zasilek.umowa_id}" if umowa is None else f"{umowa.imie} {umowa.nazwisko}"
        opisy.append(f"{osoba}, {zasilek.okres_od.isoformat()} do {zasilek.okres_do.isoformat()}")
    raise NieprawidloweDaneError(
        f"Zasiłek wypłacany przez płatnika nie ma pozycji na żadnej liście płac: {'; '.join(opisy)}. Program nie zgaduje, "
        f"czy potrąca go DRA za {okres}, czy późniejsza. Dopisz pozycję tej umowy z zasiłkiem (brutto 0, gdy osoba nie ma "
        "wynagrodzenia) na liście, którą go wypłacasz, także roboczej z późniejszą wypłatą."
        + (
            f" Gdy w {okres} nie było żadnych wypłat, wystarczy potwierdzenie: `zus potwierdz-brak-wyplat --okres {okres}`."
            if bez_listy
            else ""
        ),
        kod="zus.dra_rca_zasilek_bez_pozycji",
    )


def zasilek_do_sprawdzenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus, okres: str, *, bez_pozycji: bool = False
) -> tuple[str, ...]:
    """Zdania o złożonych DRA innych niż `okres`, które mogły już ponieść ten zasiłek płatnika, a programowi brakuje ich
    złożonego pliku. Zasiłek dopisany po złożeniu takiej DRA nie mógł w niej być, więc zdania nie ma.
    Dla zasiłku bez pozycji na liście zdanie kończy się radą o pozycji, a nie zakazem składania bieżącej DRA: taka DRA może
    tego zasiłku nie nieść."""
    umowa = place_kartoteka.pobierz_umowe(conn, zasilek.umowa_id)
    osoba = f"umowa nr {zasilek.umowa_id}" if umowa is None else f"{umowa.imie} {umowa.nazwisko}"
    zakonczenie = (
        "Jeśli jej RSA niesie ten zasiłek, nie dopisuj pozycji; sprawdź w ePłatniku."
        if bez_pozycji
        else f"Sprawdź w ePłatniku, czy jej RSA nie niesie już tego zasiłku. Jeśli niesie, nie składaj DRA za {okres} "
        "z tego programu, bo potrąci go drugi raz."
    )
    return tuple(
        f"{osoba}, zasiłek od {zasilek.okres_od.isoformat()} do {zasilek.okres_do.isoformat()}: DRA za {inny} jest złożona, "
        f"a programowi brakuje złożonego pliku. {zakonczenie}"
        for inny in sorted(okresy_dra_za_naleznosci(conn, zasilek.miesiac_naleznosci) - {okres})
        if zasilek_w_zlozonej_dra(cfg, conn, zasilek, inny) is None
        and not zasilek_dopisany_po_zlozeniu(conn, zasilek, inny)
    )


def uwagi_zasilku_przy_pozycji(
    cfg: Konfiguracja, conn: sqlite3.Connection, umowa_id: int, miesiac: str, okres_wyplaty: str
) -> tuple[str, ...]:
    """Uwagi do pozycji z zasiłkiem płatnika za `miesiac`, wypłacanej w `okres_wyplaty`, gdy inna złożona DRA ten zasiłek
    już niesie albo gdy brakuje jej pliku i program tego nie sprawdzi (`zasilek_do_sprawdzenia`)."""
    uwagi: list[str] = []
    for zasilek in place_zasilek_zus.dla_umowy_w_miesiacu(conn, umowa_id, miesiac):
        if zasilek.kwota is None:
            continue
        dni = f"zasiłek od {zasilek.okres_od.isoformat()} do {zasilek.okres_do.isoformat()}"
        for okres in sorted(okresy_dra_za_naleznosci(conn, miesiac) - {okres_wyplaty}):
            if zasilek_w_zlozonej_dra(cfg, conn, zasilek, okres):
                uwagi.append(
                    f"Złożona DRA za {okres} niesie już {dni}, więc DRA za {okres_wyplaty} nie potrąci go drugi raz."
                )
        uwagi.extend(zasilek_do_sprawdzenia(cfg, conn, zasilek, okres_wyplaty))
    return tuple(uwagi)


def oznacz_niezlozone_pliki(cfg: Konfiguracja, conn: sqlite3.Connection, okresy: set[str]) -> tuple[str, ...]:
    """Niezłożone pliki DRA płatnika za `okresy` dostają nazwę `.nieaktualny`. Złożone zostają nietknięte.
    Wołający zapisał już zmianę w bazie, więc nieudana zmiana nazwy jej nie cofa: wynikiem są ostrzeżenia."""
    uwagi: list[str] = []
    for okres in sorted(okresy):
        if not _dra_zlozona(conn, okres):
            uwagi.extend(oznacz_plik_dra_nieaktualny(sciezka_pliku_platnika(cfg, okres)))
    return tuple(uwagi)


def oznacz_pliki_bez_zasilku_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, okres_wyplaty: str
) -> tuple[str, ...]:
    """Po zmianie pozycji albo listy za `miesiac` z wypłatą w `okres_wyplaty`: niezłożony plik DRA z zasiłkiem płatnika,
    który idzie teraz do innej DRA albo do żadnej, jest nieaktualny. Niezłożony plik DRA, do której zasiłek teraz wchodzi,
    bez jego wiersza też jest nieaktualny: powstał przed tą pozycją. Wynikiem są ostrzeżenia, tak jak w
    `oznacz_niezlozone_pliki`, także o plikach, których nie udało się przeczytać."""
    okresy = okresy_dra_za_naleznosci(conn, miesiac) | {okres_wyplaty}
    nieaktualne: set[str] = set()
    uwagi: list[str] = []
    for zasilek in place_zasilek_zus.dla_miesiaca(conn, miesiac):
        if zasilek.kwota is None:
            continue
        try:
            okres_zasilku = okres_dra_zasilku_platnika(cfg, conn, zasilek)
        except OSError as blad:
            # Złożony plik, którego nie da się przeczytać, nie mówi, która DRA niesie zasiłek. Program nie zgaduje:
            # ten zasiłek nie zmienia nazw plików, a pozostałe zasiłki i pliki dostają swoje.
            uwagi.append(
                "Zmiana jest zapisana w bazie, ale nie udało się odczytać złożonego pliku DRA "
                f"{_nazwa_pliku_z_bledu(blad)} ({blad.strerror or blad}), więc program nie wie, która DRA niesie zasiłek za "
                f"{zasilek.miesiac_naleznosci} i nie zmienia nazw jego plików. Sprawdź w ePłatniku, czy RSA go niesie."
            )
            continue
        for okres in okresy:
            sciezka = sciezka_pliku_platnika(cfg, okres)
            if not sciezka.is_file():
                continue
            try:
                niesie = _wiersz_zasilku_w_pliku(conn, zasilek, sciezka)
            except OSError as blad:
                uwagi.append(_ostrzezenie_odczytu_dra(sciezka, blad))
                continue
            # Plik okresu, do którego zasiłek wchodzi, jest nieaktualny, gdy wiersza w nim nie ma; każdy inny, gdy go niesie.
            if okres == okres_zasilku:
                if niesie is False:
                    nieaktualne.add(okres)
            elif niesie:
                nieaktualne.add(okres)
    uwagi.extend(oznacz_niezlozone_pliki(cfg, conn, nieaktualne))
    return tuple(dict.fromkeys(uwagi))


def okresy_dra_zasilku(conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus) -> tuple[str, ...]:
    """DRA, w których RSA może stać ten zasiłek, z ZUS albo wypłacony przez płatnika."""
    if zasilek.kwota is None:
        return okresy_rsa_zasilku(conn, zasilek.miesiac_naleznosci)
    return tuple(sorted(okresy_dra_za_naleznosci(conn, zasilek.miesiac_naleznosci)))


def okresy_rsa_zasilku(conn: sqlite3.Connection, miesiac: str) -> tuple[str, ...]:
    """DRA, w których RSA może stać zasiłek z ZUS za `miesiac`: najpierw właściwa, za miesiąc choroby, potem te, do których
    wkładał go dawny układ RSA, czyli DRA miesięcy wypłaty list za `miesiac` i DRA miesiąca następnego."""
    return (miesiac, *sorted(okresy_dra_za_naleznosci(conn, miesiac) - {miesiac}))


def zasilki_zus_przy_dra(conn: sqlite3.Connection, okres: str) -> tuple[place_zasilek_zus.ZasilekZus, ...]:
    """Zasiłki z ZUS, które RSA za `okres` niesie albo mogła nieść w dawnym układzie (`okresy_rsa_zasilku`)."""
    return tuple(
        zasilek
        for zasilek in place_zasilek_zus.z_zus_do_miesiaca(conn, od="", do=okres)
        if okres in okresy_rsa_zasilku(conn, zasilek.miesiac_naleznosci)
    )


def zasilek_w_zlozonej_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus, okres: str
) -> bool | None:
    """Czy złożona DRA za `okres` niesie ten zasiłek w RSA: `False` także wtedy, gdy DRA za `okres` nie jest złożona.
    Odpowiedź idzie z treści złożonego pliku, a nie z dat, bo plik mógł powstać w układzie, w którym zasiłek z ZUS szedł do
    DRA miesiąca następnego. Złożony plik leży pod nazwą płatnika z osobami albo samego właściciela JDG. `None`, gdy DRA
    jest złożona, a jej pliku nie ma na dysku albo nie da się go odczytać."""
    if not _dra_zlozona(conn, okres):
        return False
    for sciezka in (sciezka_pliku_platnika(cfg, okres), sciezka_pliku(cfg, okres)):
        if _plik_jest_zlozony(conn, okres, sciezka):
            return _wiersz_zasilku_w_pliku(conn, zasilek, sciezka)
    return None


def zasilek_dopisany_po_zlozeniu(conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus, okres: str) -> bool:
    """Czy zasiłek dopisano po odnotowaniu każdego złożenia DRA za `okres`: wtedy złożony plik nie mógł go nieść. Kolejność
    idzie z dziennika zdarzeń, a nie z dat. Bez wpisu dziennika o dopisaniu albo o złożeniu odpowiedź brzmi „nie”, tak samo przy
    złożeniu bez numeru z bazy, bo jego wpisu nie da się wskazać."""

    def wpis_dziennika(operacja_wpisu: str, encja: str, encja_id: int) -> int | None:
        wiersz = conn.execute(
            "SELECT MAX(id) FROM dziennik_zdarzen WHERE operacja = ? AND encja = ? AND encja_id = ?",
            (operacja_wpisu, encja, encja_id),
        ).fetchone()
        return None if wiersz[0] is None else int(wiersz[0])

    dopisanie = wpis_dziennika("nieobecnosc_zus_rsa_dodana", "nieobecnosc_zus_rsa", zasilek.id)
    zlozenia = [
        None if z.id is None else wpis_dziennika("zlozenie_odnotowane", "zlozenie", z.id)
        for z in uslugi_zlozenia.lista(conn, kanal=KANAL_ZLOZENIA, okres=okres)
        if z.status != "odrzucone"
    ]
    if dopisanie is None or not zlozenia:
        return False
    return all(zlozenie is not None and zlozenie < dopisanie for zlozenie in zlozenia)


def sprawdzenie_po_usunieciu_zasilku(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus
) -> str:
    """Zdanie dla kogoś, kto usuwa zasiłek dopisany po złożeniu DRA, której pliku brakuje; w pozostałych przypadkach
    pusty napis. Liczy się przed usunięciem wpisu."""
    okresy = [
        okres
        for okres in okresy_dra_zasilku(conn, zasilek)
        if zasilek_w_zlozonej_dra(cfg, conn, zasilek, okres) is None
    ]
    if not okresy:
        return ""
    return (
        f"Złożona DRA za {', '.join(okresy)} nie ma pliku na dysku: sprawdź w ePłatniku, czy jej RSA nie niesie zasiłku "
        f"od {zasilek.okres_od.isoformat()} do {zasilek.okres_do.isoformat()}, a jeśli niesie, skoryguj DRA i RSA."
    )


def _dra_zlozona(conn: sqlite3.Connection, okres: str) -> bool:
    return uslugi_zlozenia.czy_zlozono(conn, kanal=KANAL_ZLOZENIA, rodzaj=RODZAJ_ZLOZENIA, okres=okres)


def _wiersz_zasilku_w_pliku(
    conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus, sciezka: Path
) -> bool | None:
    wiersze = kedu.wiersze_rsa_z_xml(sciezka.read_bytes())
    umowa = place_kartoteka.pobierz_umowe(conn, zasilek.umowa_id)
    if wiersze is None or umowa is None:
        return None
    pesel = place_kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id)
    return (pesel, zasilek.kod_swiadczenia, zasilek.okres_od.isoformat(), zasilek.okres_do.isoformat()) in wiersze


def oznacz_plik_dra_nieaktualny(sciezka: Path) -> tuple[str, ...]:
    """Plik DRA płatnika dostaje nazwę `.nieaktualny`. Zmiana w bazie jest już zapisana, więc nieudana zmiana nazwy to
    ostrzeżenie w wyniku, a nie odmowa. Zwraca pusty wynik albo jedno ostrzeżenie."""
    try:
        oznacz_plik_nieaktualny(sciezka, nadpisz_poprzedni=False)
    except OSError as blad:
        return (
            f"Zmiana jest zapisana w bazie, ale nie udało się zmienić nazwy pliku DRA {sciezka.name} na `.nieaktualny` "
            f"({blad}). Nie składaj ani nie importuj tego pliku do ePłatnika, dopóki nie zmienisz mu nazwy ręcznie.",
        )
    return ()


def _ostrzezenie_odczytu_dra(sciezka: Path, blad: OSError) -> str:
    return (
        f"Zmiana jest zapisana w bazie, ale nie udało się odczytać pliku DRA {sciezka.name} ({blad}), więc nie wiadomo, "
        "czy niesie zasiłek. Sprawdź ten plik przed złożeniem w ePłatniku."
    )


def oznacz_pliki_z_zasilkiem(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus
) -> tuple[str, ...]:
    """Po dopisaniu albo usunięciu zasiłku z ZUS niezłożony plik DRA za miesiąc choroby jest nieaktualny. Plik za
    późniejszy miesiąc tylko wtedy, gdy niesie ten zasiłek (dawny układ RSA). Złożony plik zostaje nietknięty.
    Wynikiem są ostrzeżenia o plikach, których nie udało się zmienić ani przeczytać."""
    miesiac = zasilek.miesiac_naleznosci
    uwagi: list[str] = []
    for okres in okresy_rsa_zasilku(conn, miesiac):
        sciezka = sciezka_pliku_platnika(cfg, okres)
        if _dra_zlozona(conn, okres) or not sciezka.is_file():
            continue
        if okres == miesiac:
            uwagi.extend(oznacz_plik_dra_nieaktualny(sciezka))
            continue
        try:
            niesie = _wiersz_zasilku_w_pliku(conn, zasilek, sciezka)
        except OSError as blad:
            uwagi.append(_ostrzezenie_odczytu_dra(sciezka, blad))
            continue
        if niesie:
            uwagi.extend(oznacz_plik_dra_nieaktualny(sciezka))
    return tuple(dict.fromkeys(uwagi))


def _nazwa_pliku_z_bledu(blad: OSError) -> str:
    return Path(blad.filename).name if blad.filename else "(bez nazwy)"


def korekta_rsa_zasilku(cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus) -> str:
    """Zdanie o korekcie złożonej DRA, której RSA nie zgadza się z zasiłkiem z ZUS; pusty napis, gdy korekty nie trzeba.
    Nieczytelny złożony plik to też zdanie, a nie wyjątek: zasiłek jest już zapisany, a wyjątek zgubiłby to potwierdzenie.
    Bez odczytu program nie wie, która DRA niesie zasiłek, więc nie zgaduje i nie pisze o żadnej korekcie."""
    try:
        return _korekta_rsa_zasilku(cfg, conn, zasilek)
    except OSError as blad:
        return (
            f"Nie udało się odczytać złożonego pliku DRA {_nazwa_pliku_z_bledu(blad)} ({blad.strerror or blad}), więc "
            "program nie wie, czy RSA ma ten zasiłek. Sprawdź w ePłatniku RSA za ten miesiąc i skoryguj DRA, jeśli trzeba."
        )


def _korekta_rsa_zasilku(cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus) -> str:
    """Bez obsługi błędu odczytu (zob. `korekta_rsa_zasilku`). Zasiłek należy do RSA za miesiąc choroby. Podaje osobę i okres, bez numeru PESEL. Korekty DRA płatnika z osobami
    program nie robi, więc zdanie odsyła do ePłatnika."""
    if zasilek.kwota is not None:
        return ""
    miesiac = zasilek.miesiac_naleznosci
    zdania: list[str] = []
    w_miesiacu = zasilek_w_zlozonej_dra(cfg, conn, zasilek, miesiac)
    zlozona = _dra_zlozona(conn, miesiac)
    if zlozona and w_miesiacu is None:
        zdania.append(
            f"DRA za {miesiac} jest złożona, a programowi brakuje jej pliku: sprawdź w ePłatniku, czy RSA za {miesiac} "
            "ma ten zasiłek, a jeśli nie, skoryguj DRA i RSA za ten miesiąc."
        )
    elif zlozona and not w_miesiacu:
        zdania.append(
            f"Złożona DRA za {miesiac} nie ma tego zasiłku w RSA. Skoryguj w ePłatniku DRA i RSA za {miesiac}: dopisz ten "
            "okres, a zerowy RCA tej osoby usuń, gdy zasiłek obejmuje cały jej miesiąc."
        )
    w_zlej_dra = False
    for okres in okresy_rsa_zasilku(conn, miesiac)[1:]:
        niesie = zasilek_w_zlozonej_dra(cfg, conn, zasilek, okres)
        if niesie is None:
            zdania.append(
                f"DRA za {okres} jest złożona, a programowi brakuje jej pliku: sprawdź w ePłatniku, czy RSA za {okres} "
                f"nie ma tego zasiłku, bo należy do RSA za {miesiac}."
            )
        elif niesie:
            w_zlej_dra = True
            zdania.append(
                f"Złożona DRA za {okres} ma ten zasiłek w RSA za zły miesiąc. Skoryguj w ePłatniku DRA i RSA za {okres}: "
                "usuń stamtąd ten okres, a gdy osoba nie miała wypłaty i nie była cały ten miesiąc na zasiłku, dopisz jej zerowy RCA."
            )
    if w_zlej_dra and not zlozona:
        zdania.append(f"DRA za {miesiac} nie jest złożona: program wpisze do niej ten zasiłek.")
    if not zdania:
        return ""
    umowa = place_kartoteka.pobierz_umowe(conn, zasilek.umowa_id)
    osoba = "Osoba nieznana" if umowa is None else f"{umowa.imie} {umowa.nazwisko}"
    return (
        f"{osoba}, zasiłek z ZUS (kod {zasilek.kod_swiadczenia}) od {zasilek.okres_od.isoformat()} do "
        f"{zasilek.okres_do.isoformat()}: " + " ".join(zdania) + " Program nie robi korekty DRA płatnika z osobami i nie wie, "
        "czy została złożona w ePłatniku: jeśli tak, pomiń ten komunikat."
    )


def korekty_rsa(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilki: tuple[place_zasilek_zus.ZasilekZus, ...]
) -> tuple[str, ...]:
    """Zdania `korekta_rsa_zasilku` dla tych zasiłków, które wymagają korekty złożonej DRA."""
    zdania = (korekta_rsa_zasilku(cfg, conn, z) for z in zasilki)
    return tuple(z for z in zdania if z)


def _zatwierdzone_za_miesiac(conn: sqlite3.Connection, miesiac: str) -> list[place_lista.ListaPlac]:
    """Zatwierdzone listy za miesiąc należności `miesiac`, bez względu na dzień wypłaty."""
    return [
        lista
        for lista in place_lista.lista_list(conn)
        if lista.miesiac_naleznosci == miesiac and lista.status == place_lista.STATUS_ZATWIERDZONA
    ]


def brak_wyplat_potwierdzony(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy właściciel potwierdził, że za `okres` nie było wypłat (wpis `potwierdz_brak_wyplat` w dzienniku).
    Program tego nie wnioskuje z kartoteki ani z braku listy: bez wpisu potwierdzenia nie ma."""
    return (
        conn.execute(
            "SELECT 1 FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat' "
            "AND json_extract(dane_po, '$.okres') = ? LIMIT 1",
            (okres,),
        ).fetchone()
        is not None
    )


def _umowy_wyplacone_przed(conn: sqlite3.Connection, miesiac: str, okres: str) -> set[int]:
    """Umowy z pozycją na zatwierdzonej liście za `miesiac` wypłaconej przed `okres`. Ich płacę i zasiłki płatnika za
    `miesiac` niesie DRA miesiąca tamtej wypłaty, więc DRA za `okres` nie ma czego z nich brać."""
    return {
        pozycja.umowa_id
        for lista in _zatwierdzone_za_miesiac(conn, miesiac)
        if lista.data_wyplaty.strftime("%Y-%m") < okres
        for pozycja in place_lista.pozycje_listy(conn, lista.id)
    }


def _brak_listy_dozwolony(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    miesiac: str,
    *,
    brak_wyplat_potwierdzony: bool,
) -> bool:
    """Czy DRA za `okres` może pójść bez zatwierdzonej listy z wypłatą. Umowy z obowiązkiem za miesiąc należności
    (`miesiac`) muszą być cały czas na zasiłku ZUS albo wypłacone wcześniej (płaca w miesiącu pracy). Umowy za miesiąc
    DRA (`okres`) muszą być cały czas na zasiłku wypłacanym przez ZUS, chyba że właściciel potwierdził brak wypłat
    w `okres`: bez potwierdzenia program nie wie, czy płaca wypadła. Zasiłek z kwotą wypłaca płatnik z listy, więc bez listy
    też nie wiadomo, czy wypłata wypadła w `okres`. Po potwierdzeniu osoby z tymi umowami idą do RCA jako zerowe bloki
    (`_dodaj_osoby_bez_wyplaty`), także w spółce. Bez żadnej takiej umowy zgodzić się może tylko JDG: jej właściciel płaci
    za siebie. Spółka bez umowy odmawia."""
    wyplacone = _umowy_wyplacone_przed(conn, miesiac, okres)
    for umowa in _umowy_z_obowiazkiem(conn, miesiac):
        if umowa.id not in wyplacone and not _caly_aktywny_czas_na_zasilku(conn, umowa, miesiac):
            return False
    if not brak_wyplat_potwierdzony:
        for umowa in _umowy_z_obowiazkiem(conn, okres):
            z_zus = tuple(
                z for z in place_zasilek_zus.dla_umowy_w_miesiacu(conn, umowa.id, okres) if z.kwota is None
            )
            if not _zasilki_przez_caly_czas_umowy(z_zus, umowa, okres):
                return False
    return cfg.forma_prawna == "jdg" or any(_umowy_z_obowiazkiem(conn, m) for m in (miesiac, okres))


def _odmowa_bez_listy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    miesiac: str,
    *,
    potwierdzony: bool,
) -> str:
    """Treść odmowy DRA bez zatwierdzonej listy. Gdy potwierdzenie braku wypłat wystarczyłoby, podaje jego polecenie;
    gdy potwierdzenie już jest, a umowa za miesiąc należności nie jest na zasiłku ani wypłacona, mówi to wprost."""
    if potwierdzony:
        return (
            f"Za {okres} potwierdzono brak wypłat, ale umowa z obowiązkiem za miesiąc należności {miesiac} "
            "nie jest cały czas na zasiłku ZUS i nie ma jej na zatwierdzonej liście wypłaconej wcześniej. "
            f"Program nie zgaduje, czy jej płaca za ten miesiąc wypadła w {okres}, więc DRA nie powstaje."
        )
    poczatek = (
        f"Nie ma zatwierdzonej listy płac z wypłatą w {okres}: DRA z osobami zgłoszonymi nie ma czego zgłosić."
    )
    if _brak_listy_dozwolony(cfg, conn, okres, miesiac, brak_wyplat_potwierdzony=True):
        return (
            poczatek
            + f" Jeśli w {okres} nie było wypłat, potwierdź to poleceniem "
            f"`zus potwierdz-brak-wyplat --okres {okres}`; wtedy DRA płatnika niesie osoby bez wypłaty w zerowych "
            "blokach. Program nie zgaduje wypłaty."
        )
    return poczatek


def _dane_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date, *, do_pliku: bool = True
) -> tuple[kedu_platnika.DaneDraRca, str]:
    """Dane DRA z zatwierdzonych list o wypłacie w `okres`. Odmowa, gdy: lista za
    ten miesiąc jest robocza (jej pozycje wypadłyby z sum), nie ma zatwierdzonej
    listy, a osoba z umową za miesiąc należności nie jest cały czas na zasiłku ani wypłacona wcześniej (JDG bez takiej umowy
    składa DRA z samym blokiem właściciela), albo stopy nie ma na koniec miesiąca wypłaty. Umowa za miesiąc DRA
    przechodzi bez listy tylko po potwierdzeniu braku wypłat (`potwierdz_brak_wyplat`). Stopa idzie
    z miesiąca wypłaty (okresu DRA). Listy z różnych miesięcy należności wchodzą do jednej DRA, a każdy
    miesiąc sprawdza swoje umowy. Program nie zgaduje stopy. Dla JDG w sumach jest też właściciel
    (`_platnik_jdg`); płatnikiem jest zawsze nazwa skrócona z configu (II.p6), także dla JDG. Zwraca dane i zdanie
    o rocznym, którego w danych nie ma (`do_pliku=False`, pusty przy pełnym rocznym). Plik idzie z `do_pliku=True`,
    gdzie odmowa rocznego zatrzymuje dane."""
    listy = [
        lista
        for lista in place_lista.lista_list(conn)
        if lista.data_wyplaty.strftime("%Y-%m") == okres
    ]
    if any(lista.status == place_lista.STATUS_ROBOCZY for lista in listy):
        raise NieprawidloweDaneError(
            f"Za wypłaty w {okres} jest lista robocza. Zatwierdź ją przed DRA: "
            "robocza lista nie wchodzi do sum deklaracji.",
            kod="zus.dra_rca_lista_robocza",
        )
    zatwierdzone = [
        lista for lista in listy if lista.status == place_lista.STATUS_ZATWIERDZONA
    ]
    if zatwierdzone:
        miesiace = tuple(sorted({lista.miesiac_naleznosci for lista in zatwierdzone}))
    else:
        # Bez listy DRA powstaje tylko wtedy, gdy każda osoba z umową za miesiąc należności jest na zasiłku ZUS
        # przez cały swój czas (wynagrodzenia nie ma, więc listy nie ma) albo dostała płacę wcześniej.
        # Umowa z obowiązkiem za miesiąc DRA
        # (pierwszy miesiąc zatrudnienia przy płacy z dołu) idzie bez listy tylko z potwierdzeniem właściciela
        # braku wypłat w tym miesiącu: bez niego program nie wie, czy płaca wypadła w `okres`, i odmawia.
        # Po potwierdzeniu JDG składa DRA z blokiem właściciela (art. 46 ust. 1 u.s.u.s.), a osoba z umową bez
        # wypłaty dostaje zerowy blok (`_dodaj_osoby_bez_wyplaty`). Spółka bez umowy odmawia.
        miesiac = miesiac_naleznosci_dla_dra(okres)
        potwierdzony = brak_wyplat_potwierdzony(conn, okres)
        if not _brak_listy_dozwolony(cfg, conn, okres, miesiac, brak_wyplat_potwierdzony=potwierdzony):
            raise NieprawidloweDaneError(
                _odmowa_bez_listy(cfg, conn, okres, miesiac, potwierdzony=potwierdzony),
                kod="zus.dra_rca_brak_listy",
            )
        # Lista za miesiąc należności wypłacona wcześniej (płaca w miesiącu pracy) ma swoją DRA, a w niej wyrównania za ten
        # miesiąc. Bez pustej krotki weszłyby do DRA drugi raz.
        miesiace = () if _umowy_wyplacone_przed(conn, miesiac, okres) else (miesiac,)
    bez_podstawy = place_lista.ekwiwalenty_bez_podstawy(conn, [lista.id for lista in zatwierdzone])
    if bez_podstawy:
        wskazane = "; ".join(f"lista nr {e.lista_plac_id}, umowa nr {e.umowa_id}" for e in bez_podstawy)
        raise NieprawidloweDaneError(
            "Ekwiwalent za urlop zapisany przed poprawką, bez miesięcznej podstawy (liczony od sumy 12 miesięcy, "
            f"czyli 12 razy za wysoko): {wskazane}. Zatwierdzonej listy program nie przelicza, więc DRA i RCA z tymi "
            "listami nie powstaną, dopóki ekwiwalent nie zostanie ustalony ręcznie.",
            kod="zus.dra_rca_ekwiwalent_sprzed_poprawki",
        )
    # Stopa wypadkowa idzie z miesiąca wypłaty, czyli z okresu DRA, tak jak stopa właściciela JDG w
    # `tryb_skladek_w_miesiacu`: składki DRA są za miesiąc wypłaty, a jedna DRA ma jedną stopę.
    stopa = podatki_skladki_spoleczne.stopa_wypadkowa_platnika(
        conn, date(int(okres[:4]), int(okres[5:7]), 1), dolicz_wlasciciela=cfg.forma_prawna == "jdg"
    ) * 100
    zbiory, fp_fs, fgsp = _osoby_do_rca(conn, miesiace, zatwierdzone)
    # Potwierdzony brak wypłat mówi, że zasiłek nie wypłacił się w `okres`, więc ta DRA go nie niesie i może powstać.
    if zatwierdzone or not brak_wyplat_potwierdzony(conn, okres):
        _sprawdz_zasilki_bez_pozycji(cfg, conn, okres, bez_listy=not zatwierdzone)
    # Osoba z umową w `okres` bez pozycji wchodzi jako zerowy blok, a nie znika z RCA po cichu.
    _dodaj_osoby_bez_wyplaty(cfg, conn, okres, zbiory, zatwierdzone)
    # Pusty zbiór RCA jest poprawny, gdy każda osoba z umową w `okres` jest cała na zasiłku: niesie ją wtedy RSA tej DRA.
    # Płatnika bez nikogo zgłoszonego odrzuca wcześniej `wymog_dra_rca`, a DRA bez RCA i bez RSA odrzuca `buduj_xml`.
    platnik_osoba: kedu_platnika.PlatnikOsoba | None = None
    cz2: kedu.DaneDraCz2 | None = None
    nazwa_skrocona = cfg.zus_nazwa_skrocona_platnika
    wlasciciel: _ZbiorOsoby | None = None
    uwaga_roczna = ""
    if cfg.forma_prawna == "jdg" and _jdg_bez_skladek_wlasciciela(cfg, conn, okres):
        # JDG zawieszona w całym miesiącu nie płaci składek za siebie (art. 36a ust. 3 u.s.u.s.), a po miesiącu końca
        # działalności właściciel nie ma tytułu, więc blok właściciela w RCA (zdrowotna z minimum, FP, FGŚ) nie wchodzi
        # do DRA. Płatnik zostaje w bloku II jako osoba fizyczna: bez niego plik nie przejdzie `zus.dra_rca_platnik`.
        # Program nie wylicza zdrowotnej z minimum dla takiego miesiąca i nie ma kodu tytułu właściciela do wpisania.
        # Osoby na listach idą dalej, także z wypłatą po końcu działalności.
        platnik_osoba = _tozsamosc_platnika_jdg(cfg, _platnik(conn))
    elif cfg.forma_prawna == "jdg":
        platnik_osoba, wlasciciel, fp_wlasciciela, fgsp_wlasciciela, cz2, uwaga_roczna = _platnik_jdg(
            cfg, conn, okres, dzis, do_pliku=do_pliku
        )
        # PESEL właściciela nie wejdzie na listę jako pracownik: kartoteka odmawia
        # umowy na PESEL z rolą 'wlasciciel' (`place.osoba`), więc klucz nie zderzy się.
        zbiory[(wlasciciel.pesel, wlasciciel.kod)] = wlasciciel
        fp_fs += fp_wlasciciela
        fgsp += fgsp_wlasciciela
    osoby = tuple(
        kedu_platnika.OsobaRca(
            nazwisko=z.nazwisko,
            imie=z.imie,
            pesel=z.pesel,
            kod_tytulu=z.kod,
            wymiar=z.wymiar,
            podstawa_emerytalna=z.podstawa_er,
            podstawa_chorobowa=z.podstawa_chorobowa,
            podstawa_wypadkowa=z.podstawa_wypadkowa,
            przekroczenie_limitu=z.przekroczenie_limitu,
            emerytalne_ub=z.emerytalne_ub,
            rentowe_ub=z.rentowe_ub,
            chorobowe_ub=z.chorobowe_ub,
            emerytalne_pl=z.emerytalne_pl,
            rentowe_pl=z.rentowe_pl,
            wypadkowe_pl=z.wypadkowe_pl,
            wypadkowe_ub=z.wypadkowe_ub,
            podstawa_zdrowotna=z.podstawa_zdrowotna,
            zdrowotna=z.zdrowotna,
            roczna=z.roczna,
            zdrowotna_e=z.zdrowotna_e,
            ma_zdrowotna=not z.zerowy,
        )
        for z in sorted(zbiory.values(), key=lambda z: (z.nazwisko, z.imie, z.pesel, z.kod))
    )
    # Zasiłki wypłacone przez płatnika, które DRA rozlicza (V.01), i wynagrodzenie płatnika od nich (V.02): te same, które
    # niesie RSA. Zasiłek bez kwoty płaci ZUS, więc nie wchodzi tu.
    zasilki = zasilki_platnika_w_dra(cfg, conn, okres)
    # V.01: świadczenia z ubezpieczenia chorobowego (311, 312, 313, 319, 327): art. 2 ustawy zasiłkowej.
    zasilki_z_ubezpieczenia_chorobowego = sum(
        (
            z.kwota
            for z in zasilki
            if z.kwota is not None and z.kod_swiadczenia in place_zasilki.KODY_Z_UBEZPIECZENIA_CHOROBOWEGO
        ),
        Decimal("0"),
    )
    # V.02: wynagrodzenie od tych świadczeń, przy których płatnik zdecydował je pobrać (art. 3 ust. 2 u.s.u.s.,
    # § 1 rozporządzenia z 14.12.1998: świadczenia „w razie choroby i macierzyństwa”). Jedną decyzję
    # za miesiąc pilnuje zapis zasiłku.
    wynagrodzenie_podstawa = sum(
        (
            z.kwota
            for z in zasilki
            if z.kwota is not None
            and z.kod_swiadczenia in place_zasilki.KODY_Z_UBEZPIECZENIA_CHOROBOWEGO
            and z.pobiera_wynagrodzenie
        ),
        Decimal("0"),
    )
    # V.03: zasiłki wypadkowe (314) wypłacone przez płatnika; bez wynagrodzenia (art. 3 ust. 2 u.s.u.s.
    # dotyczy tylko świadczeń z ubezpieczenia chorobowego).
    zasilki_wypadkowe = sum(
        (z.kwota for z in zasilki if z.kwota is not None and z.kod_swiadczenia == "314"),
        Decimal("0"),
    )
    # Raport wakacyjny właściciela (składki z budżetu) idzie osobno, bo to inny raport niż ten z jego składkami.
    osoby_budzetowe: tuple[kedu_platnika.OsobaRca, ...] = ()
    if wlasciciel is not None and wlasciciel.kod_budzetowy:
        osoby_budzetowe = (
            kedu_platnika.OsobaRca(
                nazwisko=wlasciciel.nazwisko,
                imie=wlasciciel.imie,
                pesel=wlasciciel.pesel,
                kod_tytulu=wlasciciel.kod_budzetowy,
                wymiar=None,
                podstawa_emerytalna=wlasciciel.budzet_podstawa_er,
                podstawa_chorobowa=wlasciciel.budzet_podstawa_chorobowa,
                podstawa_wypadkowa=wlasciciel.budzet_podstawa_wypadkowa,
                emerytalne_ub=_ZERO,
                rentowe_ub=_ZERO,
                chorobowe_ub=_ZERO,
                emerytalne_pl=_ZERO,
                rentowe_pl=_ZERO,
                wypadkowe_pl=_ZERO,
                podstawa_zdrowotna=_ZERO,
                zdrowotna=_ZERO,
                budzet_emerytalne=wlasciciel.budzet_emerytalne,
                budzet_rentowe=wlasciciel.budzet_rentowe,
                budzet_chorobowe=wlasciciel.budzet_chorobowe,
                budzet_wypadkowe=wlasciciel.budzet_wypadkowe,
                ma_zdrowotna=False,
                przekroczenie_limitu=wlasciciel.budzet_przekroczenie_limitu,
            ),
        )
    fep_suma, fep_liczba = _fep_zatwierdzonych(conn, okres)
    dane = kedu_platnika.DaneDraRca(
        okres=okres,
        nip=cfg.firma_nip,
        regon=cfg.firma_regon,
        nazwa_skrocona=nazwa_skrocona,
        platnik_osoba=platnik_osoba,
        stopa_wypadkowa=f"{stopa:.2f}",
        fp_fs=fp_fs,
        fgsp=fgsp,
        osoby=osoby,
        osoby_budzetowe=osoby_budzetowe,
        data_wypelnienia=dzis,
        producent=cfg.zus_producent_programu,
        symbol=SYMBOL_PROGRAMU,
        wersja=__version__,
        termin_przesylania=termin_przesylania(cfg),
        fep=fep_suma,
        liczba_pracownikow_fep=fep_liczba,
        nieobecnosci=_nieobecnosci_rsa(conn, zatwierdzone) + _nieobecnosci_zus_rsa(cfg, conn, okres, miesiace),
        zasilki_z_ubezpieczenia_chorobowego=zasilki_z_ubezpieczenia_chorobowego,
        zasilki_wypadkowe=zasilki_wypadkowe,
        wynagrodzenie_od_zasilkow=place_zasilki.wynagrodzenie_platnika_od_zasilkow(
            wynagrodzenie_podstawa, na_dzien=date(int(okres[:4]), int(okres[5:7]), 1)
        ),
        cz2=cz2,
    )
    return dane, uwaga_roczna


def skladki_spoleczne_jdg_do_zaplaty(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> Decimal:
    """Składki społeczne właściciela JDG za `okres` poza DRA: kwota z `tryb_skladek_w_miesiacu` bez częścią z budżetu,
    plus FP i FS (`suma_do_zaplaty`). To ta sama kwota, co składki właściciela w IX.02 DRA. Odmowa kartoteki wychodzi wyjątkiem."""
    return podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(
        conn, okres, data_zakonczenia=_koniec_w_miesiacu(cfg, conn, okres)
    ).suma_do_zaplaty


def kwota_dra_do_zaplaty(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date) -> Decimal:
    """Kwota z `naleznosc_dra` bez zdania o dopłacie rocznej."""
    return naleznosc_dra(cfg, conn, okres, dzis).kwota


def naleznosc_dra(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date) -> Naleznosc:
    """Kwota DRA płatnika do wpłaty za `okres`: IX.02 z tych samych danych co plik KEDU, bez składki
    zdrowotnej właściciela JDG i bez jego składek społecznych (`skladki_spoleczne_wlasciciela_w_dra`). Te
    składki mają własne pozycje w płatnościach i własne wpłaty, więc w sumie należności stoją raz. Plik KEDU niesie pełne
    IX.02 (`dra_rca_kedu_platnika`). Odmowa, gdy list nie da się zestawić (`NieprawidloweDaneError`): zależność
    wtedy nie jest policzona, a nie zero. Roczne rozliczenie na ryczałcie bez wyliczenia nie wchodzi do kwoty: `uwaga`
    to zdanie o tym, czego brakuje."""
    dane, uwaga = _dane_platnika(cfg, conn, okres, dzis, do_pliku=False)
    kwota = (
        kedu_platnika.kwota_do_zaplaty(dane)
        - _zdrowotna_wlasciciela_w_dra(dane)
        - _skladki_spoleczne_wlasciciela_w_dra(cfg, conn, okres, dane)
    )
    return Naleznosc(kwota=kwota, uwaga=uwaga)


def skladki_spoleczne_wlasciciela_w_dra(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date) -> Decimal:
    """Składki społeczne właściciela JDG odjęte od przelewu DRA płatnika (`naleznosc_dra`) i płacone osobno: ta sama
    kwota co pozycja płatności. Zero, gdy ich nie odejmuje."""
    return _skladki_spoleczne_wlasciciela_w_dra(cfg, conn, okres, _dane_platnika(cfg, conn, okres, dzis, do_pliku=False)[0])


def _skladki_spoleczne_wlasciciela_w_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dane: kedu_platnika.DaneDraRca
) -> Decimal:
    """Zero, gdy DRA nie ma osoby-właściciela (spółka), gdy składek społecznych właściciela nie ma poza DRA, albo gdy
    miesiąc nie ma bloku właściciela w DRA (zawieszenie, koniec działalności)."""
    # Import w ciele: `uslugi.rozliczenie` przez `uslugi.kpir` importuje ten moduł.
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    if dane.platnik_osoba is None or not uslugi_rozliczenie.skladki_spoleczne_jdg_poza_dra(cfg, conn, okres):
        return Decimal("0")
    if _jdg_bez_skladek_wlasciciela(cfg, conn, okres):
        return Decimal("0")
    return skladki_spoleczne_jdg_do_zaplaty(cfg, conn, okres)


def skladka_zdrowotna_wlasciciela_w_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzis: date
) -> Decimal:
    """Składka zdrowotna właściciela JDG-płatnika za `okres` w tej samej kwocie, którą DRA odejmuje od
    IX.02 (`kwota_dra_do_zaplaty`). Pozycja „Składka zdrowotna” w płatnościach bierze ją stąd, a nie z wyliczenia
    PIT: przy ryczałcie i przy odmowie PIT-36L wyliczenie kwoty nie daje, a DRA tę składkę już odjęła. Odmowa tą
    samą drogą co DRA (`NieprawidloweDaneError`, `KonfiguracjaError`)."""
    return _zdrowotna_wlasciciela_w_dra(_dane_platnika(cfg, conn, okres, dzis, do_pliku=False)[0])


def _jdg_bez_skladek_wlasciciela(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy w `okres` działalność JDG jest zawieszona w całym miesiącu albo skończyła się przed nim, i nie ma okresu
    wspólnika. Taki miesiąc nie ma żadnej składki właściciela w DRA płatnika (art. 36a ust. 3 u.s.u.s., a po końcu
    brak tytułu). Okres wspólnika zostawia to `dra_kedu`, a tu odmawia `zus.dra_rca_wspolnik` przed zbudowaniem
    bloku. Rozjazd dat końca to odmowa."""
    pierwszy, ostatni = place_kartoteka.granice_miesiaca(okres)
    if podatki_wspolnik.okres_nachodzacy_na_miesiac(conn, pierwszy) is not None:
        return False
    if podatki_profil.zawieszony_caly_okres(conn, pierwszy, ostatni):
        return True
    try:
        return zakonczenie_przed_okresem(cfg, conn, okres) is not None
    except KpirError as blad:
        raise NieprawidloweDaneError(str(blad), kod="zus.koniec_dzialalnosci_rozjazd") from blad


def _zdrowotna_wlasciciela_w_dra(dane: kedu_platnika.DaneDraRca) -> Decimal:
    """Miesięczna składka zdrowotna właściciela JDG w DRA płatnika (VI.02 bez dopłaty rocznej). Dopłata
    roczna z kwietnia zostaje w DRA, bo ZUS ją wpisuje do IX.02. Bez płatnika osoby fizycznej zero."""
    if dane.platnik_osoba is None:
        return _ZERO
    return sum(
        (o.zdrowotna for o in dane.osoby if o.pesel == dane.platnik_osoba.pesel), _ZERO
    )


def liczba_stanowisk_fep_z_tekstu(tekst: str) -> int | None:
    """VIII.02 z pola formularza albo opcji wiersza poleceń: pusty tekst to brak wartości, a liczba całkowita od 1
    to wartość. Każdy inny tekst odmawia: program nie zaokrągla i nie zgaduje liczby stanowisk."""
    czysty = tekst.strip()
    if czysty == "":
        return None
    if not re.fullmatch(r"[0-9]+", czysty) or int(czysty) < 1:
        raise NieprawidloweDaneError(
            "Liczba stanowisk FEP (VIII.02) to liczba całkowita od 1 w górę, bez znaków i ułamków.",
            kod="zus.dra_rca_stanowiska_format",
        )
    return int(czysty)


def potwierdz_brak_wyplat(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> None:
    """Zapisuje w dzienniku, że za `okres` nie było wypłat. To jedyna droga do DRA płatnika z umową w tym miesiącu,
    gdy zatwierdzonej listy z wypłatą jeszcze nie ma: osoba bez wypłaty wchodzi do RCA jako zerowy blok (JDG dodatkowo
    z blokiem właściciela). Nic nie wylicza i niczego nie wysyła.

    Odmawia bez zapisu: dla spółki bez umowy z obowiązkiem w `okres`, gdy za `okres` jest lista płac z datą wypłaty w tym
    miesiącu (każdy status: program nie ma podstaw, żeby zaprzeczać liście), gdy potwierdzenie już jest."""
    kedu.sprawdz_format_okresu(okres)
    if cfg.forma_prawna != "jdg" and not _umowy_z_obowiazkiem(conn, okres):
        raise NieprawidloweDaneError(
            f"Spółka nie ma w {okres} osoby z umową z obowiązkiem: potwierdzenie braku wypłat nie ma czego zgłosić.",
            kod="zus.brak_wyplat_bez_umowy",
        )
    if any(lista.data_wyplaty.strftime("%Y-%m") == okres for lista in place_lista.lista_list(conn)):
        raise NieprawidloweDaneError(
            f"Za wypłaty w {okres} jest lista płac z tą datą wypłaty. Brak wypłat nie da się potwierdzić, "
            "bo to sprzeczne z listą.",
            kod="zus.brak_wyplat_jest_lista",
        )
    if brak_wyplat_potwierdzony(conn, okres):
        raise NieprawidloweDaneError(
            f"Brak wypłat za {okres} jest już potwierdzony w dzienniku.",
            kod="zus.brak_wyplat_juz_potwierdzony",
        )
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            operacja="brak_wyplat_potwierdzony",
            encja="zus_brak_wyplat",
            dane_po={"okres": okres},
        )


def dra_rca_kedu_platnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzis: date,
    stanowiska_fep_tekst: str = "",
    zapisz: bool = True,
    oczekiwany_sha256: str | None = None,
) -> PlikDraRcaKedu:
    """Plik KEDU 5.7 płatnika z osobami zgłoszonymi za `okres` (miesiąc wypłaty
    zatwierdzonych list): ZUSDRA z sumami, ZUSRCA z blokiem III na każdą parę osoba + kod
    tytułu z pozycją na liście, a osoba z umową w `okres` bez pozycji z zerowym blokiem (bez niego jest tylko osoba
    na zasiłku ZUS przez cały `okres`) i ZUSRSA, gdy są nieobecności. Płatnik to spółka albo JDG; właściciel JDG wchodzi
    do sum jako osoba za siebie. Zwalidowany XSD przed zapisem; sumy DRA sprawdza
    `kedu_platnika.buduj_xml` względem RCA.

    Bez zatwierdzonej listy z wypłatą odmawia, chyba że właściciel JDG potwierdził brak wypłat w `okres`
    (`potwierdz_brak_wyplat`). Odmawia bez zapisu pliku (kody `zus.dra_rca_*`, brak nazwy skróconej w
    configu, niezgodność z XSD). Złożony plik jest nietykalny jak w
    `dra_kedu`; wcześniejszy plik tego okresu dostaje `….nieaktualny`."""
    kedu.sprawdz_format_okresu(okres)
    sciezka = sciezka_pliku_platnika(cfg, okres)
    # Poza `try`: zły tekst VIII.02 nie może oznaczyć istniejącego pliku jako nieaktualnego.
    stanowiska = liczba_stanowisk_fep_z_tekstu(stanowiska_fep_tekst)
    try:
        # Przed listami: spółka albo JDG bez osób zgłoszonych nie ma czego składać,
        # a odmowa ma powód z predykatu, nie „brak listy”.
        wymog = wymog_dra_rca(conn, okres, wakacje=wakacje_wlasciciela(cfg, conn, okres))
        if not wymog.wymagana:
            raise NieprawidloweDaneError(wymog.zdanie, kod="zus.dra_rca_brak_osob")
        # Złożony plik niesie datę wypełnienia (XIII p1): porównanie skrótu idzie z tą datą, nie z `dzis`.
        data_zlozonej = _data_wypelnienia_zlozonej(conn, okres, sciezka)
        dane = replace(
            _dane_platnika(cfg, conn, okres, dzis)[0],
            liczba_stanowisk_fep=stanowiska,
            data_wypelnienia=dzis if data_zlozonej is None else data_zlozonej,
        )
        xml = kedu_platnika.buduj_xml(dane, katalog_xsd=cfg.sciezka("xsd"))
        skrot = hashlib.sha256(xml).hexdigest()
        _sprawdz_nie_zmienia_zlozonej(
            conn,
            okres,
            skrot,
            kod="zus.dra_rca_kedu",
            korekty=korekty_rsa(cfg, conn, zasilki_zus_przy_dra(conn, okres)),
        )
        if oczekiwany_sha256 is not None and skrot != oczekiwany_sha256.lower():
            raise NieprawidloweDaneError(
                f"Dane DRA za {okres} zmieniły się od podglądu albo podgląd jest z innego dnia. Nic nie zapisano. "
                "Pokaż podgląd jeszcze raz.",
                kod=KOD_PODGLAD_NIEAKTUALNY,
            )
        # Przed zapisem: plik i kwota wpłaty idą z tych samych danych, więc odmowa kwoty nie zostawia pliku bez kwoty.
        skladki_wlasciciela = _skladki_spoleczne_wlasciciela_w_dra(cfg, conn, okres, dane)
        if zapisz:
            _odloz_odrzucony(conn, okres, sciezka)
            _zapisz_atomowo(sciezka, xml)
    except BaseException as e:
        if zapisz and not _zmieniono_od_podgladu(e):
            _oznacz_nieaktualny(e, conn, okres, sciezka)
        raise
    if zapisz:
        # Poza `try`, jak w `dra_kedu`: nowy plik już leży na dysku, więc błąd zmiany nazwy starego pliku go nie oznacza.
        _przenies_druga_droge_nieaktualny(cfg, conn, okres, zapisano_platnika=True)
    skladki = sum((o.skladki_spoleczne() for o in dane.osoby), _ZERO)
    fp_fgsp = dane.fp_fs + dane.fgsp
    ix02 = kedu_platnika.kwota_do_zaplaty(dane)
    zdrowotna_wlasciciela = _zdrowotna_wlasciciela_w_dra(dane)
    return PlikDraRcaKedu(
        okres=okres,
        sciezka=sciezka,
        sha256=skrot,
        fep=dane.fep,
        liczba_pracownikow_fep=dane.liczba_pracownikow_fep,
        liczba_stanowisk_fep=dane.liczba_stanowisk_fep,
        xml=xml,
        liczba_osob=len({o.pesel for o in dane.osoby}),
        # Raport wakacyjny bez III.C jest w `osoby_budzetowe`, więc brak zdrowotnej tutaj znaczy tylko zerowy blok.
        osob_bez_wyplaty=len({o.pesel for o in dane.osoby if not o.ma_zdrowotna}),
        korekty_rsa=korekty_rsa(cfg, conn, place_zasilek_zus.z_zus_do_miesiaca(conn, od="", do=okres)),
        do_sprawdzenia=(
            *(
                zdanie
                for zasilek in zasilki_platnika_w_dra(cfg, conn, okres)
                for zdanie in zasilek_do_sprawdzenia(cfg, conn, zasilek, okres)
            ),
            *zdania_zasilkow_w_zlozonej_wczesniejszej(cfg, conn, okres),
        ),
        skladki_spoleczne=skladki,
        zdrowotna=kedu_platnika.zdrowotna_do_przekazania(dane),
        fp_fs_fgsp=fp_fgsp,
        zasilki_do_potracenia=kedu_platnika.suma_v05(dane),
        ix02=ix02,
        zdrowotna_wlasciciela=zdrowotna_wlasciciela,
        skladki_spoleczne_wlasciciela=skladki_wlasciciela,
        do_zaplaty=ix02 - zdrowotna_wlasciciela - skladki_wlasciciela,
        doplata_roczna=sum(
            (o.roczna.doplata for o in dane.osoby if o.roczna is not None), _ZERO
        ),
        zwrot_roczny=sum(
            (o.roczna.zwrot for o in dane.osoby if o.roczna is not None), _ZERO
        ),
        cz2=dane.cz2,
    )


def opis_wyniku_platnika(wynik: PlikDraRcaKedu, *, zapisano: bool = True) -> str:
    """Tekst po zapisie DRA płatnika: sumy bloków i ścieżka. Nazwiska są tylko przy złożonych DRA do korekty."""
    return "\n".join(
        (
            f"ZUS DRA 01 za {wynik.okres} z osobami zgłoszonymi (KEDU 5.7): "
            f"osób {wynik.liczba_osob}",
            *(
                (
                    f"UWAGA: osoby z umową bez wypłaty w {wynik.okres}: {wynik.osob_bez_wyplaty}. Mają zerowy blok RCA. "
                    "Jeśli któraś miała wypłatę, najpierw zatwierdź jej listę płac i zapisz plik ponownie.",
                )
                if wynik.osob_bez_wyplaty
                else ()
            ),
            *(f"UWAGA, KOREKTA: {zdanie}" for zdanie in wynik.korekty_rsa),
            *(f"UWAGA: {zdanie}" for zdanie in wynik.do_sprawdzenia),
            f"Składki społeczne (IV.37): {wynik.skladki_spoleczne:.2f} zł",
            f"Składka zdrowotna (VI.07): {wynik.zdrowotna:.2f} zł, w tym dopłata z rocznego rozliczenia "
            f"(III.F): {wynik.doplata_roczna:.2f} zł",
            f"Nadpłata z rocznego rozliczenia (III.F p20): {wynik.zwrot_roczny:.2f} zł, nie pomniejsza VI.07 ani IX.02 "
            "(ZUS zaliczy ją z urzędu albo zwróci po wniosku płatnika)",
            f"FP, FS i FGŚP (VII.03): {wynik.fp_fs_fgsp:.2f} zł",
            f"FEP (VIII.01: {wynik.liczba_pracownikow_fep} pracowników; VIII.02, liczba stanowisk: "
            f"{wynik.liczba_stanowisk_fep or 0}; VIII.03, w IX.02): {wynik.fep:.2f} zł",
            f"Zasiłki do potrącenia (V.05): {wynik.zasilki_do_potracenia:.2f} zł",
            f"IX.02 w pliku KEDU: {wynik.ix02:.2f} zł",
            f"Do zapłaty z DRA: {wynik.do_zaplaty:.2f} zł"
            + (
                f" (IX.02 bez składek właściciela: zdrowotnej {wynik.zdrowotna_wlasciciela:.2f} zł i "
                f"społecznych {wynik.skladki_spoleczne_wlasciciela:.2f} zł, które mają własne pozycje w płatnościach; "
                "wszystkie kwoty wpłaca się jednym przelewem na rachunek płatnika)"
                if wynik.zdrowotna_wlasciciela or wynik.skladki_spoleczne_wlasciciela
                else ""
            ),
            *_wiersz_cz2(wynik.cz2, wynik.okres, dokument="RCA", pkt=1),
            _wiersz_zapisu(wynik.sciezka, zapisano),
            f"SHA-256: {wynik.sha256}",
            ZDANIE_IMPORT_EPLATNIKA,
        )
    )


def _fep_zatwierdzonych(conn: sqlite3.Connection, okres: str) -> tuple[Decimal, int]:
    """Suma FEP (VIII.03) i liczba pracowników z FEP (VIII.01) z pozycji zatwierdzonych list z wypłatą w `okres`.
    Liczy się po zatwierdzeniu, tak jak sumy DRA. Pracownik to PESEL z kartoteki, nie pozycja listy: osoba z dwiema
    pozycjami liczy się raz."""
    suma = Decimal("0")
    pesele: set[str] = set()
    for lista in place_lista.lista_list(conn):
        if lista.data_wyplaty.strftime("%Y-%m") != okres or lista.status != place_lista.STATUS_ZATWIERDZONA:
            continue
        for pozycja in place_lista.pozycje_listy(conn, lista.id):
            if pozycja.fep == Decimal("0"):
                continue
            umowa = place_kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
            if umowa is None:
                raise NieprawidloweDaneError(
                    f"Pozycja {pozycja.id} wskazuje nieistniejącą umowę.", kod="zus.dra_rca_brak_umowy"
                )
            suma += pozycja.fep
            pesele.add(place_kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id))
    return suma, len(pesele)


def _sprawdz_nie_zmienia_zlozonej(
    conn: sqlite3.Connection, okres: str, skrot: str, *, kod: str, korekty: tuple[str, ...]
) -> None:
    """Złożona DRA płatnika zostaje: nowe bajty to odmowa, nie korekta w tle. Korekty płatnika (numer 02 i dalej)
    nie ma w generatorze `kedu_platnika`, więc tu zostaje odmowa. `korekty` mówią, co z zasiłków trzeba skorygować."""
    zlozone = _skroty_zlozone(conn, okres)
    if zlozone and skrot not in zlozone:
        raise NieprawidloweDaneError(
            f"DRA za {okres} jest już złożona (rejestr złożeń ma jej SHA-256), a "
            "z obecnych danych wychodzi inny plik. Korekty DRA płatnika z osobami nie ma w programie; "
            "złożony plik zostaje bez zmian." + "".join(f" {zdanie}" for zdanie in korekty),
            kod=kod,
        )


def _zapisz_atomowo(sciezka: Path, xml: bytes) -> None:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    try:
        tymczasowy.write_bytes(xml)
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise


def _oznacz_nieaktualny(e: BaseException, conn: sqlite3.Connection, okres: str, sciezka: Path) -> None:
    """Odmowa po wcześniejszym zapisie: plik tego okresu schodzi na nazwę
    `….nieaktualny`, chyba że został złożony (wtedy zostaje nietknięty)."""
    if _plik_jest_zlozony(conn, okres, sciezka):
        return
    try:
        nieaktualny = oznacz_plik_nieaktualny(sciezka, nadpisz_poprzedni=False)
    except OSError as blad_nazwy:
        e.add_note(
            f"Nie udało się zmienić nazwy {sciezka}: {blad_nazwy} — plik ma "
            "stare kwoty, nie importuj go."
        )
    else:
        if nieaktualny is not None:
            e.add_note(
                f"Poprzedni plik DRA za {okres} dostał nazwę {nieaktualny} — nie "
                "importuj go."
            )


def _przenies_druga_droge_nieaktualny(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, zapisano_platnika: bool
) -> None:
    """Po udanym zapisie jedną drogą DRA za `okres` niezłożony plik drugiej drogi dostaje nazwę
    `….nieaktualny`. Bez tego jego stare kwoty leżałyby pod nazwą bieżącej deklaracji i dałoby się je zaimportować.
    Złożony plik zostaje nietknięty, tak jak w `_oznacz_nieaktualny`. Zmiana nazwy, która się nie uda, jest
    błędem wyjściowym: nowy plik już leży na dysku, więc wołający nie może uznać zapisu za czysty."""
    if zapisano_platnika:
        kandydaci = sorted(sciezka_pliku(cfg, okres).parent.glob(f"{okres}-dra-[0-9][0-9]-kedu.xml"))
    else:
        kandydaci = [sciezka_pliku_platnika(cfg, okres)]
    for sciezka in kandydaci:
        if not sciezka.is_file() or _plik_jest_zlozony(conn, okres, sciezka):
            continue
        try:
            oznacz_plik_nieaktualny(sciezka, nadpisz_poprzedni=False)
        except OSError as blad:
            raise NieprawidloweDaneError(
                f"Zapisano nowy plik DRA za {okres} i zostaje pod swoją nazwą. Nie udało się zmienić nazwy starego "
                f"pliku {sciezka.name} ({blad}), więc to on jest nieaktualny: nie importuj {sciezka.name}.",
                kod="zus.dra_druga_droga",
            ) from blad


# --- Zgłoszenia ZUS w KEDU 5.7: ZUA i ZZA, ZWUA ---
#
# Każdy dokument ma jedną funkcję tutaj. Dane osoby, kod tytułu i data powstania obowiązku biorzą się z
# kartoteki: okres ubezpieczenia właściciela albo umowa z list płac. Program tworzy plik w `dane/eksport/`
# i niczego nie wysyła. Wysyłkę i wpis w rejestrze złożeń (`zlozenia dodaj`) robi człowiek.

#: Rodzaje zgłoszenia osoby do ubezpieczeń z kartoteki (ZUA: zgłoszenie do ubezpieczeń społecznych i zdrowotnego,
#: ZZA: tylko ubezpieczenie zdrowotne). Zmiana tytułu to ZWUA z ostatnim dniem starego tytułu, a potem ZUA albo ZZA
#: z nowym (art. 36 ust. 14 u.s.u.s.); wybór rodzaju robi człowiek, bo program nie zna przyczyny zgłoszenia.
RODZAJE_ZGLOSZENIA_OSOBY = kedu.RODZAJE_ZGLOSZEN
#: Rodzaje zgłoszeń ZUS, które zapisuje usługa i wybiera okno oraz strona. ZPA nie ma: spółka z KRS zgłasza dane do US (NIP-8).
RODZAJE_ZGLOSZEN_ZUS = (*RODZAJE_ZGLOSZENIA_OSOBY, "ZWUA")
#: Kody przyczyny wyrejestrowania (ZWUA) do wyboru na ekranie; generator odmawia kodu spoza tej listy.
KODY_PRZYCZYN_WYREJESTROWANIA = kedu.KODY_PRZYCZYN_WYREJESTROWANIA


@dataclass(frozen=True)
class PlikZgloszeniaKedu:
    """Wynik zgłoszenia ZUS: zapisany plik, jego SHA-256 i terminy. Bez PESEL-u i nazwiska: idzie na ekran."""

    rodzaj: str
    sciezka: Path
    sha256: str
    #: Identyfikator w rejestrze złożeń (`identyfikator_zgloszenia`); plik leży pod nazwą z tym identyfikatorem.
    identyfikator: str
    xml: bytes
    #: Sześć cyfr kodu tytułu, z którego zgłoszenie.
    kod_tytulu: str
    #: Data powstania obowiązku (ZUA, ZZA) albo ostatni dzień tytułu plus jeden (ZWUA).
    data: date
    #: Termin z 7 dni (art. 36 ust. 4 i 11 u.s.u.s.), z przesunięciem na dzień roboczy.
    termin: date | None
    po_terminie: bool


def _osoba_po_id(conn: sqlite3.Connection, ubezpieczony_id: int) -> podatki_ubezpieczenie.Ubezpieczony:
    for osoba in podatki_ubezpieczenie.lista_ubezpieczonych(conn):
        if osoba.id == ubezpieczony_id:
            return osoba
    raise NieprawidloweDaneError("Brak osoby o tym numerze w kartotece ubezpieczonych.", kod="zus.zgloszenie_dane")


#: Składki obowiązkowe wspólnika w programie (`_skladki_wspolnika`). Chorobowa jest dobrowolna i idzie do zakresu
#: tylko wtedy, gdy odpowiedź w okresie jest „tak” (`chorobowa_w_miesiacu`), więc nie wchodzi do tej stałej.
ZAKRES_WSPOLNIKA = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")


@dataclass(frozen=True)
class _Zgloszona:
    """Osoba zgłoszenia z tytułem. `podlega` to składki obowiązkowe (ZUA VI p2–p5), a `dobrowolne_chorobowe` to
    wniosek o chorobowe z zakresu (ZUA VIII). Chorobowe pracownika jest obowiązkowe, więc wniosku nie ma."""

    osoba: podatki_ubezpieczenie.Ubezpieczony
    kod: str
    #: Kod tytułu z umowy albo okresu, sprzed `kod_tytulu_dla_osoby`: identyfikator zgłoszenia liczy się z niego.
    kod_umowy: str
    od: date
    do: date | None
    klucz: str
    podlega: tuple[str, ...]
    dobrowolne_chorobowe: bool


#: Prawo do emerytury lub renty w 5. znaku kodu tytułu, zapisane jak w `place osoba status --prawo`.
_PRAWO_Z_ZNAKU: dict[str, str] = {"0": "nie", "1": "emerytura", "2": "renta"}


def _sprawdz_koncowke_kodu(
    conn: sqlite3.Connection, osoba: podatki_ubezpieczenie.Ubezpieczony, kod: str, miesiac: str
) -> None:
    """Końcówka kodu tytułu (5. i 6. znak) inna niż 00 musi zgadzać się ze statusem osoby z `miesiac`.
    Kod okresu właściciela wpisuje człowiek i może mieć dowolną końcówkę, a `kod_tytulu_dla_osoby`
    zastępuje ją statusem, więc bez tego sprawdzenia rozjazd trafiałby do pliku bez ostrzeżenia. Kod wspólnika
    (`054300`) ma stałą końcówkę 00, więc tu się nie odmawia. Odmowa idzie przed
    plikiem i wpisem. Końcówka 00 zostaje wypełniona statusem, jak dotąd. Kod umowy płacowej kończy się na 00,
    więc tej odmowy nie dotyczy."""
    koncowka = kod[4:]
    if koncowka == "00":
        return
    prawo, stopien = place_kartoteka.status_osoby(conn, osoba.id, miesiac)
    if koncowka == f"{prawo}{stopien}":
        return
    kod_tekst = _kod_z_spacjami(kod)
    if (
        koncowka[:1] not in place_kartoteka.PRAWO_EMERYTURY_RENTY
        or koncowka[1:2] not in place_kartoteka.STOPNIE_NIEPELNOSPRAWNOSCI
    ):
        raise NieprawidloweDaneError(
            f"Kod tytułu {kod_tekst} ma końcówkę {koncowka}, a w załączniku nr 24 prawo do emerytury lub renty to "
            "0, 1 albo 2, a stopień niepełnosprawności to 0 do 4. Program nie zgaduje, co miało być wpisane: "
            "zgłoszenie nie powstało i nic nie zapisano. Popraw kod tytułu w okresie.",
            kod="zus.zgloszenie_koncowka_kodu",
        )
    raise NieprawidloweDaneError(
        f"Kod tytułu {kod_tekst} kończy się na {koncowka}, a status osoby w {miesiac} to prawo do emerytury lub renty: "
        f"{_PRAWO_Z_ZNAKU[prawo]}, stopień niepełnosprawności: {stopien}. Program nie zastępuje wpisanej końcówki "
        "statusem, więc zgłoszenie nie powstało i nic nie zapisano. Uzupełnij status osoby obowiązujący od "
        f"{miesiac}-01, zgodny z kodem: `place osoba status --prawo {_PRAWO_Z_ZNAKU[koncowka[0]]} "
        f"--stopien {koncowka[1]} --od {miesiac}-01` (PESEL czyta się z wejścia standardowego). To samo w oknie "
        "i na stronie na ekranie „Osoby i umowy”: w oknie przycisk „Status osoby…”, na stronie sekcja "
        "„Status osoby: emerytura, renta, niepełnosprawność”.",
        kod="zus.zgloszenie_koncowka_kodu",
    )


def _zgloszona(
    conn: sqlite3.Connection,
    osoba: podatki_ubezpieczenie.Ubezpieczony,
    kod: str,
    od: date,
    do: date | None,
    klucz: str,
    zakres: tuple[str, ...],
    *,
    pracownik: bool,
    status_na: date | None = None,
) -> _Zgloszona:
    """Zakres składek osoby rozdzielony na obowiązkowe i wniosek o dobrowolne chorobowe. Kod tytułu idzie przez
    `kod_tytulu_dla_osoby`, bo prawo do emerytury lub renty i stopień niepełnosprawności są w historii statusu osoby.
    Status bierze się z miesiąca `status_na`, a bez niego z miesiąca `od`: ZUA chce statusu z początku tytułu,
    ZWUA z końca (ostatni dzień tytułu), inaczej wyrejestrowanie niesie kod z dnia, w którym tytułu już nie ma.
    Końcówka kodu inna niż 00 musi zgadzać się ze statusem tego miesiąca, inaczej odmowa (`_sprawdz_koncowke_kodu`)."""
    miesiac = (status_na or od).strftime("%Y-%m")
    _sprawdz_koncowke_kodu(conn, osoba, kod, miesiac)
    dobrowolne = "chorobowe" in zakres and not pracownik
    return _Zgloszona(
        osoba=osoba,
        kod=place_kartoteka.kod_tytulu_dla_osoby(conn, osoba.id, kod, miesiac),
        kod_umowy=kod,
        od=od,
        do=do,
        klucz=klucz,
        podlega=tuple(s for s in zakres if not (s == "chorobowe" and dobrowolne)),
        dobrowolne_chorobowe=dobrowolne,
    )


def _zgloszona_osoba(
    conn: sqlite3.Connection,
    umowa_id: int | None,
    kod_tytulu: str | None,
    data: date | None,
    zakres: tuple[str, ...] | None = None,
    *,
    zwua: bool = False,
) -> _Zgloszona:
    """Osoba, kod tytułu, pierwszy i ostatni dzień tytułu oraz klucz nazwy pliku. Bez `umowa_id` to właściciel,
    z okresu ubezpieczenia najnowszego w kartotece. Z `umowa_id` to osoba umowy z list płac (kod z umowy).

    Podane `kod_tytulu` i `data` zastępują kartotekę tytułu. Wtedy `data` jest zarówno pierwszym, jak i ostatnim
    dniem, a wołający bierze ją tam, gdzie jej potrzebuje (ZUA: początek, ZWUA: ostatni dzień). Osobę nadal
    wyznacza kartoteka osób, bo PESEL i nazwisko są tylko tam. `zakres` dotyczy tylko właściciela z podanym
    `kod_tytulu` (wspólnik); bez niego to `ZAKRES_WSPOLNIKA`."""
    if (kod_tytulu is None) != (data is None):
        raise NieprawidloweDaneError(
            "Kod tytułu i datę podaje się razem: bez obu zgłoszenie bierze tytuł z kartoteki.",
            kod="zus.zgloszenie_dane",
        )
    if umowa_id is None:
        osoba = _platnik(conn)
        if kod_tytulu is not None and data is not None:
            return _zgloszona(
                conn, osoba, kod_tytulu, data, data, "wlasciciel",
                ZAKRES_WSPOLNIKA if zakres is None else zakres, pracownik=False,
            )
        okresy = podatki_ubezpieczenie.okresy_osoby(conn, osoba.id)
        if not okresy:
            raise NieprawidloweDaneError(
                "Kartoteka nie ma okresu ubezpieczenia właściciela, więc nie ma kodu tytułu do zgłoszenia. "
                "Dodaj okres w profilu ubezpieczeniowym.", kod="zus.zgloszenie_brak_tytulu"
            )
        okres = okresy[0]
        return _zgloszona(
            conn, osoba, okres.kod_tytulu, okres.obowiazuje_od, okres.obowiazuje_do, "wlasciciel",
            okres.zakres_skladek, pracownik=False,
        )
    umowa = place_kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError("Nie ma umowy o tym numerze w kartotece płacowej.", kod="zus.zgloszenie_brak_umowy")
    osoba = _osoba_po_id(conn, umowa.ubezpieczony_id)
    if kod_tytulu is not None and data is not None:
        return _zgloszona(
            conn, osoba, kod_tytulu, data, data, f"umowa-{umowa_id}", umowa.zakres,
            pracownik=umowa.rodzaj == "umowa_o_prace",
        )
    if umowa.kod_tytulu is None:
        raise NieprawidloweDaneError(
            "Ta umowa nie niesie kodu tytułu (nieodpłatne powołanie), więc nie ma czego zgłosić do ubezpieczeń.",
            kod="zus.zgloszenie_brak_tytulu",
        )
    return _zgloszona(
        conn, osoba, umowa.kod_tytulu, umowa.obowiazuje_od, umowa.obowiazuje_do, f"umowa-{umowa_id}",
        umowa.zakres, pracownik=umowa.rodzaj == "umowa_o_prace",
        status_na=umowa.obowiazuje_do if zwua else None,
    )


def _dane_osoby_zgloszenia(osoba: podatki_ubezpieczenie.Ubezpieczony) -> kedu.OsobaZgloszenia:
    """Blok III zgłoszenia z kartoteki: PESEL, nazwisko, imię, a data urodzenia z PESEL-u (ta sama data, którą DRA
    sprawdza), więc program nie wpisuje daty z ręki."""
    if len(osoba.pesel) != 11 or not osoba.pesel.isdigit():
        raise NieprawidloweDaneError("PESEL zgłaszanej osoby nie ma 11 cyfr.", kod="zus.zgloszenie_dane")
    return kedu.OsobaZgloszenia(
        pesel=osoba.pesel,
        nazwisko=osoba.nazwisko,
        imie=osoba.imie,
        data_urodzenia=kedu.data_urodzenia_z_pesel(osoba.pesel),
    )


def identyfikator_zgloszenia(
    conn: sqlite3.Connection, *, osoba_id: int, klucz: str, data: date, kod_umowy: str, status_na: date
) -> str:
    """Identyfikator zgłoszenia ZUA, ZZA albo ZWUA: wpis w rejestrze złożeń i nazwa pliku. Składa się z klucza osoby
    (`wlasciciel` albo `umowa-<id>`), daty (początek tytułu w ZUA i ZZA, dzień po końcu tytułu w ZWUA) i kodu tytułu
    tak jak w pliku, czyli po `kod_tytulu_dla_osoby` ze statusem z miesiąca `status_na`: początku tytułu w ZUA i ZZA,
    ostatniego dnia tytułu w ZWUA. Kod wchodzi w identyfikator, bo zmiana kodu przy tej samej dacie
    (0110 na 0411) to nowe zgłoszenie. Jedna funkcja dla pliku, terminu, zaległości i tekstu naprawy, więc podpowiedź
    i plik nie różnią się zapisem."""
    kod = place_kartoteka.kod_tytulu_dla_osoby(conn, osoba_id, kod_umowy, status_na.strftime("%Y-%m"))
    return f"{klucz}-{data.isoformat()}-{kod}"


def identyfikator_zwua_wlasciciela(conn: sqlite3.Connection, *, koniec: date) -> str | None:
    """Identyfikator ZWUA właściciela za tytuł kończący się `koniec` (`[dzialalnosc] data_zakonczenia`). Koniec z configu
    dotyczy najnowszego okresu, tak jak w `_koniec_tytulu_wlasciciela`, więc kod bierze się z niego. `None`, gdy kartoteka
    nie ma jednoznacznego właściciela albo okresu: bez tytułu nie ma kodu, więc zgłoszenia nie da się nazwać."""
    try:
        osoba = _platnik(conn)
    except NieprawidloweDaneError:
        return None
    okresy = podatki_ubezpieczenie.okresy_osoby(conn, osoba.id)
    if not okresy:
        return None
    return identyfikator_zgloszenia(
        conn, osoba_id=osoba.id, klucz="wlasciciel", data=koniec + timedelta(days=1), kod_umowy=okresy[0].kod_tytulu,
        status_na=koniec,
    )


def _sciezka_zgloszenia(cfg: Konfiguracja, *, rodzaj: str, identyfikator: str) -> Path:
    """Miejsce pliku zgłoszenia w `dane/eksport/`: rodzaj i identyfikator, bez PESEL-u w nazwie."""
    return cfg.sciezka("eksport") / f"{rodzaj}-{identyfikator}.xml"


def zgloszenie_zlozone(cfg: Konfiguracja, conn: sqlite3.Connection, *, rodzaj: str, identyfikator: str) -> bool:
    """Czy zgłoszenie o tym rodzaju i identyfikatorze (`identyfikator_zgloszenia`) jest złożone. Są dwie drogi, obie przez
    rejestr złożeń: wpis z tym identyfikatorem (`zlozenia dodaj --kanal inny --identyfikator <identyfikator>`) dla zgłoszenia
    złożonego poza programem, bez pliku; albo plik wytworzony przez program pod tą nazwą, którego skrót stoi w rejestrze jako
    nieodrzucony. Brak obu to brak dowodu, więc zgłoszenie uchodzi za niezłożone.

    Pliki z wydań, w których nazwa nie miała kodu tytułu (`ZUA-umowa-3-2027-01-04.xml`), rozpoznaje dziennik zdarzeń:
    ma nazwę, kod i skrót każdego zapisanego zgłoszenia, więc złożone już zgłoszenie nie wraca na listę zaległych."""
    if any(
        z.rodzaj == rodzaj and z.identyfikator == identyfikator and z.status != "odrzucone"
        for z in uslugi_zlozenia.lista(conn)
    ):
        return True
    bez_kodu, _, kod = identyfikator.rpartition("-")
    if conn.execute(
        "SELECT 1 FROM v_zlozenie z JOIN dziennik_zdarzen d ON json_extract(d.dane_po, '$.sha256') = z.sha256_pliku "
        "WHERE z.rodzaj = ? AND z.status <> 'odrzucone' AND d.operacja = 'zgloszenie_zus_zapisane' "
        "AND json_extract(d.dane_po, '$.plik') = ? AND json_extract(d.dane_po, '$.kod_tytulu') = ? LIMIT 1",
        (rodzaj, f"{rodzaj}-{bez_kodu}.xml", kod),
    ).fetchone():
        return True
    sciezka = _sciezka_zgloszenia(cfg, rodzaj=rodzaj, identyfikator=identyfikator)
    if not sciezka.is_file():
        return False
    skrot = hashlib.sha256(sciezka.read_bytes()).hexdigest()
    return any(
        z.sha256_pliku == skrot and z.rodzaj == rodzaj and z.status != "odrzucone"
        for z in uslugi_zlozenia.lista(conn)
    )


def _zapisz_zgloszenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rodzaj: str, identyfikator: str, xml: bytes, kod_tytulu: str, data: date, termin: date | None, dzis: date
) -> PlikZgloszeniaKedu:
    """Plik zgłoszenia do `dane/eksport/` pod nazwą z rodzajem i identyfikatorem (bez PESEL-u w nazwie)."""
    sciezka = _sciezka_zgloszenia(cfg, rodzaj=rodzaj, identyfikator=identyfikator)
    if sciezka.is_file() and sciezka.read_bytes() != xml:
        # Plik z rejestru złożeń jest dowodem tego, co poszło do ZUS. Nowe bajty by go zniszczyły.
        zapisany = hashlib.sha256(sciezka.read_bytes()).hexdigest()
        # Odrzucone zgłoszenie nie jest złożone, więc jego plik nie blokuje poprawionego (ten sam stan co `zgloszenie_zlozone`).
        if conn.execute(
            "SELECT 1 FROM v_zlozenie WHERE sha256_pliku = ? AND status <> 'odrzucone'", (zapisany,)
        ).fetchone():
            raise NieprawidloweDaneError(
                f"Zgłoszenie {rodzaj} z datą {data.isoformat()} jest już złożone (rejestr złożeń ma SHA-256 "
                f"pliku {sciezka.name}), a z obecnych danych wychodzi inny plik. Złożony plik zostaje bez zmian.",
                kod="zus.zgloszenie_zlozone",
            )
    _zapisz_atomowo(sciezka, xml)
    return PlikZgloszeniaKedu(
        rodzaj=rodzaj,
        identyfikator=identyfikator,
        sciezka=sciezka,
        sha256=hashlib.sha256(xml).hexdigest(),
        xml=xml,
        kod_tytulu=kod_tytulu,
        data=data,
        termin=termin,
        po_terminie=termin is not None and termin < dzis,
    )


def _podany_adres(wartosci: dict[str, str | None], prefiks: str) -> bool:
    """Czy na karcie jest choć jedno pole adresu z tym prefiksem. Bez żadnego adres zamieszkania albo do korespondencji
    jest taki jak zameldowania, więc bloku nie ma w pliku."""
    return any(wartosc is not None for klucz, wartosc in wartosci.items() if klucz.startswith(f"{prefiks}_"))


def _dane_osobowe_zgloszenia(conn: sqlite3.Connection, osoba: podatki_ubezpieczenie.Ubezpieczony) -> kedu.DaneZgloszenia:
    """Dane zgłoszenia z karty osoby, wpisane przez człowieka: blok IV, kod zawodu, kod oddziału NFZ i adresy.
    Płeć z dziesiątej cyfry PESEL-u (ta sama reguła, którą czyta próg wiekowy FP)."""
    w = place_kartoteka.dane_zgloszenia_osoby(conn, osoba.id)
    plec = "K" if place_obliczenia.plec_z_pesel(osoba.pesel) == "kobieta" else "M"
    return kedu.DaneZgloszenia(
        nazwisko_rodowe=w["nazwisko_rodowe"],
        obywatelstwo=w["obywatelstwo"],
        plec=plec,
        kod_zawodu=w["kod_zawodu"],
        kod_oddzialu_nfz=w["kod_oddzialu_nfz"],
        adres_zameldowania=kedu.Adres(
            kod_pocztowy=w["zameldowanie_kod"],
            miejscowosc=w["zameldowanie_miejscowosc"],
            gmina=w["zameldowanie_gmina"],
            ulica=w["zameldowanie_ulica"],
            numer_domu=w["zameldowanie_dom"],
            numer_lokalu=w["zameldowanie_lokal"],
            telefon=w["zameldowanie_telefon"],
        ),
        adres_zamieszkania=(
            kedu.Adres(
                kod_pocztowy=w["zamieszkanie_kod"],
                miejscowosc=w["zamieszkanie_miejscowosc"],
                gmina=w["zamieszkanie_gmina"],
                ulica=w["zamieszkanie_ulica"],
                numer_domu=w["zamieszkanie_dom"],
                numer_lokalu=w["zamieszkanie_lokal"],
                telefon=w["zamieszkanie_telefon"],
            )
            if _podany_adres(w, "zamieszkanie")
            else None
        ),
        adres_korespondencyjny=(
            kedu.AdresKorespondencyjny(
                kod_pocztowy=w["korespondencja_kod"],
                miejscowosc=w["korespondencja_miejscowosc"],
                ulica=w["korespondencja_ulica"],
                numer_domu=w["korespondencja_dom"],
                numer_lokalu=w["korespondencja_lokal"],
                telefon=w["korespondencja_telefon"],
            )
            if _podany_adres(w, "korespondencja")
            else None
        ),
    )


def zgloszenie_do_ubezpieczen(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    umowa_id: int | None,
    dzis: date,
    kod_tytulu: str | None = None,
    data: date | None = None,
    klucz_pliku: str | None = None,
    zakres: tuple[str, ...] | None = None,
) -> PlikZgloszeniaKedu:
    """Plik ZUA albo ZZA dla właściciela (bez `umowa_id`) albo osoby z umowy (`umowa_id`). Data powstania
    obowiązku to początek okresu albo umowy; termin 7 dni (`kedu.termin_zgloszenia`) przesuwa się z soboty i dnia
    wolnego na dzień roboczy.
    Podane `kod_tytulu` i `data` (razem) zastępują kartotekę tytułu. `klucz_pliku` zastępuje klucz osoby w identyfikatorze
    (wspólnik: `wspolnik`, żeby jego ZUA nie nazywał się jak ZUA właściciela). Odmowa bez pliku: brak kodu tytułu,
    brak osoby, rodzaj spoza ZUA/ZZA, dane osoby albo kod poza wzorem."""
    if rodzaj not in RODZAJE_ZGLOSZENIA_OSOBY:
        raise NieprawidloweDaneError(
            f"Rodzaj zgłoszenia {rodzaj!r} to nie ZUA ani ZZA.", kod="zus.zgloszenie_dane"
        )
    zg = _zgloszona_osoba(conn, umowa_id, kod_tytulu, data, zakres)
    # Art. 36 ust. 4b u.s.u.s. dotyczy zgłoszenia do ubezpieczeń społecznych osoby z Małym ZUS Plus, więc kod idzie tylko do ZUA.
    ustawowy, _opis = kedu.termin_zgloszenia(zg.od, rodzaj, kod_tytulu=zg.kod if rodzaj == "ZUA" else None)
    termin = terminarz_model.przesun_na_dzien_roboczy(ustawowy)
    # Wniosek o dobrowolne chorobowe idzie tylko do ZUA. Zgłoszenie w terminie obejmuje chorobowym od dnia wskazanego
    # we wniosku, także wcześniejszego niż złożenie (art. 14 ust. 1a u.s.u.s.), więc od powstania obowiązku. Po terminie
    # nie wcześniej niż od dnia złożenia (ust. 1); plik powstaje dziś, więc za dzień złożenia bierze się dziś.
    chorobowe_od = None
    if rodzaj == "ZUA" and zg.dobrowolne_chorobowe:
        chorobowe_od = zg.od if dzis <= termin else dzis
    xml = kedu.buduj_zgloszenie_xml(
        rodzaj,
        _dane_osoby_zgloszenia(zg.osoba),
        zg.kod,
        zg.od,
        dane_osobowe=_dane_osobowe_zgloszenia(conn, zg.osoba),
        podlega=zg.podlega,
        dobrowolne_chorobowe_od=chorobowe_od,
        nip_platnika=cfg.firma_nip,
        producent=cfg.zus_producent_programu,
        symbol=SYMBOL_PROGRAMU,
        wersja=__version__,
        katalog_xsd=cfg.sciezka("xsd"),
    )
    identyfikator = identyfikator_zgloszenia(
        conn, osoba_id=zg.osoba.id, klucz=klucz_pliku or zg.klucz, data=zg.od, kod_umowy=zg.kod_umowy,
        status_na=zg.od,
    )
    return _zapisz_zgloszenie(
        cfg, conn, rodzaj=rodzaj, identyfikator=identyfikator, xml=xml, kod_tytulu=zg.kod, data=zg.od,
        termin=termin, dzis=dzis,
    )


def _koniec_tytulu_wlasciciela(cfg: Konfiguracja, z_kartoteki: date | None) -> date | None:
    """Ostatni dzień tytułu właściciela: data z okresu ubezpieczeń albo koniec działalności z configu
    (`[dzialalnosc] data_zakonczenia`, wpisywany przy zamknięciu firmy). Obie daty podane i różne to odmowa: program
    nie wybiera między dwiema datami tego samego końca. Komunikat nie zawiera daty z kartoteki, bo to dane zgłaszanej osoby."""
    koniec = cfg.data_zakonczenia
    if koniec is None:
        return z_kartoteki
    if z_kartoteki is not None and z_kartoteki != koniec:
        raise NieprawidloweDaneError(
            "Koniec okresu ubezpieczenia właściciela w kartotece i data zakończenia działalności w configu są różne: "
            "popraw jedną z nich, zanim zgłoszenie ZWUA pójdzie do pliku.",
            kod="zus.zgloszenie_dane",
        )
    return koniec


def _przedluzenie_tytulu(okres: podatki_ubezpieczenie.OkresUbezpieczenia, nastepny: podatki_ubezpieczenie.OkresUbezpieczenia, do: date) -> bool:
    """Czy `nastepny` (okres nowszy, od dnia po `do`) przedłuża ten sam tytuł z tym samym kodem i zakresem."""
    return (
        nastepny.obowiazuje_od == do + timedelta(days=1)
        and nastepny.kod_tytulu == okres.kod_tytulu
        and set(nastepny.zakres_skladek) == set(okres.zakres_skladek)
    )


def _okres_wlasciciela_do_wyrejestrowania(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int | None = None
) -> _Zgloszona:
    """Okres właściciela, z którego idzie ZWUA bez podanego tytułu: najnowszy zakończony tytuł, czyli najnowszy okres
    z datą końca. Otwarty okres po zakończonym (zmiana tytułu: 05 10 do 31.12, potem 05 70 od 1.01) nie jest
    wyrejestrowywany: zakończony tytuł dostaje ZWUA, a nowy zgłasza się ZUA albo ZZA (art. 36 ust. 14 u.s.u.s.).
    Koniec z configu (`data_zakonczenia`) dotyczy tylko najnowszego okresu: koniec działalności zamyka bieżący tytuł.
    Okres przedłużony następnym okresem tego samego tytułu (ten sam kod i zakres, od dnia po końcu) nie wygasł, więc jest
    pomijany. Gdy ZWUA najnowszego tytułu jest już złożone (`zgloszenie_zlozone`), odmowa kodem `zus.zgloszenie_zlozone` wymienia
    starsze zakończone tytuły bez złożonego ZWUA, żeby wskazać jeden z nich przez `okres_id`. `okres_id` wybiera okres
    z kartoteki zamiast najnowszego."""
    osoba = _platnik(conn)
    okresy = podatki_ubezpieczenie.okresy_osoby(conn, osoba.id)
    if not okresy:
        raise NieprawidloweDaneError(
            "Kartoteka nie ma okresu ubezpieczenia właściciela, więc nie ma kodu tytułu do zgłoszenia. "
            "Dodaj okres w profilu ubezpieczeniowym.", kod="zus.zgloszenie_brak_tytulu"
        )
    if okres_id is not None:
        return _okres_wskazany_do_wyrejestrowania(cfg, conn, osoba, okresy, okres_id)
    zakonczone = _zakonczone_tytuly_wlasciciela(cfg, okresy)
    if zakonczone:
        najnowszy, do = zakonczone[0]
        if not _zwua_zlozone(cfg, conn, osoba, najnowszy, do):
            return _zgloszona(
                conn, osoba, najnowszy.kod_tytulu, najnowszy.obowiazuje_od, do, "wlasciciel", najnowszy.zakres_skladek,
                pracownik=False, status_na=do,
            )
        starsze = [(okres, koniec) for okres, koniec in zakonczone[1:] if not _zwua_zlozone(cfg, conn, osoba, okres, koniec)]
        if starsze:
            wskazanie = (
                "Starsze zakończone tytuły bez złożonego ZWUA: "
                + "; ".join(_opis_tytulu_do_wyrejestrowania(okres, koniec) for okres, koniec in starsze)
                + ". Wskaż wybrany tytuł: `zus wyrejestrowanie --przyczyna KOD --okres ID`."
            )
        else:
            wskazanie = "Starszych zakończonych tytułów bez złożonego ZWUA nie ma, więc nie ma czego zgłaszać."
        raise NieprawidloweDaneError(
            f"Najnowszy zakończony tytuł właściciela (do {do.isoformat()}) ma już złożone ZWUA. {wskazanie}",
            kod="zus.zgloszenie_zlozone",
        )
    raise NieprawidloweDaneError(
        "Tytuł nie ma daty końca w kartotece, więc nie ma ostatniego dnia do wyrejestrowania. "
        "Zamknij okres poleceniem `podatki okres-zamknij --okres ID --do RRRR-MM-DD` (albo umowę datą końca), "
        "a potem zgłoś ZWUA.", kod="zus.zgloszenie_tytul_trwa"
    )


def _zakonczone_tytuly_wlasciciela(
    cfg: Konfiguracja, okresy: tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...]
) -> list[tuple[podatki_ubezpieczenie.OkresUbezpieczenia, date]]:
    """Zakończone tytuły właściciela od najnowszego, z ostatnim dniem każdego. Okres przedłużony następnym okresem tego
    samego tytułu (od dnia po końcu, ten sam kod i zakres) nie wygasł, więc go pomijamy."""
    zakonczone: list[tuple[podatki_ubezpieczenie.OkresUbezpieczenia, date]] = []
    for indeks, okres in enumerate(okresy):
        do = _koniec_tytulu_wlasciciela(cfg, okres.obowiazuje_do) if indeks == 0 else okres.obowiazuje_do
        if do is None:
            continue
        if indeks > 0 and _przedluzenie_tytulu(okres, okresy[indeks - 1], do):
            continue
        zakonczone.append((okres, do))
    return zakonczone


def _zwua_zlozone(
    cfg: Konfiguracja, conn: sqlite3.Connection, osoba: podatki_ubezpieczenie.Ubezpieczony,
    okres: podatki_ubezpieczenie.OkresUbezpieczenia, do: date,
) -> bool:
    """Czy ZWUA za ten tytuł jest złożone: ten sam identyfikator co w pliku, sprawdzony w rejestrze złożeń."""
    identyfikator = identyfikator_zgloszenia(
        conn, osoba_id=osoba.id, klucz="wlasciciel", data=do + timedelta(days=1), kod_umowy=okres.kod_tytulu,
        status_na=do,
    )
    return zgloszenie_zlozone(cfg, conn, rodzaj="ZWUA", identyfikator=identyfikator)


def _opis_tytulu_do_wyrejestrowania(okres: podatki_ubezpieczenie.OkresUbezpieczenia, do: date) -> str:
    """Numer okresu, kod tytułu i ostatni dzień w jednym zdaniu odmowy. Bez PESEL-u i nazwiska."""
    return f"okres {okres.id}: kod {_kod_z_spacjami(okres.kod_tytulu)}, ostatni dzień {do.isoformat()}"


def _okres_wskazany_do_wyrejestrowania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    osoba: podatki_ubezpieczenie.Ubezpieczony,
    okresy: tuple[podatki_ubezpieczenie.OkresUbezpieczenia, ...],
    okres_id: int,
) -> _Zgloszona:
    """Okres właściciela wskazany numerem (`OkresUbezpieczenia.id`). Musi należać do właściciela, mieć datę końca,
    nie być przedłużony następnym okresem tego samego tytułu i nie mieć już złożonego ZWUA."""
    wybrane = [(indeks, okres) for indeks, okres in enumerate(okresy) if okres.id == okres_id]
    if not wybrane:
        raise NieprawidloweDaneError(
            f"Okres o numerze {okres_id} nie należy do właściciela w kartotece ubezpieczeń.", kod="zus.zgloszenie_okres_obcy"
        )
    indeks, okres = wybrane[0]
    do = _koniec_tytulu_wlasciciela(cfg, okres.obowiazuje_do) if indeks == 0 else okres.obowiazuje_do
    if do is None:
        raise NieprawidloweDaneError(
            f"Okres {okres_id} nie ma daty końca, więc nie ma ostatniego dnia do wyrejestrowania. Zamknij okres poleceniem "
            "`podatki okres-zamknij --okres ID --do RRRR-MM-DD`, a potem zgłoś ZWUA.",
            kod="zus.zgloszenie_tytul_trwa",
        )
    if indeks > 0 and _przedluzenie_tytulu(okres, okresy[indeks - 1], do):
        raise NieprawidloweDaneError(
            f"Okres {okres_id} jest przedłużony następnym okresem tego samego tytułu, więc nie wygasł. "
            "Wskaż okres, który kończy tytuł.",
            kod="zus.zgloszenie_tytul_trwa",
        )
    if _zwua_zlozone(cfg, conn, osoba, okres, do):
        raise NieprawidloweDaneError(
            f"ZWUA dla okresu {okres_id} jest już złożone, więc nie ma czego zgłaszać.", kod="zus.zgloszenie_zlozone"
        )
    return _zgloszona(
        conn, osoba, okres.kod_tytulu, okres.obowiazuje_od, do, "wlasciciel", okres.zakres_skladek, pracownik=False,
        status_na=do,
    )


def wyrejestrowanie_zwua(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    umowa_id: int | None,
    kod_przyczyny: str,
    dzis: date,
    kod_tytulu: str | None = None,
    data: date | None = None,
    klucz_pliku: str | None = None,
    okres_id: int | None = None,
) -> PlikZgloszeniaKedu:
    """Plik ZWUA z wyrejestrowaniem osoby (właściciela albo z umowy) z ostatniego dnia tytułu z kartoteki. Dzień
    wyrejestrowania to dzień następny po ostatnim dniu; termin 7 dni liczy `kedu.termin_wyrejestrowania`. Tytuł bez
    daty końca to odmowa: program nie zgaduje, kiedy się skończy. Pracownik (grupa 01) odmawia w generatorze.
    Podane `kod_tytulu` i `data` (razem) to kod i ostatni dzień tytułu zamiast kartoteki. `okres_id` (`OkresUbezpieczenia.id`)
    wskazuje okres właściciela zamiast najnowszego zakończonego."""
    if umowa_id is None and kod_tytulu is None:
        zg = _okres_wlasciciela_do_wyrejestrowania(cfg, conn, okres_id)
    else:
        if okres_id is not None:
            raise NieprawidloweDaneError(
                "Okres właściciela podaje się bez umowy i bez kodu tytułu, bo one wskazują inny tytuł.",
                kod="zus.zgloszenie_dane",
            )
        zg = _zgloszona_osoba(conn, umowa_id, kod_tytulu, data, zwua=True)
    osoba, kod, do, klucz = zg.osoba, zg.kod, zg.do, zg.klucz
    if do is None:
        raise NieprawidloweDaneError(
            "Tytuł nie ma daty końca w kartotece, więc nie ma ostatniego dnia do wyrejestrowania. "
            "Domknij okres albo umowę datą końca, a potem zgłoś ZWUA.", kod="zus.zgloszenie_tytul_trwa"
        )
    xml = kedu.buduj_wyrejestrowanie_xml(
        _dane_osoby_zgloszenia(osoba),
        kod,
        do,
        kod_przyczyny,
        nip_platnika=cfg.firma_nip,
        producent=cfg.zus_producent_programu,
        symbol=SYMBOL_PROGRAMU,
        wersja=__version__,
        katalog_xsd=cfg.sciezka("xsd"),
    )
    ustawowy, _opis = kedu.termin_wyrejestrowania(do, "ZWUA")
    termin = terminarz_model.przesun_na_dzien_roboczy(ustawowy)
    identyfikator = identyfikator_zgloszenia(
        conn, osoba_id=osoba.id, klucz=klucz_pliku or klucz, data=do + timedelta(days=1), kod_umowy=zg.kod_umowy,
        status_na=do,
    )
    return _zapisz_zgloszenie(
        cfg, conn,
        rodzaj="ZWUA",
        identyfikator=identyfikator,
        xml=xml,
        kod_tytulu=kod,
        data=do + timedelta(days=1),
        termin=termin,
        dzis=dzis,
    )


#: Kod tytułu wspólnika jednoosobowej spółki z o.o. (05 43 00), ten sam co w kartotece wspólnika.
KOD_TYTULU_WSPOLNIKA = podatki_wspolnik.KOD_TYTULU


def zgloszenie_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    kod_przyczyny: str,
    dzis: date,
) -> PlikZgloszeniaKedu:
    """ZUA od dnia wpisu do KRS albo ZWUA z ostatniego dnia wspólnika (dzień wykreślenia, włącznie) z kartoteki
    `okres_wspolnika` właściciela, z kodem 05 43 00. Termin 7 dni liczy ta sama funkcja co dla innych osób.
    Tytuł wspólnika niesie ZUA (składki społeczne i zdrowotna), tytuł jdg niesie ZZA (sama zdrowotna, bo składki
    społeczne płaci JDG). Podstawa z etatu co najmniej minimalnej czyni składki społeczne dobrowolnymi: wtedy ZUA
    odmawia ze wskazówką na ZZA, a ZZA idzie bez względu na tytuł. Po zakończeniu JDG tytuł nie rozstrzyga: ZUA idzie
    bez wyboru, a ZZA odmawia. ZWUA bez wykreślenia to odmowa, bo tytuł jeszcze trwa."""
    if rodzaj not in ("ZUA", "ZZA", "ZWUA"):
        raise NieprawidloweDaneError(
            f"Dla wspólnika jednoosobowej spółki z o.o. zgłasza się ZUA (tytuł wspólnika), ZZA (tytuł jdg) albo ZWUA, "
            f"nie {rodzaj!r}.",
            kod="zus.zgloszenie_dane",
        )
    okres = podatki_wspolnik.okres_do_zgloszenia(conn)
    po_koncu = False
    tytul_skladek: str | None = None
    dobrowolne: podatki_skladki_spoleczne.DobrowolneSkladkiWspolnika | None = None
    if rodzaj in ("ZUA", "ZZA"):
        # Po zakończeniu JDG tytuł nie rozstrzyga zbiegu (`skladki_spoleczne._skladki_miesiaca_bez_limitu`), więc
        # brak wyboru nie blokuje zgłoszenia. Przed końcem JDG tytuł z miesiąca wpisu: zgłoszenie jest za dzień wpisu,
        # a tytuł może się potem zmienić od innego miesiąca.
        po_koncu = podatki_skladki_spoleczne.po_zakonczeniu(okres.obowiazuje_od.strftime("%Y-%m"), cfg.data_zakonczenia)
        if not po_koncu:
            tytul_skladek = podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres.id, okres.obowiazuje_od)
            if tytul_skladek is None:
                raise NieprawidloweDaneError(
                    "Okres wspólnika nakłada się na działalność z JDG, a nie wybrano tytułu składek. Bez niego program nie wie, "
                    "czy zgłosić składki społeczne z tytułu wspólnika. Wybierz: `podatki wspolnik-okres --tytul-skladek jdg|wspolnik`.",
                    kod=podatki_wspolnik.KOD_TYTUL_NIEUSTALONY,
                )
        # Podstawa z etatu co najmniej minimalnej czyni składki społeczne wspólnika dobrowolnymi (art. 9 ust. 1 u.s.u.s.):
        # wtedy zgłasza się tylko zdrowotną (ZZA), niezależnie od tytułu.
        dobrowolne = podatki_skladki_spoleczne.dobrowolne_skladki_wspolnika(conn, okres.obowiazuje_od)
    if rodzaj == "ZUA":
        if dobrowolne is not None:
            raise NieprawidloweDaneError(
                f"Podstawa z etatu {dobrowolne.etat} zł za {okres.obowiazuje_od.strftime('%Y-%m')} nie jest niższa niż "
                f"minimalne wynagrodzenie {dobrowolne.minimum} zł, więc składki społeczne wspólnika są dobrowolne "
                "(art. 9 ust. 1 u.s.u.s.) i ZUA ich nie zgłasza. Wspólnik zgłasza się tylko do ubezpieczenia zdrowotnego: to ZZA.",
                kod=podatki_wspolnik.KOD_WSPOLNIK_DOBROWOLNY,
            )
        if not po_koncu and tytul_skladek != podatki_wspolnik.TYTUL_WSPOLNIK:
            raise NieprawidloweDaneError(
                "Przy tytule jdg składki społeczne płaci JDG, więc wspólnik zgłasza się tylko do ubezpieczenia "
                "zdrowotnego: to ZZA, nie ZUA.",
                kod="zus.zgloszenie_dane",
            )
        # Wniosek o dobrowolne chorobowe zaczyna się od `obowiazuje_od` (`zgloszenie_do_ubezpieczen` daje tam
        # `dobrowolne_chorobowe_od`), więc bierze odpowiedź obowiązującą w tym dniu. Ta sama funkcja liczy
        # chorobową w DRA za ten miesiąc (`_skladki_wspolnika`), więc wniosek i składka nie mogą się rozjechać.
        # Zmiana odpowiedzi później w okresie nie zmienia wniosku, bo zapisuje się od dnia zmiany.
        # Brak odpowiedzi to odmowa, bo program nie zgaduje, czy wspólnik zgłosił chorobową.
        chorobowa = podatki_wspolnik.chorobowa_w_miesiacu(conn, okres, okres.obowiazuje_od)
        if chorobowa is None:
            raise NieprawidloweDaneError(
                f"Okres wspólnika od {okres.obowiazuje_od.isoformat()} nie ma odpowiedzi o dobrowolną chorobową "
                "(art. 11 ust. 2 u.s.u.s.). Program nie zgaduje, czy została zgłoszona: wpisz ją poleceniem "
                "`podatki wspolnik-okres --chorobowa tak|nie`.",
                kod=podatki_wspolnik.KOD_CHOROBOWA_NIEUSTALONA,
            )
        zakres = (*ZAKRES_WSPOLNIKA, "chorobowe") if chorobowa else ZAKRES_WSPOLNIKA
        wynik = zgloszenie_do_ubezpieczen(
            cfg, conn, rodzaj="ZUA", umowa_id=None, dzis=dzis,
            kod_tytulu=KOD_TYTULU_WSPOLNIKA, data=okres.obowiazuje_od, klucz_pliku="wspolnik", zakres=zakres,
        )
        conn.execute(
            "INSERT INTO wspolnik_zgloszenie (okres_id, rodzaj, sciezka) VALUES (?, 'ZUA', ?)",
            (okres.id, str(wynik.sciezka)),
        )
        return wynik
    if rodzaj == "ZZA":
        if dobrowolne is None and (po_koncu or tytul_skladek != podatki_wspolnik.TYTUL_JDG):
            if po_koncu:
                komunikat = (
                    "Po zakończeniu JDG składki społeczne wspólnika są obowiązkowe, więc zgłasza się je ZUA. "
                    "ZZA zgłasza samo zdrowotną, a przy obowiązkowych składkach społecznych to za mało."
                )
            else:
                komunikat = "Przy tytule wspólnika zgłasza się ZUA (składki społeczne i zdrowotna), nie ZZA."
            raise NieprawidloweDaneError(komunikat, kod="zus.zgloszenie_dane")
        wynik = zgloszenie_do_ubezpieczen(
            cfg, conn, rodzaj="ZZA", umowa_id=None, dzis=dzis,
            kod_tytulu=KOD_TYTULU_WSPOLNIKA, data=okres.obowiazuje_od, klucz_pliku="wspolnik",
            zakres=("zdrowotne",),
        )
        conn.execute(
            "INSERT INTO wspolnik_zgloszenie (okres_id, rodzaj, sciezka) VALUES (?, 'ZZA', ?)",
            (okres.id, str(wynik.sciezka)),
        )
        return wynik
    if okres.obowiazuje_do is None:
        raise NieprawidloweDaneError(
            "Okres wspólnika trwa, bo nie wpisano wykreślenia z KRS, więc nie ma ostatniego dnia do "
            "wyrejestrowania. Wpisz wykreślenie (`podatki wspolnik-zamknij --do`), a potem zgłoś ZWUA.",
            kod="zus.zgloszenie_tytul_trwa",
        )
    wynik = wyrejestrowanie_zwua(
        cfg, conn, umowa_id=None, kod_przyczyny=kod_przyczyny, dzis=dzis,
        kod_tytulu=KOD_TYTULU_WSPOLNIKA, data=okres.obowiazuje_do, klucz_pliku="wspolnik",
    )
    conn.execute(
        "INSERT INTO wspolnik_zgloszenie (okres_id, rodzaj, sciezka) VALUES (?, 'ZWUA', ?)",
        (okres.id, str(wynik.sciezka)),
    )
    return wynik


def zgloszenie_zus(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    umowa_id: int | None,
    kod_przyczyny: str,
    dzis: date,
    kontekst: Kontekst,
    wspolnik: bool = False,
    okres_id: int | None = None,
) -> PlikZgloszeniaKedu:
    """Jedno wejście dla CLI (`zus zgloszenie`, `zus wyrejestrowanie`, `zus zgloszenie-platnika`), okna i strony:
    rodzaj wybiera właściwą funkcję zgłoszenia. Daty przychodzą tekstem RRRR-MM-DD. Pola, których rodzaj nie używa,
    są puste. `wspolnik=True` zgłasza wspólnika z kartoteki okresów wspólnika (bez `umowa_id`).

    Zapisany plik trafia do `dziennik_zdarzen` (rodzaj, nazwa pliku, SHA-256). Odmowa nie zostawia wpisu, bo
    transakcja wycofuje się razem z wyjątkiem."""
    with operacja(conn, kontekst), transakcja(conn):
        wynik = _plik_zgloszenia(
            cfg,
            conn,
            rodzaj=rodzaj,
            umowa_id=umowa_id,
            kod_przyczyny=kod_przyczyny,
            dzis=dzis,
            wspolnik=wspolnik,
            okres_id=okres_id,
        )
        dziennik.zapisz(
            conn,
            operacja="zgloszenie_zus_zapisane",
            encja="zgloszenie_zus",
            dane_po={
                "rodzaj": wynik.rodzaj,
                "plik": wynik.sciezka.name,
                "sha256": wynik.sha256,
                "kod_tytulu": wynik.kod_tytulu,
                "data": wynik.data.isoformat(),
                "termin": wynik.termin.isoformat() if wynik.termin is not None else None,
            },
        )
    return wynik


def _plik_zgloszenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    umowa_id: int | None,
    kod_przyczyny: str,
    dzis: date,
    wspolnik: bool,
    okres_id: int | None = None,
) -> PlikZgloszeniaKedu:
    if okres_id is not None and (rodzaj != "ZWUA" or wspolnik or umowa_id is not None):
        raise NieprawidloweDaneError(
            "Okres właściciela wskazuje się tylko przy ZWUA właściciela, bez wspólnika i bez umowy.",
            kod="zus.zgloszenie_dane",
        )
    if wspolnik:
        if umowa_id is not None:
            raise NieprawidloweDaneError(
                "Wspólnik i osoba z umowy to dwie różne osoby: podaj jedno z nich.", kod="zus.zgloszenie_dane"
            )
        return zgloszenie_wspolnika(cfg, conn, rodzaj=rodzaj, kod_przyczyny=kod_przyczyny, dzis=dzis)
    if rodzaj in RODZAJE_ZGLOSZENIA_OSOBY:
        return zgloszenie_do_ubezpieczen(cfg, conn, rodzaj=rodzaj, umowa_id=umowa_id, dzis=dzis)
    if rodzaj == "ZWUA":
        return wyrejestrowanie_zwua(
            cfg, conn, umowa_id=umowa_id, kod_przyczyny=kod_przyczyny, dzis=dzis, okres_id=okres_id
        )
    if rodzaj == "ZPA":
        # Spółka z KRS nie zgłasza płatnika do ZUS (art. 43 ust. 5c u.s.u.s.): program nie tworzy pliku ZPA.
        raise NieprawidloweDaneError(ZDANIE_ZPA_KRS, kod="zus.zgloszenie_zpa_krs")
    raise NieprawidloweDaneError(
        f"Rodzaj zgłoszenia {rodzaj!r} nie jest ani ZUA, ZZA, ani ZWUA.", kod="zus.zgloszenie_dane"
    )


def rodzaj_zgloszenia_umowy(umowa: place_kartoteka.UmowaPlacowa) -> str:
    """ZZA, gdy umowa niesie tylko ubezpieczenie zdrowotne (powołanie z wynagrodzeniem, zlecenie w zbiegu z etatem,
    `place_kartoteka.zakres_skladek_dla`), w pozostałych przypadkach ZUA. Tej reguły używają terminy i zaległości."""
    return "ZZA" if umowa.zakres == ("zdrowotne",) else "ZUA"


def terminy_zgloszen_zus(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[tuple[date, str], ...]:
    """Terminy ZUA albo ZZA (`rodzaj_zgloszenia_umowy`) z umów płacowych z kodem tytułu, w postaci dla `terminy_jednorazowe` (przesuwalne).

    Termin ustawowy to 7 dni od dnia powstania obowiązku (`obowiazuje_od` umowy, art. 36 ust. 4 u.s.u.s.). `najblizsze`
    przesuwa go na dzień roboczy, gdy wypada w sobotę albo dzień wolny (art. 57 § 4 KPA przez art. 123 u.s.u.s.), i zachowuje
    obie daty: `data` po przesunięciu, `data_ustawowa` sprzed niego. Pozycja znika, gdy zgłoszenie tego rodzaju tej umowy jest
    odnotowane jako złożone. Umowa bez kodu tytułu (nieodpłatne powołanie, umowa o dzieło) nie ma ZUA ani ZZA. ZUA właściciela
    JDG nie wchodzi: jego zgłoszenie idzie przez wpis do CEIDG. Terminy minione odpada `najblizsze`, więc stare umowy nie wracają
    na listę."""
    wynik: list[tuple[date, str]] = []
    for umowa in place_kartoteka.lista_umow(conn):
        if umowa.kod_tytulu is None:
            continue
        rodzaj = rodzaj_zgloszenia_umowy(umowa)
        identyfikator = identyfikator_zgloszenia(
            conn, osoba_id=umowa.ubezpieczony_id, klucz=f"umowa-{umowa.id}", data=umowa.obowiazuje_od,
            kod_umowy=umowa.kod_tytulu, status_na=umowa.obowiazuje_od,
        )
        if zgloszenie_zlozone(cfg, conn, rodzaj=rodzaj, identyfikator=identyfikator):
            continue
        co_zglasza = "zgłoszenie do ubezpieczeń" if rodzaj == "ZUA" else "zgłoszenie do ubezpieczenia zdrowotnego"
        wynik.append(
            kedu.termin_zgloszenia(
                umowa.obowiazuje_od,
                f"ZUS {rodzaj}, umowa nr {umowa.id} (od {umowa.obowiazuje_od.isoformat()}): {co_zglasza} "
                "w 7 dni od powstania obowiązku\n"
                f"Zgłoś: python -m eliczydlo zus zgloszenie --rodzaj {rodzaj} --umowa {umowa.id}; po złożeniu pliku z "
                f"programu odnotuj `zlozenia dodaj --kanal inny --rodzaj {rodzaj} --identyfikator {identyfikator} "
                "--plik-zlozony <ścieżka z dane/eksport/> --zlozono <data>`; złożone poza programem bez pliku: "
                f"`zlozenia dodaj --kanal inny --rodzaj {rodzaj} --identyfikator {identyfikator} --zlozono <data>`.",
            )
        )
    return tuple(wynik)


def opis_zgloszenia(wynik: PlikZgloszeniaKedu) -> str:
    """Tekst po zapisie zgłoszenia: ten sam dla konsoli, okna i strony. Bez PESEL-u i nazwiska."""
    linie = [f"{wynik.rodzaj} (KEDU 5.7)"]
    if wynik.rodzaj in RODZAJE_ZGLOSZENIA_OSOBY:
        linie.append(ZDANIE_BRAKI_ZUA)
    if wynik.kod_tytulu:
        linie.append(f"kod tytułu {_kod_z_spacjami(wynik.kod_tytulu)}")
    linie.append(f"data: {wynik.data.isoformat()}")
    if wynik.termin is not None:
        linie.append(
            f"termin zgłoszenia: {wynik.termin.isoformat()}"
            + (" (termin minął)" if wynik.po_terminie else "")
        )
    linie.extend(
        (
            f"Zapisano: {wynik.sciezka}",
            f"SHA-256: {wynik.sha256}",
            ZDANIE_IMPORT_EPLATNIKA,
            "Po wysłaniu odnotuj złożenie: `zlozenia dodaj --kanal inny --rodzaj "
            f"{wynik.rodzaj} --identyfikator {wynik.identyfikator} --zlozono <data> --plik-zlozony {wynik.sciezka}`.",
        )
    )
    return "\n".join(linie)
