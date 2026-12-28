"""Kod QR przelewu dla zobowiązań kroku 6 (Płatności): PIT-36L, VAT i
zaliczka CIT na mikrorachunek podatkowy, zaliczka PIT-4 płatnika na mikrorachunek,
składka zdrowotna i składki DRA na rachunek składkowy ZUS. Składek społecznych
właściciela kod nie obejmuje (`TEKST_SKLADKI_SPOLECZNE_BEZ_KODU`).

Zobowiązanie bierze z `uslugi.rozliczenie.zobowiazania_miesiaca` — tego
samego źródła, z którego korzysta ekran kroku 6 w oknie i na stronie, więc
kod kieruje przelew DOKŁADNIE na kwotę „do zapłaty” z tego ekranu
(należność minus zarejestrowane wpłaty), nigdy na drugą, niezależnie
liczoną. Format kodu i obraz PNG pochodzą z
`eliczydlo.podatki.przelew_qr` (standard ZBP 2D).

Plik ląduje w `20_BIEZACE/<rok>/przelewy/` — tej samej szufladzie, w którą
trafiają potwierdzenia przelewów przypinane do wpłat. Kod QR NIE jest
poleceniem przelewu: to dane do przepisania jednym zeskanowaniem; przelew
zatwierdza właściciel w banku, a fakt wpłaty rejestruje `podatki wplata
dodaj` tak jak dziś."""

from __future__ import annotations

import calendar
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.bledy import BladProgramuError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import przelew_qr as format_qr
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "KodPrzelewu",
    "generuj",
    "opis_wyniku",
    "powody_braku_kodu",
    "sciezka_pliku",
]

#: Okres to wyłącznie RRRR-MM: `zobowiazania_miesiaca` rozbiera go na rok i
#: miesiąc, a komunikat odmowy obiecuje jeden format.
_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

#: Zdanie pod wynikiem w konsoli, oknie i na stronie.
ZDANIE_ZATWIERDZENIA = (
    "Kod odczyta aplikacja banku (standard ZBP 2D) i wypełni przelew: "
    "sprawdź kwotę i odbiorcę na ekranie banku, zanim zatwierdzisz "
    "przelew, a po jego zaksięgowaniu zarejestruj wpłatę poleceniem "
    "`podatki wplata dodaj`."
)

#: Składki społeczne właściciela nie mają kodu: program nie ma ustalonego
#: tytułu przelewu dla tej wpłaty na rachunek składkowy i go nie zgaduje.
#: Zdanie jest odmową w `generuj` i powodem w oknie oraz na stronie.
TEKST_SKLADKI_SPOLECZNE_BEZ_KODU = (
    "Składki społeczne właściciela nie mają kodu QR: program nie ma ustalonego "
    "tytułu przelewu dla tej wpłaty na rachunek składkowy, więc go nie zgaduje. "
    "Przelew wypełnij ręcznie według decyzji ZUS albo danych z PUE/eZUS."
)

#: Symbol formularza w tytule płatności kodu (pole 11, limit 32 znaków),
#: dla każdego rodzaju wpłaty, którego zobowiązanie umie wyliczyć
#: `uslugi.rozliczenie.zobowiazania_miesiaca`, poza zaliczką PIT: ta zależy od
#: formy opodatkowania i idzie przez `uslugi.podatki.symbol_zaliczki_pit`. VAT MIESIĘCZNY
#: idzie pod symbolem JPK-V7M z `podatki.mikrorachunek` (ten sam, co tytuł
#: kroku 6); VAT KWARTALNY idzie pod JPK-V7K, zob. `_tytul_kodu`. Zaliczka CIT
#: idzie pod symbolem zaliczki miesięcznej z wykazu (`CIT`), a nie pod
#: `CIT-8`, który to zeznanie roczne. Składka zdrowotna
#: idzie jako „DRA”, jak `symbol_formularza` pozycji składki: ZUS
#: księguje wpłatę po rachunku składkowym, tytuł jest opisowy. Zaliczka ryczałtu idzie pod symbolem PPE
#: (`mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU`), a kwartalna z okresem RRKk, zob. `_tytul_kodu`.
_SYMBOLE_RODZAJOW = {
    wplaty.RODZAJ_VAT: podatki_mikrorachunek.SYMBOL_VAT_MIESIECZNY,
    wplaty.RODZAJ_ZALICZKA_CIT: podatki_mikrorachunek.SYMBOL_ZALICZKA_CIT,
    wplaty.RODZAJ_SKLADKA_ZDROWOTNA: "DRA",
    wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA: "DRA",
    wplaty.RODZAJ_ZALICZKA_PIT4: podatki_mikrorachunek.SYMBOL_PIT4R,
    wplaty.RODZAJ_ZALICZKA_PIT8AR: podatki_mikrorachunek.SYMBOL_PIT8AR,
    wplaty.RODZAJ_ZALICZKA_RYCZALTU: podatki_mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU,
}


@dataclass(frozen=True)
class KodPrzelewu:
    """Wynik `generuj`: zapisany plik PNG, jego SHA-256 i dane, które
    trafiły do kodu — te same, które ekran kroku 6 pokazuje jako pozycję."""

    okres: str
    rodzaj: str
    #: Nazwa pozycji kroku 6 („PIT-36L”, „Składka zdrowotna”, „VAT”,
    #: „Zaliczka CIT”).
    nazwa: str
    #: Nazwa odbiorcy wpisana DO KODU — ucięta do 20 znaków rekomendacji.
    odbiorca: str
    #: Rachunek odbiorcy: 26 cyfr NRB (mikrorachunek podatkowy albo
    #: rachunek składkowy ZUS z configu).
    rachunek: str
    #: Tytuł płatności wpisany do kodu (do 32 znaków).
    tytul: str
    #: Kwota „do zapłaty” z kroku 6 — należność minus zarejestrowane wpłaty.
    kwota: Decimal
    #: Ciąg zakodowany w obrazie (§2.3 rekomendacji).
    lancuch: str
    sciezka: Path
    sha256: str
    #: Ostrzeżenie o numerze rachunku składkowego, gdy ostatnie 10 cyfr
    #: różni się od NIP płatnika (puste, gdy nie ma uwag — patrz
    #: `_ostrzezenie_rachunku`).
    ostrzezenie: str


@dataclass(frozen=True)
class _Przygotowany:
    """Wszystko, co kod niesie, policzone i sprawdzone PRZED zapisem pliku."""

    nazwa: str
    odbiorca: str
    rachunek: str
    tytul: str
    kwota: Decimal
    lancuch: str
    ostrzezenie: str


def sciezka_pliku(cfg: Konfiguracja, okres: str, rodzaj: str) -> Path:
    """Miejsce pliku: `20_BIEZACE/<rok>/przelewy/<okres>-qr-przelew-
    <rodzaj>.png` — szuflada potwierdzeń przelewów roku, jedna na dysku,
    niezależnie od powłoki, która plik wygenerowała."""
    return (
        cfg.sciezka("biezace")
        / okres[:4]
        / "przelewy"
        / f"{okres}-qr-przelew-{rodzaj}.png"
    )


#: Rodzaje, które idą na rachunek składkowy ZUS (nie na mikrorachunek urzędu).
_RODZAJE_NA_RACHUNEK_SKLADKOWY = (wplaty.RODZAJ_SKLADKA_ZDROWOTNA, wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)


def _pozycja(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    rodzaj: str,
    *,
    dzisiaj: date | None,
) -> uslugi_rozliczenie.ZobowiazanieDoZaplaty:
    """Pozycja kroku 6 dla `rodzaj` — odmowa, gdy podmiot w tym okresie
    takiego zobowiązania nie ma (zaliczka CIT na KPiR, składka zdrowotna
    w spółce, PIT w spółce, zaliczka PIT-4 albo DRA spółki bez zatwierdzonej listy płac).
    Zobowiązania płatnika mają tu tę samą drogę co pozostałe: kwota, termin i odbiorca
    pochodzą z `zobowiazania_miesiaca`, nie z osobnego liczenia."""
    pozycje = uslugi_rozliczenie.zobowiazania_miesiaca(
        cfg, conn, okres, dzisiaj=dzisiaj
    ).pozycje
    for pozycja in pozycje:
        if pozycja.rodzaj == rodzaj:
            return pozycja
    raise PodatkiError(
        f"Zobowiązanie rodzaju „{rodzaj}” nie istnieje za {okres}: kroku 6 "
        f"tego podmiotu mają rodzaje "
        f"{', '.join(sorted(p.rodzaj for p in pozycje))}.",
        kod="przelew_qr.brak_pozycji",
    )


def _rachunek_odbiorcy(
    cfg: Konfiguracja, rodzaj: str, rachunek_pozycji: str
) -> str:
    """Rachunek, na który kod kieruje przelew: pozycja kroku 6 niesie
    mikrorachunek podatkowy (PIT, VAT, CIT), ale składka zdrowotna idzie
    na rachunek składkowy ZUS, nadany płatnikowi indywidualnie — program
    go nie wyliczy i bierze go z config.toml [zus], którego właściwość
    sama odmawia (`KonfiguracjaError`), gdy właściciel go jeszcze nie
    wpisał."""
    if rodzaj not in _RODZAJE_NA_RACHUNEK_SKLADKOWY:
        if not rachunek_pozycji:
            raise PodatkiError(
                "Mikrorachunek podatkowy nie da się złożyć z NIP "
                f"{cfg.firma_nip} — popraw NIP w config.toml [firma], "
                "zanim kod QR powstanie (numer wyliczony błędnie jest "
                "gorszy niż puste pole).",
                kod="przelew_qr.brak_rachunku",
            )
        return rachunek_pozycji
    return cfg.zus_rachunek_skladkowy


def _tytul_kodu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, rodzaj: str, symbol: str
) -> str:
    """Tytuł pola 11 w tym samym układzie co krok 6 i Płatności (`symbol RRMMM / NIP nip`
    albo `symbol RRKk / NIP nip`, rozporządzenie MF z 8.04.2026, Dz.U. 2026 poz. 537,
    pole 11: okres bez znaków rozdzielających). Kwartalnik płaci VAT jedną wpłatą za
    kwartał (art. 103 ust. 2 ustawy o VAT), więc kod za ostatni miesiąc kwartału niesie
    symbol JPK-V7K i okres RRKk; bez tego urząd księgowałby wpłatę pod JPK-V7M na inne
    zobowiązanie. Składanie tytułu jest w `podatki.mikrorachunek.tytul_przelewu`, nie tutaj."""
    if rodzaj == wplaty.RODZAJ_ZALICZKA_CIT:
        # Ten sam tytuł co krok 6 spółki (`uslugi.rozliczenie.tytul_zaliczki_cit`): kwartalna kartoteka niesie RRKk.
        return uslugi_rozliczenie.tytul_zaliczki_cit(cfg, conn, okres)
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    if rodzaj == wplaty.RODZAJ_VAT and (
        podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia) is True
    ):
        return podatki_mikrorachunek.tytul_przelewu(
            podatki_mikrorachunek.SYMBOL_VAT_KWARTALNY,
            rok=rok,
            kwartal=(miesiac - 1) // 3 + 1,
            nip=cfg.firma_nip,
        )
    if rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU and uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=okres):
        # Wpłata kwartalna ryczałtu niesie okres RRKk za kwartał tego miesiąca, tak jak VAT kwartalny.
        return podatki_mikrorachunek.tytul_przelewu(
            symbol, rok=rok, kwartal=(miesiac - 1) // 3 + 1, nip=cfg.firma_nip
        )
    if rodzaj == wplaty.RODZAJ_ZALICZKA_PIT:
        return uslugi_podatki.tytul_zaliczki_pit(cfg, conn, okres, cfg.firma_nip)
    return podatki_mikrorachunek.tytul_przelewu(
        symbol, rok=rok, miesiac=miesiac, nip=cfg.firma_nip
    )


def _ostrzezenie_rachunku(rachunek_nrb: str, nip: str, rodzaj: str) -> str:
    """Ostrzeżenie (NIE odmowa) o numerze rachunku składkowego, którego
    ostatnie 10 cyfr różni się od NIP płatnika: ZUS nie publikuje wzoru
    NRS, a u źródeł opisujących numer ostatnie 10 cyfr to NIP płatnika
    albo numer konta, więc rozbieżność może być i błędem przepisania,
    i poprawnym zapisem — rozstrzygnąć może tylko właściciel wobec
    PUE/eZUS. Dotyczy składek idących na rachunek składkowy ZUS (zdrowotna i DRA płatnika); mikrorachunek podatkowy wylicza
    program z NIP-u sam)."""
    if rodzaj not in _RODZAJE_NA_RACHUNEK_SKLADKOWY or rachunek_nrb[-10:] == nip:
        return ""
    return (
        f"Uwaga: ostatnie 10 cyfr numeru rachunku ({rachunek_nrb[-10:]}) "
        f"różni się od NIP {nip} — sprawdź numer rachunku składkowego w "
        "PUE/eZUS, bo zwykle kończy się on NIP-em płatnika."
    )


def _odbiorca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    pierwszy_dzien_okresu: date,
    ostatni_dzien_okresu: date,
    dzien_wytworzenia: date,
) -> str:
    """Nazwa odbiorcy do kodu: ZUS dla składki zdrowotnej, urząd skarbowy
    (warstwa maszynowa rozstrzygnięcia) dla mikrorachunku."""
    if rodzaj in _RODZAJE_NA_RACHUNEK_SKLADKOWY:
        return uslugi_podatki.ODBIORCA_ZUS
    odbiorca, komunikat = uslugi_podatki.rozstrzygnij_odbiorce_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=dzien_wytworzenia,
    )
    if odbiorca is None:
        raise PodatkiError(
            f"Odbiorcy przelewu nie da się ustalić: {komunikat}",
            kod="przelew_qr.brak_odbiorcy",
        )
    return odbiorca


def _sprawdz_zlecenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, rodzaj: str
) -> str:
    """Odmowy, które nie czytają pozycji kroku 6: rodzaj, format okresu, profil
    PIT i VAT, którego okres nie ma. Zwraca symbol formularza do tytułu."""
    if rodzaj == wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA:
        raise PodatkiError(TEKST_SKLADKI_SPOLECZNE_BEZ_KODU, kod="przelew_qr.skladki_spoleczne")
    if rodzaj != wplaty.RODZAJ_ZALICZKA_PIT and rodzaj not in _SYMBOLE_RODZAJOW:
        raise PodatkiError(
            f"Rodzaj „{rodzaj}” jest nieznany. Dopuszczalne: "
            + ", ".join(sorted((wplaty.RODZAJ_ZALICZKA_PIT, *_SYMBOLE_RODZAJOW)))
            + ".",
            kod="przelew_qr.rodzaj",
        )
    if not _OKRES.fullmatch(okres):
        raise PodatkiError(
            f"Okres „{okres}” nie ma formatu RRRR-MM.",
            kod="przelew_qr.okres",
        )
    symbol = (
        uslugi_podatki.symbol_zaliczki_pit(cfg, conn, okres)
        if rodzaj == wplaty.RODZAJ_ZALICZKA_PIT
        else _SYMBOLE_RODZAJOW[rodzaj]
    )

    if (
        rodzaj == wplaty.RODZAJ_VAT
        and podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False
    ):
        raise PodatkiError(
            f"{uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg)} Za {okres} nie ma czego "
            "przelewać — kod QR nie powstanie.",
            kod="przelew_qr.vat_nie_dotyczy",
        )
    return symbol


def _przygotuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    symbol: str,
    pozycja: uslugi_rozliczenie.ZobowiazanieDoZaplaty,
    *,
    dzisiaj: date | None,
) -> _Przygotowany:
    """Reszta odmów, tych które czytają kwotę, rachunek, odbiorcę i tytuł, oraz
    składają ciąg kodu. `generuj` zapisuje plik dopiero po tym kroku, a okno i
    strona pytają o powód przez `powody_braku_kodu` tą samą drogą, bez zapisu."""
    rodzaj = pozycja.rodzaj
    # Reszta po wpłatach liczy usługa (`ZobowiazanieDoZaplaty.pozostalo`), tą samą liczbą co kolumna na ekranie.
    do_zaplaty = pozycja.pozostalo
    if do_zaplaty is None:
        # Powód z pozycji, nie zgadywany: każda odmowa (PIT, składka, DRA, CIT, VAT bez
        # profilu) niesie własny tekst, a komunikat ma mówić to, co faktycznie zawiodło.
        raise PodatkiError(
            f"Kwoty zobowiązania za {okres} nie da się policzyć. "
            f"{pozycja.powod_braku_kwoty} Kod QR bez kwoty nie powstanie.",
            kod="przelew_qr.kwota_nieznana",
        )
    if pozycja.kwota is not None and pozycja.kwota <= 0:
        # Zerowa zaliczka albo nadwyżka VAT: wpłat mogło nie być wcale, więc zdanie o wyrównaniu wpłatami byłoby nieprawdą.
        raise PodatkiError(
            f"W pozycji „{pozycja.nazwa}” za {okres} nie ma kwoty do zapłaty, więc kod QR nie powstanie.",
            kod="przelew_qr.nic_do_zaplaty",
        )
    if do_zaplaty <= 0:
        raise PodatkiError(
            f"Zobowiązanie „{pozycja.nazwa}” za {okres} jest wyrównane: "
            "po zarejestrowanych wpłatach nic nie zostało do zapłaty, "
            "kod QR nie powstanie.",
            kod="przelew_qr.nic_do_zaplaty",
        )

    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rachunek_nrb = format_qr.normalizuj_rachunek(
        _rachunek_odbiorcy(cfg, rodzaj, pozycja.rachunek)
    )
    ostrzezenie = _ostrzezenie_rachunku(rachunek_nrb, cfg.firma_nip, rodzaj)
    odbiorca = _odbiorca(
        cfg,
        conn,
        rodzaj=rodzaj,
        pierwszy_dzien_okresu=podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia),
        ostatni_dzien_okresu=date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]),
        dzien_wytworzenia=dzisiaj if dzisiaj is not None else date.today(),
    )
    tytul = _tytul_kodu(cfg, conn, okres, rodzaj, symbol)
    lancuch = format_qr.lancuch(
        rachunek=rachunek_nrb,
        kwota=do_zaplaty,
        nazwa_odbiorcy=odbiorca,
        tytul=tytul,
    )
    return _Przygotowany(
        nazwa=pozycja.nazwa,
        odbiorca=format_qr.nazwa_do_kodu(odbiorca),
        rachunek=rachunek_nrb,
        tytul=tytul,
        kwota=do_zaplaty,
        lancuch=lancuch,
        ostrzezenie=ostrzezenie,
    )


def generuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    rodzaj: str,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> KodPrzelewu:
    """Kod QR przelewu (PNG, standard ZBP 2D) dla zobowiązania `rodzaj`
    za `okres` ('RRRR-MM'), zapisany pod `sciezka_pliku` i wpisany do
    dziennika zdarzeń.

    Odmowy zanim cokolwiek powstanie: `PodatkiError` (składka społeczna
    właściciela, która kodu nie ma, rodzaj spoza listy kroku 6, zaliczka
    PIT bez profilu na ten miesiąc albo przy formie bez zaliczki PIT,
    zobowiązanie, którego ten podmiot w tym okresie nie ma, kwota nieznana,
    kwota wyrównana wpłatami, NIP zbyt zepsuty na mikrorachunek, odbiorca
    nieustalony, rachunek o złej sumie kontrolnej) i `KonfiguracjaError`
    dla nieustawionego rachunku składkowego ZUS (tylko ta pozycja go czyta).
    Ten sam zestaw odmów, z tym samym tekstem, daje `powody_braku_kodu`
    dla okna i strony. Ostrożne ostrzeżenie (nie odmowa) — o NRS, którego
    ostatnie 10 cyfr różni się od NIP — wraca w `KodPrzelewu.ostrzezenie`.
    Kontekst jest wymagany, bo zapis zostawia wpis `qr_przelew_zapisany`
    w dzienniku zdarzeń: plik na dysku jest dowodem, wpis mówi, kiedy i po
    co go zapisano.
    `dzisiaj` jest `data_wytworzenia` dla reguły dwupoziomowej art. 18/18a
    Ordynacji (odbiorca urzędu) — testy podają własny, żeby wynik był
    porównywalny."""
    symbol = _sprawdz_zlecenie(cfg, conn, okres, rodzaj)
    pozycja = _pozycja(cfg, conn, okres, rodzaj, dzisiaj=dzisiaj)
    przygotowany = _przygotuj(cfg, conn, okres, symbol, pozycja, dzisiaj=dzisiaj)
    zawartosc = format_qr.png(przygotowany.lancuch)
    sciezka = sciezka_pliku(cfg, okres, rodzaj)
    skrot = hashlib.sha256(zawartosc).hexdigest()

    with operacja(conn, kontekst):
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="qr_przelew_zapisany",
                encja="przelew",
                sciezka=sciezka,
                bajty=zawartosc,
                dane_po={
                    "okres": okres,
                    "rodzaj": rodzaj,
                    "kwota": str(przygotowany.kwota),
                    "odbiorca": przygotowany.odbiorca,
                    "rachunek": przygotowany.rachunek,
                    "tytul": przygotowany.tytul,
                    "sciezka": str(sciezka),
                    "sha256": skrot,
                    "ostrzezenie": przygotowany.ostrzezenie,
                },
            )
    return KodPrzelewu(
        okres=okres,
        rodzaj=rodzaj,
        nazwa=przygotowany.nazwa,
        odbiorca=przygotowany.odbiorca,
        rachunek=przygotowany.rachunek,
        tytul=przygotowany.tytul,
        kwota=przygotowany.kwota,
        lancuch=przygotowany.lancuch,
        sciezka=sciezka,
        sha256=skrot,
        ostrzezenie=przygotowany.ostrzezenie,
    )


def _powod_braku_kodu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    pozycja: uslugi_rozliczenie.ZobowiazanieDoZaplaty,
    *,
    dzisiaj: date | None,
) -> str:
    """Odmowa `generuj` dla jednej pozycji, bez zapisu: ta sama ścieżka co zapis,
    więc powód i odmowa nie mogą się rozjechać. Pusty tekst znaczy, że kod powstanie."""
    try:
        symbol = _sprawdz_zlecenie(cfg, conn, okres, pozycja.rodzaj)
        _przygotuj(cfg, conn, okres, symbol, pozycja, dzisiaj=dzisiaj)
    except BladProgramuError as blad:
        return str(blad)
    return ""


def powody_braku_kodu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    platnosci: uslugi_rozliczenie.PlatnosciMiesiaca,
    *,
    dzisiaj: date | None = None,
) -> dict[str, str]:
    """Rodzaj pozycji kroku 6 → powód, dla którego przy niej nie ma kodu QR
    (pusty tekst, gdy kod powstanie). Okno i strona pokazują przycisk tylko
    przy pustym powodzie, a w przeciwnym razie ten tekst zamiast przycisku.
    Tylko odczyt: plik i wpis w dzienniku powstają dopiero w `generuj`."""
    return {
        pozycja.rodzaj: _powod_braku_kodu(cfg, conn, platnosci.okres, pozycja, dzisiaj=dzisiaj)
        for pozycja in platnosci.pozycje
    }


def opis_wyniku(wynik: KodPrzelewu) -> str:
    """Tekst po zapisie, ten sam dla konsoli, okna i strony (bez
    końcowego znaku nowej linii)."""
    linie = [
        f"Kod QR przelewu za {wynik.okres} ({wynik.nazwa}, "
        f"{formatuj_kwote(wynik.kwota)} zł).",
        f"Odbiorca: {wynik.odbiorca}, rachunek {wynik.rachunek}.",
        f"Tytuł: {wynik.tytul}.",
        f"Zapisano: {wynik.sciezka}",
        f"SHA-256: {wynik.sha256}",
    ]
    if wynik.ostrzezenie:
        linie.append(wynik.ostrzezenie)
    linie.append(ZDANIE_ZATWIERDZENIA)
    return "\n".join(linie)
