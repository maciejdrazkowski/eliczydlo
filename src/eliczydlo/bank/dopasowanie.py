"""Dopasowanie pozycji wyciągu do faktur.

Zasada nadrzędna zadania: **program proponuje, nie rozstrzyga**.
Automatyczny zapis do `wyciag_pozycja.faktura_sprzedazy_id` /
`faktura_zakupu_id` następuje WYŁĄCZNIE, gdy pewność dopasowania jest
`'pewne'`. Wszystko poniżej tego progu zostaje z FK `NULL` (co najwyżej
`pewnosc_dopasowania='niepewne'` jako informacja) i trafia na listę do
ręcznego przejrzenia (`dopasuj_wszystkie.do_przejrzenia`) — z
podpowiedzią najlepszego kandydata, ale bez automatycznego przypisania.

## Próg pewności — świadomie konserwatywny

Fałszywe automatyczne dopasowanie jest gorsze niż jego brak: raz
oznaczone jako dopasowane, znika z listy do przejrzenia i błąd (np.
przypisanie wpłaty do NIEWŁAŚCIWEJ faktury o identycznej kwocie) może
zostać zauważony dopiero przy rozbieżności rozrachunków miesiące
później. Dlatego `'pewne'` wymaga PODWÓJNEGO potwierdzenia jednocześnie
— nigdy jednego kryterium z osobna:

- **Sprzedaż** (wpłata od kontrahenta, `kwota > 0`): numer faktury
  (`FV/{rok}/{nr}` albo korekty `FK/{rok}/{nr}`, dowolna popularna forma
  zapisu w tytule przelewu — patrz `_RE_NUMER_FAKTURY`) wystąpił w opisie
  operacji **ORAZ** kwota operacji zgadza się co do grosza z `brutto`
  DOKŁADNIE JEDNEJ faktury o tym numerze. Wpłata równa sumie faktury i jej
  korekty jest `'niepewne'` z takim uzasadnieniem — pozycja wyciągu
  wskazuje jedną fakturę, a scalenie należności czeka na decyzję
  właściciela.
- **Zakup** (zapłata dostawcy, `kwota < 0`): numer faktury dostawcy
  (`faktura_zakupu.numer_faktury`, tekst dowolny — pole dostawcy, nie
  nasza numeracja) **LUB** numer KSeF tej faktury wystąpił w opisie operacji
  (sam NIP dostawcy to `'niepewne'`: abonament płaci tę samą kwotę co do każdej
  jego faktury, więc NIP nie wskazuje, którą fakturę płacimy)
  **ORAZ** kwota operacji zgadza się co do grosza z `brutto` DOKŁADNIE
  JEDNEJ takiej faktury.

Rachunek kontrahenta (IBAN) **NIE jest** używany jako samodzielne
kryterium — obecny model danych (`faktura_sprzedazy`/`faktura_zakupu`,
migracje 0002/0004) nie przechowuje numeru rachunku kontrahenta per
faktura (tylko NIP), więc nie ma z czym porównać `kontrahent_rachunek`
odczytanego z wyciągu. Pole jest mimo to zapisywane na pozycji wyciągu
(przydatne, gdy w przyszłości powstanie rejestr kontrahentów z ich
rachunkami; tabela `kontrahent` jeszcze
nie istnieje).

Każdy inny przypadek (sama zgodność kwoty bez potwierdzenia
tekstowego; kilka faktur pasujących kwotą naraz; numer w opisie przy
niezgodnej kwocie) jest `'niepewne'` — i **nigdy** nie jest zapisywany
jako dopasowanie, tylko zgłaszany do przejrzenia z uzasadnieniem
(`Kandydat.powod`), żeby człowiek widział DLACZEGO program się waha."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pathlib import Path
from typing import Literal

from eliczydlo.bank.przelew_mpp import (
    czy_mpp_z_dokumentu,
    kwota_vat_w_opisie,
    kwoty_pln_zakupu,
    numer_ksef_w_komunikacie,
    obowiazek_mpp,
    vat_pln_zakupu_lub_none,
    xml_nieczytelny,
)
from eliczydlo.bledy import BankError, KsiegiError
from eliczydlo.core import dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.odtworz import ZakupXmlError
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kpir import roznice_kursowe
from eliczydlo.kursy import nbp
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.rejestr_vat import model as rv_model

_GROSZ = Decimal("0.01")
_PLN = "PLN"

#: Dopasowuje "FV/2026/1", "FV 2026/12", "FV-2026-3", "fv/2026/007" itd.
#: — tolerancyjne na separator między serią a rokiem i między rokiem a
#: numerem w roku, bo to WŁASNY tytuł przelewu wpisywany ręcznie przez
#: kontrahenta (przepisujący numer z faktury), nie ustandaryzowane pole.
#: Seria FK to faktury korygujące (migracja 0041, `faktury koryguj`) —
#: ta sama tolerancja zapisu: "FK/2026/1", "fk 2026-1". Lewa granica
#: odrzuca serię sklejoną z poprzedzającym znakiem ("XFV/2026/1").
#: Prawa granica odrzuca trafienie, po którym stoi kolejna cyfra albo separator (`/`, `.`, `_`, `-`) i cyfra:
#: "FV 2026-11-30" to data faktury, a nie numer FV/2026/11, i nie może przypisać wpłaty do tej faktury.
#: Spacja przed kwotą nie jest separatorem numeru: "FV/2026/12 7000,00" to numer FV/2026/12.
_RE_NUMER_FAKTURY_SPRZEDAZY = re.compile(
    r"(?<![A-Za-z0-9])(FV|FK)[\s/._-]*(\d{4})[\s/._-]+(\d+)(?!\d)(?![/._-]\d)", re.IGNORECASE
)

_STATUSY_FAKTURY_WYSTAWIONEJ = ("przyjeta", "wyslana", "offline")


@dataclass(frozen=True)
class Kandydat:
    faktura_id: int
    typ: str  # 'sprzedaz' | 'zakup'
    numer: str
    pewnosc: str  # 'pewne' | 'niepewne'
    powod: str
    #: Główna przyczyna, dla której automat nie zatwierdził pary jako pewnej; pusta, gdy nic nie stoi na przeszkodzie.
    przeszkoda: Literal['', 'mpp', 'cofnieta', 'waluta', 'reszta', 'nadplata', 'reczna_wplata'] = ''


@dataclass(frozen=True)
class WierszDoPrzejrzenia:
    pozycja_id: int
    kwota: Decimal
    opis: str
    kandydat: Kandydat | None  # None = program nie ma ŻADNEJ propozycji
    #: Dlaczego nie ma propozycji z przyczyny rachunku (brak w kartotece, brak waluty); pusty, gdy waluta znana.
    powod_braku: str = ""


@dataclass(frozen=True)
class RaportDopasowania:
    dopasowane_automatycznie: tuple[int, ...]  # id pozycji wyciag_pozycja
    do_przejrzenia: tuple[WierszDoPrzejrzenia, ...]
    #: Ostrzeżenia o wypłatach z rachunku walutowego przypisanych automatycznie (ta sama treść co przy ręcznym zatwierdzeniu).
    ostrzezenia: tuple[str, ...] = ()


@dataclass(frozen=True)
class PozycjaNierozliczona:
    pozycja_id: int
    data_waluty: date
    kwota: Decimal  # dodatnia = wpłata, ujemna = wypłata
    opis: str


@dataclass(frozen=True)
class ZaplataBezDatyZlecenia:
    """Zapłata dopasowana do faktury zakupu, której nie wpisano daty zlecenia przelewu."""

    pozycja_id: int
    data_waluty: date
    kwota: Decimal  # ujemna: wypłata za fakturę zakupu
    opis: str
    faktura_zakupu_id: int


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _numery_faktur_sprzedazy_w_opisie(opis: str) -> list[str]:
    wyniki = []
    for m in _RE_NUMER_FAKTURY_SPRZEDAZY.finditer(opis):
        seria, rok, nr = m.group(1).upper(), m.group(2), m.group(3)
        wyniki.append(f"{seria}/{rok}/{int(nr)}")
    return wyniki


def _faktura_z_korekta(conn: sqlite3.Connection, faktura_id: int) -> list[sqlite3.Row]:
    """Faktura podstawowa i jej korekta (FK) jako lista wierszy, podstawowa
    pierwsza — niezależnie od tego, czy `faktura_id` wskazuje fakturę czy
    korektę. Dokument przypisany już do pozycji wyciągu (opłacony osobno)
    do grupy nie wchodzi. Pusta lista, gdy zostaje mniej niż dwa dokumenty:
    wtedy nie ma czego sumować. Korekty korekty ani drugiej korekty tej samej faktury program
    nie wystawia (`uslugi.faktury.koryguj_i_zaksieguj`), więc grupa ma
    najwyżej dwa dokumenty."""
    placeholders = ",".join("?" for _ in _STATUSY_FAKTURY_WYSTAWIONEJ)
    wiersz = conn.execute(
        "SELECT id, koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    podstawowa_id = wiersz["koryguje_fakture_id"] or wiersz["id"]
    grupa = conn.execute(
        f"SELECT id, numer, brutto FROM faktura_sprzedazy "
        f"WHERE (id = ? OR koryguje_fakture_id = ?) AND status IN ({placeholders}) "
        f"AND id NOT IN (SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE faktura_sprzedazy_id IS NOT NULL) "
        f"AND id NOT IN (SELECT faktura_sprzedazy_id FROM wyciag_pozycja_przypisanie) "
        f"ORDER BY koryguje_fakture_id IS NOT NULL, id",
        (podstawowa_id, podstawowa_id, *_STATUSY_FAKTURY_WYSTAWIONEJ),
    ).fetchall()
    return grupa if len(grupa) > 1 else []


def _pozycja_oplacajaca(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> int | None:
    """Id pozycji wyciągu, która opłaca fakturę sprzedaży: przypisaniem albo przydziałem rozdzielonej wpłaty."""
    wiersz = conn.execute(
        "SELECT id FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ? "
        "UNION ALL SELECT pozycja_id FROM wyciag_pozycja_przypisanie WHERE faktura_sprzedazy_id = ? LIMIT 1",
        (faktura_sprzedazy_id, faktura_sprzedazy_id),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def _podpowiedz_z_numeru(
    conn: sqlite3.Connection, kwota_abs: Decimal, numery_w_opisie: list[str], waluta: str
) -> Kandydat | None:
    """Podpowiedź `niepewne` z numeru w opisie, gdy żadna faktura z opisu
    nie pasuje kwotą. Idzie PRZED podpowiedzią samą kwotą: wpłata z
    numerem FV/2026/2 na sumę faktury i korekty ma wskazać tę fakturę, a
    nie obcą fakturę, która przypadkiem ma brutto równe tej sumie."""
    placeholders = ",".join("?" for _ in _STATUSY_FAKTURY_WYSTAWIONEJ)
    # Numer w opisie, ale żadna faktura FAKTYCZNIE WYSTAWIONA i JESZCZE
    # NIEPRZYPISANA nie ma pasującej kwoty — nadal warto zgłosić jako
    # podpowiedź do ręcznego przejrzenia, jeśli numer odpowiada
    # wystawionej fakturze (`_STATUSY_FAKTURY_WYSTAWIONEJ` — szkic 'robocza'/
    # 'odrzucona' to NIE jest faktura, więc nie jest nawet kandydatem
    # "niepewnym", tylko brakiem kandydata). Rozróżniamy DWA powody
    # braku dopasowania kwotą, żeby komunikat dla człowieka był
    # trafny: kwota faktycznie inna, ALBO faktura już przypisana gdzie
    # indziej (a to jest istotna informacja, nie szum).
    for numer in numery_w_opisie:
        # Faktura w innej walucie niż wyciąg nie jest podpowiedzią: jej brutto
        # nie da się porównać z kwotą wyciągu bez kursu, a program nie zgaduje.
        wiersz = conn.execute(
            f"SELECT id, numer, brutto FROM faktura_sprzedazy "
            f"WHERE numer = ? AND waluta = ? AND status IN ({placeholders})",
            (numer, waluta, *_STATUSY_FAKTURY_WYSTAWIONEJ),
        ).fetchone()
        if wiersz is None:
            continue
        juz_przypisana = _pozycja_oplacajaca(conn, wiersz["id"])
        grupa = _faktura_z_korekta(conn, wiersz["id"])
        if juz_przypisana is not None:
            powod = (
                f"numer {numer} znaleziony w opisie, ale ta faktura jest już przypisana "
                f"do innej pozycji wyciągu (id={juz_przypisana}) — możliwa podwójna zapłata"
            )
        elif grupa and _zaokr(sum((_dec(g["brutto"]) for g in grupa), Decimal("0"))) == _zaokr(kwota_abs):
            # Jedna wpłata za fakturę i jej korektę. Pozycja wyciągu
            # wskazuje jedną fakturę (`faktura_sprzedazy_id`), a
            # rozrachunki liczą fakturę i korektę osobno — automat jej
            # nie przypisuje, dopóki właściciel nie rozstrzygnie, czy to
            # jedna należność.
            skladniki = " + ".join(f"{g['numer']} ({g['brutto']})" for g in grupa)
            wiersz = grupa[0]
            powod = (
                f"numer {numer} znaleziony w opisie, kwota wyciągu ({kwota_abs}) równa sumie "
                f"faktury i korekty: {skladniki} — jedna wpłata za oba dokumenty, "
                f"przypisanie do rozstrzygnięcia ręcznie"
            )
        else:
            powod = (
                f"numer {numer} znaleziony w opisie, ale kwota wyciągu ({kwota_abs}) "
                f"nie zgadza się z brutto faktury ({wiersz['brutto']})"
            )
        return Kandydat(faktura_id=wiersz["id"], typ="sprzedaz", numer=wiersz["numer"], pewnosc="niepewne", powod=powod)
    return None


def _dopasuj_sprzedaz(
    conn: sqlite3.Connection, kwota_abs: Decimal, opis: str, waluta: str
) -> Kandydat | None:
    conn.row_factory = sqlite3.Row
    placeholders = ",".join("?" for _ in _STATUSY_FAKTURY_WYSTAWIONEJ)
    # Faktura już przypisana do INNEJ pozycji wyciągu (`faktura_sprzedazy_id
    # IS NOT NULL` gdziekolwiek indziej) nie jest kandydatem na KOLEJNE
    # automatyczne dopasowanie — inaczej dwie różne wpłaty o tym samym
    # tytule/kwocie (np. omyłkowa podwójna zapłata) obie zaklaimowałyby tę
    # samą fakturę jako 'pewne'. Drugi taki przypadek ma trafić do ręcznego
    # przejrzenia, nie zniknąć jako rzekomo rozstrzygnięty.
    kandydaci_kwota = conn.execute(
        f"SELECT id, numer, brutto FROM faktura_sprzedazy "
        f"WHERE status IN ({placeholders}) AND brutto = ? AND waluta = ? "
        f"AND id NOT IN (SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE faktura_sprzedazy_id IS NOT NULL) "
        f"AND id NOT IN (SELECT faktura_sprzedazy_id FROM wyciag_pozycja_przypisanie)",
        (*_STATUSY_FAKTURY_WYSTAWIONEJ, str(_zaokr(kwota_abs)), waluta),
    ).fetchall()

    numery_w_opisie = _numery_faktur_sprzedazy_w_opisie(opis)

    dopasowane_numerem = [w for w in kandydaci_kwota if w["numer"] in numery_w_opisie]
    if len(dopasowane_numerem) == 1:
        w = dopasowane_numerem[0]
        return Kandydat(
            faktura_id=w["id"],
            typ="sprzedaz",
            numer=w["numer"],
            pewnosc="pewne",
            powod=f"numer {w['numer']} w opisie ORAZ kwota {kwota_abs} zgodne z brutto faktury",
        )
    if len(dopasowane_numerem) > 1:
        # Np. FV i jej korekta z tytułu przelewu o tym samym brutto.
        w = dopasowane_numerem[0]
        numery = ", ".join(d["numer"] for d in dopasowane_numerem)
        return Kandydat(
            faktura_id=w["id"],
            typ="sprzedaz",
            numer=w["numer"],
            pewnosc="niepewne",
            powod=f"więcej niż jedna faktura z opisu pasuje kwotą: {numery}",
        )

    ostrzezenie = ""
    if numery_w_opisie:
        z_numeru = _podpowiedz_z_numeru(conn, kwota_abs, numery_w_opisie, waluta)
        if z_numeru is not None:
            if _pozycja_oplacajaca(conn, z_numeru.faktura_id) is None or not kandydaci_kwota:
                return z_numeru
            # Faktura z tytułu jest już opłacona, a czeka inna o tej samej kwocie (stały abonament z tytułem
            # z poprzedniego miesiąca): kandydatem jest ta czekająca, a ostrzeżenie idzie do powodu.
            ostrzezenie = f"; {z_numeru.powod}"

    if not kandydaci_kwota:
        return None

    if len(kandydaci_kwota) == 1:
        w = kandydaci_kwota[0]
        return Kandydat(
            faktura_id=w["id"],
            typ="sprzedaz",
            numer=w["numer"],
            pewnosc="niepewne",
            powod=f"jedyna faktura z pasującą kwotą {kwota_abs}, ale jej numer nie wystąpił w opisie operacji{ostrzezenie}",
        )

    w = kandydaci_kwota[0]
    return Kandydat(
        faktura_id=w["id"],
        typ="sprzedaz",
        numer=w["numer"],
        pewnosc="niepewne",
        powod=f"{len(kandydaci_kwota)} faktur sprzedaży pasuje kwotą {kwota_abs} — opis nie rozstrzyga jednoznacznie{ostrzezenie}",
    )

def tytul_przelewu_za_fakture_zakupu(nr_ksef: str, numer_faktury: str) -> str:
    """Tytuł przelewu za fakturę zakupu z KSeF: numer faktury dostawcy
    dla człowieka i numer KSeF, którego od 1.01.2027 wymaga art. 108g
    ustawy o VAT. Jedna funkcja dla każdego klienta (reguła twarda 4):
    CLI `kontrahenci do-zaplaty`, kontrola przy dopasowaniu wyciągu i
    ewentualne kolejne ekrany składają ten sam napis.

    Bez numeru KSeF odmawia: tytuł bez numeru to dokładnie to, czego
    od 2027 r. przepis zabrania, więc podpowiedź nie ma prawa go złożyć
    (reguła twarda 5)."""
    if not nr_ksef:
        raise ValueError(
            "Faktura nie ma numeru KSeF, więc tytuł przelewu z numerem "
            "KSeF (art. 108g ustawy o VAT) nie da się złożyć."
        )
    return f"Za fakturę {numer_faktury}; nr KSeF {nr_ksef}"


_STAN_108G_TAK = "tak"
_STAN_108G_NIE = "nie"
_STAN_108G_NIEUSTALONY = "nieustalony"


@dataclass(frozen=True)
class Obowiazek108g:
    """Czy art. 108g ust. 1 ustawy o VAT obowiązuje przy jednej płatności za fakturę zakupu.

    `stan`: `tak` (nabywca i dostawca są czynnymi podatnikami VAT na dzień płatności),
    `nie` (któraś ze stron nie jest czynna albo przepis jeszcze nie obowiązuje) albo
    `nieustalony` (program nie ma statusu na dzień płatności). `powod` to zdanie o tym,
    skąd wynik. `zdanie` składa się tu, żeby CLI, okno i strona pokazywały ten sam tekst."""

    stan: str
    powod: str

    @property
    def zdanie(self) -> str:
        if self.stan == _STAN_108G_TAK:
            return f"Art. 108g ustawy o VAT obowiązuje: {self.powod}."
        if self.stan == _STAN_108G_NIE:
            return f"Art. 108g ustawy o VAT nie obowiązuje przy tej płatności: {self.powod}."
        return f"Nie wiadomo, czy art. 108g ustawy o VAT obowiązuje przy tej płatności: {self.powod}."


def obowiazek_108g(
    conn: sqlite3.Connection, *, nip: str, nr_ksef: str | None, data_platnosci: date
) -> Obowiazek108g:
    """Art. 108g ust. 1 i 3: numer KSeF w tytule przelewu za fakturę ustrukturyzowaną jest
    obowiązkiem tylko wtedy, gdy NABYWCA (ta firma) i DOSTAWCA są czynnymi podatnikami VAT
    na dzień dokonywania płatności. Faktura bez numeru KSeF nie jest ustrukturyzowana,
    więc przepisu przy niej nie ma.

    Nabywca: status z kartoteki firmy na `data_platnosci` (profil JDG albo kartoteka spółki).
    Dostawca: odpowiedź wykazu na ten dzień, zapisana przy sprawdzeniu z tą datą. Ostatnie
    sprawdzenie w `kontrahenci_cache` nie wystarcza, bo może być z innego dnia.

    Brak danych to `nieustalony`, a nie `nie`: program nie zakłada, że przepisu nie ma."""
    if not nr_ksef:
        return Obowiazek108g(_STAN_108G_NIE, "faktura bez numeru KSeF nie jest ustrukturyzowana")
    dzien = data_platnosci.isoformat()
    if not numer_ksef_w_komunikacie(data_platnosci):
        return Obowiazek108g(
            _STAN_108G_NIE, "przepis obowiązuje od 1.01.2027, a płatność jest wcześniejsza"
        )

    okres = podatki_status_vat.na_dzien(conn, data_platnosci)
    if okres is None:
        return Obowiazek108g(
            _STAN_108G_NIEUSTALONY,
            f"nie ma kartoteki statusu VAT firmy na {dzien}, więc nie wiadomo, czy nabywca "
            f"jest czynnym podatnikiem VAT (sprawdź: podatki profil status --na-dzien {dzien})",
        )
    if okres.status_vat != "czynny":
        return Obowiazek108g(
            _STAN_108G_NIE,
            f"nabywca, czyli ta firma, nie jest czynnym podatnikiem VAT na {dzien} "
            f"(status: {okres.status_vat})",
        )

    status_dostawcy = kontrahenci_cache.status_na_dzien(conn, nip, data_platnosci)
    if status_dostawcy is None:
        return Obowiazek108g(
            _STAN_108G_NIEUSTALONY,
            f"wykaz nie ma sprawdzenia statusu dostawcy NIP {nip} na {dzien}, więc nie wiadomo, "
            f"czy jest czynnym podatnikiem VAT (sprawdź: kontrahenci sprawdz {nip} --data {dzien})",
        )
    if status_dostawcy.casefold() != "czynny":
        return Obowiazek108g(
            _STAN_108G_NIE,
            f"dostawca NIP {nip} nie jest czynnym podatnikiem VAT na {dzien} według wykazu "
            f"(status: {status_dostawcy})",
        )
    return Obowiazek108g(
        _STAN_108G_TAK, f"nabywca i dostawca NIP {nip} są czynnymi podatnikami VAT na {dzien}"
    )


def _uwaga_mpp_105a(conn: sqlite3.Connection, wiersz: sqlite3.Row, data_waluty: date, opis: str) -> str:
    """Dopisek o solidarnej odpowiedzialności nabywcy z art. 105a ust. 1 przy zapłacie od 1.01.2027 r.
    poza mechanizmem podzielonej płatności. Wyłączenia z ust. 3, które program umie stwierdzić:
    pkt 5 (towar z załącznika nr 15 ponad 15 000 zł, czyli P_18A = 1 przy progu MPP) oraz pkt 6
    (zapłata w MPP, poznawana po podpolu /VAT/ w opisie wyciągu tej samej faktury).
    Reszty program nie rozstrzyga: z dokumentu nie wynika, czy zakup to towar z załącznika 15
    czy usługa z załącznika 16, a progi pkt 7 i przesłanka wiedzy wymagają danych, których nie ma.
    Wtedy obowiązek jest nieustalony, nie wykluczony."""
    if not numer_ksef_w_komunikacie(data_waluty):
        return ""
    try:
        ponad_prog = obowiazek_mpp(conn, wiersz["id"], data_waluty)
    except BankError as blad:
        if blad.kod != "bank.mpp_brak_kursu":
            raise
        # Bez kwoty w złotych (kurs albo XML) nie wiadomo, czy próg przekroczono, więc wyłączenia z pkt 5 nie da się stwierdzić.
        ponad_prog = None
    if ponad_prog:
        return ""
    kwota_z_opisu = kwota_vat_w_opisie(opis)
    if kwota_z_opisu is not None and kwota_z_opisu == vat_pln_zakupu_lub_none(conn, wiersz["id"]):
        return ""
    return (
        "; UWAGA: obowiązek z art. 105a ust. 1 ustawy o VAT jest nieustalony: program nie wie, czy "
        "zakup to towar z załącznika nr 15 czy usługa z załącznika nr 16, nie liczy progów ust. 3 pkt 5 i 7 "
        "ani przesłanki wiedzy nabywcy, a zapłata nie idzie w MPP"
    )


def uwagi_zakupu_przy_rozstrzygnieciu(conn: sqlite3.Connection, pozycja_id: int, faktura_zakupu_id: int) -> str:
    """Dopiski kontroli zakupu (art. 108g i 105a) dla pozycji wyciągu rozstrzyganej ręcznie
    na tę fakturę. Człowiek może wskazać inną fakturę niż propozycja programu, więc
    kontrola idzie z tej samej funkcji, co propozycja. Pusty napis, gdy nie ma czego pokazać."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        pozycja = conn.execute(
            "SELECT data_waluty, opis FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
        ).fetchone()
        faktura = conn.execute(
            "SELECT id, numer_faktury, sprzedawca_nip, "
            "CASE WHEN zrodlo = 'ksef' THEN nr_ksef END AS nr_ksef, sciezka_xml "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    if pozycja is None or faktura is None:
        return ""
    uwagi = _uwagi_zakupu(
        conn, faktura, _opis_do_szukania(pozycja["opis"]), date.fromisoformat(pozycja["data_waluty"])
    )
    return uwagi.removeprefix("; ")


def _uwagi_zakupu(
    conn: sqlite3.Connection, wiersz: sqlite3.Row, opis: str, data_waluty: date
) -> str:
    """Wszystkie dopiski kontroli przy zakupie, składane w jednym miejscu."""
    obowiazek = obowiazek_108g(
        conn, nip=wiersz["sprzedawca_nip"], nr_ksef=wiersz["nr_ksef"], data_platnosci=data_waluty
    )
    zbiorczy = identyfikator_zbiorczy_obejmuje(conn, opis, wiersz["nr_ksef"])
    return _uwaga_o_tytule(wiersz, opis, data_waluty, obowiazek, zbiorczy=zbiorczy) + _uwaga_mpp_105a(
        conn, wiersz, data_waluty, opis
    )


def identyfikatory_zbiorcze_w_opisie(conn: sqlite3.Connection, opis: str) -> dict[str, frozenset[str]]:
    """Identyfikatory zbiorcze KSeF z bazy (`ksef_identyfikator_zbiorczy`, migracja 0234), które stoją w opisie
    przelewu, z numerami KSeF ich faktur. Identyfikator ma 35 znaków, więc wystarczy, że występuje w opisie."""
    opis_fold = _bez_odstepow(opis.casefold())
    wynik: dict[str, set[str]] = {}
    for identyfikator, nr_ksef in conn.execute("SELECT identyfikator, nr_ksef FROM ksef_identyfikator_zbiorczy"):
        if identyfikator.casefold() in opis_fold:
            wynik.setdefault(identyfikator, set()).add(nr_ksef)
    return {klucz: frozenset(numery) for klucz, numery in wynik.items()}


def identyfikator_zbiorczy_obejmuje(conn: sqlite3.Connection, opis: str, nr_ksef: str | None) -> bool:
    """Czy opis przelewu niesie identyfikator zbiorczy z bazy, który obejmuje fakturę o `nr_ksef`. Taka faktura
    spełnia art. 108g, więc brak numeru w opisie nie jest uwagą. Pusty numer to brak wiedzy: `False`."""
    if not nr_ksef:
        return False
    return any(nr_ksef in numery for numery in identyfikatory_zbiorcze_w_opisie(conn, opis).values())


def _uwaga_o_tytule(
    wiersz: sqlite3.Row, opis: str, data_waluty: date, obowiazek: Obowiazek108g, *, zbiorczy: bool = False
) -> str:
    """Dopisek do `powod`, gdy zapłata za fakturę z numerem KSeF idzie
    bez tego numeru w opisie operacji i art. 108g może obowiązywać. Przy
    `nie` milczy. Przy `nieustalony` mówi, czego brakuje i jak to sprawdzić.
    Kontrola, nie kara: program wypisuje przepis i gotowy tytuł, decyzja
    o korekcie tytułu należy do człowieka."""
    if (
        not wiersz["nr_ksef"]
        or wiersz["nr_ksef"].casefold() in opis.casefold()
        or zbiorczy
        or obowiazek.stan == _STAN_108G_NIE
    ):
        return ""
    tytul = tytul_przelewu_za_fakture_zakupu(
        wiersz["nr_ksef"], wiersz["numer_faktury"] or ""
    )
    if obowiazek.stan == _STAN_108G_TAK:
        ostrzezenie = (
            "od 1.01.2027 tytuł przelewu za fakturę ustrukturyzowaną musi zawierać "
            "numer KSeF (art. 108g ustawy o VAT)"
        )
    else:
        ostrzezenie = obowiazek.zdanie
    return (
        f"; UWAGA: {ostrzezenie}; w opisie tej płatności numeru "
        f"{wiersz['nr_ksef']} nie ma; tytuł: {tytul}"
    )


def _wiele_faktur_ksef_w_przelewie(
    conn: sqlite3.Connection, kwota_abs: Decimal, opis: str, data_waluty: date
) -> Kandydat | None:
    """Od 1.01.2027 r. jeden przelew za kilka faktur ustrukturyzowanych wymaga
    identyfikatora zbiorczego KSeF albo osobnych przelewów (art. 108g ust. 1
    ustawy o VAT). Identyfikator zbiorczy z bazy spełnia 108g (`identyfikator_zbiorczy_obejmuje`), więc tu chodzi o numery KSeF
    w opisie: przy kilku ostrzega, a nie przypisuje przelewu do jednej faktury.
    Podpowiedź jest `niepewne`, bo żadna z faktur nie została stwierdzona."""
    if not numer_ksef_w_komunikacie(data_waluty):
        return None
    opis_fold = _bez_odstepow(opis.casefold())
    nazwane = conn.execute(
        "SELECT id, numer_faktury, sprzedawca_nip, brutto, nr_ksef, sciezka_xml "
        "FROM faktura_zakupu WHERE zrodlo = 'ksef' AND nr_ksef IS NOT NULL AND nr_ksef <> '' "
        "AND anulowany_powod IS NULL "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja "
        "WHERE faktura_zakupu_id IS NOT NULL) "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja_przypisanie_zakup) "
        "AND instr(?, lower(nr_ksef)) > 0 ORDER BY id",
        (opis_fold,),
    ).fetchall()
    obowiazkowe = [
        w
        for w in nazwane
        if obowiazek_108g(
            conn, nip=w["sprzedawca_nip"], nr_ksef=w["nr_ksef"], data_platnosci=data_waluty
        ).stan
        != _STAN_108G_NIE
    ]
    if len(obowiazkowe) < 2:
        return None
    suma = sum((_dec(w["brutto"]) for w in obowiazkowe), Decimal("0"))
    pierwsza = obowiazkowe[0]
    return Kandydat(
        faktura_id=pierwsza["id"],
        typ="zakup",
        numer=pierwsza["numer_faktury"] or f"id={pierwsza['id']}",
        pewnosc="niepewne",
        powod=(
            f"przelew wymienia {len(obowiazkowe)} faktur zakupu z numerem KSeF "
            f"(suma brutto {formatuj_kwote(suma)} zł, przelew {formatuj_kwote(kwota_abs)} zł); "
            "od 1.01.2027 tytuł za fakturę ustrukturyzowaną musi nieść numer KSeF albo "
            "identyfikator zbiorczy (art. 108g ustawy o VAT); przy kilku fakturach płać "
            "osobnymi przelewami albo podaj identyfikator zbiorczy nadany przez KSeF"
        ),
    )


def _caly_numer(numer: str, opis: str) -> bool:
    """Czy `numer` stoi w opisie jako całość: `1/12/2026` nie jest częścią `11/12/2026` ani `1/12/2026/A`."""
    return (
        re.search(rf"(?<![0-9/])(?<![0-9A-Za-z]-){re.escape(numer)}(?![0-9A-Za-z])(?![/-][0-9A-Za-z])", opis) is not None
    )


def _uwaga_przed_wystawieniem(wiersz: sqlite3.Row, data_waluty: date) -> str:
    """Dopisek, gdy zapłata jest datowana przed wystawieniem faktury zakupu. Taka zapłata nie może być jej zapłatą
    bez potwierdzenia, więc obniża pewność. Faktura bez daty wystawienia nie daje podstawy do takiego wniosku."""
    wystawiona = wiersz["data_wystawienia"]
    if not wystawiona or data_waluty.isoformat() >= str(wystawiona)[:10]:
        return ""
    return (
        f"; płatność z {data_waluty.isoformat()} jest sprzed wystawienia faktury ({str(wystawiona)[:10]}), "
        "więc nie dopasowuje się sama"
    )


def _zakup_z_przypisanym_numerem(
    conn: sqlite3.Connection, opis: str, waluta: str, numer_kandydata: str = ""
) -> Kandydat | None:
    """Numer faktury zakupu stoi w opisie, ale faktura jest już przypisana do innej pozycji wyciągu:
    druga zapłata za ten sam dokument. Tak jak w sprzedaży (`_podpowiedz_z_numeru`) program nie
    proponuje jej jako kandydata do zapisu, tylko zgłasza ją do przejrzenia z ostrzeżeniem.

    `numer_kandydata` to numer faktury z pasującą kwotą. Gdy stoi w opisie, tłumaczy każdy numer, który się w nim
    zawiera, więc opłacona faktura innego dostawcy o tym samym numerze nie daje fałszywego ostrzeżenia."""
    opis_fold = opis.casefold()
    wyjasniony = numer_kandydata.casefold().strip()
    if not wyjasniony or not _caly_numer(wyjasniony, opis_fold):
        wyjasniony = ""
    # Zapłaty faktur zakupu z wyciągu: przypisania pozycji i przydziały rozdziału.
    przypisane = conn.execute(
        "SELECT f.id AS id, f.numer_faktury AS numer_faktury, MIN(p.pozycja_id) AS pozycja_id FROM faktura_zakupu f "
        "JOIN (SELECT faktura_zakupu_id, id AS pozycja_id FROM wyciag_pozycja WHERE faktura_zakupu_id IS NOT NULL "
        "UNION ALL SELECT faktura_zakupu_id, pozycja_id FROM wyciag_pozycja_przypisanie_zakup) p "
        "ON p.faktura_zakupu_id = f.id "
        "WHERE f.numer_faktury IS NOT NULL AND f.waluta = ? AND f.anulowany_powod IS NULL "
        "GROUP BY f.id ORDER BY f.id",
        (waluta,),
    ).fetchall()
    for w in przypisane:
        numer = w["numer_faktury"].casefold().strip()
        # Ten sam próg co przy `numer_ok` w `_dopasuj_zakup`: krótki numer trafia w datę albo inny numer.
        if len(numer) > 3 and numer in opis_fold and _caly_numer(numer, opis_fold) and not _caly_numer(numer, wyjasniony):
            return Kandydat(
                faktura_id=w["id"],
                typ="zakup",
                numer=w["numer_faktury"],
                pewnosc="niepewne",
                powod=(
                    f"numer {w['numer_faktury']} znaleziony w opisie, ale ta faktura zakupu jest już przypisana "
                    f"do innej pozycji wyciągu (id={w['pozycja_id']}) — możliwa podwójna zapłata"
                ),
            )
    return None


def _dopasuj_zakup(
    conn: sqlite3.Connection, kwota_abs: Decimal, opis: str, data_waluty: date, waluta: str
) -> Kandydat | None:
    conn.row_factory = sqlite3.Row
    wielu = _wiele_faktur_ksef_w_przelewie(conn, kwota_abs, opis, data_waluty)
    if wielu is not None:
        return wielu
    kandydaci = _zakupy_z_kwota(conn, kwota_abs, waluta, zaplacone_bez_rachunku=False)
    kandydat = _kandydat_zakupu_z_kwota(conn, kandydaci, kwota_abs, opis, data_waluty) if kandydaci else None
    if not any(_wskazana_w_opisie(w, opis) for w in kandydaci):
        # Opis wskazuje fakturę zapłaconą bez rachunku, a żadnej niezapłaconej: człowiek ma zobaczyć, że przelew
        # byłby drugą zapłatą. Niezapłacona faktura wskazana w opisie ma pierwszeństwo i swoją pewność.
        kandydat = _zakup_zaplacony_bez_rachunku(conn, kwota_abs, opis, data_waluty, waluta) or kandydat
    if kandydat is None:
        return _zakup_z_przypisanym_numerem(conn, opis, waluta)

    przypisana = _zakup_z_przypisanym_numerem(conn, opis, waluta, kandydat.numer)
    if przypisana is None:
        return kandydat
    # Druga zapłata za ten sam dokument nie zastępuje kandydata z pasującą kwotą: on zostaje, a ostrzeżenie
    # idzie do powodu. Pewność spada do „niepewne”, żeby automat nie zapisał go bez człowieka.
    return replace(kandydat, pewnosc="niepewne", powod=f"{kandydat.powod}; {przypisana.powod}")


def _zakupy_z_kwota(
    conn: sqlite3.Connection, kwota_abs: Decimal, waluta: str, *, zaplacone_bez_rachunku: bool
) -> list[sqlite3.Row]:
    """Faktury zakupu o tej kwocie i walucie, bez przypisanej płatności z wyciągu, nieanulowane i niepominięte.
    `zaplacone_bez_rachunku` wybiera albo faktury bez zapłaty gotówką lub kartą, albo tylko takie z nią."""
    # faktura_zakupu.brutto to TEXT (Decimal, migracja 0009 — wcześniej
    # REAL) — filtr SQL z tolerancją na jawnym CAST do
    # REAL (spójnie z `bank/rozrachunki.py`, ten sam wzorzec dla kolumn
    # Decimal-w-TEXT), ostateczna zgodność co do grosza sprawdzana w
    # Pythonie przez Decimal, żeby uniknąć fałszywych (nie)dopasowań z
    # powodu reprezentacji zmiennoprzecinkowej.
    # Wykluczenie już przypisanych faktur — patrz analogiczny komentarz w
    # `_dopasuj_sprzedaz` (druga zapłata o tej samej kwocie/opisie ma
    # trafić do ręcznego przejrzenia, nie zaklaimować tę samą fakturę ponownie).
    # Kwota wiersza bierze się z `rv_model.kwota_wiersza_zakupu`: wiersz RR ma w `brutto` kwotę z wystawienia, a
    # przelew z wyciągu płaci kwotę z chwili zapłaty. SQL bierze zwykłe faktury z tą kwotą w `brutto` i każdą fakturę RR,
    # a grosz sprawdza Python.
    surowi = conn.execute(
        "SELECT id, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, brutto, data_wystawienia, "
        "CASE WHEN zrodlo = 'ksef' THEN nr_ksef END AS nr_ksef, sciezka_xml "
        "FROM faktura_zakupu WHERE (CAST(brutto AS REAL) BETWEEN ? - 0.005 AND ? + 0.005 "
        "OR id IN (SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE faktura_zakupu_wystawienia_id IS NOT NULL)) "
        "AND waluta = ? "
        "AND anulowany_powod IS NULL "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE faktura_zakupu_id IS NOT NULL) "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja_przypisanie_zakup) "
        "AND (id IN (SELECT faktura_zakupu_id FROM zaplata_bez_rachunku)) = ? "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM pominiecie_faktury_zakupu)",
        (float(kwota_abs), float(kwota_abs), waluta, int(zaplacone_bez_rachunku)),
    ).fetchall()
    return [
        w for w in surowi
        if _zaokr(rv_model.kwota_wiersza_zakupu(conn, int(w["id"]))) == _zaokr(kwota_abs)
    ]


def _potwierdzenia_w_opisie(w: sqlite3.Row, opis: str) -> tuple[bool, bool, bool]:
    """Co z faktury zakupu stoi w opisie przelewu: `(numer faktury, NIP dostawcy, numer KSeF)`."""
    opis_fold = opis.casefold()
    # Najpierw zwykłe „czy tekst w opisie”, dopiero potem dokładne sprawdzenie granic: przy wielu kandydatach
    # o tej samej kwocie większość numerów nie występuje w opisie i nie kosztuje to kolejnych wyrażeń regularnych.
    nip = w["sprzedawca_nip"] or ""
    nip_ok = bool(nip) and nip in opis and _caly_numer(nip, opis)
    numer = (w["numer_faktury"] or "").casefold().strip()
    # Krótki numer („5”, „12”) trafia w datę albo inny numer, więc sam niczego nie potwierdza.
    numer_ok = bool(numer) and (nip_ok or len(numer) > 3) and numer in opis_fold and _caly_numer(numer, opis_fold)
    # Numer KSeF w opisie to najsilniejsze potwierdzenie treści:
    # od 2027 r. właśnie on musi być w tytule przelewu za fakturę
    # ustrukturyzowaną (art. 108g ustawy o VAT).
    ksef_ok = bool(w["nr_ksef"]) and w["nr_ksef"].casefold() in _bez_odstepow(opis_fold)
    return numer_ok, nip_ok, ksef_ok


def _wskazana_w_opisie(w: sqlite3.Row, opis: str) -> bool:
    """Czy opis wskazuje tę fakturę: numerem faktury albo numerem KSeF. Sam NIP dostawcy nie wskazuje faktury."""
    numer_ok, _nip_ok, ksef_ok = _potwierdzenia_w_opisie(w, opis)
    return numer_ok or ksef_ok


def _zakup_zaplacony_bez_rachunku(
    conn: sqlite3.Connection, kwota_abs: Decimal, opis: str, data_waluty: date, waluta: str
) -> Kandydat | None:
    """Faktura zapłacona gotówką albo kartą, którą wskazuje opis przelewu. Zawsze „niepewne”, z powodem: przelew
    byłby drugą zapłatą. Sama kwota nie wystarcza, bo wtedy nic nie łączy przelewu z tą fakturą."""
    wskazane = [
        w for w in _zakupy_z_kwota(conn, kwota_abs, waluta, zaplacone_bez_rachunku=True) if _wskazana_w_opisie(w, opis)
    ]
    if not wskazane:
        return None
    w = wskazane[0]
    if waluta == _PLN:
        powod = _powod_reszty(kwota_abs, _reszta_przed_platnoscia(conn, "zakup", int(w["id"]), data_waluty))
    else:
        powod = "faktura ma już zapłatę bez rachunku (gotówką albo kartą)"
    return Kandydat(
        faktura_id=w["id"],
        typ="zakup",
        numer=w["numer_faktury"] or f"id={w['id']}",
        pewnosc="niepewne",
        powod=f"opis wskazuje fakturę zakupu {w['numer_faktury'] or w['nr_ksef']}, ale {powod}",
    )


def _kandydat_zakupu_z_kwota(
    conn: sqlite3.Connection,
    kandydaci: list[sqlite3.Row],
    kwota_abs: Decimal,
    opis: str,
    data_waluty: date,
) -> Kandydat:
    """Wybiera kandydata spośród faktur zakupu o pasującym brutto (`kandydaci` są niepuste)."""
    silne: list[tuple[sqlite3.Row, bool, bool, bool]] = []
    samo_nip: list[sqlite3.Row] = []
    for w in kandydaci:
        numer_ok, nip_ok, ksef_ok = _potwierdzenia_w_opisie(w, opis)
        if numer_ok or ksef_ok:
            silne.append((w, numer_ok, nip_ok, ksef_ok))
        elif nip_ok:
            samo_nip.append(w)

    if len(silne) == 1:
        w, numer_ok, nip_ok, ksef_ok = silne[0]
        powody = []
        if numer_ok:
            powody.append(f"numer faktury dostawcy {w['numer_faktury']!r} w opisie")
        if nip_ok:
            powody.append(f"NIP dostawcy {w['sprzedawca_nip']} w opisie")
        if ksef_ok:
            powody.append("numer KSeF faktury w opisie")
        # Ostrzeżenie z art. 108g nie może zginąć w automacie, który zapisuje tylko
        # `pewne` bez komentarza. Z takim dopiskiem płatność idzie do przejrzenia.
        uwaga_108g = _uwaga_o_tytule(
            w,
            opis,
            data_waluty,
            obowiazek_108g(
                conn, nip=w["sprzedawca_nip"], nr_ksef=w["nr_ksef"], data_platnosci=data_waluty
            ),
            zbiorczy=identyfikator_zbiorczy_obejmuje(conn, opis, w["nr_ksef"]),
        )
        # Dopisek 105a przy P_18A = 1 (zapłata poza MPP) jest ostrzeżeniem o ryzyku, więc obniża pewność
        # tak samo jak 108g. Sam w `powod` nikt by go w automacie nie zobaczył. Bez P_18A = 1 obowiązek jest
        # tylko nieustalony: dopisek zostaje w `powod`, a pewności nie obniża.
        uwaga_105a = _uwaga_mpp_105a(conn, w, data_waluty, opis)
        ryzyko_105a = bool(uwaga_105a) and czy_mpp_z_dokumentu(w["sciezka_xml"]) is True
        uwaga_przed = _uwaga_przed_wystawieniem(w, data_waluty)
        return Kandydat(
            faktura_id=w["id"],
            typ="zakup",
            numer=w["numer_faktury"] or f"id={w['id']}",
            pewnosc="niepewne" if uwaga_108g or ryzyko_105a or uwaga_przed else "pewne",
            powod=(
                " oraz ".join(powody)
                + f"; kwota {kwota_abs} zgodna z brutto faktury"
                + uwaga_108g
                + uwaga_105a
                + uwaga_przed
            ),
        )
    if len(silne) > 1:
        w = silne[0][0]
        return Kandydat(
            faktura_id=w["id"],
            typ="zakup",
            numer=w["numer_faktury"] or f"id={w['id']}",
            pewnosc="niepewne",
            powod=(
                f"{len(silne)} faktur zakupu pasuje kwotą I mają potwierdzenie "
                "tekstowe w opisie — niejednoznaczne"
                + _uwagi_zakupu(conn, w, opis, data_waluty)
            ),
        )

    # NIP dostawcy bez numeru faktury i bez numeru KSeF w opisie nie rozstrzyga, której faktury dotyczy płatność.
    dopisek_nip = (
        "; NIP dostawcy jest w opisie, ale sam NIP nie wystarcza do pewnego dopasowania" if samo_nip else ""
    )
    if len(kandydaci) == 1:
        w = kandydaci[0]
        return Kandydat(
            faktura_id=w["id"],
            typ="zakup",
            numer=w["numer_faktury"] or f"id={w['id']}",
            pewnosc="niepewne",
            powod=(
                f"jedyna faktura zakupu z pasującą kwotą {kwota_abs}, "
                "brak potwierdzenia numerem/NIP w opisie"
                + dopisek_nip
                + _uwaga_przed_wystawieniem(w, data_waluty)
                + _uwagi_zakupu(conn, w, opis, data_waluty)
            ),
        )

    w = kandydaci[0]
    return Kandydat(
        faktura_id=w["id"],
        typ="zakup",
        numer=w["numer_faktury"] or f"id={w['id']}",
        pewnosc="niepewne",
        powod=(
            f"{len(kandydaci)} faktur zakupu pasuje kwotą {kwota_abs} — "
            "brak jednoznacznego potwierdzenia tekstowego"
            + dopisek_nip
            + _uwagi_zakupu(conn, w, opis, data_waluty)
        ),
    )


def _klucz_iban(rachunek: str) -> str:
    """Ten sam klucz co kolumna `rachunek_bankowy.iban_znormalizowany`
    (migracja 0026): bez spacji, myślników i kropek, wielkimi, bez prefiksu PL."""
    bez_znakow = rachunek.replace(" ", "").replace("-", "").replace(".", "").upper()
    return bez_znakow[2:] if bez_znakow.startswith("PL") else bez_znakow


def waluta_wyciagu(conn: sqlite3.Connection, rachunek_wlasny: str) -> str | None:
    """Waluta, w jakiej wyciąg podaje kwoty: waluta rachunku własnego z kartoteki.
    `None` = rachunku nie ma w kartotece albo waluta nieznana. NULL to nie PLN,
    więc takiej pozycji program nie dopasowuje."""
    if not rachunek_wlasny.strip():
        return None
    wiersz = conn.execute(
        "SELECT waluta FROM rachunek_bankowy WHERE iban_znormalizowany = ?",
        (_klucz_iban(rachunek_wlasny),),
    ).fetchone()
    # Jedyna kolumna zapytania; połączenie nie ma `row_factory = sqlite3.Row`, więc po pozycji.
    return None if wiersz is None else wiersz[0]


def powod_braku_waluty(conn: sqlite3.Connection, rachunek_wlasny: str) -> str:
    """Powód, dla którego rachunek własny nie daje waluty do dopasowania. Pusty napis = waluta znana.

    Program nie zgaduje PLN (migracja 0026): rachunek bez wpisu w kartotece albo bez waluty to
    odmowa, a ten napis mówi, która z dwóch rzeczy jest prawdą."""
    if not rachunek_wlasny.strip():
        return "wyciąg nie podaje numeru rachunku własnego"
    wiersz = conn.execute(
        "SELECT id, waluta FROM rachunek_bankowy WHERE iban_znormalizowany = ?",
        (_klucz_iban(rachunek_wlasny),),
    ).fetchone()
    if wiersz is None:
        return "rachunku nie ma w kartotece bankowej (bank rachunek dodaj)"
    if wiersz[1] is None:
        return (
            f"rachunek w kartotece nie ma waluty; ustaw ją: bank rachunek ustaw-walute "
            f"--id {wiersz[0]} --waluta KOD. Program nie zgaduje PLN."
        )
    return ""


def _opis_do_szukania(opis: str | None) -> str:
    """Tytuł przelewu bez znaczników podpól MT940 (`~20` … `~25`), które przyklejałyby się do numeru.

    `~20` i `~21` … `~25` stojące między cyfrą a literą są granicą słów (`…2026~21dziekujemy`), więc zamieniają się
    na spację, a numer faktury zostaje oddzielony. W każdym innym miejscu znacznik znika, bo przecinałby numer
    (`FV/2026/1~212` to `FV/2026/12`). Numer KSeF szuka się w tekście bez odstępów, patrz `_bez_odstepow`.
    Zapisany opis zostaje bez zmian, bo wchodzi do klucza idempotencji wyciągu."""
    tekst = re.sub(r"~20", " ", opis or "")
    tekst = re.sub(r"(?<=\d)~2[1-5](?=[^\W\d_])", " ", tekst)
    return re.sub(r"~2[1-5]", "", tekst)


def _bez_odstepow(tekst: str) -> str:
    """Tekst bez odstępów. Numer KSeF jest jednym ciągiem znaków, a znacznik podpola mógł wstawić spację w jego środek."""
    return re.sub(r"\s+", "", tekst)


def dopasuj_pozycje(conn: sqlite3.Connection, pozycja_id: int) -> Kandydat | None:
    """Zwraca propozycję dopasowania dla jednej pozycji wyciągu — albo
    `None`, gdy program nie ma żadnego kandydata. NIE zapisuje niczego do
    bazy (patrz `dopasuj_wszystkie` dla wersji zapisującej "pewne").

    Kwota wyciągu porownywana jest tylko z fakturą w TEJ SAMEJ walucie co
    rachunek własny. Brak waluty rachunku to odmowa: nie zgadujemy PLN."""
    conn.row_factory = sqlite3.Row
    pozycja = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    if pozycja is None:
        raise BankError(
            f"Brak pozycji wyciągu id={pozycja_id}", kod="bank.nieznana_pozycja_wyciagu"
        )

    kwota = _dec(pozycja["kwota"])
    if kwota == 0:
        return None  # nic do dopasowania (patrz README, sekcja idempotencji)
    waluta = waluta_wyciagu(conn, pozycja["rachunek_wlasny"])
    if waluta is None:
        return None
    opis = _opis_do_szukania(pozycja["opis"])
    data_waluty = date.fromisoformat(pozycja["data_waluty"])
    if kwota > 0:
        return _dopasuj_sprzedaz(conn, kwota, opis, waluta)
    return _dopasuj_zakup(conn, -kwota, opis, data_waluty, waluta)


def wiersze_nierozliczone(conn: sqlite3.Connection, *, okres: str | None = None) -> list[sqlite3.Row]:
    """Surowe wiersze `wyciag_pozycja` bez przypisanej faktury (obie FK
    `NULL`) I bez ręcznego rozstrzygnięcia „brak dopasowania",
    opcjonalnie ograniczone do miesiąca `okres` ('RRRR-MM', filtr po
    `data_waluty`). Współdzielone przez `dopasuj_wszystkie` (mutujący
    dopasowywacz, patrz jego docstring) i `pozycje_nierozliczone`
    (czysty odczyt niżej) — obie liczą DOKŁADNIE ten sam zbiór "co jest
    nierozliczone", więc nie mają osobnych kopii tego WHERE.

    Warunek „brak dopasowania” i warunek decyzji o propozycji wpisu są tu
    i tylko tu — nie osobnym filtrem w każdym
    wołającym z osobna — dokładnie po to, żeby `dopasuj_wszystkie`
    NIE mogło przypadkiem ponownie zaproponować (i nadpisać) pozycji,
    którą właściciel już ręcznie rozstrzygnął jako „bez dopasowania".
    Rozstrzygnięcie na konkretnego kandydata (`zatwierdz_dopasowanie`)
    nie potrzebuje osobnego wykluczenia — ustawia FK, więc pierwszy
    warunek już je wyklucza, tak samo jak dopasowanie automatyczne.
    Pozycja z decyzją o propozycji wpisu (zatwierdzoną albo odrzuconą)
    znika z tej listy; dalej zajmuje się nią ścieżka propozycji."""
    conn.row_factory = sqlite3.Row
    warunki = [
        "faktura_sprzedazy_id IS NULL",
        "faktura_zakupu_id IS NULL",
        "id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_bez_dopasowania)",
        "id NOT IN (SELECT pozycja_id FROM bank_propozycja_decyzja)",
        "id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie)",
        "id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie_zakup)",
        # Ruch zaliczki zablokowuje pozycję tylko, dopóki jego dekret jest czynny: storno zwalnia wpłatę.
        "id NOT IN (SELECT z.pozycja_id FROM zaliczka_ruch_wyciagu AS z JOIN dekret AS d ON d.id = z.dekret_id "
        "WHERE d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL)",
    ]
    parametry: list[object] = []
    if okres is not None:
        warunki.append("substr(data_waluty, 1, 7) = ?")
        parametry.append(okres)
    sql = (
        "SELECT id, data_waluty, kwota, opis, rachunek_wlasny FROM wyciag_pozycja "
        f"WHERE {' AND '.join(warunki)} ORDER BY id"
    )
    return conn.execute(sql, parametry).fetchall()


def pozycje_nierozliczone(conn: sqlite3.Connection, *, okres: str | None = None) -> tuple[PozycjaNierozliczona, ...]:
    """Czysty ODCZYT: pozycje wyciągu bez przypisanej faktury (obie FK
    `NULL`) i bez decyzji o propozycji wpisu, opcjonalnie ograniczone do
    miesiąca `okres` ('RRRR-MM'). NIC nie zapisuje do bazy — w przeciwieństwie do `dopasuj_wszystkie`,
    które przy liczeniu TEGO SAMEGO zbioru od razu zapisuje 'pewne'
    dopasowania i wpis do dziennika zdarzeń.

    Do użycia przez ekrany, które mają tylko POKAZAĆ liczbę/nierozliczone
    pozycje (np. krok "Bank" procesu rozliczenia miesiąca) — wywołanie
    tej funkcji nigdy nie zmienia ksiąg, więc bezpiecznie wołać ją przy
    samym rysowaniu ekranu, bez transakcji zapisu."""
    wiersze = wiersze_nierozliczone(conn, okres=okres)
    return tuple(
        PozycjaNierozliczona(
            pozycja_id=w["id"],
            data_waluty=date.fromisoformat(w["data_waluty"]),
            kwota=_dec(w["kwota"]),
            opis=w["opis"] or "",
        )
        for w in wiersze
    )


def ocen_pozycje(conn: sqlite3.Connection, pozycja: sqlite3.Row, *, roznica_w_kpir: bool) -> Kandydat | None:
    """Ocena jednej pozycji wyciągu w tej samej kolejności co przy `dopasuj_wszystkie`: kandydat z `dopasuj_pozycje`,
    potem odmowy (MPP, para cofnięta, waluta, reszta, nadpłata, ręczna wpłata). Każda odmowa zmienia pewność na
    `niepewne` i wpisuje w `przeszkoda` powód, dla którego automat nie zatwierdza pary. Dla kwoty 0 nie ma oceny.
    Nic nie zapisuje: zapis i ostrzeżenia należą do `dopasuj_wszystkie` i do rozstrzygnięcia."""
    kwota = _dec(pozycja["kwota"])
    if kwota == 0:
        return None
    kandydat = dopasuj_pozycje(conn, pozycja["id"])
    # Przeszkodę ustawia tylko odmowa, która zmienia pewne na niepewne. Cofnięta para ma pierwszeństwo przed MPP.
    cofnieta = kandydat is not None and kandydat.pewnosc == "pewne" and _para_cofnieta(conn, pozycja["id"], kandydat)
    if kandydat is not None and kandydat.typ == "zakup" and _brak_odpowiedzi_mpp(conn, pozycja, kandydat.faktura_id):
        # Ta sama odmowa co w ręcznym zatwierdzeniu: program nie wie, czy zapłata poszła w MPP.
        kandydat = replace(
            kandydat,
            pewnosc="niepewne",
            powod=f"{kandydat.powod}; opis wyciągu nie mówi, czy zapłacono w MPP, odpowiedz przy rozstrzygnięciu (`--mpp`)",
            przeszkoda=("cofnieta" if cofnieta else "mpp") if kandydat.pewnosc == "pewne" else "",
        )
    if kandydat is not None and kandydat.pewnosc == "pewne" and cofnieta:
        # Właściciel cofnął tę parę: zostaje do przejrzenia, a nie wraca sama jako pewna.
        kandydat = replace(
            kandydat,
            pewnosc="niepewne",
            powod=f"{kandydat.powod}; ta para była cofnięta, zatwierdź ją ręcznie",
            przeszkoda="cofnieta",
        )
    if (
        kandydat is not None
        and kandydat.pewnosc == "pewne"
        and roznica_w_kpir
        and _waluta_faktury(conn, kandydat.typ, kandydat.faktura_id) != _PLN
    ):
        # Zapis bez różnicy kursowej zostawiałby w KPiR brak wpisu art. 24c na zawsze, bo pozycja
        # przypisana automatycznie nie wraca do ręcznego rozstrzygnięcia. Kurs podaje człowiek.
        kandydat = replace(
            kandydat, pewnosc="niepewne", powod=f"{kandydat.powod}; {_POWOD_KURSU_KPIR}", przeszkoda="waluta"
        )
    if (
        kandydat is not None
        and kandydat.pewnosc == "pewne"
        and _waluta_faktury(conn, kandydat.typ, kandydat.faktura_id) == _PLN
    ):
        # Ta sama reguła co przy ręcznym przypisaniu: faktura bez reszty albo płatność ponad nią nie jest pewna.
        zostalo = _reszta_przed_platnoscia(
            conn, kandydat.typ, kandydat.faktura_id, date.fromisoformat(pozycja["data_waluty"])
        )
        if zostalo is None or zostalo <= 0 or abs(kwota) > zostalo:
            kandydat = replace(
                kandydat,
                pewnosc="niepewne",
                powod=f"{kandydat.powod}; {_powod_reszty(kwota, zostalo)}",
                przeszkoda="reszta",
            )
    if kandydat is not None and kandydat.pewnosc == "pewne":
        # Ta sama odmowa co w ręcznym zatwierdzeniu: nadpłata na metodzie kasowej blokuje JPK.
        przekroczenie = podatki_vat_kasowy.przekroczenie_brutto(
            conn, kandydat.typ, kandydat.faktura_id, abs(kwota)
        )
        if przekroczenie is not None:
            kandydat = replace(
                kandydat, pewnosc="niepewne", powod=f"{kandydat.powod}; {przekroczenie}", przeszkoda="nadplata"
            )
    if kandydat is not None and kandydat.pewnosc == "pewne":
        # Ta sama wpłata ręcznie i z wyciągu liczy się w JPK dwa razy: zostaje do przejrzenia.
        duplikat = podatki_vat_kasowy.reczna_ta_sama_wplata(
            conn,
            kandydat.typ,
            kandydat.faktura_id,
            date.fromisoformat(pozycja["data_waluty"]),
            abs(kwota),
        )
        if duplikat is not None:
            kandydat = replace(
                kandydat, pewnosc="niepewne", powod=f"{kandydat.powod}; {duplikat}", przeszkoda="reczna_wplata"
            )
    return kandydat


def dopasuj_wszystkie(conn: sqlite3.Connection, *, roznica_w_kpir: bool = True) -> RaportDopasowania:
    """MUTUJE bazę (patrz `pozycje_nierozliczone` wyżej, jeśli chodzi
    wyłącznie o odczyt liczby/listy nierozliczonych pozycji — ta funkcja
    NIE nadaje się do rysowania ekranu, bo przy okazji zapisuje 'pewne'
    dopasowania).

    `roznica_w_kpir=True` (KPiR) oznacza, że różnicę kursową liczy program
    przy zapłacie, a ta wymaga kursu NBP, którego automat nie zna. Para z
    fakturą w walucie obcej nie jest więc zapisywana: idzie do przejrzenia z
    uzasadnieniem, o jaki kurs chodzi. Spółka (`False`) rozlicza różnicę przy
    domknięciu rozrachunków i tu nic nie zmienia.

    Przechodzi po wszystkich niedopasowanych pozycjach wyciągu
    (`faktura_sprzedazy_id IS NULL AND faktura_zakupu_id IS NULL`),
    zapisuje automatycznie WYŁĄCZNIE kandydatów `pewne`, resztę zwraca
    jako listę do ręcznego przejrzenia (i oznacza w bazie
    `pewnosc_dopasowania='niepewne'`, żeby dało się je odpytać wprost,
    bez ponownego przeliczania).

    Wybór niedopasowanych pozycji, liczenie kandydatów i zapis wyniku są
    w JEDNEJ transakcji. To nie jest kosmetyka: kryterium `'pewne'` opiera
    się na tym, że faktura NIE jest jeszcze przypisana do żadnej innej
    pozycji wyciągu (`id NOT IN (SELECT ...)` w `_dopasuj_sprzedaz` /
    `_dopasuj_zakup`). Do to sprawdzenie leżało poza transakcją,
    a commit szedł po każdym UPDATE — dwa równoległe dopasowania mogły
    więc jednocześnie zobaczyć tę samą fakturę jako wolną i obie uznać
    swoją pozycję za 'pewną'. `BEGIN IMMEDIATE` na całym przebiegu
    domyka tę szczelinę."""
    conn.row_factory = sqlite3.Row
    dopasowane: list[int] = []
    do_przejrzenia: list[WierszDoPrzejrzenia] = []
    ostrzezenia: list[str] = []

    with transakcja(conn):
        pozycje = wiersze_nierozliczone(conn)

        for p in pozycje:
            kwota = _dec(p["kwota"])
            if kwota == 0:
                continue
            kandydat = ocen_pozycje(conn, p, roznica_w_kpir=roznica_w_kpir)
            if kandydat is not None and kandydat.pewnosc == "pewne":
                kolumna = "faktura_sprzedazy_id" if kandydat.typ == "sprzedaz" else "faktura_zakupu_id"
                if kandydat.typ == "zakup":
                    # Znacznik MPP idzie w tym samym zapisie co dopasowanie, inaczej licznik progu go nie widzi.
                    conn.execute(
                        f"UPDATE wyciag_pozycja SET {kolumna} = ?, pewnosc_dopasowania = 'pewne', zaplata_mpp = ? "
                        "WHERE id = ?",
                        (kandydat.faktura_id, _znacznik_mpp_z_opisu(conn, p["opis"] or "", kandydat.faktura_id), p["id"]),
                    )
                else:
                    conn.execute(
                        f"UPDATE wyciag_pozycja SET {kolumna} = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
                        (kandydat.faktura_id, p["id"]),
                    )
                dziennik.zapisz(
                    conn,
                    operacja="dopasowanie_platnosci",
                    encja="wyciag_pozycja",
                    dane_po={"id": p["id"], "typ": kandydat.typ, "faktura_id": kandydat.faktura_id, "powod": kandydat.powod},
                )
                dopasowane.append(p["id"])
                ostrzezenie = _ostrzezenie_wyplaty_walutowej(conn, p["rachunek_wlasny"], kwota, roznica_w_kpir)
                if ostrzezenie is not None:
                    ostrzezenia.append(ostrzezenie)
                if kandydat.typ == "zakup":
                    ostrzezenie_rr = _ostrzezenie_faktury_rr(conn, kandydat.faktura_id)
                    if ostrzezenie_rr is not None:
                        ostrzezenia.append(ostrzezenie_rr)
            else:
                if kandydat is not None:
                    conn.execute(
                        "UPDATE wyciag_pozycja SET pewnosc_dopasowania = 'niepewne' WHERE id = ?",
                        (p["id"],),
                    )
                powod_braku = "" if kandydat is not None else powod_braku_waluty(conn, p["rachunek_wlasny"])
                do_przejrzenia.append(
                    WierszDoPrzejrzenia(
                        pozycja_id=p["id"],
                        kwota=kwota,
                        opis=p["opis"] or "",
                        kandydat=kandydat,
                        powod_braku=powod_braku,
                    )
                )

    return RaportDopasowania(
        dopasowane_automatycznie=tuple(dopasowane),
        do_przejrzenia=tuple(do_przejrzenia),
        ostrzezenia=tuple(ostrzezenia),
    )


def sprawdz_niezajeta(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Pozycja, której kwota już poszła gdzie indziej, nie jest do rozstrzygnięcia. Dotyczy to rozdzielonej
    zapłaty zakupu (`rozdziel_zaplate_zakupu`, przydziały w `wyciag_pozycja_przypisanie_zakup`), rozdzielonej
    wpłaty (`rozdziel_wplate`, przydziały w `wyciag_pozycja_przypisanie`) i pozycji zaksięgowanej jako ruch zaliczki
    (`zaliczka_ruch_wyciagu`). Wszystkie mają FK na pozycji równe NULL, więc sama kolumna faktury tego nie pokazuje.
    Każda droga rozstrzygnięcia (zatwierdzenie, brak dopasowania, propozycja wpisu, ponowny rozdział) odmawia tu,
    zanim cokolwiek zapisze, inaczej ta sama wpłata pokrywałaby kilka pozycji naraz."""
    if conn.execute(
        "SELECT 1 FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? LIMIT 1", (pozycja_id,)
    ).fetchone() is not None:
        raise BankError(
            f"Zapłata id={pozycja_id} jest już rozdzielona na faktury zakupu. Najpierw cofnij rozdział poleceniem "
            f"`bank cofnij-rozdzial-zakupu --pozycja {pozycja_id}`, a dopiero potem rozstrzygaj pozycję.",
            kod="bank.rozdzial_juz_rozdzielona",
        )
    if conn.execute(
        "SELECT 1 FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ? LIMIT 1", (pozycja_id,)
    ).fetchone() is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} jest rozdzielona na faktury. Najpierw cofnij rozdział poleceniem "
            f"`bank cofnij-przypisanie --pozycja {pozycja_id}`, a potem rozstrzygnij pozycję od nowa.",
            kod="bank.pozycja_juz_rozstrzygnieta",
        )
    if conn.execute(
        "SELECT 1 FROM zaliczka_ruch_wyciagu AS z JOIN dekret AS d ON d.id = z.dekret_id "
        "WHERE z.pozycja_id = ? AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL LIMIT 1",
        (pozycja_id,),
    ).fetchone() is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} jest już zaksięgowana jako ruch zaliczki w księgach. Nie rozstrzyga się jej "
            "drugi raz; najpierw cofnij zapis zaliczki w księgach (storno).",
            kod="bank.pozycja_juz_rozstrzygnieta",
        )


def _pobierz_pozycje_do_rozstrzygniecia(conn: sqlite3.Connection, pozycja_id: int) -> sqlite3.Row:
    """Wspólna walidacja `zatwierdz_dopasowanie`/`oznacz_bez_dopasowania`
    pozycja musi istnieć I musi być NADAL do przejrzenia
    — ani FK ustawione (już dopasowana), ani wcześniejszy wpis w
    `wyciag_pozycja_bez_dopasowania` (już rozstrzygnięta jako „brak
    dopasowania"), ani rozdział na faktury zakupu (`wyciag_pozycja_przypisanie_zakup`). Podwójne rozstrzygnięcie tej samej pozycji jest
    błędem programisty/UI (przycisk powinien zniknąć z listy po
    pierwszym rozstrzygnięciu — patrz `wiersze_nierozliczone`), nie
    czymś, co ma się cicho powieść po raz drugi."""
    conn.row_factory = sqlite3.Row
    pozycja = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    if pozycja is None:
        raise BankError(
            f"Brak pozycji wyciągu id={pozycja_id}", kod="bank.nieznana_pozycja_wyciagu"
        )
    if pozycja["faktura_sprzedazy_id"] is not None or pozycja["faktura_zakupu_id"] is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} jest już dopasowana do faktury — nie jest do przejrzenia.",
            kod="bank.pozycja_juz_rozstrzygnieta",
        )
    juz_bez_dopasowania = conn.execute(
        "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    if juz_bez_dopasowania is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma już zapisane rozstrzygnięcie „brak dopasowania”.",
            kod="bank.pozycja_juz_rozstrzygnieta",
        )
    sprawdz_niezajeta(conn, pozycja_id)
    z_propozycja = conn.execute(
        "SELECT 1 FROM bank_propozycja_decyzja WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    if z_propozycja is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma już rozstrzygniętą propozycję wpisu — nie jest do przejrzenia.",
            kod="bank.propozycja_rozstrzygnieta",
        )
    return pozycja


def _przyczyna_braku_kwoty_pln(blad: BankError) -> str:
    """Czego brakuje do kwoty faktury w złotych. Przyczynę niesie `__cause__` błędu z `kwoty_pln_zakupu`, tym samym
    odczytem co `uslugi.skrzynka._naprawa_braku_kwoty_pln`. Ta ścieżka zna dwie przyczyny: plik XML zakupu
    (`ZakupXmlError`) i kurs (`rejestr_vat.kurs_vat_brak`), więc reszta to kurs. Dokładny komunikat źródła jest w `str(blad)`."""
    if isinstance(blad.__cause__, ZakupXmlError):
        return "brakuje czytelnego pliku XML zakupu"
    if isinstance(blad.__cause__, KsiegiError):
        return rv_model.opis_braku_oryginalu(blad.__cause__.kod)
    return "brakuje kursu"


def _ponad_progiem_mpp_lub_bez_kursu(conn: sqlite3.Connection, faktura_id: int, data_platnosci: date) -> bool:
    """Brutto faktury w złotych ponad prógem MPP. Brak kursu traktuje się jak ponad próg: program nie zgaduje."""
    try:
        _, brutto_pln = kwoty_pln_zakupu(conn, faktura_id)
    except BankError as blad:
        if blad.kod != "bank.mpp_brak_kursu":
            raise
        return True
    return brutto_pln > rejestr_regul.wartosc(rejestr_regul.VAT_PROG_MPP_BRUTTO, data_platnosci)


def _ustal_zaplate_mpp(
    conn: sqlite3.Connection, pozycja: sqlite3.Row, faktura_id: int, odpowiedz: bool | None
) -> int | None:
    """Znacznik MPP przy zapłacie za fakturę zakupu. Źródłem jest opis wyciągu (`/VAT/` z kwotą
    podatku tej faktury), a odpowiedź człowieka tylko wtedy, gdy opis nic nie mówi. Program nie
    przyjmuje odpowiedzi domyślnej: gdy faktura podlega MPP, brak i odpowiedzi, i opisu to odmowa.
    Opis z kwotą innej faktury nie świadczy o tej, więc się go nie bierze."""
    faktura = conn.execute(
        "SELECT numer_faktury, sciezka_xml FROM faktura_zakupu WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if faktura is None:
        raise BankError(f"Brak faktury zakupu id={faktura_id}", kod="bank.nieznana_faktura")
    data_platnosci = date.fromisoformat(pozycja["data_waluty"])
    kwota_z_opisu = kwota_vat_w_opisie(pozycja["opis"] or "")
    vat_pln = vat_pln_zakupu_lub_none(conn, faktura_id)
    if kwota_z_opisu is not None and vat_pln is not None and kwota_z_opisu == vat_pln:
        if odpowiedz is False:
            raise BankError(
                "Opis wyciągu niesie podpole /VAT/ z kwotą podatku tej faktury, czyli zapłatę w MPP, "
                "a odpowiedź mówi „nie”. Popraw odpowiedź albo sprawdź, którą fakturę pozycja pokrywa.",
                kod="bank.mpp_sprzeczne",
            )
        return 1
    if odpowiedz is None:
        try:
            podlega = obowiazek_mpp(conn, faktura_id, data_platnosci)
        except BankError as blad:
            if blad.kod != "bank.mpp_brak_kursu":
                raise
            raise BankError(
                f"Faktura {faktura['numer_faktury'] or faktura_id} nie ma kwoty w złotych, bo "
                f"{_przyczyna_braku_kwoty_pln(blad)}, więc nie wiadomo, czy przekracza próg MPP. {blad} "
                "Bez tego wskaż: `--mpp tak` albo `--mpp nie`.",
                kod="bank.mpp_brak_odpowiedzi",
            ) from blad
        if podlega is None and xml_nieczytelny(faktura["sciezka_xml"]):
            if _ponad_progiem_mpp_lub_bez_kursu(conn, faktura_id, data_platnosci):
                raise BankError(
                    f"Nie da się odczytać pliku {Path(faktura['sciezka_xml']).name} faktury "
                    f"{faktura['numer_faktury'] or faktura_id}, więc nie wiadomo, czy P_18A wymaga MPP. "
                    "Brutto przekracza próg MPP albo nie ma kwoty w złotych. Wskaż: `--mpp tak` albo `--mpp nie`.",
                    kod="bank.mpp_brak_odpowiedzi",
                )
        if podlega:
            raise BankError(
                f"Faktura {faktura['numer_faktury'] or faktura_id} podlega MPP (P_18A = 1, kwota "
                "powyżej progu), a opis wyciągu nie mówi, jak zapłacono. Wskaż: `--mpp tak` albo `--mpp nie`.",
                kod="bank.mpp_brak_odpowiedzi",
            )
        return None
    return 1 if odpowiedz else 0


def _przelew_mpp_rozdzialu(
    conn: sqlite3.Connection, pozycja: sqlite3.Row, faktury_ids: list[int], zaplata_mpp: bool | None
) -> bool:
    """Czy przelew rozdziału poszedł w MPP: `/VAT/` w opisie równa się sumie VAT wszystkich faktur rozdziału.
    Taki przelew jest jedną zapłatą w MPP, więc każda faktura dostaje znacznik 1 jak przy odpowiedzi „tak”, a odpowiedź
    „nie” odmawia kodem `bank.mpp_sprzeczne` przed zapisem. Brak `/VAT/`, nieznany VAT którejkolwiek faktury (waluta
    bez kursu) zostawiają dotychczasowe zachowanie: wtedy wynik to `False`."""
    kwota_z_opisu = kwota_vat_w_opisie(pozycja["opis"] or "")
    if kwota_z_opisu is None:
        return False
    vat: list[Decimal] = []
    for faktura_id in faktury_ids:
        kwota_vat = vat_pln_zakupu_lub_none(conn, faktura_id)
        if kwota_vat is None:
            return False
        vat.append(kwota_vat)
    if sum(vat, Decimal("0")) != kwota_z_opisu:
        return False
    if zaplata_mpp is False:
        raise BankError(
            "Opis wyciągu niesie podpole /VAT/ równe sumie VAT faktur tego rozdziału, czyli zapłatę w MPP, "
            "a odpowiedź mówi „nie”. Popraw odpowiedź albo sprawdź, które faktury pozycja pokrywa.",
            kod="bank.mpp_sprzeczne",
        )
    return True


def _brak_odpowiedzi_mpp(conn: sqlite3.Connection, pozycja: sqlite3.Row, faktura_id: int) -> bool:
    """Czy automat nie wie, czy zapłata poszła w MPP. Opis z /VAT/ to odpowiedź. Bez niej P_18A = 1 albo P_18A
    nieodczytany (`obowiazek_mpp` = None, brak XML) przy brutto powyżej progu to brak odpowiedzi: program nie zgaduje,
    więc para idzie do przejrzenia. Tylko P_18A = 0, brak obowiązku albo brutto do progu pozwala zapisać 'pewne'."""
    try:
        znacznik = _ustal_zaplate_mpp(conn, pozycja, faktura_id, None)
    except BankError as blad:
        if blad.kod != "bank.mpp_brak_odpowiedzi":
            raise
        return True
    if znacznik is not None:
        return False
    data_platnosci = date.fromisoformat(pozycja["data_waluty"])
    podlega = obowiazek_mpp(conn, faktura_id, data_platnosci)
    if podlega is not None:
        # Brak kwoty w złotych przy P_18A = 1 kończy się wyżej odmową `bank.mpp_brak_odpowiedzi`, więc tu kwota w złotych jest.
        return podlega is not False
    # P_18A nieznane: obowiązek MPP może istnieć tylko przy kwocie ponad próg (art. 108a ust. 1a ustawy o VAT), więc
    # najpierw sprawdzamy brutto w złotych. Brutto do progu znaczy brak obowiązku bez pytania. Bez kwoty w złotych nie wiadomo,
    # czy próg przekroczono, więc pytamy dalej.
    try:
        _, brutto_pln = kwoty_pln_zakupu(conn, faktura_id)
    except BankError as blad:
        if blad.kod != "bank.mpp_brak_kursu":
            raise
        return True
    return brutto_pln > rejestr_regul.wartosc(rejestr_regul.VAT_PROG_MPP_BRUTTO, data_platnosci)


def _odpowiedz_mpp_dla_przydzialu(
    conn: sqlite3.Connection, pozycja: sqlite3.Row, faktura_id: int, zaplata_mpp: bool | None
) -> bool | None:
    """Odpowiedź z przelewu na pytanie o MPP dla jednej faktury rozdziału. „Tak” obejmuje każdą fakturę, bo przelew
    w MPP jest jeden: bez znacznika przy fakturze bez obowiązku MPP komunikat o koszcie kazałby zmniejszyć koszt,
    choć zapłacono w MPP. „Nie” dostaje tylko faktura, która wymaga odpowiedzi (obowiązek jest albo nie jest pewny,
    albo opis już odpowiada); pozostałe zostają bez znacznika (`None`)."""
    if zaplata_mpp is not False:
        return zaplata_mpp
    if _brak_odpowiedzi_mpp(conn, pozycja, faktura_id):
        return zaplata_mpp
    return zaplata_mpp if _ustal_zaplate_mpp(conn, pozycja, faktura_id, None) is not None else None


_POWOD_KURSU_KPIR = (
    "faktura w walucie obcej w KPiR: różnica kursowa z art. 24c wymaga kursu NBP, więc pozycja idzie "
    "do rozstrzygnięcia ręcznego z kursem (bank rozstrzygnij --kurs)"
)


def _waluta_faktury(conn: sqlite3.Connection, typ: str, faktura_id: int) -> str | None:
    tabela = "faktura_sprzedazy" if typ == "sprzedaz" else "faktura_zakupu"
    wiersz = conn.execute(f"SELECT waluta FROM {tabela} WHERE id = ?", (faktura_id,)).fetchone()
    return None if wiersz is None else wiersz[0]


def _sprawdz_fakture_dopasowania(
    conn: sqlite3.Connection,
    typ: str,
    faktura_id: int,
    kwota: Decimal,
    pozycja_id: int,
    waluta_rachunku: str | None,
    *,
    zgoda_na_nadplate: bool = False,
) -> None:
    """Faktura wskazana ręcznie: istnieje, jest wystawiona, a wpływ i wypłata zgadzają się z jej kierunkiem.
    Korekta zmniejszająca ma brutto ujemne, więc jej zwrot idzie w drugą stronę. Faktura w złotych
    nie zamyka się płatnością z rachunku w innej walucie (automat wymaga tej samej waluty) i nie
    przyjmuje kolejną płatność tylko do wysokości reszty do zapłaty (wpłata częściowa), a nadpłatę odmawia."""
    if typ == "sprzedaz":
        faktura = conn.execute(
            "SELECT numer, brutto, status, waluta FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()
    else:
        faktura = conn.execute(
            "SELECT COALESCE(numer_faktury, 'id ' || id) AS numer, brutto, 'przyjeta' AS status, waluta, "
            "anulowany_powod FROM faktura_zakupu WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    if faktura is None:
        raise BankError(f"Brak faktury o id={faktura_id}.", kod="bank.nieznana_faktura")
    if typ != "sprzedaz" and faktura["anulowany_powod"] is not None:
        raise BankError(
            f"Faktura {faktura['numer']} jest wycofana ({faktura['anulowany_powod']}), więc nie ma czego opłacić.",
            kod="bank.faktura_wycofana",
        )
    if faktura["status"] not in _STATUSY_FAKTURY_WYSTAWIONEJ:
        raise BankError(
            f"Faktura {faktura['numer']} nie jest wystawiona (stan: {faktura['status']}), więc nie ma czego opłacić.",
            kod="bank.faktura_niewystawiona",
        )
    wplyw = (_dec(faktura["brutto"]) > 0) == (typ == "sprzedaz")
    if (kwota > 0) != wplyw:
        raise BankError(
            f"Pozycja wyciągu na {kwota} to {'wpływ' if kwota > 0 else 'wypłata'}, a faktura {faktura['numer']} "
            f"wymaga {'wpływu' if wplyw else 'wypłaty'}. Sprawdź numer faktury.",
            kod="bank.kierunek_platnosci",
        )
    if waluta_rachunku is None:
        # Bez waluty rachunku nie wiadomo, czy kwota wyciągu jest w złotych, więc program nie przypisuje.
        raise BankError(
            f"Rachunek pozycji nie ma waluty w kartotece, więc nie wiadomo, w jakiej walucie jest kwota wyciągu. "
            "Dodaj rachunek albo ustaw jego walutę (`bank rachunek ustaw-walute`). Przypisanie nie zostało zapisane.",
            kod="bank.brak_waluty_rachunku",
        )
    if faktura["waluta"] == "PLN" and waluta_rachunku != "PLN":
        raise BankError(
            f"Faktura {faktura['numer']} jest w złotych, a wyciąg idzie z rachunku w walucie {waluta_rachunku}. "
            "Przypisanie nie zostało zapisane.",
            kod="bank.waluta_nie_zgadza",
        )
    kolumna = "faktura_sprzedazy_id" if typ == "sprzedaz" else "faktura_zakupu_id"
    oplacona = conn.execute(
        f"SELECT id FROM wyciag_pozycja WHERE {kolumna} = ? AND id <> ? LIMIT 1",
        (faktura_id, pozycja_id),
    ).fetchone()
    if oplacona is None and typ == "sprzedaz":
        # Wpłata rozdzielona (`rozdziel_wplate`) też opłaca fakturę.
        oplacona = conn.execute(
            "SELECT pozycja_id AS id FROM wyciag_pozycja_przypisanie WHERE faktura_sprzedazy_id = ? AND pozycja_id <> ? LIMIT 1",
            (faktura_id, pozycja_id),
        ).fetchone()
    if oplacona is None and typ == "zakup":
        # Zapłata rozdzielona (`rozdziel_zaplate_zakupu`) też opłaca fakturę zakupu.
        oplacona = conn.execute(
            "SELECT pozycja_id AS id FROM wyciag_pozycja_przypisanie_zakup "
            "WHERE faktura_zakupu_id = ? AND pozycja_id <> ? LIMIT 1",
            (faktura_id, pozycja_id),
        ).fetchone()
    if faktura["waluta"] == "PLN":
        # Wpłata częściowa jest modelowana: rozrachunki odejmują każdą płatność od należności.
        # Odmowa jest tam, gdzie reszty już nie ma (faktura opłacona), albo płatność by ją przekroczyła. Nadpłatę
        # odmawia też pierwsza płatność, bo reszta liczy wpłaty z wyciągu, przydziały i zapłaty ręczne. Brak reszty
        # sprzedaży bez wcześniejszej płatności z wyciągu nie odmawia tu: zapłata ręczna VAT kasowego ma własny
        # komunikat o przekroczeniu brutto. Zakup opłacony w całości poza wyciągiem (gotówka) odmawia tu.
        # Korekty liczy się do daty waluty tej pozycji: korekta wystawiona później nie pomniejsza jeszcze należności.
        data_waluty = date.fromisoformat(
            str(conn.execute("SELECT data_waluty FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0])
        )
        zostalo = _reszta_przed_platnoscia(conn, typ, faktura_id, data_waluty)
        if zostalo is None:
            raise BankError(
                f"Nie wiadomo, ile pokryły wcześniejsze zapłaty faktury {faktura['numer']} w złotych, więc przypisanie "
                "nie zostało zapisane.",
                kod="bank.brak_danych_o_zaplacie",
            )
        # Zero to nic nie zostało, niezależnie od tego, czym faktura została zapłacona albo wyzerowana.
        if zostalo <= 0:
            opis = (
                f"jest już opłacona (pozycja wyciągu id={oplacona[0]})"
                if oplacona is not None
                else "nie ma już czego zapłacić: zapłacono ją gotówką, korektą albo wcześniejszą nadpłatą"
            )
            raise BankError(
                f"Faktura {faktura['numer']} w złotych {opis}. Przypisanie nie zostało zapisane.",
                kod="bank.faktura_juz_oplacona",
            )
        if abs(kwota) > zostalo and not zgoda_na_nadplate:
            raise BankError(
                f"Płatność {abs(kwota)} zł przekracza resztę do zapłaty {zostalo} zł za fakturę {faktura['numer']}. "
                "Przypisanie nie zostało zapisane. Jeśli nadpłata jest zamierzona, potwierdź zgodę na nadpłatę "
                "(`--zgoda-na-nadplate` w `bank rozstrzygnij` albo `bank rozdziel`, na stronie i w oknie pole zgody): "
                "program przypisze płatność i pokaże kwotę do zwrotu w raporcie rozrachunków.",
                kod="bank.nadplata_faktury",
            )


def _suma_kwot(conn: sqlite3.Connection, sql: str, faktura_id: int) -> Decimal:
    """Suma kolumny kwot (Decimal jako TEXT) z zapytania po jednej fakturze. Pusta suma to zero."""
    return sum((_dec(wiersz[0]) for wiersz in conn.execute(sql, (faktura_id,)).fetchall()), Decimal("0"))


def _reszta_przed_platnoscia(conn: sqlite3.Connection, typ: str, faktura_id: int, data_waluty: date) -> Decimal | None:
    """Ile zostaje do zapłaty za fakturę w złotych przed nową płatnością, w wielkości ze znakiem kierunku faktury.
    Dodatnie: tyle jeszcze nie zapłacono. Zero: nic nie zostało (gotówką, korektą, w księgach albo przydziałem).
    Ujemne: nadpłata zapisana wcześniej. `None`: brak danych, bo program nie wie, ile pokryła zapłata z innej waluty.
    Wszystkie wcześniejsze zapłaty pomniejszają resztę: wpłaty z wyciągu, przydziały rozdziału (wpłaty i wydatki),
    zapłaty ręczne (ewidencja VAT kasowego, a przy zakupie także zapłata bez rachunku). Sprzedaż liczy
    `rozrachunki.saldo_faktury_sprzedazy` (z korektami), zakup `rozrachunki.saldo_zakupu_do_zaplaty`."""
    if typ == "sprzedaz":
        from eliczydlo.bank import rozrachunki  # lokalnie: rozrachunki importuje ten moduł

        wiersz = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
        saldo, _uwaga = rozrachunki.saldo_faktury_sprzedazy(conn, wiersz, korekty_do=data_waluty)
        if saldo is None:
            return None
        reczne = _suma_kwot(conn, "SELECT kwota_brutto FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ?", faktura_id)
        # Korekta zmniejszająca ma należność ujemną, więc jej zostało liczy się w kierunku zwrotu. Ręczna zapłata
        # to zawsze wielkość dodatnia, więc odejmuje się ją od zostało w tym samym kierunku.
        kierunek = Decimal("1") if _dec(wiersz["brutto"]) > 0 else Decimal("-1")
        return kierunek * saldo - reczne
    from eliczydlo.bank import rozrachunki  # lokalnie: tak samo jak przy sprzedaży

    # Kwota wiersza, a nie stan bieżący: korekta RR po zapłacie zmienia resztę dopiero przez wiersz VATRRK.
    # Korekta zakupu ma brutto ujemne, więc wielkości porównuje się bez znaku, tak jak przy sprzedaży.
    brutto = abs(rv_model.kwota_wiersza_zakupu(conn, faktura_id))
    saldo, _uwaga = rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, brutto, _PLN)
    return saldo


def _powod_reszty(kwota: Decimal, zostalo: Decimal | None) -> str:
    """Dlaczego automat nie bierze płatności na tę fakturę w złotych jako pewnej. Nadpłatę przypisuje tylko człowiek."""
    if zostalo is None:
        return "nie wiadomo, ile pokryły wcześniejsze zapłaty tej faktury"
    if zostalo <= 0:
        return "faktura nie ma już czego zapłacić (zapłacona gotówką, korektą albo wcześniejszą płatnością)"
    return f"płatność {abs(kwota)} zł przekracza resztę {zostalo} zł; nadpłatę przypisuje człowiek"


def _ostrzezenie_wyplaty_walutowej(
    conn: sqlite3.Connection, rachunek_wlasny: str, kwota: Decimal, roznica_w_kpir: bool
) -> str | None:
    """Ostrzeżenie, gdy wypłata idzie z rachunku w walucie obcej: zmniejsza środki własne w tej walucie, a różnicy
    kursowej od nich program nie liczy. Podstawa zależy od ksiąg: KPiR liczy się wg PIT, księgi handlowe wg CIT."""
    waluta = waluta_wyciagu(conn, rachunek_wlasny)
    if kwota >= 0 or waluta in (None, _PLN):
        return None
    podstawa = (
        "art. 24c ust. 3 pkt 3 oraz ust. 2 pkt 3 ustawy o PIT"
        if roznica_w_kpir
        else "art. 15a ust. 3 pkt 3 oraz ust. 2 pkt 3 ustawy o CIT"
    )
    return (
        f"Wypłata z rachunku w walucie {waluta} zmniejsza środki własne w tej walucie. "
        f"Program nie liczy różnicy kursowej od tych środków ({podstawa}); "
        "tę różnicę rozlicz poza programem."
    )


def _ostrzezenie_faktury_rr(conn: sqlite3.Connection, faktura_zakupu_id: int) -> str | None:
    """Przelew opłaca wiersz kosztu faktury VAT RR, a zapłaty RR nie ma: samo przypisanie jej nie zapisuje.

    Program nie zapisuje zapłaty RR sam, bo nie zna rachunku ani tytułu rolnika. Mówi więc, co zrobić."""
    wiersz = conn.execute(
        "SELECT numer, id FROM faktura_rr WHERE faktura_zakupu_wystawienia_id = ? AND faktura_zakupu_id IS NULL",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        return None
    return (
        f"Faktura VAT RR {wiersz[0]}: przypisanie przelewu nie zapisuje zapłaty RR. "
        f"Zapisz ją (rr zaplac, id {wiersz[1]}), inaczej nie ma wpisu w rejestrze VAT ani zwrotu."
    )


def zatwierdz_dopasowanie(
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    faktura_id: int,
    typ: str,
    kurs_platnosci: Decimal | None = None,
    zaplata_mpp: bool | None = None,
    kwota_waluty: Decimal | None = None,
    roznica_w_kpir: bool = True,
    data_zlecenia: date | None = None,
    zgoda_na_nadplate: bool = False,
    potwierdz_srodek_trwaly: bool = False,
    bramka_daty_kpir: Callable[[date], None] | None = None,
) -> tuple[str, ...]:
    """Pierwsza z dwóch czynności rozstrzygnięcia NIEPEWNEJ pozycji
    właściciel
    wskazuje KONKRETNEGO kandydata. Niekoniecznie tego samego, którego
    zaproponował `dopasuj_pozycje` — podpowiedź (`WierszDoPrzejrzenia.
    kandydat`) jest podpowiedzią, nie jedyną dopuszczalną odpowiedzią;
    ta funkcja przyjmuje `faktura_id`/`typ` wprost od wołającego.

    Zapisuje FK dokładnie tak, jak `dopasuj_wszystkie` robi to dla
    kandydata `'pewne'` — ręczne potwierdzenie właściciela jest
    przynajmniej tak pewne jak automat, więc `pewnosc_dopasowania`
    idzie na `'pewne'`, nie na nową, trzecią wartość: to wciąż jest
    fakt „ta pozycja odpowiada tej fakturze", tylko stwierdzony przez
    człowieka zamiast reguły.

    `typ` musi być `'sprzedaz'` albo `'zakup'` (jak `Kandydat.typ`) —
    inna wartość to błąd programisty (`ValueError`), sprawdzony tu
    wprost, bo żadna kolumna bazy tego nie pilnuje. Fakturę, której nie ma,
    niewystawioną albo o innym kierunku płatności odrzuca `_sprawdz_fakture_dopasowania`.

    `roznica_w_kpir=False` podaje podmiot na księgach rachunkowych: różnicę kursową
    rozlicza u niego domknięcie rozrachunków, a wpisu KPiR nie ma.

    `data_zlecenia` to data zlecenia przelewu za fakturę zakupu. Rachunek i status VAT dostawcy ocenia się
    na ten dzień, więc program nie zgaduje go z daty waluty. `None` zostawia wartość zapisaną wcześniej."""
    if typ not in ("sprzedaz", "zakup"):
        raise ValueError(f"typ musi być 'sprzedaz' albo 'zakup', dostano {typ!r}")

    # Kurs NBP idzie przez sieć, więc pobiera się go PRZED `BEGIN IMMEDIATE` (jak w `uslugi.kursy.pobierz_kurs_nbp`):
    # blokada pisarza nie może czekać na NBP. Odczyt pozycji tu jest tylko do wyboru kursu; w transakcji
    # wszystko jest sprawdzane ponownie.
    wynik_nbp: nbp.WynikKursu | None = None
    if roznica_w_kpir:
        wiersz_pozycji = conn.execute(
            "SELECT data_waluty, rachunek_wlasny FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
        ).fetchone()
        if wiersz_pozycji is not None:
            wynik_nbp = roznice_kursowe.kurs_nbp_do_zaplaty(
                conn,
                typ=typ,
                faktura_id=faktura_id,
                data_platnosci=date.fromisoformat(str(wiersz_pozycji[0])),
                waluta_rachunku=waluta_wyciagu(conn, wiersz_pozycji[1]),
            )

    with transakcja(conn):
        pozycja = _pobierz_pozycje_do_rozstrzygniecia(conn, pozycja_id)
        # Ręczna zapłata tej samej wpłaty idzie przed resztą: ręczna zapłata już zmniejsza resztę, więc bez tej kolejności
        # odmowa wyszłaby jako nadpłata albo „już opłacona” i zgubiłaby wskazówkę „cofnij”.
        duplikat = podatki_vat_kasowy.reczna_ta_sama_wplata(
            conn, typ, faktura_id, date.fromisoformat(pozycja["data_waluty"]), abs(_dec(pozycja["kwota"]))
        )
        if duplikat is not None:
            raise BankError(duplikat, kod="bank.kasowa_reczna_ta_sama_wplata")
        # Wypłata z rachunku walutowego zjada środki własne w tej walucie, a ich różnicy program nie liczy (C038#9).
        ostrzezenia: list[str] = []
        ostrzezenie = _ostrzezenie_wyplaty_walutowej(
            conn, pozycja["rachunek_wlasny"], _dec(pozycja["kwota"]), roznica_w_kpir
        )
        if ostrzezenie is not None:
            ostrzezenia.append(ostrzezenie)
        if typ == "zakup":
            ostrzezenie_rr = _ostrzezenie_faktury_rr(conn, faktura_id)
            if ostrzezenie_rr is not None:
                ostrzezenia.append(ostrzezenie_rr)
        _sprawdz_fakture_dopasowania(
            conn,
            typ,
            faktura_id,
            _dec(pozycja["kwota"]),
            pozycja_id,
            waluta_wyciagu(conn, pozycja["rachunek_wlasny"]),
            zgoda_na_nadplate=zgoda_na_nadplate,
        )
        przekroczenie = podatki_vat_kasowy.przekroczenie_brutto(conn, typ, faktura_id, abs(_dec(pozycja["kwota"])))
        if przekroczenie is not None:
            raise BankError(przekroczenie, kod="bank.kasowa_przekroczenie_brutto")
        kolumna = "faktura_sprzedazy_id" if typ == "sprzedaz" else "faktura_zakupu_id"
        if typ == "zakup":
            znacznik_mpp = _ustal_zaplate_mpp(conn, pozycja, faktura_id, zaplata_mpp)
        elif zaplata_mpp is not None:
            raise BankError(
                "Oznaczenie MPP dotyczy tylko zapłaty za fakturę zakupu.",
                kod="bank.mpp_nie_dotyczy",
            )
        else:
            znacznik_mpp = None
        if data_zlecenia is not None:
            if typ != "zakup":
                raise BankError(
                    "Data zlecenia przelewu dotyczy tylko zapłaty za fakturę zakupu.",
                    kod="bank.data_zlecenia_nie_dotyczy",
                )
            if data_zlecenia > date.fromisoformat(pozycja["data_waluty"]):
                raise BankError(
                    "Data zlecenia przelewu nie może być późniejsza niż data waluty na wyciągu.",
                    kod="bank.data_zlecenia_po_walucie",
                )
        conn.execute(
            f"UPDATE wyciag_pozycja SET {kolumna} = ?, pewnosc_dopasowania = 'pewne', zaplata_mpp = ?, "
            "data_zlecenia = COALESCE(?, data_zlecenia) WHERE id = ?",
            (
                faktura_id,
                znacznik_mpp,
                None if data_zlecenia is None else data_zlecenia.isoformat(),
                pozycja_id,
            ),
        )
        # Różnica kursowa z art. 24c liczy się w tej samej transakcji: gdy się nie da,
        # przypisanie też nie zostaje zapisane.
        if roznica_w_kpir:
            ostrzezenia.extend(
                roznice_kursowe.zaksieguj_pare(
                    conn,
                    pozycja_id=pozycja_id,
                    faktura_id=faktura_id,
                    typ=typ,
                    kwota=_dec(pozycja["kwota"]),
                    data_platnosci=date.fromisoformat(pozycja["data_waluty"]),
                    waluta_rachunku=waluta_wyciagu(conn, pozycja["rachunek_wlasny"]),
                    kurs_platnosci=kurs_platnosci,
                    kwota_waluty=kwota_waluty,
                    wynik_nbp=wynik_nbp,
                    potwierdz_srodek_trwaly=potwierdz_srodek_trwaly,
                    bramka_daty=bramka_daty_kpir,
                )
            )
        elif kurs_platnosci is not None or kwota_waluty is not None:
            raise BankError(
                "W księgach rachunkowych różnicę kursową liczy domknięcie rozrachunków. Kursu i kwoty w walucie "
                "nie podaje się przy przypisaniu płatności.",
                kod="bank.roznica_w_ksiegach",
            )
        dziennik.zapisz(
            conn,
            operacja="dopasowanie_platnosci_reczne",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_po={
                "id": pozycja_id,
                "typ": typ,
                "faktura_id": faktura_id,
                "recznie": True,
                "zaplata_mpp": znacznik_mpp,
                "data_zlecenia": None if data_zlecenia is None else data_zlecenia.isoformat(),
            },
        )
    return tuple(ostrzezenia)


def _zapamietaj_cofnieta_pare(conn: sqlite3.Connection, pozycja_id: int, typ: str, faktura_id: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO wyciag_pozycja_cofnieta_para (pozycja_id, typ, faktura_id) VALUES (?, ?, ?)",
        (pozycja_id, typ, faktura_id),
    )


def _para_cofnieta(conn: sqlite3.Connection, pozycja_id: int, kandydat: Kandydat) -> bool:
    """Czy właściciel cofnął już tę parę pozycja-faktura. Automat takiej pary nie zatwierdza jako pewnej."""
    return conn.execute(
        "SELECT 1 FROM wyciag_pozycja_cofnieta_para WHERE pozycja_id = ? AND typ = ? AND faktura_id = ?",
        (pozycja_id, kandydat.typ, kandydat.faktura_id),
    ).fetchone() is not None


def cofnij_przypisanie(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Cofa przypisanie pozycji wyciągu do faktury, ręczne albo automatyczne (C038#8, C002#5). Zdejmuje FK faktury,
    przydziały rozdzielonej wpłaty i różnicę kursową (storno w KPiR, patrz `roznice_kursowe.cofnij_pare`). Pewność
    wraca na `niepewne`, żeby automat nie przypiął tej samej pary z powrotem bez decyzji człowieka.

    Odmawia przed jakimkolwiek zapisem, gdy przypisanie jest już w księgach: pozycja ma rozliczenie rozrachunku
    (`bank.cofniecie_rozliczone`, z poleceniem `ksiegi rozrachunki cofnij`), a jej faktura ma późniejszą płatność
    przy pozycji z różnicą kursową (`bank.cofniecie_inna_zaplata`). Cofnięcie zdejmuje tylko przypisanie w wyciągu,
    nie zapis w księgach. Odmawia też, gdy pozycja ma czynny dekret wpłaty (`bank.cofniecie_dekret_czynny`): najpierw
    storno tego dekretu, bo księgi już zdjęły dług tą wpłatą. Zapłaty rozdzielonej na faktury zakupu nie cofa:
    od tego jest `cofnij_rozdzial_zakupu` (`bank.rozdzial_juz_rozdzielona`)."""
    conn.row_factory = sqlite3.Row
    with transakcja(conn):
        pozycja = conn.execute(
            "SELECT id, faktura_sprzedazy_id, faktura_zakupu_id, zaplata_mpp FROM wyciag_pozycja WHERE id = ?",
            (pozycja_id,),
        ).fetchone()
        if pozycja is None:
            raise BankError(f"Brak pozycji wyciągu o numerze {pozycja_id}.", kod="bank.nieznana_pozycja_wyciagu")
        if conn.execute(
            "SELECT 1 FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? LIMIT 1", (pozycja_id,)
        ).fetchone() is not None:
            raise BankError(
                f"Zapłata id={pozycja_id} jest rozdzielona na faktury zakupu. Cofnij rozdział poleceniem "
                f"`bank cofnij-rozdzial-zakupu --pozycja {pozycja_id}`.",
                kod="bank.rozdzial_juz_rozdzielona",
            )
        ma_przydzialy = (
            conn.execute(
                "SELECT 1 FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ? LIMIT 1", (pozycja_id,)
            ).fetchone()
            is not None
        )
        if pozycja["faktura_sprzedazy_id"] is None and pozycja["faktura_zakupu_id"] is None and not ma_przydzialy:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} nie ma przypisania do cofnięcia.", kod="bank.brak_przypisania"
            )
        if pozycja["faktura_sprzedazy_id"] is not None or pozycja["faktura_zakupu_id"] is not None:
            kolumna = "faktura_sprzedazy_id" if pozycja["faktura_sprzedazy_id"] is not None else "faktura_zakupu_id"
            # Różnica kursowa tej pozycji liczy się od wcześniejszej zapłaty, więc późniejsza zapłata tej samej faktury
            # musi zniknąć pierwsza. Bez różnicy (raty w złotych) kolejność cofania jest dowolna.
            ma_roznice = conn.execute("SELECT 1 FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()
            inna = None
            if ma_roznice is not None:
                inna = conn.execute(
                    f"SELECT id FROM wyciag_pozycja WHERE {kolumna} = ? AND id > ? LIMIT 1",
                    (pozycja[kolumna], pozycja_id),
                ).fetchone()
            if inna is None and ma_roznice is not None and kolumna == "faktura_sprzedazy_id":
                inna = conn.execute(
                    "SELECT pozycja_id AS id FROM wyciag_pozycja_przypisanie "
                    "WHERE faktura_sprzedazy_id = ? AND pozycja_id > ? LIMIT 1",
                    (pozycja[kolumna], pozycja_id),
                ).fetchone()
            if inna is not None:
                raise BankError(
                    f"Ta faktura ma późniejszą zapłatę w pozycji wyciągu id={inna['id']}. Różnica kursowa tej pozycji "
                    "liczy się od wcześniejszej zapłaty, więc najpierw cofnij późniejszą, a potem tę pozycję.",
                    kod="bank.cofniecie_inna_zaplata",
                )
        rozliczenie = conn.execute(
            "SELECT id FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ? LIMIT 1", (pozycja_id,)
        ).fetchone()
        if rozliczenie is not None:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} jest już rozliczona w księgach (rozliczenie id={rozliczenie['id']}). "
                "Cofnięcie przypisania nie zdejmuje tego rozliczenia, więc nie zostało wykonane. Najpierw cofnij "
                f"rozliczenie poleceniem `ksiegi rozrachunki cofnij --rozliczenie {rozliczenie['id']}` (zapisów nie rusza) "
                "i storno wpłaty w księgach, potem cofnij przypisanie.",
                kod="bank.cofniecie_rozliczone",
            )
        # Czynny dekret wpłaty (albo jego różnica kursowa) znaczy, że księgi już zdjęły dług tą wpłatą.
        # Przypisanie zdjęte teraz i ponowne domknięcie pod inną fakturą zaksięgowałoby wpłatę drugi raz.
        dekret = conn.execute(
            "SELECT d.id AS id FROM wyciag_pozycja_dekret_wplaty AS l "
            "JOIN dekret AS d ON d.id IN (l.dekret_id, l.dekret_roznicy_id) "
            "WHERE l.pozycja_id = ? AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL "
            "ORDER BY d.id LIMIT 1",
            (pozycja_id,),
        ).fetchone()
        if dekret is not None:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} ma czynny dekret wpłaty {dekret['id']}, więc księgi już zdjęły "
                "dług tą wpłatą i przypisania nie cofa się. Najpierw storno dekretu "
                f"{dekret['id']} (`ksiegi dekret storno --dekret {dekret['id']}`), potem cofnij przypisanie.",
                kod="bank.cofniecie_dekret_czynny",
            )
        roznice_kursowe.cofnij_pare(conn, pozycja_id)
        # Cofnięta para zostaje trwale zapamiętana, żeby automat jej ponownie nie zatwierdził (migracja 0353).
        if pozycja["faktura_sprzedazy_id"] is not None:
            _zapamietaj_cofnieta_pare(conn, pozycja_id, "sprzedaz", pozycja["faktura_sprzedazy_id"])
        if pozycja["faktura_zakupu_id"] is not None:
            _zapamietaj_cofnieta_pare(conn, pozycja_id, "zakup", pozycja["faktura_zakupu_id"])
        for przydzial in conn.execute(
            "SELECT faktura_sprzedazy_id FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ?", (pozycja_id,)
        ).fetchall():
            _zapamietaj_cofnieta_pare(conn, pozycja_id, "sprzedaz", przydzial["faktura_sprzedazy_id"])
        conn.execute("DELETE FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ?", (pozycja_id,))
        conn.execute(
            "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = NULL, faktura_zakupu_id = NULL, "
            "pewnosc_dopasowania = 'niepewne', zaplata_mpp = NULL WHERE id = ?",
            (pozycja_id,),
        )
        conn.execute("DELETE FROM mpp_rozstrzygniecie WHERE wyciag_pozycja_id = ?", (pozycja_id,))
        dziennik.zapisz(
            conn,
            operacja="dopasowanie_platnosci_cofniete",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={
                "id": pozycja_id,
                "typ": "zakup" if pozycja["faktura_zakupu_id"] is not None else "sprzedaz",
                "faktura_sprzedazy_id": pozycja["faktura_sprzedazy_id"],
                "faktura_zakupu_id": pozycja["faktura_zakupu_id"],
                "przydzialy": ma_przydzialy,
                "zaplata_mpp": pozycja["zaplata_mpp"],
            },
            dane_po={"id": pozycja_id, "rozstrzygniecie": "cofniete"},
        )


def _odmow_rozdzialu_zaksiegowanej_platnosci(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Płatność już zaksięgowana w księgach (rozliczenie rozrachunku albo czynny dekret wpłaty) nie idzie drugi raz
    przez rozdział: zapis rozdziału nie zdjąłby długu w księgach, a domknięcie zaksięgowałoby ją ponownie."""
    rozliczenie = conn.execute(
        "SELECT id FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ? LIMIT 1", (pozycja_id,)
    ).fetchone()
    if rozliczenie is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} jest już rozliczona w księgach (rozliczenie id={rozliczenie[0]}). "
            "Rozdział zaksięgowałby tę płatność drugi raz, więc nie został zapisany. Najpierw cofnij rozliczenie "
            f"poleceniem `ksiegi rozrachunki cofnij --rozliczenie {rozliczenie[0]}` i storno wpłaty w księgach.",
            kod="bank.rozdzial_rozliczona",
        )
    dekret = conn.execute(
        "SELECT d.id AS id FROM wyciag_pozycja_dekret_wplaty AS l "
        "JOIN dekret AS d ON d.id IN (l.dekret_id, l.dekret_roznicy_id) "
        "WHERE l.pozycja_id = ? AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL "
        "ORDER BY d.id LIMIT 1",
        (pozycja_id,),
    ).fetchone()
    if dekret is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma czynny dekret wpłaty {dekret[0]}, więc księgi już zdjęły dług tą "
            "płatnością. Najpierw storno dekretu "
            f"{dekret[0]} (`ksiegi dekret storno --dekret {dekret[0]} --data-ksiegowania RRRR-MM-DD`), potem rozdział.",
            kod="bank.rozdzial_dekret_czynny",
        )


def rozdziel_wplate(
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    przydzialy: list[tuple[int, Decimal]],
    zgoda_na_nadplate: bool = False,
) -> None:
    """Rozdziela JEDNĄ wpłatę z wyciągu na kilka faktur sprzedaży w złotych, każdą z własną kwotą (C002#5).
    Wydatek z wyciągu rozdziela `rozdziel_zaplate_zakupu` (C001#9), ta funkcja go odrzuca.

    Suma przydziałów musi być równa kwocie wpłaty: resztę program nie przypisuje sam, bo nie wie, do której faktury
    należy. Rozdział działa tylko dla wpłaty z rachunku w złotych na faktury w złotych. Różnica kursowa liczy się dla
    pary pozycja–faktura w `zatwierdz_dopasowanie`, a przy rozdziale jednej pary nie ma. Każda faktura przechodzi te
    same sprawdzenia co pojedyncze przypisanie (status, kierunek, reszta i zgoda na nadpłatę), a VAT kasowy sprawdza
    przekroczenie brutto i ręczną zapłatę o tej samej kwocie i dniu.

    Płatność już rozliczona w księgach (rozliczenie rozrachunku albo czynny dekret wpłaty) jest odmową: rozdział
    zaksięgowałby ją drugi raz.

    Zapis to wiersze `wyciag_pozycja_przypisanie`. FK na pozycji zostaje NULL, więc pozycja nie wraca do automatu
    ani do listy nierozliczonych. Zmiana nie wpływa na eksport CSV (kolumny `faktura_*_id` zostają puste), więc
    wyciągów nie regeneruje."""
    if not przydzialy:
        raise BankError("Rozdział wpłaty wymaga przynajmniej jednej faktury.", kod="bank.rozdzial_pusty")
    identyfikatory = [faktura_id for faktura_id, _ in przydzialy]
    if len(set(identyfikatory)) != len(identyfikatory):
        raise BankError(
            "Ta sama faktura jest w rozdziale więcej niż raz. Połącz jej kwoty w jeden przydział.",
            kod="bank.rozdzial_powtorzona_faktura",
        )
    with transakcja(conn):
        pozycja = _pobierz_pozycje_do_rozstrzygniecia(conn, pozycja_id)
        kwota = _dec(pozycja["kwota"])
        if kwota <= 0:
            raise BankError(
                f"Pozycja wyciągu na {kwota} to wypłata. Rozdzielić można tylko wpłatę (wpływ); wypłatę rozdziela "
                "`bank rozdziel-zakupu`.",
                kod="bank.rozdzial_nie_wplata",
            )
        _odmow_rozdzialu_zaksiegowanej_platnosci(conn, pozycja_id)
        waluta_rachunku = waluta_wyciagu(conn, pozycja["rachunek_wlasny"])
        if waluta_rachunku != "PLN":
            # Brak waluty w kartotece to nie waluta obca: odmowa mówi, co uzupełnić, zamiast zgadywać PLN.
            powod = (
                powod_braku_waluty(conn, pozycja["rachunek_wlasny"])
                if waluta_rachunku is None
                else "Rozdział działa tylko dla wpłaty z rachunku w złotych. Dla rachunku w walucie obcej przypisz jedną fakturę."
            )
            raise BankError(powod, kod="bank.rozdzial_waluta_rachunku")
        suma = Decimal("0")
        for faktura_id, kwota_przydzialu in przydzialy:
            if kwota_przydzialu <= 0 or kwota_przydzialu != kwota_przydzialu.quantize(Decimal("0.01")):
                raise BankError(
                    f"Przydział {kwota_przydzialu} dla faktury id={faktura_id} musi być dodatni i mieć "
                    "co najwyżej dwa miejsca po przecinku.",
                    kod="bank.rozdzial_kwota",
                )
            suma += kwota_przydzialu
        if suma != kwota:
            raise BankError(
                f"Przydziały dają {suma} zł, a wpłata to {kwota} zł. Reszty program nie przypisuje sam: "
                "dopisz ją do właściwej faktury albo popraw kwoty.",
                kod="bank.rozdzial_suma",
            )
        data_wplywu = date.fromisoformat(pozycja["data_waluty"])
        for faktura_id, kwota_przydzialu in przydzialy:
            _sprawdz_fakture_dopasowania(
                conn, "sprzedaz", faktura_id, kwota_przydzialu, pozycja_id, "PLN", zgoda_na_nadplate=zgoda_na_nadplate
            )
            waluta = conn.execute("SELECT waluta FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
            if waluta != "PLN":
                raise BankError(
                    f"Faktura id={faktura_id} jest w walucie {waluta}. Rozdział obsługuje tylko faktury w złotych; "
                    "taką fakturę przypisz pojedynczo.",
                    kod="bank.rozdzial_waluta_faktury",
                )
            przekroczenie = podatki_vat_kasowy.przekroczenie_brutto(conn, "sprzedaz", faktura_id, kwota_przydzialu)
            if przekroczenie is not None:
                raise BankError(przekroczenie, kod="bank.kasowa_przekroczenie_brutto")
            duplikat = podatki_vat_kasowy.reczna_ta_sama_wplata(
                conn, "sprzedaz", faktura_id, data_wplywu, kwota_przydzialu
            )
            if duplikat is not None:
                raise BankError(duplikat, kod="bank.kasowa_reczna_ta_sama_wplata")
            conn.execute(
                "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) "
                "VALUES (?, ?, ?)",
                (pozycja_id, faktura_id, int(kwota_przydzialu.scaleb(2))),
            )
        dziennik.zapisz(
            conn,
            operacja="wplata_rozdzielona",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_po={
                "id": pozycja_id,
                "przydzialy": [{"faktura_id": f, "kwota": str(k)} for f, k in przydzialy],
            },
        )


@dataclass(frozen=True)
class ParaBezRoznicyKursowej:
    """Pozycja przypisana automatem do faktury w walucie obcej, która nie ma wpisu różnicy kursowej (art. 24c)."""

    pozycja_id: int
    data_waluty: date
    kwota: Decimal
    typ: str  # 'sprzedaz' | 'zakup'
    faktura_id: int
    numer: str
    waluta: str
    #: Waluta rachunku, z którego zapłacono; None, gdy kartoteka rachunku jej nie ma.
    rachunek_waluta: str | None

    @property
    def waluta_kwoty(self) -> str:
        """Podpis `kwota`: wyciąg podaje ją w walucie rachunku, a nie faktury (`waluta`)."""
        return self.rachunek_waluta or "(waluta rachunku nieznana)"


def pary_bez_roznicy_kursowej(conn: sqlite3.Connection) -> tuple[ParaBezRoznicyKursowej, ...]:
    """Czysty ODCZYT: pary z automatu (FK ustawione, `pewne`) w walucie obcej bez wiersza `roznica_kursowa`.
    Zapis takiej pary pozostał bez różnicy, bo `dopasuj_wszystkie` w KPiR go nie liczy. Tę listę czyta okno,
    strona i `bank roznica-kursowa pary`, a `uzupelnij_roznice_kursowa` ją domyka."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT w.id, w.data_waluty, w.kwota, w.rachunek_wlasny, w.faktura_sprzedazy_id, w.faktura_zakupu_id, "
        "COALESCE(fs.numer, fz.numer_faktury) AS numer, COALESCE(fs.waluta, fz.waluta) AS waluta "
        "FROM wyciag_pozycja w "
        "LEFT JOIN faktura_sprzedazy fs ON fs.id = w.faktura_sprzedazy_id "
        "LEFT JOIN faktura_zakupu fz ON fz.id = w.faktura_zakupu_id "
        "WHERE (w.faktura_sprzedazy_id IS NOT NULL OR w.faktura_zakupu_id IS NOT NULL) "
        "AND NOT EXISTS (SELECT 1 FROM roznica_kursowa r WHERE r.pozycja_id = w.id) "
        "AND COALESCE(fs.waluta, fz.waluta) IS NOT NULL AND COALESCE(fs.waluta, fz.waluta) <> 'PLN' "
        "ORDER BY w.id"
    ).fetchall()
    return tuple(
        ParaBezRoznicyKursowej(
            pozycja_id=w["id"],
            data_waluty=date.fromisoformat(w["data_waluty"]),
            kwota=_dec(w["kwota"]),
            typ="sprzedaz" if w["faktura_sprzedazy_id"] is not None else "zakup",
            faktura_id=w["faktura_sprzedazy_id"] if w["faktura_sprzedazy_id"] is not None else w["faktura_zakupu_id"],
            numer=w["numer"] or "",
            waluta=w["waluta"],
            rachunek_waluta=waluta_wyciagu(conn, w["rachunek_wlasny"]),
        )
        for w in wiersze
    )


@dataclass(frozen=True)
class ZaplataBezZnacznikaMpp:
    """Zapłata dopasowana do faktury zakupu, której znacznik MPP jest nieznany (`zaplata_mpp` NULL)."""

    pozycja_id: int
    data_waluty: date
    kwota: Decimal
    opis: str
    faktura_zakupu_id: int


def zaplaty_bez_znacznika_mpp(conn: sqlite3.Connection) -> tuple[ZaplataBezZnacznikaMpp, ...]:
    """Czysty ODCZYT: zapłaty za faktury zakupu bez znacznika MPP, także przydziały rozdzielonej zapłaty (wtedy
    `kwota` to kwota przydziału). Dopasowanie automatyczne zostawia znacznik pusty, gdy opis nie mówi o MPP, a JPK
    liczy taką fakturę jako nierozstrzygniętą. Ustawia go `ustaw_znacznik_mpp`."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT id, data_waluty, kwota, opis, faktura_zakupu_id FROM wyciag_pozycja "
        "WHERE faktura_zakupu_id IS NOT NULL AND zaplata_mpp IS NULL "
        "UNION ALL SELECT w.id, w.data_waluty, printf('%.2f', -a.kwota_grosze / 100.0), w.opis, a.faktura_zakupu_id "
        "FROM wyciag_pozycja_przypisanie_zakup a JOIN wyciag_pozycja w ON w.id = a.pozycja_id "
        "WHERE a.zaplata_mpp IS NULL ORDER BY 2, 1, 5"
    ).fetchall()
    return tuple(
        ZaplataBezZnacznikaMpp(
            pozycja_id=w["id"],
            data_waluty=date.fromisoformat(w["data_waluty"]),
            kwota=_dec(w["kwota"]),
            opis=w["opis"] or "",
            faktura_zakupu_id=w["faktura_zakupu_id"],
        )
        for w in wiersze
    )


def uzupelnij_roznice_kursowa(
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    kurs_platnosci: Decimal | None = None,
    kwota_waluty: Decimal | None = None,
    potwierdz_srodek_trwaly: bool = False,
    bramka_daty_kpir: Callable[[date], None] | None = None,
) -> tuple[str, ...]:
    """Księguje różnicę kursową (art. 24c) dla pary już przypisanej do faktury w walucie obcej, która jej nie ma.
    Automat zapisuje przypisanie bez różnicy, a `zatwierdz_dopasowanie` odmawia pozycji już przypisanej, więc bez
    tej funkcji taka para zostaje w KPiR bez wpisu. Liczy ją ta sama funkcja co przy ręcznym rozstrzygnięciu
    (`roznice_kursowe.zaksieguj_pare`), w tej samej transakcji. Gdy wiersz różnicy już jest, odmawia: druga
    różnica za tę samą zapłatę zaksięgowałaby ją podwójnie."""
    conn.row_factory = sqlite3.Row
    # Jak w `zatwierdz_dopasowanie`: kurs NBP pobiera się przed `BEGIN IMMEDIATE`, a w transakcji wszystko jest
    # sprawdzane ponownie. Pozycja, która i tak dostanie odmowę (brak pary, różnica już jest), nie pyta NBP.
    wynik_nbp: nbp.WynikKursu | None = None
    para = conn.execute(
        "SELECT data_waluty, rachunek_wlasny, faktura_sprzedazy_id, faktura_zakupu_id FROM wyciag_pozycja w "
        "WHERE id = ? AND (faktura_sprzedazy_id IS NOT NULL OR faktura_zakupu_id IS NOT NULL) "
        "AND NOT EXISTS (SELECT 1 FROM roznica_kursowa r WHERE r.pozycja_id = w.id)",
        (pozycja_id,),
    ).fetchone()
    if para is not None:
        sprzedaz = para["faktura_sprzedazy_id"] is not None
        wynik_nbp = roznice_kursowe.kurs_nbp_do_zaplaty(
            conn,
            typ="sprzedaz" if sprzedaz else "zakup",
            faktura_id=para["faktura_sprzedazy_id"] if sprzedaz else para["faktura_zakupu_id"],
            data_platnosci=date.fromisoformat(para["data_waluty"]),
            waluta_rachunku=waluta_wyciagu(conn, para["rachunek_wlasny"]),
        )
    with transakcja(conn):
        pozycja = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
        if pozycja is None:
            raise BankError(f"Brak pozycji wyciągu id={pozycja_id}", kod="bank.nieznana_pozycja_wyciagu")
        if pozycja["faktura_sprzedazy_id"] is not None:
            typ, faktura_id = "sprzedaz", pozycja["faktura_sprzedazy_id"]
        elif pozycja["faktura_zakupu_id"] is not None:
            typ, faktura_id = "zakup", pozycja["faktura_zakupu_id"]
        else:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} nie jest przypisana do faktury. Najpierw rozstrzygnij ją "
                "poleceniem `bank rozstrzygnij`, a różnicę kursową uzupełnia się dla przypisanej pary.",
                kod="bank.pozycja_bez_faktury",
            )
        if conn.execute("SELECT 1 FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone() is not None:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} ma już wpis różnicy kursowej. Tej samej różnicy nie księguje się "
                "drugi raz. Nic nie zmieniono.",
                kod="bank.roznica_juz_zaksiegowana",
            )
        if _waluta_faktury(conn, typ, faktura_id) == _PLN:
            raise BankError(
                "Faktura w złotych nie ma różnicy kursowej, więc nie ma czego uzupełniać. Nic nie zmieniono.",
                kod="bank.roznica_faktura_pln",
            )
        ostrzezenia = roznice_kursowe.zaksieguj_pare(
            conn,
            pozycja_id=pozycja_id,
            faktura_id=faktura_id,
            typ=typ,
            kwota=_dec(pozycja["kwota"]),
            data_platnosci=date.fromisoformat(pozycja["data_waluty"]),
            waluta_rachunku=waluta_wyciagu(conn, pozycja["rachunek_wlasny"]),
            kurs_platnosci=kurs_platnosci,
            kwota_waluty=kwota_waluty,
            wynik_nbp=wynik_nbp,
            potwierdz_srodek_trwaly=potwierdz_srodek_trwaly,
            bramka_daty=bramka_daty_kpir,
        )
        dziennik.zapisz(
            conn,
            operacja="roznica_kursowa_uzupelniona",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_po={
                "id": pozycja_id,
                "typ": typ,
                "faktura_id": faktura_id,
                "kurs_platnosci": None if kurs_platnosci is None else str(kurs_platnosci),
                "kwota_waluty": None if kwota_waluty is None else str(kwota_waluty),
            },
        )
    return ostrzezenia


def rozstrzygniecie_wymaga_kursu_nbp(conn: sqlite3.Connection, pozycja_id: int, *, typ: str, faktura_id: int) -> bool:
    """Czy rozstrzygnięcie tej pozycji do tej faktury idzie przez kurs NBP, czyli rachunek w walucie obcej faktury.
    Strona nie ma sieci, więc taka zapłata idzie do kolejki workera, a reszta zapisuje się od razu. Czyta tylko."""
    wiersz = conn.execute("SELECT rachunek_wlasny FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    if wiersz is None:
        return False
    return roznice_kursowe.kurs_nbp_potrzebny(
        conn, typ=typ, faktura_id=faktura_id, waluta_rachunku=waluta_wyciagu(conn, wiersz[0])
    )


def uzupelnienie_wymaga_kursu_nbp(conn: sqlite3.Connection, pozycja_id: int) -> bool:
    """Czy uzupełnienie różnicy dla przypisanej pary idzie przez kurs NBP. Para bez przypisania albo z już zapisaną
    różnicą odmawia bez sieci, więc tu też zwraca `False`. Czyta tylko."""
    para = conn.execute(
        "SELECT data_waluty, rachunek_wlasny, faktura_sprzedazy_id, faktura_zakupu_id FROM wyciag_pozycja w "
        "WHERE id = ? AND (faktura_sprzedazy_id IS NOT NULL OR faktura_zakupu_id IS NOT NULL) "
        "AND NOT EXISTS (SELECT 1 FROM roznica_kursowa r WHERE r.pozycja_id = w.id)",
        (pozycja_id,),
    ).fetchone()
    if para is None:
        return False
    sprzedaz = para[2] is not None
    return roznice_kursowe.kurs_nbp_potrzebny(
        conn,
        typ="sprzedaz" if sprzedaz else "zakup",
        faktura_id=para[2] if sprzedaz else para[3],
        waluta_rachunku=waluta_wyciagu(conn, para[1]),
    )


def _znacznik_mpp_z_opisu(conn: sqlite3.Connection, opis: str, faktura_id: int) -> int | None:
    """Znacznik MPP wynikający z samego opisu: podpole /VAT/ z kwotą VAT tej faktury. Gdy opis nie rozstrzyga,
    zostaje NULL (nie wiadomo), a nie 0: program nie orzeka, że zapłata była zwykła."""
    kwota_z_opisu = kwota_vat_w_opisie(opis)
    if kwota_z_opisu is not None and kwota_z_opisu == vat_pln_zakupu_lub_none(conn, faktura_id):
        return 1
    return None


def _ustaw_znacznik_przydzialu(
    conn: sqlite3.Connection,
    wiersz: sqlite3.Row,
    przydzialy: list[sqlite3.Row],
    faktura_id: int | None,
    zaplata_mpp: bool,
) -> None:
    """Znacznik MPP przydziału jednej faktury rozdzielonej zapłaty. Zmienia tylko ten przydział, a w dzienniku jest
    jego wartość przed i po. Odpowiedź dotyczy wskazanej faktury, więc zapisuje się tak jak przy pojedynczej
    zapłacie. Bez wskazania faktury program nie wybiera jej sam."""
    pozycja_id = wiersz["id"]
    if faktura_id is None:
        raise BankError(
            f"Zapłata id={pozycja_id} jest rozdzielona na {len(przydzialy)} faktury, więc znacznik MPP ustawia się przy "
            "wskazanej fakturze. Podaj id faktury, której przydział ma dostać tę odpowiedź.",
            kod="bank.mpp_rozdzial_bez_faktury",
        )
    przydzial = next((p for p in przydzialy if p["faktura_zakupu_id"] == faktura_id), None)
    if przydzial is None:
        raise BankError(
            f"Zapłata id={pozycja_id} nie ma przydziału dla faktury id={faktura_id}.",
            kod="bank.mpp_nie_przydzial",
        )
    znacznik = 1 if _przelew_mpp_rozdzialu(conn, wiersz, [p["faktura_zakupu_id"] for p in przydzialy], zaplata_mpp) else (
        _ustal_zaplate_mpp(conn, wiersz, faktura_id, zaplata_mpp)
    )
    conn.execute(
        "UPDATE wyciag_pozycja_przypisanie_zakup SET zaplata_mpp = ? WHERE pozycja_id = ? AND faktura_zakupu_id = ?",
        (znacznik, pozycja_id, faktura_id),
    )
    dziennik.zapisz(
        conn,
        operacja="znacznik_mpp_ustawiony",
        encja="wyciag_pozycja",
        encja_id=pozycja_id,
        dane_przed={"id": pozycja_id, "faktura_id": faktura_id, "zaplata_mpp": przydzial["zaplata_mpp"]},
        dane_po={"id": pozycja_id, "faktura_id": faktura_id, "zaplata_mpp": znacznik},
    )


def ustaw_znacznik_mpp(
    conn: sqlite3.Connection, pozycja_id: int, *, zaplata_mpp: bool, faktura_id: int | None = None
) -> None:
    """Uzupełnia znacznik MPP przy zapłacie już dopasowanej do faktury zakupu. Dopasowanie automatyczne zostawia
    NULL, gdy opis nie mówi o MPP, a zatwierdzenia nie da się powtórzyć. Te samą regułę co przy zatwierdzeniu
    (`_ustal_zaplate_mpp`): opis z /VAT/ odmawia odpowiedzi „nie”. Przelew rozdziału, którego /VAT/ to suma VAT
    wszystkich jego faktur, odmawia tak samo jak przy `rozdziel_zaplate_zakupu` (`_przelew_mpp_rozdzialu`).

    Zapłata rozdzielona (przydziały `wyciag_pozycja_przypisanie_zakup`) ma wiele faktur, więc znacznik ustawia się
    przy wskazanej `faktura_id` i tylko na jej przydziale. Bez wskazania odmowa `bank.mpp_rozdzial_bez_faktury`."""
    conn.row_factory = sqlite3.Row
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, opis, data_waluty, faktura_zakupu_id, zaplata_mpp FROM wyciag_pozycja WHERE id = ?",
            (pozycja_id,),
        ).fetchone()
        if wiersz is None:
            raise BankError(f"Nie ma pozycji wyciągu o numerze {pozycja_id}.", kod="bank.pozycja")
        przydzialy = conn.execute(
            "SELECT faktura_zakupu_id, zaplata_mpp FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? "
            "ORDER BY faktura_zakupu_id",
            (pozycja_id,),
        ).fetchall()
        if przydzialy:
            _ustaw_znacznik_przydzialu(conn, wiersz, przydzialy, faktura_id, zaplata_mpp)
            return
        if wiersz["faktura_zakupu_id"] is None:
            raise BankError(
                "Pozycja nie jest dopasowana do faktury zakupu. Znacznik MPP dotyczy tylko zapłaty za fakturę zakupu.",
                kod="bank.mpp_nie_dotyczy",
            )
        if faktura_id is not None and faktura_id != wiersz["faktura_zakupu_id"]:
            raise BankError(
                f"Zapłata id={pozycja_id} jest dopasowana do faktury id={wiersz['faktura_zakupu_id']}, a nie do id={faktura_id}.",
                kod="bank.mpp_faktura_nie_pasuje",
            )
        znacznik = _ustal_zaplate_mpp(conn, wiersz, wiersz["faktura_zakupu_id"], zaplata_mpp)
        conn.execute("UPDATE wyciag_pozycja SET zaplata_mpp = ? WHERE id = ?", (znacznik, pozycja_id))
        dziennik.zapisz(
            conn,
            operacja="znacznik_mpp_ustawiony",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={"id": pozycja_id, "zaplata_mpp": wiersz["zaplata_mpp"]},
            dane_po={"id": pozycja_id, "zaplata_mpp": znacznik},
        )


def ustaw_date_zlecenia(conn: sqlite3.Connection, pozycja_id: int, *, data_zlecenia: date) -> None:
    """Uzupełnia datę zlecenia przelewu przy zapłacie już dopasowanej do faktury zakupu. Dopasowanie automatyczne
    i wpisy sprzed migracji 0319 zostawiają ją pustą, a zatwierdzenia nie da się powtórzyć. Ocena kosztu bierze
    rachunek i status VAT dostawcy na tę datę (art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 PIT), więc program nie zgaduje jej z daty
    waluty. Zmienia wyłącznie datę zlecenia: kwoty, MPP i różnica kursowa zostają bez zmian."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, data_waluty, faktura_zakupu_id, data_zlecenia FROM wyciag_pozycja WHERE id = ?",
            (pozycja_id,),
        ).fetchone()
        if wiersz is None:
            raise BankError(f"Nie ma pozycji wyciągu o numerze {pozycja_id}.", kod="bank.pozycja")
        rozdzielona = conn.execute(
            "SELECT 1 FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? LIMIT 1", (pozycja_id,)
        ).fetchone()
        if wiersz[2] is None and rozdzielona is None:
            raise BankError(
                "Pozycja nie jest dopasowana do faktury zakupu. Data zlecenia dotyczy tylko zapłaty za fakturę zakupu.",
                kod="bank.data_zlecenia_nie_dotyczy",
            )
        if data_zlecenia > date.fromisoformat(wiersz[1]):
            raise BankError(
                "Data zlecenia przelewu nie może być późniejsza niż data waluty na wyciągu.",
                kod="bank.data_zlecenia_po_walucie",
            )
        conn.execute(
            "UPDATE wyciag_pozycja SET data_zlecenia = ? WHERE id = ?", (data_zlecenia.isoformat(), pozycja_id)
        )
        dziennik.zapisz(
            conn,
            operacja="data_zlecenia_ustawiona",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={"id": pozycja_id, "data_zlecenia": wiersz[3]},
            dane_po={"id": pozycja_id, "data_zlecenia": data_zlecenia.isoformat()},
        )


def zaplaty_bez_daty_zlecenia(conn: sqlite3.Connection) -> tuple[ZaplataBezDatyZlecenia, ...]:
    """Czysty ODCZYT: zapłaty dopasowane do faktury zakupu, którym nie wpisano daty zlecenia przelewu, a których
    ocena od tej daty zależy. Dopasowanie automatyczne i wpisy sprzed migracji 0319 zostawiają ją pustą, a bez niej
    zapłata nie jest oceniana (rachunek w wykazie, status VAT dostawcy, koszt), więc właściciel musi ją widzieć
    i uzupełnić (`ustaw_date_zlecenia`). Zwroty, zapłaty MPP i zapłaty, przy których data nie zmienia oceny, na liście
    nie są (`data_zlecenia_zmienia_ocene`). Rozdzielona zapłata jest na liście raz, z całą kwotą przelewu i pierwszą
    fakturą, przy której data zmienia ocenę, bo datę zlecenia ma przelew. Nic nie zapisuje."""
    wiersze = conn.execute(
        "SELECT w.id, w.data_waluty, w.kwota, w.opis, w.faktura_zakupu_id, w.zaplata_mpp, "
        "f.data_wystawienia, f.art17_dostawa, f.kraj_dostawcy "
        "FROM wyciag_pozycja w JOIN faktura_zakupu f ON f.id = w.faktura_zakupu_id "
        "WHERE w.data_zlecenia IS NULL "
        "UNION ALL "
        "SELECT w.id, w.data_waluty, w.kwota, w.opis, a.faktura_zakupu_id, a.zaplata_mpp, "
        "f.data_wystawienia, f.art17_dostawa, f.kraj_dostawcy "
        "FROM wyciag_pozycja_przypisanie_zakup a JOIN wyciag_pozycja w ON w.id = a.pozycja_id "
        "JOIN faktura_zakupu f ON f.id = a.faktura_zakupu_id "
        "WHERE w.data_zlecenia IS NULL ORDER BY 2, 1, 5"
    ).fetchall()
    zaplaty: dict[int, ZaplataBezDatyZlecenia] = {}
    for w in wiersze:
        if w[0] not in zaplaty and data_zlecenia_zmienia_ocene(
            conn,
            kwota=_dec(w[2]),
            zaplata_mpp=w[5],
            faktura_zakupu_id=w[4],
            data_wystawienia=w[6],
            art17_dostawa=w[7],
            kraj_dostawcy=w[8],
        ):
            zaplaty[w[0]] = ZaplataBezDatyZlecenia(
                pozycja_id=w[0],
                data_waluty=date.fromisoformat(w[1]),
                kwota=_dec(w[2]),
                opis=w[3] or "",
                faktura_zakupu_id=w[4],
            )
    return tuple(zaplaty.values())


def data_zlecenia_zmienia_ocene(
    conn: sqlite3.Connection,
    *,
    kwota: Decimal,
    zaplata_mpp: int | None,
    faktura_zakupu_id: int,
    data_wystawienia: str,
    art17_dostawa: int | None,
    kraj_dostawcy: str | None,
) -> bool:
    """Czy brak daty zlecenia przelewu zmienia ocenę tej zapłaty w `uslugi.kontrahenci.komunikat_kosztu_faktury`.
    Zwrot (kwota dodatnia) nie jest zapłatą. Zapłata MPP nie jest oceniana wcale (art. 22p ust. 4 pkt 3 PIT).
    Dostawa rozliczana przez nabywcę nie ma rachunku ani statusu VAT dostawcy do sprawdzenia. Faktura do progu
    nie daje wyłączenia. Gdy próg się nie da ustalić (brak kursu), zapłata zostaje na liście: program nie wie,
    że data nie ma znaczenia."""
    if kwota >= 0 or zaplata_mpp or art17_dostawa or (kraj_dostawcy or "PL") != "PL":
        return False
    try:
        _, brutto_pln = kwoty_pln_zakupu(conn, faktura_zakupu_id)
    except BankError:
        return True
    prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.fromisoformat(data_wystawienia))
    return brutto_pln > prog


def oznacz_bez_dopasowania(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Druga z dwóch czynności rozstrzygnięcia (obok
    `zatwierdz_dopasowanie` wyżej): właściciel stwierdza, że ŻADEN
    kandydat nie pasuje tej pozycji. To NIE jest „nic nie rób" — bez
    trwałego zapisu ta sama pozycja wracałaby na listę do przejrzenia
    przy każdym kolejnym `dopasuj_wszystkie`/`pozycje_nierozliczone`
    w nieskończoność, mimo że właściciel już ją obejrzał i uznał za
    niedopasowywalną (np. zwrot bankowy, pomyłkowy przelew od obcej
    osoby, opłata bankowa — pozycja, dla której faktura po prostu nie
    istnieje).

    Zapisuje wiersz w `wyciag_pozycja_bez_dopasowania` (migracja 0031)
    — osobna tabela, NIE trzecia wartość `pewnosc_dopasowania`, bo
    „brak dopasowania" nie jest stopniem pewności żadnego dopasowania,
    jest faktem o tym, że dopasowania nie ma wcale (pełne uzasadnienie
    w migracji). `wiersze_nierozliczone` czyta tę tabelę, więc
    zarówno automat jak i czysty odczyt (`pozycje_nierozliczone`)
    pomijają pozycję od razu po tym wywołaniu — rozstrzygnięcie nie
    jest nadpisywane przy kolejnym przebiegu automatu."""
    with transakcja(conn):
        _pobierz_pozycje_do_rozstrzygniecia(conn, pozycja_id)
        conn.execute(
            "INSERT INTO wyciag_pozycja_bez_dopasowania (pozycja_id) VALUES (?)",
            (pozycja_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="dopasowanie_platnosci_brak",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_po={"id": pozycja_id, "rozstrzygniecie": "brak_dopasowania"},
        )


def rozdziel_zaplate_zakupu(
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    przydzialy: list[tuple[int, Decimal]],
    zaplata_mpp: bool | None = None,
    zgoda_na_nadplate: bool = False,
) -> tuple[str, ...]:
    """Rozdziela JEDEN wydatek z wyciągu na kilka faktur zakupu w złotych, każdą z własną kwotą (C001#9).

    Suma przydziałów musi być równa kwocie wydatku: resztę program nie przypisuje sam, bo nie wie, do której
    faktury należy. Każda faktura przechodzi te same sprawdzenia co pojedyncze przypisanie (status, już opłacona,
    waluta, przekroczenie brutto), a VAT kasowy czyta przydziały jako zapłaty tej faktury z datą wyciągu. Zapis to
    wiersze `wyciag_pozycja_przypisanie_zakup`; FK na pozycji zostaje NULL, więc pozycja nie wraca do automatu.

    `zaplata_mpp` to jedna odpowiedź na cały przelew (`_odpowiedz_mpp_dla_przydzialu`): „tak” zapisuje się przy każdej
    fakturze przelewu, „nie” tylko przy fakturach, które wymagają odpowiedzi (przy pozostałych znacznik zostaje pusty).
    Znacznik każdego przydziału ustala ta sama funkcja co przy pojedynczym
    przypisaniu, z tą samą odmową `bank.mpp_brak_odpowiedzi`, gdy brakuje odpowiedzi. Gdy /VAT/ w opisie to suma VAT
    wszystkich faktur rozdziału, przelew jest w MPP bez pytania: każda faktura dostaje 1 (także bez odpowiedzi), a "nie"
    odmawia kodem `bank.mpp_sprzeczne` przed zapisem (`_przelew_mpp_rozdzialu`)."""
    if not przydzialy:
        raise BankError("Rozdział zapłaty wymaga przynajmniej jednej faktury.", kod="bank.rozdzial_pusty")
    identyfikatory = [faktura_id for faktura_id, _ in przydzialy]
    if len(set(identyfikatory)) != len(identyfikatory):
        raise BankError(
            "Ta sama faktura jest w rozdziale więcej niż raz. Połącz jej kwoty w jeden przydział.",
            kod="bank.rozdzial_powtorzona_faktura",
        )
    for faktura_id, kwota_przydzialu in przydzialy:
        # Kwota zapisywana w groszach jest liczbą całkowitą: ułamek grosza odrzucamy przed zapisem, a nie obcinamy.
        if kwota_przydzialu <= 0 or kwota_przydzialu != kwota_przydzialu.quantize(_GROSZ):
            raise BankError(
                f"Przydział {kwota_przydzialu} dla faktury id={faktura_id} musi być dodatni i mieć "
                "co najwyżej dwa miejsca po przecinku.",
                kod="bank.rozdzial_kwota",
            )
    with transakcja(conn):
        pozycja = _pobierz_pozycje_do_rozstrzygniecia(conn, pozycja_id)
        kwota = -_dec(pozycja["kwota"])
        if kwota <= 0:
            raise BankError(
                f"Pozycja id={pozycja_id} nie jest wydatkiem, więc nie rozdziela się jej na faktury zakupu.",
                kod="bank.rozdzial_nie_wydatek",
            )
        _odmow_rozdzialu_zaksiegowanej_platnosci(conn, pozycja_id)
        # Rozdział działa tylko w złotych. Brak rachunku albo waluty w kartotece to odmowa z podpowiedzią, a nie PLN.
        waluta_rachunku = waluta_wyciagu(conn, pozycja["rachunek_wlasny"])
        if waluta_rachunku != _PLN:
            powod = (
                powod_braku_waluty(conn, pozycja["rachunek_wlasny"])
                if waluta_rachunku is None
                else f"Rachunek wyciągu jest w walucie {waluta_rachunku}, a rozdział zapłaty działa tylko w złotych."
            )
            raise BankError(powod, kod="bank.rozdzial_waluta_rachunku")
        suma = sum((kwota_przydzialu for _, kwota_przydzialu in przydzialy), Decimal("0"))
        if suma != kwota:
            raise BankError(
                f"Przydziały dają {formatuj_kwote(suma)} zł, a wydatek to {formatuj_kwote(kwota)} zł. "
                "Różnicę program nie przypisuje sam.",
                kod="bank.rozdzial_suma",
            )
        data_wydatku = date.fromisoformat(pozycja["data_waluty"])
        # Przelew, którego /VAT/ to suma VAT faktur rozdziału, jest w MPP: „nie” odmawia tu, przed zapisem.
        mpp_calego = _przelew_mpp_rozdzialu(conn, pozycja, identyfikatory, zaplata_mpp)
        zapisane: list[dict[str, object]] = []
        ostrzezenia_rr: list[str] = []
        for faktura_id, kwota_przydzialu in przydzialy:
            faktura = conn.execute("SELECT brutto, waluta FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()
            if faktura is not None and _dec(faktura[0]) <= 0:
                raise BankError(
                    f"Faktura id={faktura_id} ma brutto {faktura[0]} zł, więc nie przyjmuje zapłaty z rozdziału.",
                    kod="bank.rozdzial_brutto_niedodatnie",
                )
            if faktura is not None and faktura[1] != _PLN:
                raise BankError(
                    f"Faktura id={faktura_id} jest w walucie {faktura[1]}. Rozdział obsługuje tylko faktury w złotych; "
                    "taką fakturę przypisz pojedynczo.",
                    kod="bank.rozdzial_waluta_faktury",
                )
            duplikat = podatki_vat_kasowy.reczna_ta_sama_wplata(
                conn, "zakup", faktura_id, data_wydatku, kwota_przydzialu
            )
            if duplikat is not None:
                raise BankError(duplikat, kod="bank.kasowa_reczna_ta_sama_wplata")
            # Wydatek z wyciągu jest ujemny, a `_sprawdz_fakture_dopasowania` pyta o kierunek kwoty z wyciągu.
            _sprawdz_fakture_dopasowania(
                conn, "zakup", faktura_id, -kwota_przydzialu, pozycja_id, waluta_rachunku, zgoda_na_nadplate=zgoda_na_nadplate
            )
            przekroczenie = podatki_vat_kasowy.przekroczenie_brutto(conn, "zakup", faktura_id, kwota_przydzialu)
            if przekroczenie is not None:
                raise BankError(przekroczenie, kod="bank.kasowa_przekroczenie_brutto")
            odpowiedz = True if mpp_calego else _odpowiedz_mpp_dla_przydzialu(conn, pozycja, faktura_id, zaplata_mpp)
            znacznik_mpp = _ustal_zaplate_mpp(conn, pozycja, faktura_id, odpowiedz)
            conn.execute(
                "INSERT INTO wyciag_pozycja_przypisanie_zakup (pozycja_id, faktura_zakupu_id, kwota_grosze, zaplata_mpp) "
                "VALUES (?, ?, ?, ?)",
                (pozycja_id, faktura_id, int(kwota_przydzialu.scaleb(2)), znacznik_mpp),
            )
            zapisane.append({"faktura_id": faktura_id, "kwota": str(kwota_przydzialu), "zaplata_mpp": znacznik_mpp})
            ostrzezenie_rr = _ostrzezenie_faktury_rr(conn, faktura_id)
            if ostrzezenie_rr is not None:
                ostrzezenia_rr.append(ostrzezenie_rr)
        dziennik.zapisz(
            conn,
            operacja="zaplata_rozdzielona",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_po={"id": pozycja_id, "przydzialy": zapisane},
        )
    return tuple(ostrzezenia_rr)


def cofnij_rozdzial_zakupu(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Cofa rozdział zapłaty zakupu (`rozdziel_zaplate_zakupu`): kasuje przydziały i oddaje pozycję do przejrzenia.
    Odmawia, gdy pozycja nie jest rozdzielona, gdy rozdział wszedł już do rozliczeń rozrachunków albo gdy pozycja ma
    czynny dekret wpłaty (`bank.cofniecie_dekret_czynny`). Dekret czynny znaczy, że księgi już zdjęły dług tą wpłatą;
    przydziały zdjęte teraz i ponowne domknięcie pod inną fakturą zaksięgowałyby ją drugi raz."""
    with transakcja(conn):
        przydzialy = conn.execute(
            "SELECT faktura_zakupu_id, kwota_grosze, zaplata_mpp FROM wyciag_pozycja_przypisanie_zakup "
            "WHERE pozycja_id = ? ORDER BY faktura_zakupu_id",
            (pozycja_id,),
        ).fetchall()
        if not przydzialy:
            raise BankError(
                f"Zapłata id={pozycja_id} nie jest rozdzielona, więc nie ma czego cofnąć.",
                kod="bank.brak_rozdzialu",
            )
        rozliczona = conn.execute(
            "SELECT 1 FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ? LIMIT 1", (pozycja_id,)
        ).fetchone()
        if rozliczona is not None:
            raise BankError(
                f"Zapłata id={pozycja_id} jest już rozliczona w księgach (rozrachunek). Cofnięcie rozdziału nie "
                "zdejmuje tego rozliczenia, więc nie zostało wykonane.",
                kod="bank.cofniecie_rozliczone",
            )
        dekret = conn.execute(
            "SELECT d.id FROM wyciag_pozycja_dekret_wplaty AS l "
            "JOIN dekret AS d ON d.id IN (l.dekret_id, l.dekret_roznicy_id) "
            "WHERE l.pozycja_id = ? AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL "
            "ORDER BY d.id LIMIT 1",
            (pozycja_id,),
        ).fetchone()
        if dekret is not None:
            raise BankError(
                f"Zapłata id={pozycja_id} ma czynny dekret wpłaty {dekret[0]}, więc księgi już zdjęły dług tą wpłatą "
                "i rozdziału nie cofa się. Najpierw storno dekretu "
                f"{dekret[0]} (`ksiegi dekret storno --dekret {dekret[0]} --data-ksiegowania RRRR-MM-DD`), potem cofnij rozdział.",
                kod="bank.cofniecie_dekret_czynny",
            )
        conn.execute("DELETE FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,))
        conn.execute("DELETE FROM mpp_rozstrzygniecie WHERE wyciag_pozycja_id = ?", (pozycja_id,))
        dziennik.zapisz(
            conn,
            operacja="zaplata_rozdzial_cofniety",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={
                "id": pozycja_id,
                "przydzialy": [
                    {"faktura_id": f, "kwota_grosze": k, "zaplata_mpp": m} for f, k, m in przydzialy
                ],
            },
        )


_RODZAJE_MPP_ROZSTRZYGNIECIA: tuple[str, ...] = ("koszt_skorygowany", "dostawca_rozliczyl_vat")


def zapisz_rozstrzygniecie_mpp(
    conn: sqlite3.Connection, pozycja_id: int, faktura_id: int, *, rodzaj: str, data: date
) -> None:
    """Zapisuje rozstrzygnięcie zapłaty poza MPP: `koszt_skorygowany` (koszt tej płatności już zmniejszono) albo
    `dostawca_rozliczyl_vat` (dostawca rozliczył VAT z faktury, więc sankcja dla wszystkich jej płatności znika).
    Odmawia, gdy rodzaj jest nieznany, płatność nie jest przypisana do tej faktury, nie jest zapłatą poza MPP albo
    rozstrzygnięcie już istnieje. Znacznika `zaplata_mpp` nie rusza: dalej mówi, jak przelew poszedł do banku."""
    if rodzaj not in _RODZAJE_MPP_ROZSTRZYGNIECIA:
        raise BankError(f"Nieznany rodzaj rozstrzygnięcia MPP: {rodzaj}.", kod="bank.mpp_rozstrzygniecie_rodzaj")
    with transakcja(conn):
        znaczniki = conn.execute(
            "SELECT zaplata_mpp FROM wyciag_pozycja WHERE id = ? AND faktura_zakupu_id = ? "
            "UNION ALL "
            "SELECT zaplata_mpp FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? AND faktura_zakupu_id = ?",
            (pozycja_id, faktura_id, pozycja_id, faktura_id),
        ).fetchall()
        if not znaczniki:
            raise BankError(
                f"Zapłata id={pozycja_id} nie jest przypisana do faktury id={faktura_id}, więc nie ma czego rozstrzygać.",
                kod="bank.mpp_rozstrzygniecie_brak_platnosci",
            )
        if any(z[0] != 0 for z in znaczniki):
            raise BankError(
                f"Rozstrzygnięcie dotyczy zapłaty poza MPP (znacznik 0). Zapłata id={pozycja_id} ma inny znacznik.",
                kod="bank.mpp_rozstrzygniecie_nie_poza_mpp",
            )
        if rodzaj == "dostawca_rozliczyl_vat" and conn.execute(
            "SELECT 1 FROM mpp_rozstrzygniecie WHERE faktura_zakupu_id = ? AND rodzaj = 'dostawca_rozliczyl_vat'",
            (faktura_id,),
        ).fetchone() is not None:
            # Sankcja jest na fakturę: drugi wiersz przy innej zapłacie cofnięcia jednego nie zdejmie.
            raise BankError(
                f"Sankcja faktury id={faktura_id} jest już zdjęta rozstrzygnięciem „dostawca rozliczył VAT” przy innej "
                "zapłacie. Cofnij je najpierw, potem zapisz ponownie.",
                kod="bank.mpp_rozstrzygniecie_jest_dla_faktury",
            )
        try:
            conn.execute(
                "INSERT INTO mpp_rozstrzygniecie (wyciag_pozycja_id, faktura_zakupu_id, rodzaj, data) VALUES (?, ?, ?, ?)",
                (pozycja_id, faktura_id, rodzaj, data.isoformat()),
            )
        except sqlite3.IntegrityError as blad:
            raise BankError(
                f"Rozstrzygnięcie „{rodzaj}” dla zapłaty id={pozycja_id} i faktury id={faktura_id} już jest zapisane.",
                kod="bank.mpp_rozstrzygniecie_jest",
            ) from blad
        dziennik.zapisz(
            conn,
            operacja="mpp_rozstrzygniecie_zapisany",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_po={"id": pozycja_id, "faktura_id": faktura_id, "rodzaj": rodzaj, "data": data.isoformat()},
        )


def usun_rozstrzygniecie_mpp(conn: sqlite3.Connection, pozycja_id: int, faktura_id: int, *, rodzaj: str) -> None:
    """Cofa rozstrzygnięcie zapłaty poza MPP, które zapisał człowiek. Przywraca kartę, którą rozstrzygnięcie zdjęło.
    Odmawia, gdy takiego rozstrzygnięcia nie ma."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, data FROM mpp_rozstrzygniecie WHERE wyciag_pozycja_id = ? AND faktura_zakupu_id = ? AND rodzaj = ?",
            (pozycja_id, faktura_id, rodzaj),
        ).fetchone()
        if wiersz is None:
            raise BankError(
                f"Zapłata id={pozycja_id} nie ma rozstrzygnięcia „{rodzaj}” dla faktury id={faktura_id}, więc nie ma czego cofnąć.",
                kod="bank.mpp_rozstrzygniecie_nie_ma",
            )
        conn.execute("DELETE FROM mpp_rozstrzygniecie WHERE id = ?", (wiersz[0],))
        dziennik.zapisz(
            conn,
            operacja="mpp_rozstrzygniecie_cofniety",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={"id": pozycja_id, "faktura_id": faktura_id, "rodzaj": rodzaj, "data": wiersz[1]},
        )


def cofnij_brak_dopasowania(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Cofa rozstrzygnięcie „brak dopasowania” (`oznacz_bez_dopasowania`): pozycja wraca do przejrzenia.

    Bez tego omyłkowe kliknięcie przy wpłacie, która płaci fakturę sprzedaży, zabierałoby pozycję na zawsze:
    automat i lista pozycji pomijają ją po wpisie w `wyciag_pozycja_bez_dopasowania`, a `zatwierdz_dopasowanie`
    odmawia pozycji z takim wpisem. Usuwa wiersz rozstrzygnięcia i zostawia wpis w dzienniku. Odmawia, gdy
    pozycja nie ma rozstrzygnięcia „brak dopasowania” (`bank.brak_dopasowania_nie_ma`).
    """
    conn.row_factory = sqlite3.Row
    with transakcja(conn):
        pozycja = conn.execute("SELECT id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
        if pozycja is None:
            raise BankError(f"Brak pozycji wyciągu id={pozycja_id}", kod="bank.nieznana_pozycja_wyciagu")
        rozstrzygniecie = conn.execute(
            "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
        ).fetchone()
        if rozstrzygniecie is None:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} nie ma rozstrzygnięcia „brak dopasowania”, więc nie ma czego cofnąć.",
                kod="bank.brak_dopasowania_nie_ma",
            )
        conn.execute("DELETE FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,))
        dziennik.zapisz(
            conn,
            operacja="dopasowanie_platnosci_brak_cofniete",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={"id": pozycja_id, "rozstrzygniecie": "brak_dopasowania"},
            dane_po={"id": pozycja_id, "rozstrzygniecie": "cofniete"},
        )
