"""Kod QR przelewu dla zobowiązań kroku 6 (Płatności): PIT-36L, VAT i
zaliczka CIT na mikrorachunek podatkowy, składka zdrowotna na rachunek
składkowy ZUS.

Zobowiązanie bierze z `uslugi.rozliczenie.platnosci_miesiaca` — tego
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
from typing import Literal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import przelew_qr as format_qr
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "KodPrzelewu",
    "generuj",
    "opis_wyniku",
    "sciezka_pliku",
]

#: Okres to wyłącznie RRRR-MM: `platnosci_miesiaca` rozbiera go na rok i
#: miesiąc, a komunikat odmowy obiecuje jeden format.
_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

#: Zdanie pod wynikiem w konsoli, oknie i na stronie.
ZDANIE_ZATWIERDZENIA = (
    "Kod odczyta aplikacja banku (standard ZBP 2D) i wypełni przelew: "
    "sprawdź kwotę i odbiorcę na ekranie banku, zanim zatwierdzisz "
    "przelew, a po jego zaksięgowaniu zarejestruj wpłatę poleceniem "
    "`podatki wplata dodaj`."
)

#: Symbol formularza w tytule płatności kodu (pole 11, limit 32 znaków),
#: dla każdego rodzaju wpłaty, którego zobowiązanie umie wyliczyć
#: `uslugi.rozliczenie.platnosci_miesiaca`. VAT MIESIĘCZNY idzie pod symbolem
#: JPK-V7M z `podatki.mikrorachunek` (ten sam, co tytuł kroku 6); VAT KWARTALNY
#: idzie pod JPK-V7K, zob. `_tytul_kodu`. PIT-36L i CIT-8 to symbole bankowe z tych
#: samych tytułów kroku 6. Składka zdrowotna
#: idzie jako „DRA”, jak `symbol_formularza` pozycji składki: ZUS
#: księguje wpłatę po rachunku składkowym, tytuł jest opisowy.
_SYMBOLE_RODZAJOW = {
    wplaty.RODZAJ_ZALICZKA_PIT: "PIT-36L",
    wplaty.RODZAJ_VAT: podatki_mikrorachunek.SYMBOL_VAT_MIESIECZNY,
    wplaty.RODZAJ_ZALICZKA_CIT: "CIT-8",
    wplaty.RODZAJ_SKLADKA_ZDROWOTNA: "DRA",
    wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA: "DRA",
    wplaty.RODZAJ_ZALICZKA_PIT4: podatki_mikrorachunek.SYMBOL_PIT4R,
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


def _pozycja_skladek_platnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None,
) -> uslugi_rozliczenie.ZobowiazanieDoZaplaty:
    """Składki płatnika za DRA `okres`: należne IX.02 z list (ta sama suma co plik KEDU)
    minus wpłaty za okres. Gdy listy nie dają się zestawić, odmowa, bo kwota byłaby
    zgadywana."""
    try:
        nalezne = uslugi_zus.kwota_dra_do_zaplaty(
            cfg, conn, okres, dzisiaj if dzisiaj is not None else date.today()
        )
    except NieprawidloweDaneError as blad:
        raise PodatkiError(
            f"Składek płatnika za {okres} nie da się policzyć: {blad}",
            kod="przelew_qr.skladki_nieznane",
        ) from blad
    zaplacono = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, rok=int(okres[:4])
    ).get(okres, Decimal("0"))
    status: Literal["nieoplacone", "czesciowo", "oplacone"]
    if zaplacono <= 0:
        status = "nieoplacone"
    elif zaplacono < nalezne:
        status = "czesciowo"
    else:
        status = "oplacone"
    return uslugi_rozliczenie.ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        nazwa="Składki ZUS płatnika (DRA)",
        kwota_tekst=formatuj_kwote(nalezne),
        termin="",
        odbiorca=uslugi_podatki.ODBIORCA_ZUS,
        rachunek="",
        tytul_przelewu="",
        zaplacono_tekst=formatuj_kwote(zaplacono),
        status=status,
        kwota=nalezne,
        zaplacono=zaplacono,
    )


def _pozycja_zaliczek_pit4(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> uslugi_rozliczenie.ZobowiazanieDoZaplaty:
    """Zaliczki PIT płatnika za wypłaty `okres`: suma zaliczek z ZATWIERDZONYCH list tego
    miesiąca minus wpłaty rodzaju `zaliczka_pit4` za `okres`. Bez takiej listy kwota byłaby
    zgadywana, więc odmowa. Rachunek to mikrorachunek podatkowy płatnika (art. 42 ust. 1 PIT)."""
    nalezne = place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn).get(okres)
    if nalezne is None:
        raise PodatkiError(
            f"Za {okres} nie ma zatwierdzonej listy z zaliczką PIT-4 — kod QR nie powstanie.",
            kod="przelew_qr.zaliczka_pit4_brak",
        )
    try:
        rachunek = podatki_mikrorachunek.numer_z_odstepami(cfg.firma_nip)
    except NieprawidloweDaneError as blad:
        raise PodatkiError(
            f"Mikrorachunek nie da się złożyć z NIP {cfg.firma_nip}: {blad}",
            kod="przelew_qr.brak_rachunku",
        ) from blad
    zaplacono = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT4, rok=int(okres[:4])
    ).get(okres, Decimal("0"))
    status: Literal["nieoplacone", "czesciowo", "oplacone"]
    if zaplacono <= 0:
        status = "nieoplacone"
    elif zaplacono < nalezne:
        status = "czesciowo"
    else:
        status = "oplacone"
    return uslugi_rozliczenie.ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT4,
        nazwa="Zaliczki PIT-4",
        kwota_tekst=formatuj_kwote(nalezne),
        termin="",
        odbiorca="",
        rachunek=rachunek,
        tytul_przelewu="",
        zaplacono_tekst=formatuj_kwote(zaplacono),
        status=status,
        kwota=nalezne,
        zaplacono=zaplacono,
    )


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
    w spółce, PIT w spółce)."""
    pozycje = uslugi_rozliczenie.platnosci_miesiaca(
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
    return podatki_mikrorachunek.tytul_przelewu(
        symbol, rok=rok, miesiac=miesiac, nip=cfg.firma_nip
    )


def _ostrzezenie_rachunku(rachunek_nrb: str, nip: str, rodzaj: str) -> str:
    """Ostrzeżenie (NIE odmowa) o numerze rachunku składkowego, którego
    ostatnie 10 cyfr różni się od NIP płatnika: ZUS nie publikuje wzoru
    NRS, a u źródeł opisujących numer ostatnie 10 cyfr to NIP płatnika
    albo numer konta, więc rozbieżność może być i błędem przepisania,
    i poprawnym zapisem — rozstrzygnąć może tylko właściciel wobec
    PUE/eZUS. Dotyczy wyłącznie składki (mikrorachunek podatkowy wylicza
    program z NIP-u sam)."""
    if rodzaj != wplaty.RODZAJ_SKLADKA_ZDROWOTNA or rachunek_nrb[-10:] == nip:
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

    Odmowy zanim cokolwiek powstanie: `PodatkiError` (rodzaj spoza listy
    kroku 6, zobowiązanie, którego ten podmiot w tym okresie
    nie ma, kwota nieznana, kwota wyrównana wpłatami, NIP zbyt zepsuty
    na mikrorachunek, odbiorca nieustalony, rachunek o złej sumie
    kontrolnej) i `KonfiguracjaError` dla nieustawionego rachunku
    składkowego ZUS (tylko ta pozycja go czyta). Ostrożne ostrzeżenie
    (nie odmowa) — o NRS, którego ostatnie 10 cyfr różni się od NIP —
    wraca w `KodPrzelewu.ostrzezenie`. Kontekst jest wymagany, bo zapis
    zostawia wpis `qr_przelew_zapisany` w dzienniku zdarzeń: plik na
    dysku jest dowodem, wpis mówi, kiedy i po co go zapisano.
    `dzisiaj` jest `data_wytworzenia` dla reguły dwupoziomowej art. 18/18a
    Ordynacji (odbiorca urzędu) — testy podają własny, żeby wynik był
    porównywalny."""
    symbol = _SYMBOLE_RODZAJOW.get(rodzaj)
    if symbol is None:
        raise PodatkiError(
            f"Rodzaj „{rodzaj}” jest nieznany. Dopuszczalne: "
            + ", ".join(sorted(_SYMBOLE_RODZAJOW))
            + ".",
            kod="przelew_qr.rodzaj",
        )
    if not _OKRES.fullmatch(okres):
        raise PodatkiError(
            f"Okres „{okres}” nie ma formatu RRRR-MM.",
            kod="przelew_qr.okres",
        )

    if (
        rodzaj == wplaty.RODZAJ_VAT
        and podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False
    ):
        raise PodatkiError(
            f"{podatki_profil.TEKST_VAT_NIE_DOTYCZY} Za {okres} nie ma czego "
            "przelewać — kod QR nie powstanie.",
            kod="przelew_qr.vat_nie_dotyczy",
        )
    if rodzaj == wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA:
        pozycja = _pozycja_skladek_platnika(cfg, conn, okres, dzisiaj=dzisiaj)
    elif rodzaj == wplaty.RODZAJ_ZALICZKA_PIT4:
        pozycja = _pozycja_zaliczek_pit4(cfg, conn, okres)
    else:
        pozycja = _pozycja(cfg, conn, okres, rodzaj, dzisiaj=dzisiaj)
    if pozycja.kwota is None or pozycja.zaplacono is None:
        raise PodatkiError(
            f"Kwoty zobowiązania „{pozycja.nazwa}” za {okres} nie da się "
            "policzyć (brak stawek na ten rok albo profil podatkowy nie rozstrzyga "
            "metody JPK — uzupełnij kartotekę „Profile podatkowe”) — kod QR bez "
            "kwoty nie powstanie.",
            kod="przelew_qr.kwota_nieznana",
        )
    do_zaplaty = max(pozycja.kwota - pozycja.zaplacono, Decimal("0"))
    if do_zaplaty <= 0:
        raise PodatkiError(
            f"Zobowiązanie „{pozycja.nazwa}” za {okres} jest wyrównane "
            f"(należność {formatuj_kwote(pozycja.kwota)} zł, "
            f"zarejestrowane wpłaty {formatuj_kwote(pozycja.zaplacono)} "
            "zł) — kod QR nie powstanie, bo nic nie zostało do zapłaty.",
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
        pierwszy_dzien_okresu=date(rok, miesiac, 1),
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
    zawartosc = format_qr.png(lancuch)
    sciezka = sciezka_pliku(cfg, okres, rodzaj)
    odbiorca_w_kodzie = format_qr.nazwa_do_kodu(odbiorca)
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
                    "kwota": str(do_zaplaty),
                    "odbiorca": odbiorca_w_kodzie,
                    "rachunek": rachunek_nrb,
                    "tytul": tytul,
                    "sciezka": str(sciezka),
                    "sha256": skrot,
                    "ostrzezenie": ostrzezenie,
                },
            )
    return KodPrzelewu(
        okres=okres,
        rodzaj=rodzaj,
        nazwa=pozycja.nazwa,
        odbiorca=odbiorca_w_kodzie,
        rachunek=rachunek_nrb,
        tytul=tytul,
        kwota=do_zaplaty,
        lancuch=lancuch,
        sciezka=sciezka,
        sha256=skrot,
        ostrzezenie=ostrzezenie,
    )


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
