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
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bank.przelew_mpp import (
    czy_mpp_z_dokumentu,
    kwota_vat_w_opisie,
    numer_ksef_w_komunikacie,
    obowiazek_mpp,
    vat_pln_zakupu_lub_none,
)
from eliczydlo.bledy import BankError
from eliczydlo.core import dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kpir import roznice_kursowe
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy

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


@dataclass(frozen=True)
class PozycjaNierozliczona:
    pozycja_id: int
    data_waluty: date
    kwota: Decimal  # dodatnia = wpłata, ujemna = wypłata
    opis: str


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _waluta_faktury(conn: sqlite3.Connection, typ: str, faktura_id: int) -> str:
    tabela = "faktura_sprzedazy" if typ == "sprzedaz" else "faktura_zakupu"
    wiersz = conn.execute(f"SELECT waluta FROM {tabela} WHERE id = ?", (faktura_id,)).fetchone()
    return str(wiersz[0])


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
        f"ORDER BY koryguje_fakture_id IS NOT NULL, id",
        (podstawowa_id, podstawowa_id, *_STATUSY_FAKTURY_WYSTAWIONEJ),
    ).fetchall()
    return grupa if len(grupa) > 1 else []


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
        juz_przypisana = conn.execute(
            "SELECT id FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?", (wiersz["id"],)
        ).fetchone()
        grupa = _faktura_z_korekta(conn, wiersz["id"])
        if juz_przypisana is not None:
            powod = (
                f"numer {numer} znaleziony w opisie, ale ta faktura jest już przypisana "
                f"do innej pozycji wyciągu (id={juz_przypisana['id']}) — możliwa podwójna zapłata"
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
        f"AND id NOT IN (SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE faktura_sprzedazy_id IS NOT NULL)",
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

    if numery_w_opisie:
        z_numeru = _podpowiedz_z_numeru(conn, kwota_abs, numery_w_opisie, waluta)
        if z_numeru is not None:
            return z_numeru

    if not kandydaci_kwota:
        return None

    if len(kandydaci_kwota) == 1:
        w = kandydaci_kwota[0]
        return Kandydat(
            faktura_id=w["id"],
            typ="sprzedaz",
            numer=w["numer"],
            pewnosc="niepewne",
            powod=f"jedyna faktura z pasującą kwotą {kwota_abs}, ale jej numer nie wystąpił w opisie operacji",
        )

    w = kandydaci_kwota[0]
    return Kandydat(
        faktura_id=w["id"],
        typ="sprzedaz",
        numer=w["numer"],
        pewnosc="niepewne",
        powod=f"{len(kandydaci_kwota)} faktur sprzedaży pasuje kwotą {kwota_abs} — opis nie rozstrzyga jednoznacznie",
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
        # Bez kursu nie wiadomo, czy próg przekroczono, więc wyłączenia z pkt 5 nie da się stwierdzić.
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
        conn, faktura, pozycja["opis"] or "", date.fromisoformat(pozycja["data_waluty"])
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
    opis_fold = opis.casefold()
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
    opis_fold = opis.casefold()
    nazwane = [
        w
        for w in conn.execute(
            "SELECT id, numer_faktury, sprzedawca_nip, brutto, nr_ksef, sciezka_xml "
            "FROM faktura_zakupu WHERE zrodlo = 'ksef' AND nr_ksef IS NOT NULL AND nr_ksef <> '' "
            "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja "
            "WHERE faktura_zakupu_id IS NOT NULL) "
            "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja_przypisanie_zakup) ORDER BY id"
        ).fetchall()
        if w["nr_ksef"].casefold() in opis_fold
    ]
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


def _dopasuj_zakup(
    conn: sqlite3.Connection, kwota_abs: Decimal, opis: str, data_waluty: date, waluta: str
) -> Kandydat | None:
    conn.row_factory = sqlite3.Row
    wielu = _wiele_faktur_ksef_w_przelewie(conn, kwota_abs, opis, data_waluty)
    if wielu is not None:
        return wielu
    # faktura_zakupu.brutto to TEXT (Decimal, migracja 0009 — wcześniej
    # REAL) — filtr SQL z tolerancją na jawnym CAST do
    # REAL (spójnie z `bank/rozrachunki.py`, ten sam wzorzec dla kolumn
    # Decimal-w-TEXT), ostateczna zgodność co do grosza sprawdzana w
    # Pythonie przez Decimal, żeby uniknąć fałszywych (nie)dopasowań z
    # powodu reprezentacji zmiennoprzecinkowej.
    # Wykluczenie już przypisanych faktur — patrz analogiczny komentarz w
    # `_dopasuj_sprzedaz` (druga zapłata o tej samej kwocie/opisie ma
    # trafić do ręcznego przejrzenia, nie zaklaimować tę samą fakturę ponownie).
    surowi = conn.execute(
        "SELECT id, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, brutto, data_wystawienia, "
        "CASE WHEN zrodlo = 'ksef' THEN nr_ksef END AS nr_ksef, sciezka_xml "
        "FROM faktura_zakupu WHERE ABS(CAST(brutto AS REAL) - ?) < 0.005 AND waluta = ? "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE faktura_zakupu_id IS NOT NULL) "
        # Faktura opłacona gotówką albo pominięta nie jest kandydatem: przelew za nią byłby drugą zapłatą.
        "AND id NOT IN (SELECT faktura_zakupu_id FROM wyciag_pozycja_przypisanie_zakup) "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM zaplata_bez_rachunku) "
        "AND id NOT IN (SELECT faktura_zakupu_id FROM pominiecie_faktury_zakupu)",
        (float(kwota_abs), waluta),
    ).fetchall()
    kandydaci = [w for w in surowi if _zaokr(_dec(w["brutto"])) == _zaokr(kwota_abs)]
    if not kandydaci:
        return None

    opis_fold = opis.casefold()
    silne: list[tuple[sqlite3.Row, bool, bool, bool]] = []
    samo_nip: list[sqlite3.Row] = []
    for w in kandydaci:
        nip_ok = bool(w["sprzedawca_nip"]) and _caly_numer(w["sprzedawca_nip"], opis)
        # Krótki numer („5”, „12”) trafia w datę albo inny numer, więc sam niczego nie potwierdza.
        numer_ok = (
            bool(w["numer_faktury"])
            and (nip_ok or len(w["numer_faktury"].strip()) > 3)
            and _caly_numer(w["numer_faktury"].casefold().strip(), opis_fold)
        )
        # Numer KSeF w opisie to najsilniejsze potwierdzenie treści:
        # od 2027 r. właśnie on musi być w tytule przelewu za fakturę
        # ustrukturyzowaną (art. 108g ustawy o VAT).
        ksef_ok = bool(w["nr_ksef"]) and w["nr_ksef"].casefold() in opis_fold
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


def _powod_braku_waluty(conn: sqlite3.Connection, rachunek_wlasny: str) -> str:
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
    opis = pozycja["opis"] or ""
    data_waluty = date.fromisoformat(pozycja["data_waluty"])
    if kwota > 0:
        return _dopasuj_sprzedaz(conn, kwota, opis, waluta)
    return _dopasuj_zakup(conn, -kwota, opis, data_waluty, waluta)


def _wiersze_nierozliczone(conn: sqlite3.Connection, *, okres: str | None = None) -> list[sqlite3.Row]:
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
        "id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie_zakup)",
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
    wiersze = _wiersze_nierozliczone(conn, okres=okres)
    return tuple(
        PozycjaNierozliczona(
            pozycja_id=w["id"],
            data_waluty=date.fromisoformat(w["data_waluty"]),
            kwota=_dec(w["kwota"]),
            opis=w["opis"] or "",
        )
        for w in wiersze
    )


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

    with transakcja(conn):
        pozycje = _wiersze_nierozliczone(conn)

        for p in pozycje:
            kwota = _dec(p["kwota"])
            if kwota == 0:
                continue
            kandydat = dopasuj_pozycje(conn, p["id"])
            if (
                kandydat is not None
                and kandydat.typ == "zakup"
                and _brak_odpowiedzi_mpp(conn, p, kandydat.faktura_id)
            ):
                # Ta sama odmowa co w ręcznym zatwierdzeniu: program nie wie, czy zapłata poszła w MPP.
                kandydat = replace(
                    kandydat,
                    pewnosc="niepewne",
                    powod=f"{kandydat.powod}; opis wyciągu nie mówi, czy zapłacono w MPP, odpowiedz przy rozstrzygnięciu (`--mpp`)",
                )
            if (
                kandydat is not None
                and kandydat.pewnosc == "pewne"
                and roznica_w_kpir
                and (waluta_faktury := _waluta_faktury(conn, kandydat.typ, kandydat.faktura_id)) != _PLN
            ):
                # Automat nie zapisuje pary z fakturą w walucie obcej bez różnicy kursowej: bez zapisu
                # różnicy KPiR koszt (albo przychód) z art. 24c nie trafia do ksiąg, a późniejsze
                # rozstrzygnięcie ręczne odmawia, bo pozycja jest już przypisana.
                kandydat = replace(
                    kandydat,
                    pewnosc="niepewne",
                    powod=(
                        f"{kandydat.powod}; faktura w walucie {waluta_faktury}: różnicę kursową "
                        "(art. 24c ustawy o PIT) liczy się przy zapłacie, a kursu program nie zna — "
                        "podaj kurs NBP z ostatniego dnia roboczego przed zapłatą (`bank rozstrzygnij --kurs`)"
                    ),
                )
            if kandydat is not None and kandydat.pewnosc == "pewne":
                # Ta sama odmowa co w ręcznym zatwierdzeniu: nadpłata na metodzie kasowej blokuje JPK.
                przekroczenie = podatki_vat_kasowy.przekroczenie_brutto(
                    conn, kandydat.typ, kandydat.faktura_id, abs(_dec(p["kwota"]))
                )
                if przekroczenie is not None:
                    kandydat = replace(kandydat, pewnosc="niepewne", powod=f"{kandydat.powod}; {przekroczenie}")
            if kandydat is not None and kandydat.pewnosc == "pewne":
                # Ta sama wpłata ręcznie i z wyciągu liczy się w JPK dwa razy: zostaje do przejrzenia.
                duplikat = podatki_vat_kasowy.reczna_ta_sama_wplata(
                    conn,
                    kandydat.typ,
                    kandydat.faktura_id,
                    date.fromisoformat(p["data_waluty"]),
                    abs(_dec(p["kwota"])),
                )
                if duplikat is not None:
                    kandydat = replace(kandydat, pewnosc="niepewne", powod=f"{kandydat.powod}; {duplikat}")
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
            else:
                if kandydat is not None:
                    conn.execute(
                        "UPDATE wyciag_pozycja SET pewnosc_dopasowania = 'niepewne' WHERE id = ?",
                        (p["id"],),
                    )
                powod_braku = "" if kandydat is not None else _powod_braku_waluty(conn, p["rachunek_wlasny"])
                do_przejrzenia.append(
                    WierszDoPrzejrzenia(
                        pozycja_id=p["id"],
                        kwota=kwota,
                        opis=p["opis"] or "",
                        kandydat=kandydat,
                        powod_braku=powod_braku,
                    )
                )

    return RaportDopasowania(dopasowane_automatycznie=tuple(dopasowane), do_przejrzenia=tuple(do_przejrzenia))


def _pobierz_pozycje_do_rozstrzygniecia(conn: sqlite3.Connection, pozycja_id: int) -> sqlite3.Row:
    """Wspólna walidacja `zatwierdz_dopasowanie`/`oznacz_bez_dopasowania`
    pozycja musi istnieć I musi być NADAL do przejrzenia
    — ani FK ustawione (już dopasowana), ani wcześniejszy wpis w
    `wyciag_pozycja_bez_dopasowania` (już rozstrzygnięta jako „brak
    dopasowania"), ani rozdział na faktury zakupu (`wyciag_pozycja_przypisanie_zakup`). Podwójne rozstrzygnięcie tej samej pozycji jest
    błędem programisty/UI (przycisk powinien zniknąć z listy po
    pierwszym rozstrzygnięciu — patrz `_wiersze_nierozliczone`), nie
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
    rozdzielona = conn.execute(
        "SELECT 1 FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    if rozdzielona is not None:
        raise BankError(
            f"Zapłata id={pozycja_id} jest już rozdzielona na faktury zakupu. Najpierw cofnij rozdział, "
            "a dopiero potem rozstrzygaj pozycję.",
            kod="bank.rozdzial_juz_rozdzielona",
        )
    juz_bez_dopasowania = conn.execute(
        "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    if juz_bez_dopasowania is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma już zapisane rozstrzygnięcie „brak dopasowania”.",
            kod="bank.pozycja_juz_rozstrzygnieta",
        )
    z_propozycja = conn.execute(
        "SELECT 1 FROM bank_propozycja_decyzja WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    if z_propozycja is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma już rozstrzygniętą propozycję wpisu — nie jest do przejrzenia.",
            kod="bank.propozycja_rozstrzygnieta",
        )
    return pozycja


def _ustal_zaplate_mpp(
    conn: sqlite3.Connection, pozycja: sqlite3.Row, faktura_id: int, odpowiedz: bool | None
) -> int | None:
    """Znacznik MPP przy zapłacie za fakturę zakupu. Źródłem jest opis wyciągu (`/VAT/` z kwotą
    podatku tej faktury), a odpowiedź człowieka tylko wtedy, gdy opis nic nie mówi. Program nie
    przyjmuje odpowiedzi domyślnej: gdy faktura podlega MPP, brak i odpowiedzi, i opisu to odmowa.
    Opis z kwotą innej faktury nie świadczy o tej, więc się go nie bierze."""
    faktura = conn.execute(
        "SELECT numer_faktury FROM faktura_zakupu WHERE id = ?",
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
                f"Faktura {faktura['numer_faktury'] or faktura_id} jest w walucie bez kursu, więc nie wiadomo, "
                f"czy przekracza próg MPP. {blad} Bez tego wskaż: `--mpp tak` albo `--mpp nie`.",
                kod="bank.mpp_brak_odpowiedzi",
            ) from blad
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
    """Czy automat nie wie, czy zapłata poszła w MPP. Opis z /VAT/ to odpowiedź. Bez niej P_18A = 1
    albo P_18A nieodczytany (`obowiazek_mpp` = None, brak XML) to brak odpowiedzi: program nie zgaduje,
    więc para idzie do przejrzenia. Tylko P_18A = 0 albo brak obowiązku pozwala zapisać 'pewne'."""
    try:
        znacznik = _ustal_zaplate_mpp(conn, pozycja, faktura_id, None)
    except BankError as blad:
        if blad.kod != "bank.mpp_brak_odpowiedzi":
            raise
        return True
    if znacznik is not None:
        return False
    # Brak kursu przy P_18A = 1 kończy się wyżej odmową `bank.mpp_brak_odpowiedzi`, więc tu kwota w złotych jest.
    return obowiazek_mpp(conn, faktura_id, date.fromisoformat(pozycja["data_waluty"])) is not False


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


def _sprawdz_fakture_dopasowania(
    conn: sqlite3.Connection,
    typ: str,
    faktura_id: int,
    kwota: Decimal,
    pozycja_id: int,
    waluta_rachunku: str | None,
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
            "SELECT COALESCE(numer_faktury, 'id ' || id) AS numer, brutto, 'przyjeta' AS status, waluta "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    if faktura is None:
        raise BankError(f"Brak faktury o id={faktura_id}.", kod="bank.nieznana_faktura")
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
    if faktura["waluta"] == "PLN" and waluta_rachunku not in (None, "PLN"):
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
    if oplacona is None and typ == "zakup":
        # Zapłata rozdzielona (`rozdziel_zaplate_zakupu`) też opłaca fakturę zakupu.
        oplacona = conn.execute(
            "SELECT pozycja_id AS id FROM wyciag_pozycja_przypisanie_zakup "
            "WHERE faktura_zakupu_id = ? AND pozycja_id <> ? LIMIT 1",
            (faktura_id, pozycja_id),
        ).fetchone()
    # Zakup z brutto dodatnim liczy resztę zawsze, także bez innej zapłaty: przydział nie może przekroczyć brutto.
    # Korekta zakupu (brutto ujemne) ma zwrot w drugim kierunku, więc jej reszta nie jest tu mierzona.
    liczy_reszte_zakupu = typ == "zakup" and _dec(faktura["brutto"]) > 0
    if faktura["waluta"] == "PLN" and (oplacona is not None or liczy_reszte_zakupu):
        # Wpłata częściowa jest modelowana: rozrachunki odejmują każdą płatność od należności.
        # Odmowa jest tam, gdzie reszty już nie ma, albo płatność by ją przekroczyła.
        reszta = _reszta_przed_platnoscia(conn, typ, faktura_id)
        if reszta is None:
            pozycja_platnosci = "" if oplacona is None else f" (pozycja wyciągu id={oplacona[0]})"
            raise BankError(
                f"Faktura {faktura['numer']} w złotych jest już opłacona{pozycja_platnosci}. "
                "Przypisanie nie zostało zapisane.",
                kod="bank.faktura_juz_oplacona",
            )
        if abs(kwota) > reszta:
            raise BankError(
                f"Płatność {abs(kwota)} zł przekracza resztę do zapłaty {reszta} zł za fakturę {faktura['numer']}. "
                "Przypisanie nie zostało zapisane.",
                kod="bank.nadplata_faktury",
            )


def _reszta_przed_platnoscia(conn: sqlite3.Connection, typ: str, faktura_id: int) -> Decimal | None:
    """Reszta do zapłaty za fakturę w złotych przed nową płatnością, albo `None`, gdy nic nie zostało.
    Sprzedaż liczy `rozrachunki.reszta_do_zaplaty` (z korektami). Zakup liczy `rozrachunki.reszta_zakupu_do_zaplaty`:
    odejmuje wpłaty z wyciągu, przydziały rozdziału, gotówkę i ręczne zapłaty kasowe, bo wszystkie opłacają tę samą fakturę."""
    if typ == "sprzedaz":
        from eliczydlo.bank import rozrachunki  # lokalnie: rozrachunki importuje ten moduł

        wiersz = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
        return rozrachunki.reszta_do_zaplaty(conn, wiersz)
    from eliczydlo.bank import rozrachunki  # lokalnie: tak samo jak przy sprzedaży

    brutto, waluta = conn.execute("SELECT brutto, waluta FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()
    return rozrachunki.reszta_zakupu_do_zaplaty(conn, faktura_id, brutto, waluta)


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
) -> None:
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
    rozlicza u niego domknięcie rozrachunków, a wpisu KPiR nie ma."""
    if typ not in ("sprzedaz", "zakup"):
        raise ValueError(f"typ musi być 'sprzedaz' albo 'zakup', dostano {typ!r}")

    with transakcja(conn):
        pozycja = _pobierz_pozycje_do_rozstrzygniecia(conn, pozycja_id)
        # Ręczna zapłata tej samej wpłaty idzie przed resztą: ręczna zapłata już zmniejsza resztę, więc bez tej kolejności
        # odmowa wyszłaby jako nadpłata albo „już opłacona” i zgubiłaby wskazówkę „cofnij”.
        duplikat = podatki_vat_kasowy.reczna_ta_sama_wplata(
            conn, typ, faktura_id, date.fromisoformat(pozycja["data_waluty"]), abs(_dec(pozycja["kwota"]))
        )
        if duplikat is not None:
            raise BankError(duplikat, kod="bank.kasowa_reczna_ta_sama_wplata")
        _sprawdz_fakture_dopasowania(
            conn,
            typ,
            faktura_id,
            _dec(pozycja["kwota"]),
            pozycja_id,
            waluta_wyciagu(conn, pozycja["rachunek_wlasny"]),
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
        conn.execute(
            f"UPDATE wyciag_pozycja SET {kolumna} = ?, pewnosc_dopasowania = 'pewne', zaplata_mpp = ? "
            "WHERE id = ?",
            (faktura_id, znacznik_mpp, pozycja_id),
        )
        # Różnica kursowa z art. 24c liczy się w tej samej transakcji: gdy się nie da,
        # przypisanie też nie zostaje zapisane.
        if roznica_w_kpir:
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
            },
        )


def _znacznik_mpp_z_opisu(conn: sqlite3.Connection, opis: str, faktura_id: int) -> int | None:
    """Znacznik MPP wynikający z samego opisu: podpole /VAT/ z kwotą VAT tej faktury. Gdy opis nie rozstrzyga,
    zostaje NULL (nie wiadomo), a nie 0: program nie orzeka, że zapłata była zwykła."""
    kwota_z_opisu = kwota_vat_w_opisie(opis)
    if kwota_z_opisu is not None and kwota_z_opisu == vat_pln_zakupu_lub_none(conn, faktura_id):
        return 1
    return None


def cofnij_przypisanie(conn: sqlite3.Connection, pozycja_id: int, *, data_cofniecia: date) -> None:
    """Cofa przypisanie pozycji wyciągu do faktury, ręczne albo automatyczne, i oddaje pozycję do przejrzenia.

    Jedyna droga naprawy błędnej pary. Para zapisana przez dawny automat bez różnicy kursowej też tędy
    wraca do przejrzenia i dopiero stamtąd rozstrzyga się ją z kursem. Cofnięcie zdejmuje FK i znacznik MPP,
    kasuje wiersze `roznica_kursowa` (wpisy KPiR dostają storno w miesiącu `data_cofniecia`) i zostawia
    wpis w dzienniku. Odmawia, gdy:
    - pozycja nie jest przypisana (`bank.pozycja_nieprzypisana`),
    - ta sama faktura ma inną przypisaną pozycję (`bank.cofniecie_inna_zaplata`): późniejsza zapłata liczy
      różnicę od wcześniejszej, więc nie cofa się wcześniejszej pod nią,
    - przypisanie weszło już do rozliczeń rozrachunków (`bank.cofniecie_rozliczone`): tam poprawia się
      storno dekretu, a nie wiersz wyciągu.
    """
    conn.row_factory = sqlite3.Row
    with transakcja(conn):
        pozycja = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
        if pozycja is None:
            raise BankError(
                f"Brak pozycji wyciągu id={pozycja_id}", kod="bank.nieznana_pozycja_wyciagu"
            )
        if pozycja["faktura_sprzedazy_id"] is not None:
            typ, faktura_id, kolumna = "sprzedaz", pozycja["faktura_sprzedazy_id"], "faktura_sprzedazy_id"
        elif pozycja["faktura_zakupu_id"] is not None:
            typ, faktura_id, kolumna = "zakup", pozycja["faktura_zakupu_id"], "faktura_zakupu_id"
        else:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} nie jest przypisana do faktury, więc nie ma czego cofnąć.",
                kod="bank.pozycja_nieprzypisana",
            )
        inna = conn.execute(
            f"SELECT id FROM wyciag_pozycja WHERE {kolumna} = ? AND id <> ? LIMIT 1",
            (faktura_id, pozycja_id),
        ).fetchone()
        if inna is not None:
            raise BankError(
                f"Ta faktura jest też przypisana do pozycji wyciągu id={inna['id']}. Najpierw cofnij późniejszą "
                "zapłatę; różnica kursowa liczy się od wcześniejszej zapłaty, więc pozycji nie cofa się pod nią.",
                kod="bank.cofniecie_inna_zaplata",
            )
        rozliczona = conn.execute(
            "SELECT 1 FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ? LIMIT 1", (pozycja_id,)
        ).fetchone()
        if rozliczona is not None:
            raise BankError(
                f"Pozycja wyciągu id={pozycja_id} jest już rozliczona w księgach (rozrachunek). Cofnięcie "
                "przypisania nie zdejmuje tego rozliczenia, więc nie zostało wykonane.",
                kod="bank.cofniecie_rozliczone",
            )
        roznice_kursowe.cofnij_pare(conn, pozycja_id=pozycja_id, data_cofniecia=data_cofniecia)
        conn.execute(
            "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = NULL, faktura_zakupu_id = NULL, "
            "pewnosc_dopasowania = NULL, zaplata_mpp = NULL WHERE id = ?",
            (pozycja_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="dopasowanie_platnosci_cofniete",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={
                "id": pozycja_id,
                "typ": typ,
                "faktura_id": faktura_id,
                "zaplata_mpp": pozycja["zaplata_mpp"],
            },
            dane_po={"id": pozycja_id, "rozstrzygniecie": "cofniete"},
        )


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
    w migracji). `_wiersze_nierozliczone` czyta tę tabelę, więc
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
) -> None:
    """Rozdziela JEDEN wydatek z wyciągu na kilka faktur zakupu w złotych, każdą z własną kwotą (C001#9).

    Suma przydziałów musi być równa kwocie wydatku: resztę program nie przypisuje sam, bo nie wie, do której
    faktury należy. Każda faktura przechodzi te same sprawdzenia co pojedyncze przypisanie (status, już opłacona,
    waluta, przekroczenie brutto), a VAT kasowy czyta przydziały jako zapłaty tej faktury z datą wyciągu. Zapis to
    wiersze `wyciag_pozycja_przypisanie_zakup`; FK na pozycji zostaje NULL, więc pozycja nie wraca do automatu.

    `zaplata_mpp` to jedna odpowiedź na cały przelew. Stosuje się ją tylko do faktur, które jej wymagają
    (`_odpowiedz_mpp_dla_przydzialu`). Znacznik każdego przydziału ustala ta sama funkcja co przy pojedynczym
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
        # Rozdział działa tylko w złotych. Brak rachunku albo waluty w kartotece to odmowa z podpowiedzią, a nie PLN.
        waluta_rachunku = waluta_wyciagu(conn, pozycja["rachunek_wlasny"])
        if waluta_rachunku != _PLN:
            powod = (
                _powod_braku_waluty(conn, pozycja["rachunek_wlasny"])
                if waluta_rachunku is None
                else f"Rachunek wyciągu jest w walucie {waluta_rachunku}, a rozdział zapłaty działa tylko w złotych."
            )
            raise BankError(powod, kod="bank.rozdzial_waluta_faktury")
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
            _sprawdz_fakture_dopasowania(conn, "zakup", faktura_id, -kwota_przydzialu, pozycja_id, waluta_rachunku)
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
        dziennik.zapisz(
            conn,
            operacja="zaplata_rozdzielona",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_po={"id": pozycja_id, "przydzialy": zapisane},
        )


def cofnij_rozdzial_zakupu(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Cofa rozdział zapłaty zakupu (`rozdziel_zaplate_zakupu`): kasuje przydziały i oddaje pozycję do przejrzenia.
    Odmawia, gdy pozycja nie jest rozdzielona albo rozdział wszedł już do rozliczeń rozrachunków."""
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
        conn.execute("DELETE FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,))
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
