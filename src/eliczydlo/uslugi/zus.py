"""Usługa pliku KEDU z deklaracją ZUS DRA.

Jedna funkcja dla trzech powłok: dziś woła ją CLI `zus dra-kedu`; okno i
strona (ścieżka F-D) mają wołać `dra_kedu` tak samo. Program tworzy plik i niczego nie wysyła: import do ePłatnika
i wysyłkę robi właściciel. Przyjęcie pliku KEDU 5.7 przez ePłatnik nie
jest jeszcze sprawdzone na prawdziwym imporcie."""

from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo import __version__
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.pliki import oznacz_plik_nieaktualny
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.podatki import deklaracja, rejestr_regul
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.okres_dzialalnosci import sprawdz_okres_w_zakresie_dzialalnosci
from eliczydlo.zus import kedu
from eliczydlo.zus.kedu import DaneDRA

SYMBOL_PROGRAMU = "eliczydlo"

#: Kanał i rodzaj wpisu rejestru złożeń dla zaimportowanego pliku DRA —
#: te same, które właściciel podaje w CLI `zlozenia dodaj --kanal zus_dra
# --rodzaj "ZUS DRA" --plik-zlozony …`.
KANAL_ZLOZENIA = "zus_dra"
RODZAJ_ZLOZENIA = "ZUS DRA"

#: Zdanie pod wynikiem i pod odmową w konsoli, oknie i na stronie.
ZDANIE_IMPORT_EPLATNIKA = (
    "Program pliku nie wysyła: import do ePłatnika i wysyłkę robi "
    "właściciel. Przyjęcie KEDU 5.7 przez ePłatnik nie jest jeszcze sprawdzone."
)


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
    #: Cała kwota do zapłaty z IX.02 DRA: składka zdrowotna plus składki
    #: społeczne i FP/FS, jeśli miesiąc je niesie. Równa `skladka` przy
    #: zbiegu tytułów i uldze na start.
    do_zaplaty: Decimal = Decimal("0.00")
    #: Sześć cyfr bez spacji (np. '051000'), z okresu ubezpieczenia płatnika.
    kod_tytulu: str = ""


def sciezka_pliku(cfg: Konfiguracja, okres: str) -> Path:
    """Miejsce pliku DRA za `okres`; okres spoza RRRR-MM to odmowa, zanim
    trafi do ścieżki (strona podaje go z formularza)."""
    kedu.sprawdz_okres(okres)
    return cfg.sciezka("biezace") / okres[:4] / "zus" / f"{okres}-dra-01-kedu.xml"


def regula_dra_terminu(cfg: Konfiguracja) -> tuple[int, str]:
    """Reguła DNIA deklaracji rozliczeniowej podmiotu: (15, …) dla płatnika
    z osobowością prawną, (20, …) dla pozostałych — art. 47 ust. 1 pkt 3
    i pkt 4 ustawy o systemie ubezpieczeń społecznych (t.j. Dz.U. 2026
    poz. 1474, sprawdzone w ELI; tekst jednolity poz. 199 wygasł
    8.11.2026), komentarz przy stałych w `terminarz.model`.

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


def dra_kedu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, dzis: date
) -> PlikDraKedu:
    """Plik KEDU 5.7 z deklaracją ZUS DRA nr 01 za `okres` ('RRRR-MM'),
    zwalidowany XSD przed zapisem (AGENTS.md, reguła twarda 8).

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

    Odmawia bez zapisu pliku: format okresu i kwiecień
    (`zus.brak_wzoru_kedu`), okres przed startem działalności
    (`KonfiguracjaError`), brak reguł na okres
    (`podatki.brak_reguly` z nazwą reguły), brak danych płatnika
    (`zus.dra_kedu`, `KonfiguracjaError`, `podatki.brak_okresu_ubezpieczenia`),
    kod tytułu poza zakresem generatora
    (`podatki.zakres_skladek_nieobslugiwany`), osoby zgłaszane przez
    płatnika w tym miesiącu (`zus.dra_kedu_osoby` — deklaracja
    właściciela nie opisuje obowiązków wobec nich, a DRA i RCA płatnika
    oraz tor JDG z pracownikami nie są jeszcze w programie), niezgodność
    z XSD. Po odmowie wcześniejszy plik tego okresu dostaje
    nazwę `….nieaktualny`, żeby stare kwoty nie leżały pod nazwą bieżącej
    deklaracji.

    Plik złożony (wiersz `zlozenie` z kanałem `zus_dra`, okresem i
    `sha256_pliku`) jest nietykalny: gdy nowe kwoty dałyby inne bajty,
    odmowa („korekty poza zakresem”), a złożony plik zostaje pod swoją
    nazwą. Wcześniejszy `….nieaktualny` nie jest nadpisywany (kolejny dostaje
    `.2`, `.3`, …). Strata w miesiącu poprzedzającym: w XI dochód 0,00,
    podstawa minimalna, składka minimalna (`kedu.dochod_do_bloku_xi`, FAQ
    ZUS); `PlikDraKedu.dochod_podstawy` zostaje faktyczny, ujemny."""
    kedu.sprawdz_okres(okres)
    uslugi_kpir.wymagaj_kpir(cfg)
    sciezka = sciezka_pliku(cfg, okres)
    try:
        # Wewnątrz try: odmowa przechodzi przez tę samą ścieżkę co każda
        # inna, więc wcześniejszy plik tego okresu schodzi na nazwę
        # `….nieaktualny` (komentarz niżej) i nie zostaje pod nazwą
        # bieżącej deklaracji.
        if place_kartoteka.czy_platnik_skladek(conn, okres):
            raise NieprawidloweDaneError(
                f"Kartoteka płacowa ma osoby zgłaszane przez płatnika w miesiącu "
                f"{okres}, a ten generator buduje wyłącznie deklarację "
                "właściciela z tytułu 05 10/05 12 (i zbiegu). Jedna deklaracja "
                "opisałaby tylko jego, choć obowiązek raportowy obejmuje też te "
                "osoby (art. 46 i 47 ustawy o systemie ubezpieczeń społecznych). "
                "DRA i RCA płatnika oraz tor JDG z pracownikami nie są jeszcze "
                "w programie, więc DRA za ten miesiąc nie powstanie.",
                kod="zus.dra_kedu_osoby",
            )
        return _dra_kedu_zapisz(cfg, conn, okres, dzis, sciezka)
    except BaseException as e:
        if _plik_jest_zlozony(conn, okres, sciezka):
            raise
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
        raise


def _skroty_zlozone(conn: sqlite3.Connection, okres: str) -> set[str]:
    return {
        z.sha256_pliku
        for z in uslugi_zlozenia.lista(conn, kanal="zus_dra", okres=okres)
        if z.sha256_pliku
    }


def _plik_jest_zlozony(conn: sqlite3.Connection, okres: str, sciezka: Path) -> bool:
    """Plik na dysku ma skrót zapisany w rejestrze złożeń dla tego okresu."""
    skroty = _skroty_zlozone(conn, okres)
    if not skroty or not sciezka.is_file():
        return False
    with sciezka.open("rb") as strumien:
        return hashlib.file_digest(strumien, "sha256").hexdigest() in skroty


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


def _dra_kedu_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    dzis: date,
    sciezka: Path,
) -> PlikDraKedu:
    sprawdz_okres_w_zakresie_dzialalnosci(cfg, okres)
    pierwszy_dzien = date(int(okres[:4]), int(okres[5:7]), 1)
    # Reguły przed modułem stawek: brak przepisów na okres ma wyjść jako
    # `podatki.brak_reguly` z nazwą reguły, nie jako brak pliku stawek.
    podstawa_minimalna = rejestr_regul.wartosc(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, pierwszy_dzien
    )

    imie = cfg.podatnik_imie.strip()
    nazwisko = cfg.podatnik_nazwisko.strip()
    if not imie or not nazwisko:
        raise NieprawidloweDaneError(
            "config.toml [podatnik] imie i nazwisko muszą być wypełnione — "
            "DRA identyfikuje płatnika nazwiskiem i imieniem.", kod="zus.dra_kedu"
        )
    try:
        data_urodzenia = date.fromisoformat(str(cfg.podatnik_data_urodzenia))
    except ValueError:
        # Bez wartości w komunikacie: to dana osobowa, a komunikat idzie na stronę.
        raise KonfiguracjaError(
            "config.toml [podatnik] data_urodzenia: zły format RRRR-MM-DD.", kod="konfiguracja.podatnik_data_urodzenia_format"
        ) from None
    platnik = _platnik(conn)
    if not platnik.pesel:
        raise NieprawidloweDaneError("Brak PESEL płatnika w kartotece ubezpieczonych.", kod="zus.dra_kedu")
    kedu.sprawdz_pesel(platnik.pesel, data_urodzenia)
    # Tryb składek z kartoteki: jeden rozsądek dla DRA, PIT i okna — kod
    # tytułu okresu rozstrzyga, czy DRA ma same zdrowotne (zbieg z etatem
    # 05 10/05 12 z zakresem wyłącznie zdrowotnym, ulga na start 05 40),
    # czy pełne społeczne (pełny ZUS 05 10/05 12 z podstawą, preferencyjna
    # 05 70/05 72, Mały ZUS Plus 05 90/05 92). Brak okresu i 05 11
    # (współpracujący) odmawiają w środku, zanim cokolwiek trafi do pliku.
    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, okres)
    wynik = deklaracja.skladka_za_miesiac_wg_profilu(
        conn, okres, skladki_spoleczne=tryb.odliczenie_pit
    )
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

    dane = DaneDRA(
        okres=okres,
        nip=cfg.firma_nip,
        regon=cfg.firma_regon,
        pesel=platnik.pesel,
        nazwisko=nazwisko,
        imie=imie,
        data_urodzenia=data_urodzenia,
        kod_tytulu=tryb.kod_tytulu,
        forma=wynik.forma,
        # Strata nie jest zerowana: `kedu` odmówi z nazwaną stratą, bo
        # Załącznik 1 nie mówi, jak ją wpisać w XI.
        dochod_podstawy=wynik.dochod_podstawy,
        podstawa=podstawa,
        skladka=wynik.skladka,
        fp_fs=tryb.fp_fs,
        # Składki społeczne i podstawy bloku X — pełny ZUS (05 10/05 12
        # bez zbiegu, 05 70/05 72, 05 90/05 92) daje kwoty niezerowe;
        # przy zbiegu i uldze na start tryb ma je zerowe i te same
        # defaults generatora wystarczają.
        podstawa_spol=tryb.podstawa,
        podstawa_chorobowej_spol=tryb.podstawa_chorobowej,
        emerytalne=tryb.emerytalne,
        rentowe=tryb.rentowe,
        chorobowe=tryb.chorobowe,
        wypadkowe=tryb.wypadkowe,
        data_wypelnienia=dzis,
        producent=cfg.zus_producent_programu,
        symbol=SYMBOL_PROGRAMU,
        wersja=__version__,
    )
    xml = kedu.buduj_xml(dane, katalog_xsd=cfg.sciezka("xsd"))
    skrot = hashlib.sha256(xml).hexdigest()
    zlozone = _skroty_zlozone(conn, okres)
    if zlozone and skrot not in zlozone:
        raise NieprawidloweDaneError(
            f"DRA za {okres} jest już złożona (rejestr złożeń ma jej SHA-256), a "
            "z obecnych danych wychodzi inny plik. Korekty DRA (numer 02 i "
            "dalej) są poza zakresem generatora; plik złożony zostaje bez zmian.", kod="zus.dra_kedu"
        )

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    try:
        tymczasowy.write_bytes(xml)
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise
    return PlikDraKedu(
        okres=okres,
        sciezka=sciezka,
        sha256=skrot,
        xml=xml,
        forma=wynik.forma,
        dochod_podstawy=dane.dochod_podstawy,
        podstawa=podstawa,
        skladka=wynik.skladka,
        do_zaplaty=tryb.suma_do_zaplaty + wynik.skladka,
        kod_tytulu=tryb.kod_tytulu,
    )


def _kod_z_spacjami(kod: str) -> str:
    return f"{kod[:2]} {kod[2:4]} {kod[4:]}" if len(kod) == 6 else kod


def _wiersz_dochodu(dochod_podstawy: Decimal) -> str:
    if dochod_podstawy < 0:
        return (
            f"Strata miesiąca poprzedzającego: {-dochod_podstawy:.2f} zł — w bloku XI "
            f"dochód {kedu.dochod_do_bloku_xi(dochod_podstawy):.2f} zł (FAQ ZUS: przy "
            "stracie wykazuje się 0 zł)"
        )
    return f"Dochód miesiąca poprzedzającego: {dochod_podstawy:.2f} zł"


def opis_wyniku(wynik: PlikDraKedu) -> str:
    """Tekst po zapisie — ten sam dla konsoli, okna i strony."""
    return "\n".join(
        (
            f"ZUS DRA 01 za {wynik.okres} (KEDU 5.7), kod tytułu {_kod_z_spacjami(wynik.kod_tytulu)}, forma: {wynik.forma}",
            _wiersz_dochodu(wynik.dochod_podstawy),
            f"Podstawa składki zdrowotnej: {wynik.podstawa:.2f} zł",
            f"Do zapłaty (IX.02): {wynik.do_zaplaty:.2f} zł, w tym składka "
            f"zdrowotna {wynik.skladka:.2f} zł",
            f"Zapisano: {wynik.sciezka}",
            f"SHA-256: {wynik.sha256}",
            ZDANIE_IMPORT_EPLATNIKA,
        )
    )
