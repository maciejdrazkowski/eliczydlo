"""Kartoteka osób ubezpieczonych i ich okresów podlegania (ekran 22,
migracja `0026_kartoteki_i_historie.sql`, tabele `ubezpieczony`,
`okres_ubezpieczenia`, `zakres_skladek_okresu`, `ulga_skladkowa`).

## Czym to jest, a czym nie jest

To jest zapis STANU podatnika wobec ZUS — kto jest ubezpieczony, pod
jakim kodem tytułu i od kiedy. Ten moduł nie liczy żadnej składki
(`podatki/obliczenia.py`), nie wysyła niczego do ZUS i nie tworzy plików
KEDU — plik KEDU z DRA tworzy `zus/kedu.py` przez `uslugi/zus.py`
(`zus dra-kedu`), który czyta stąd PESEL płatnika i kod tytułu; import
do ePłatnika robi właściciel. Kwoty składek wylicza z tych zapisów
`podatki.skladki_spoleczne.tryb_skladek_w_miesiacu` (kod tytułu, ulgi,
zadeklarowana podstawa); stąd PESEL właściciela zasila też próg wiekowy
składki na Fundusz Pracy.

## Effective dating i blokady — jak w `podatki.profil`

`obowiazuje_do IS NULL` znaczy „podlega nadal", więc NALEŻY do każdego
późniejszego dnia. Nakładanie się okresów tej samej osoby
(`trg_okres_ubezpieczenia_nakladanie_*`) i najwyżej jeden PESEL
(`uq_ubezpieczony_pesel`) pilnuje baza; ten moduł tłumaczy kolizję na
czytelny wyjątek, nie powiela sprawdzenia w Pythonie.

## PESEL

`ubezpieczony.pesel` w tym module jest ZAWSZE pełny — to jest warstwa
domenowa, tak samo jak `podatki.wplaty.Wplata.kwota` niesie pełną kwotę,
a nie napis do wyświetlenia. Maskowanie do `'870101•••••'` robi warstwa
usług (`uslugi/podatki.py`), która jako jedyna rozmawia z GUI —
`maskuj_pesel` niżej jest narzędziem dla NIEJ, nie dla tego modułu.

## Sześć miesięcy „ulgi na start" — przepis, nie stała

Art. 18 ust. 1 ustawy z 6.03.2018 r. — Prawo przedsiębiorców: zwolnienie
z obowiązkowych ubezpieczeń społecznych trwa 6 miesięcy od dnia
podjęcia działalności. Do zadania ta liczba mieszkała tu jako
zaszyta stała `ULGA_NA_START_MIESIECY_LIMIT`, jawnie oznaczona jako złe
miejsce. Od mieszka tam, gdzie mieszka każdy inny przepis w tym
programie — w `podatki.rejestr_regul` pod kluczem
`ULGA_NA_START_LIMIT_MIESIECY` — i `zapisz_ulge` czyta ją stamtąd na
dzień rozpoczęcia ulgi. Brak reguły na ten dzień (np. ulga zgłoszona
przed 30.04.2018) kończy się `podatki.brak_reguly` z rejestru, nie cichym
podstawieniem szóstki."""

from __future__ import annotations

import calendar
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.core import pamiec_odczytu
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul, wplaty
from eliczydlo.podatki.kody_tytulu import sformatuj_do_czytania, znormalizuj
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.zus.kedu import pesel_ma_poprawna_cyfre_kontrolna

ROLE: tuple[str, ...] = ("wlasciciel", "osoba_wspolpracujaca", "pracownik")
PODSTAWY_ZDROWOTNEJ: tuple[str, ...] = ("dochod", "przychod", "ryczalt")
SKLADKI: tuple[str, ...] = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
RODZAJE_ULG: tuple[str, ...] = (
    "ulga_na_start", "preferencyjne_skladki", "maly_zus_plus", "wakacje_skladkowe",
)
#: Ulgi, przy których zapis wymaga odpowiedzi, czy działalność jest wykonywana na rzecz byłego
#: pracodawcy (art. 18 ust. 1 ustawy Prawo przedsiębiorców, art. 18a ust. 2 pkt 2 u.s.u.s.).
_ULGI_Z_ODPOWIEDZIA_O_PRACODAWCE: tuple[str, ...] = ("ulga_na_start", "preferencyjne_skladki")

#: Kod standardowego tytułu działalności (wykaz kodów tytułu: 05 10 =
#: prowadzący działalność z podstawą nie niższą niż 60% przeciętnego
#: wynagrodzenia, bez ustalonego prawa do renty). Przy zbiegu tytułów
#: (etat + działalność) przedsiębiorca zgłasza TEN SAM kod 05 10,
#: opłacając z działalności wyłącznie zdrowotną — zbieg rozstrzyga stan
#: faktyczny, nie kod; program rozpoznaje go po zakresie składek okresu.
KOD_ZBIEGU_TYTULOW = "0510"

#: Składki preferencyjne przysługują przez 24 miesiące kalendarzowe od rozpoczęcia działalności (art. 18a ust. 1
#: u.s.u.s.). Stałą czyta zapis ulgi (limit łączny) i tryb składek w `skladki_spoleczne`.
PREFERENCJA_MIESIECY = 24

#: Kody Małego ZUS Plus (art. 18c u.s.u.s.). Podstawa dla nich jest na ROK kalendarzowy
#: (tabela `podstawa_mzp_roku`, migracja 0251), nie na okres, więc okres jej nie niesie.
KODY_MZP: tuple[str, ...] = ("0590", "0592")

#: Składki preferencyjne (art. 18a u.s.u.s.): 05 70 i 05 72. Jedno źródło dla składek i dla odmów okresu.
KODY_PREFERENCYJNE: tuple[str, ...] = ("0570", "0572")

#: Okresy ulgowe: ulga na start (05 40) i składki preferencyjne (05 70, 05 72). Tylko one przedłużają jedną
#: działalność. Przylegający okres 05 10 albo 05 90 to działalność prowadzona, więc przerywa ciągłość.
KODY_ULGOWE: tuple[str, ...] = ("0540", "0570", "0572")

#: Zakres programu w składkach ZUS, jednym zdaniem dla użytkownika. Ten sam
#: tekst stoi w odmowie zaliczki i DRA, w oknie, na stronie i w konsoli.
ZAKRES_SKLADEK = (
    "Program liczy składki ZUS z działalności dla tytułów: 05 10 xx i "
    "05 12 xx (składki standardowe albo zbieg tytułów — rozstrzyga kartoteka: "
    "zapisana podstawa znaczy pełny ZUS z Funduszem Pracy, zakres wyłącznie "
    "zdrowotny znaczy zbieg), 05 40 xx (ulga na start), 05 70 xx i 05 72 xx "
    "(preferencyjna podstawa), 05 90 xx i 05 92 xx (Mały ZUS Plus, art. 18c "
    "u.s.u.s.). Kod 05 11 xx to współpracujący — odmowa."
)

#: Co uzupełnić, gdy program nie zna tytułu ubezpieczenia właściciela.
CO_UZUPELNIC = (
    "Uzupełnij profil ubezpieczeniowy: osobę w roli właściciela i jej okres "
    "ubezpieczenia (okno: Podatki, profil ubezpieczeniowy; CLI: `podatki "
    "profil-ubezpieczonego` i `podatki okres-ubezpieczenia`)."
)

_PODPIS_NAKLADANIE_OKRES = "nachodzi na istniejący okres tej osoby"
_PODPIS_NAKLADANIE_ZMIANA = "nachodzi na inny okres tej osoby"
_PODPIS_PESEL = "UNIQUE constraint failed: ubezpieczony.pesel"


@dataclass(frozen=True)
class Ubezpieczony:
    id: int
    imie: str
    nazwisko: str
    #: Zawsze PEŁNY — patrz „PESEL" w docstringu modułu.
    pesel: str
    rola: str
    aktywny: bool


@dataclass(frozen=True)
class OkresUbezpieczenia:
    id: int
    ubezpieczony_id: int
    #: Postać KANONICZNA (sześć cyfr, bez spacji) — `podatki.kody_tytulu
    #: .sformatuj_do_czytania` robi rozbicie na grupy dla czytelnika.
    kod_tytulu: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    podstawa_zdrowotnej: str
    #: Zadeklarowana podstawa wymiaru składek społecznych w tym okresie
    #: (art. 18 ust. 8, art. 18a, art. 18c u.s.u.s.); `None` = nie
    #: zdeklarowana — tryb wymagający podstawy odmówi zamiast przyjąć
    #: najniższą dopuszczalną kwotę. Kwota zapisana napisem dziesiętnym
    #: (konwencja kwot programu: TEXT, nigdy REAL).
    podstawa_deklarowana: str | None
    zakres_skladek: tuple[str, ...]

    def obowiazuje(self, dzien: date) -> bool:
        if dzien < self.obowiazuje_od:
            return False
        return self.obowiazuje_do is None or dzien <= self.obowiazuje_do

    @property
    def biezacy(self) -> bool:
        return self.obowiazuje_do is None


@dataclass(frozen=True)
class UlgaSkladkowa:
    id: int
    okres_ubezpieczenia_id: int
    rodzaj: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    podstawa_prawna: str
    #: Odpowiedź właściciela: czy działalność jest wykonywana na rzecz byłego pracodawcy. `None` przy
    #: ulgach zapisanych przed migracją 0123 i przy Małym ZUS Plus, gdzie pola nie ma.
    byly_pracodawca: bool | None
    #: Początek liczenia składek preferencyjnych, gdy działalność zaczęła się przed ulgą (migracja 0357). `None`
    #: znaczy od `obowiazuje_od`. Ulga na start go nie ma.
    liczona_od: date | None

    @property
    def poczatek_liczenia(self) -> date:
        """Od tego dnia liczy się limit ulgi i licznik miesięcy składek preferencyjnych w DRA."""
        return self.obowiazuje_od if self.liczona_od is None else self.liczona_od


def maskuj_pesel(pesel: str) -> str:
    """`'87010112345'` -> `'870101•••••'` — sześć pierwszych cyfr
    (data urodzenia zakodowana w PESEL-u) zostaje jawna, reszta jest
    zamaskowana PO JEDNYM znaku na cyfrę, żeby liczba kropek mówiła
    prawdę o liczbie ukrytych cyfr."""
    return pesel[:6] + "•" * max(len(pesel) - 6, 0)


def _dodaj_miesiace(d: date, n: int) -> date:
    """`d` przesunięty o `n` miesięcy, z przycięciem dnia do ostatniego
    dnia miesiąca docelowego, gdy `d.day` w nim nie istnieje (31 stycznia
    + 1 miesiąc -> 28/29 lutego, nie błąd)."""
    total = d.month - 1 + n
    rok = d.year + total // 12
    miesiac = total % 12 + 1
    ostatni_dzien = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(d.day, ostatni_dzien))


def _z_wiersza_ubezpieczonego(r: sqlite3.Row) -> Ubezpieczony:
    return Ubezpieczony(
        id=int(r["id"]),
        imie=r["imie"],
        nazwisko=r["nazwisko"],
        pesel=r["pesel"],
        rola=r["rola"],
        aktywny=bool(r["aktywny"]),
    )


def zapisz_ubezpieczonego(
    conn: sqlite3.Connection, *, imie: str, nazwisko: str, pesel: str, rola: str
) -> int:
    """Zapisuje osobę ubezpieczoną i zwraca jej `id`.

    Kształt PESEL-u (jedenaście cyfr) pilnuje CHECK w schemacie; tu
    sprawdzane jest tylko to, czego CHECK sprawdzić nie umie (czytelny
    komunikat zamiast surowego `CHECK constraint failed`) i to, co
    naprawdę bywa pomyłką wpisania — spacje albo myślniki w numerze."""
    if not imie.strip():
        raise NieprawidloweDaneError("Imię nie może być puste.", kod="podatki.ubezpieczony")
    if not nazwisko.strip():
        raise NieprawidloweDaneError("Nazwisko nie może być puste.", kod="podatki.ubezpieczony")
    if rola not in ROLE:
        raise NieprawidloweDaneError(
            f"Rola „{rola}” jest nieznana. Dopuszczalne: " + ", ".join(ROLE) + ".", kod="podatki.ubezpieczony"
        )
    pesel_oczyszczony = pesel.replace(" ", "").replace("-", "")
    if len(pesel_oczyszczony) != 11 or not pesel_oczyszczony.isdigit():
        raise NieprawidloweDaneError(
            f"PESEL „{pesel}” nie ma kształtu jedenastu cyfr.", kod="podatki.ubezpieczony"
        )
    if not pesel_ma_poprawna_cyfre_kontrolna(pesel_oczyszczony):
        raise NieprawidloweDaneError(
            "PESEL ma błędną cyfrę kontrolną, więc to prawdopodobnie literówka. Popraw numer i zapisz ponownie.",
            kod="podatki.ubezpieczony",
        )
    with transakcja(conn):
        # Nowa osoba nie ma jeszcze wiersza, więc porównanie idzie bez `id`. Zdublowany PESEL zostaje odmową
        # z `_komunikat_zdublowanego_pesel`, a tu sprawdzamy tylko, czy drugi aktywny właściciel nie wejdzie.
        if rola == "wlasciciel" and conn.execute(
            "SELECT 1 FROM ubezpieczony WHERE pesel = ?", (pesel_oczyszczony,)
        ).fetchone() is None:
            _wymagaj_braku_innego_wlasciciela(conn, None)
        try:
            kursor = conn.execute(
                "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) "
                "VALUES (?, ?, ?, ?)",
                (imie.strip(), nazwisko.strip(), pesel_oczyszczony, rola),
            )
        except sqlite3.IntegrityError as kolizja:
            if _PODPIS_PESEL not in str(kolizja):
                raise
            raise PodatkiError(
                _komunikat_zdublowanego_pesel(conn, pesel_oczyszczony), kod="podatki.zdublowany_pesel"
            ) from kolizja
        return wymagany_lastrowid(kursor)


def _komunikat_zdublowanego_pesel(conn: sqlite3.Connection, pesel: str) -> str:
    """Odmowa przy zdublowanym PESEL. Nieaktywna osoba o tym numerze to droga do przywrócenia, a nie drugi profil."""
    wiersz = conn.execute("SELECT id, aktywny FROM ubezpieczony WHERE pesel = ?", (pesel,)).fetchone()
    if wiersz is not None and not wiersz[1]:
        return (
            f"Osoba o numerze PESEL {maskuj_pesel(pesel)} jest już w kartotece jako nieaktywna (nr {wiersz[0]}). "
            f"Nie dodawaj jej drugi raz: przywróć ją poleceniem `podatki osoba-przywroc --ubezpieczony {wiersz[0]}`. "
            "Jeśli zmieniło się nazwisko, po przywróceniu popraw dane poleceniem "
            f"`podatki osoba-popraw --ubezpieczony {wiersz[0]} --imie … --nazwisko …` "
            "albo przyciskiem „Popraw imię i nazwisko”."
        )
    return (
        f"Osoba o numerze PESEL {maskuj_pesel(pesel)} jest już w kartotece — sprawdź, czy to nie duplikat."
    )


def lista_ubezpieczonych(
    conn: sqlite3.Connection, *, tylko_aktywni: bool = False
) -> tuple[Ubezpieczony, ...]:
    """Osoby w kartotece. W bloku `pamiec_odczytu.na_wywolanie()` czytane raz na wariant `tylko_aktywni`."""
    return pamiec_odczytu.raz(
        conn, ("ubezpieczeni", tylko_aktywni), lambda: _lista_ubezpieczonych_z_bazy(conn, tylko_aktywni)
    )


def _lista_ubezpieczonych_z_bazy(conn: sqlite3.Connection, tylko_aktywni: bool) -> tuple[Ubezpieczony, ...]:
    conn.row_factory = sqlite3.Row
    sql = "SELECT * FROM ubezpieczony"
    if tylko_aktywni:
        sql += " WHERE aktywny = 1"
    sql += " ORDER BY nazwisko, imie"
    return tuple(_z_wiersza_ubezpieczonego(w) for w in conn.execute(sql).fetchall())


def _zakres_skladek_okresu(conn: sqlite3.Connection, okres_id: int) -> tuple[str, ...]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT skladka FROM zakres_skladek_okresu "
        "WHERE okres_ubezpieczenia_id = ? ORDER BY skladka",
        (okres_id,),
    ).fetchall()
    return tuple(w["skladka"] for w in wiersze)


def _z_wiersza_okresu(conn: sqlite3.Connection, r: sqlite3.Row) -> OkresUbezpieczenia:
    return OkresUbezpieczenia(
        id=int(r["id"]),
        ubezpieczony_id=int(r["ubezpieczony_id"]),
        kod_tytulu=r["kod_tytulu"],
        obowiazuje_od=date.fromisoformat(r["obowiazuje_od"]),
        obowiazuje_do=date.fromisoformat(r["obowiazuje_do"]) if r["obowiazuje_do"] else None,
        podstawa_zdrowotnej=r["podstawa_zdrowotnej"],
        podstawa_deklarowana=r["podstawa_deklarowana"],
        zakres_skladek=_zakres_skladek_okresu(conn, int(r["id"])),
    )


def _zweryfikuj_podstawe_deklarowana(
    podstawa_deklarowana: str | None,
    *,
    nazwa: str = "Podstawa deklarowana",
) -> str | None:
    """Napis kwoty znormalizowany do dwóch miejsc po przecinku albo `None`.
    Odrzuca śmieci na wejściu zamiast pozwolić SQLite na ciszę: ujemna
    podstawa i zero nie są deklaracją, a nieparsowalny napis nie dojdzie
    do czytelnika w zrozumiałej formie. `nazwa` wstawia się do komunikatu."""
    if podstawa_deklarowana is None:
        return None
    kwota = parsuj_kwote(podstawa_deklarowana.replace("zł", ""))
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"{nazwa} {kwota} zł jest pusta albo ujemna — "
            "deklaracja podstawy to kwota dodatnia.", kod="podatki.okres_ubezpieczenia"
        )
    if kwota != kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        raise NieprawidloweDaneError(
            f"{nazwa} {kwota} ma więcej niż dwa miejsca po "
            "przecinku — podstawa wymiaru jest kwotą do grosza.", kod="podatki.okres_ubezpieczenia"
        )
    return f"{kwota.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def zapisz_okres(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    kod_tytulu: str,
    obowiazuje_od: date,
    obowiazuje_do: date | None,
    podstawa_zdrowotnej: str,
    podstawa_deklarowana: str | None,
    zakres_skladek: tuple[str, ...],
) -> int:
    """Zapisuje okres podlegania ubezpieczeniu wraz z zakresem składek i
    zwraca `id` okresu. `kod_tytulu` przyjmuje dowolny zapis (ze spacjami
    albo bez) i normalizuje go do postaci kanonicznej PRZED wysłaniem do
    baza — baza spacji nie przepuści (CHECK GLOB sześciu cyfr).
    `podstawa_deklarowana` to kwota albo `None` (nie zadeklarowana); napis
    jest normalizowany do dwóch miejsc po przecinku, żeby w bazie nie
    stanęły dwa zapisy tej samej kwoty. Podstawy z etatu okres nie niesie:
    jest w kartotece podstaw (`zapisz_podstawe_etatu`), bo zmienia się co rok."""
    kod_kanoniczny = znormalizuj(kod_tytulu)
    if kod_kanoniczny[:4] in KODY_MZP and podstawa_deklarowana is not None:
        raise NieprawidloweDaneError(
            "Podstawę Małego ZUS Plus wpisuje się na rok kalendarzowy, nie w okresie: "
            "`podatki mzp-zapisz --ubezpieczony ID --rok RRRR --kwota KWOTA`.",
            kod="podatki.podstawa_mzp",
        )
    if podstawa_zdrowotnej not in PODSTAWY_ZDROWOTNEJ:
        raise NieprawidloweDaneError(
            f"Podstawa składki zdrowotnej „{podstawa_zdrowotnej}” jest nieznana. "
            "Dopuszczalne: " + ", ".join(PODSTAWY_ZDROWOTNEJ) + ".", kod="podatki.okres_ubezpieczenia"
        )
    if obowiazuje_do is not None and obowiazuje_do < obowiazuje_od:
        raise NieprawidloweDaneError(
            f"Data końca {obowiazuje_do.isoformat()} jest wcześniejsza niż data "
            f"początku {obowiazuje_od.isoformat()}.", kod="podatki.okres_ubezpieczenia"
        )
    zakres_bez_duplikatow = tuple(dict.fromkeys(zakres_skladek))
    if not zakres_bez_duplikatow:
        raise NieprawidloweDaneError(
            "Okres ubezpieczenia musi wskazywać przynajmniej jeden rodzaj składki.", kod="podatki.okres_ubezpieczenia"
        )
    nieznane = [s for s in zakres_bez_duplikatow if s not in SKLADKI]
    if nieznane:
        raise NieprawidloweDaneError(
            f"Nieznane rodzaje składek: {', '.join(nieznane)}. Dopuszczalne: "
            + ", ".join(SKLADKI) + ".", kod="podatki.okres_ubezpieczenia"
        )

    if conn.execute("SELECT 1 FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone() is None:
        raise NieprawidloweDaneError(
            f"Nie ma osoby o numerze {ubezpieczony_id} w kartotece.", kod="podatki.okres_ubezpieczenia"
        )
    podstawa_baza = _zweryfikuj_podstawe_deklarowana(podstawa_deklarowana)
    with transakcja(conn):
        try:
            kursor = conn.execute(
                "INSERT INTO okres_ubezpieczenia "
                "(ubezpieczony_id, kod_tytulu, obowiazuje_od, obowiazuje_do, "
                "podstawa_zdrowotnej, podstawa_deklarowana) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    ubezpieczony_id,
                    kod_kanoniczny,
                    obowiazuje_od.isoformat(),
                    obowiazuje_do.isoformat() if obowiazuje_do else None,
                    podstawa_zdrowotnej,
                    podstawa_baza,
                ),
            )
        except sqlite3.IntegrityError as kolizja:
            if _PODPIS_NAKLADANIE_OKRES not in str(kolizja):
                raise
            raise PodatkiError(str(kolizja), kod="podatki.nakladanie_okresow_ubezpieczenia") from kolizja
        okres_id = wymagany_lastrowid(kursor)
        for skladka in zakres_bez_duplikatow:
            conn.execute(
                "INSERT INTO zakres_skladek_okresu (okres_ubezpieczenia_id, skladka) "
                "VALUES (?, ?)",
                (okres_id, skladka),
            )
        return okres_id


def okres_o_id(conn: sqlite3.Connection, okres_id: int) -> OkresUbezpieczenia:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM okres_ubezpieczenia WHERE id = ?", (okres_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nie ma okresu ubezpieczenia nr {okres_id}.", kod="podatki.okres_ubezpieczenia"
        )
    return _z_wiersza_okresu(conn, wiersz)


def zamknij_okres(
    conn: sqlite3.Connection, *, okres_id: int, obowiazuje_do: date, potwierdzam_korekte_dra: bool = False
) -> tuple[OkresUbezpieczenia, OkresUbezpieczenia]:
    """Ustawia ostatni dzień okresu (art. 36a ust. 2 u.s.u.s.: ustanie obowiązku od dnia zawieszenia albo
    wykreślenia). Okres, który trwa, się zamyka. Okres z już ustawionym końcem dostaje poprawioną datę, bo
    błędnej daty nie można zostawić. Zwraca (przed, po). Nakładanie na następny okres pilnuje baza.

    Miesiąc rozliczony (wpłata albo złożona DRA), który wypada po nowym końcu albo na zmienionym zakresie, zmienia się
    tylko z `potwierdzam_korekte_dra`: to korekta DRA za ten miesiąc (`miesiace_do_korekty_zamkniecia`)."""
    przed = okres_o_id(conn, okres_id)
    if przed.obowiazuje_do == obowiazuje_do:
        raise NieprawidloweDaneError(
            f"Okres ubezpieczenia nr {okres_id} ma już datę końca {obowiazuje_do.isoformat()}, więc nie ma czego zmieniać.",
            kod="podatki.okres_ubezpieczenia",
        )
    if obowiazuje_do < przed.obowiazuje_od:
        raise NieprawidloweDaneError(
            f"Data końca {obowiazuje_do.isoformat()} jest wcześniejsza niż data "
            f"początku {przed.obowiazuje_od.isoformat()}.", kod="podatki.okres_ubezpieczenia"
        )
    do_korekty = miesiace_do_korekty_zamkniecia(conn, okres_id=okres_id, obowiazuje_do=obowiazuje_do)
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(do_korekty, f"Ustawienie końca na {obowiazuje_do.isoformat()} zmienia")
    with transakcja(conn):
        try:
            conn.execute(
                "UPDATE okres_ubezpieczenia SET obowiazuje_do = ? WHERE id = ?",
                (obowiazuje_do.isoformat(), okres_id),
            )
        except sqlite3.IntegrityError as kolizja:
            if _PODPIS_NAKLADANIE_ZMIANA not in str(kolizja):
                raise
            raise PodatkiError(str(kolizja), kod="podatki.nakladanie_okresow_ubezpieczenia") from kolizja
    return przed, okres_o_id(conn, okres_id)


def usun_okres(
    conn: sqlite3.Connection, *, okres_id: int, potwierdzam_korekte_dra: bool = False
) -> OkresUbezpieczenia:
    """Usuwa okres wpisany przez pomyłkę i zwraca go sprzed usunięcia. Zamknięcie nie wystarcza, gdy zła jest sama
    data początku: wyzwalacz zakresów nie dopuszcza poprawnego okresu na te same dni, dopóki błędny stoi.

    Okres z ulgami odmawia, bo ulga bez okresu zostałaby osierocona: najpierw usuwa się ją osobno. Miesiąc rozliczony
    (wpłata albo złożona DRA), który okres obejmuje, zmienia się tylko z `potwierdzam_korekte_dra`. Zakres składek
    znika z okresem w tej samej transakcji."""
    przed = okres_o_id(conn, okres_id)
    ulgi = ulgi_okresu(conn, okres_id)
    if ulgi:
        raise NieprawidloweDaneError(
            f"Okres ubezpieczenia nr {okres_id} ma ulgi składkowe ({len(ulgi)}), więc usunięcie okresu zostawiłoby je "
            "bez okresu. Najpierw usuń ulgi poleceniem `podatki ulga-usun --ulga ID` (ID na ekranie Profile "
            "ubezpieczeniowe).",
            kod="podatki.okres_ma_ulgi",
        )
    rozliczone = miesiace_rozliczone(conn, okres=przed)
    if rozliczone and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(rozliczone, "Usunięcie okresu zmienia")
    with transakcja(conn):
        conn.execute("DELETE FROM zakres_skladek_okresu WHERE okres_ubezpieczenia_id = ?", (okres_id,))
        conn.execute("DELETE FROM okres_ubezpieczenia WHERE id = ?", (okres_id,))
    return przed


def dezaktywuj_osobe(conn: sqlite3.Connection, *, ubezpieczony_id: int, dzis: date) -> Ubezpieczony:
    """Ustawia `aktywny = 0` i zwraca osobę sprzed zmiany. Zmienia wskazanie „aktywny”; dla właściciela znaczy
    też, że zaliczka PIT, DRA, składki i wspólnik nie wybierają jej (`lista_ubezpieczonych(tylko_aktywni=True)`).
    Odmawia, gdy cokolwiek w kartotece jeszcze trwa albo ma rozliczone miesiące. „Trwa” to brak daty końca albo
    koniec w `dzis` lub później, a dla okna z etatu ostatni miesiąc bieżący lub późniejszy:
    - okres ubezpieczenia, okres wspólnika i umowa płacowa: najpierw zamknij, bo program nie zgaduje daty końca;
    - podstawa z etatu: najpierw zamknij okno;
    - miesiąc rozliczony (wpłata składek albo złożona DRA): dezaktywacja nie cofa rozliczenia, a zmiana za taki
      miesiąc to korekta DRA, której program nie składa. Rozliczone miesiące liczy `miesiace_rozliczone`, jak zamknięcie okresu."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma osoby nr {ubezpieczony_id}.", kod="podatki.ubezpieczony")
    przed = _z_wiersza_ubezpieczonego(wiersz)
    if not przed.aktywny:
        raise NieprawidloweDaneError(
            f"Osoba nr {ubezpieczony_id} jest już nieaktywna.", kod="podatki.ubezpieczony"
        )
    dzis_iso = dzis.isoformat()
    okres = conn.execute(
        "SELECT id, obowiazuje_do FROM okres_ubezpieczenia WHERE ubezpieczony_id = ? "
        "AND (obowiazuje_do IS NULL OR obowiazuje_do >= ?) ORDER BY obowiazuje_od LIMIT 1",
        (ubezpieczony_id, dzis_iso),
    ).fetchone()
    if okres is not None:
        if okres["obowiazuje_do"] is None:
            tresc = (
                f"Okres ubezpieczenia nr {okres['id']} tej osoby nie ma daty końca. Najpierw go zamknij "
                "(`podatki okres-zamknij --okres ID --do RRRR-MM-DD`), bo program nie zgaduje daty końca."
            )
        else:
            tresc = (
                f"Okres ubezpieczenia nr {okres['id']} tej osoby kończy się {okres['obowiazuje_do']}, a trwa do "
                "końca tego dnia. Osobę można dezaktywować dopiero po nim."
            )
        raise NieprawidloweDaneError(tresc, kod="podatki.ubezpieczony_okres_trwa")
    etat = conn.execute(
        "SELECT id, miesiac_do FROM podstawa_etatu WHERE ubezpieczony_id = ? "
        "AND (miesiac_do IS NULL OR miesiac_do >= ?) ORDER BY miesiac_od LIMIT 1",
        (ubezpieczony_id, dzis.strftime("%Y-%m")),
    ).fetchone()
    if etat is not None:
        if etat["miesiac_do"] is None:
            tresc = (
                f"Podstawa z etatu nr {etat['id']} tej osoby nie ma ostatniego miesiąca. Najpierw zamknij okno "
                "(`podatki podstawa-etatu-zamknij --ubezpieczony ID --do RRRR-MM`), bo program nie zgaduje końca."
            )
        else:
            tresc = (
                f"Podstawa z etatu nr {etat['id']} tej osoby kończy się w miesiącu {etat['miesiac_do']}, a trwa "
                "do końca tego miesiąca. Osobę można dezaktywować dopiero po nim."
            )
        raise NieprawidloweDaneError(tresc, kod="podatki.ubezpieczony_etat_trwa")
    wspolnik = conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do FROM okres_wspolnika WHERE ubezpieczony_id = ? "
        "AND (obowiazuje_do IS NULL OR obowiazuje_do >= ?) ORDER BY obowiazuje_od LIMIT 1",
        (ubezpieczony_id, dzis_iso),
    ).fetchone()
    if wspolnik is not None:
        raise NieprawidloweDaneError(
            f"Okres wspólnika nr {wspolnik['id']} tej osoby trwa (od {wspolnik['obowiazuje_od']}, do "
            f"{wspolnik['obowiazuje_do'] or 'bez końca'}). Otwarty okres zamyka się poleceniem `podatki "
            "wspolnik-zamknij --do RRRR-MM-DD`; okres z datą końca przestaje trwać po tym dniu.",
            kod="podatki.ubezpieczony_wspolnik_trwa",
        )
    umowa = conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do FROM umowa_placowa WHERE ubezpieczony_id = ? "
        "AND (obowiazuje_do IS NULL OR obowiazuje_do >= ?) ORDER BY obowiazuje_od LIMIT 1",
        (ubezpieczony_id, dzis_iso),
    ).fetchone()
    if umowa is not None:
        if umowa["obowiazuje_do"] is None:
            tresc = (
                f"Umowa płacowa nr {umowa['id']} tej osoby trwa (od {umowa['obowiazuje_od']}). Listy płac i DRA "
                "liczą tę osobę dalej, więc dezaktywacja odmawia. Najpierw zakończ umowę: "
                "`place umowa zakoncz --id ID --do RRRR-MM-DD`."
            )
        else:
            # `place umowa zakoncz` odmawia umowy, która ma już datę końca, więc komunikat mówi tylko, do kiedy trwa.
            tresc = (
                f"Umowa płacowa nr {umowa['id']} tej osoby kończy się {umowa['obowiazuje_do']}, a trwa do "
                "końca tego dnia. Osobę można dezaktywować dopiero po nim."
            )
        raise NieprawidloweDaneError(tresc, kod="podatki.ubezpieczony_umowa_trwa")
    for (okres_id,) in conn.execute(
        "SELECT id FROM okres_ubezpieczenia WHERE ubezpieczony_id = ? ORDER BY obowiazuje_od", (ubezpieczony_id,)
    ).fetchall():
        rozliczone = miesiace_rozliczone(conn, okres=okres_o_id(conn, okres_id))
        if rozliczone:
            raise NieprawidloweDaneError(
                f"Okres ubezpieczenia nr {okres_id} ma miesiąc rozliczony {rozliczone[0]} (wpłacona składka albo "
                "złożona DRA). Osoby z rozliczonymi miesiącami nie dezaktywuje się: zmiana za te miesiące to korekta "
                "DRA, której program nie składa.",
                kod="podatki.ubezpieczony_rozliczony",
            )
    with transakcja(conn):
        conn.execute("UPDATE ubezpieczony SET aktywny = 0 WHERE id = ?", (ubezpieczony_id,))
    return przed


def _wymagaj_braku_innego_wlasciciela(conn: sqlite3.Connection, poza_id: int | None) -> None:
    """Odmowa, gdy inna aktywna osoba ma rolę właściciela. Program nie wybiera między dwoma właścicielami, bo
    zaliczka, DRA i składki czytają jednego. `poza_id` to osoba liczona przy przywracaniu, a `None` przy nowym wpisie."""
    sql = "SELECT id FROM ubezpieczony WHERE rola = 'wlasciciel' AND aktywny = 1"
    parametry: tuple[int, ...] = ()
    if poza_id is not None:
        sql += " AND id <> ?"
        parametry = (poza_id,)
    inny = conn.execute(sql + " ORDER BY id LIMIT 1", parametry).fetchone()
    if inny is not None:
        raise NieprawidloweDaneError(
            f"Kartoteka ma już aktywnego właściciela nr {inny[0]}. Program nie wybiera między dwoma "
            "właścicielami: najpierw dezaktywuj tamtego.",
            kod="podatki.ubezpieczony_wlasciciel_dwoch",
        )


def popraw_osobe(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, imie: str, nazwisko: str
) -> Ubezpieczony:
    """Poprawia imię i nazwisko osoby (literówka w kartotece) i zwraca ją sprzed zmiany. PESEL i rola zostają.
    Okresy, składki i DRA idą po PESEL-u, a nie po nazwisku, więc zmiana niczego nie przelicza."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma osoby nr {ubezpieczony_id}.", kod="podatki.ubezpieczony")
    if not imie.strip():
        raise NieprawidloweDaneError("Imię nie może być puste.", kod="podatki.ubezpieczony")
    if not nazwisko.strip():
        raise NieprawidloweDaneError("Nazwisko nie może być puste.", kod="podatki.ubezpieczony")
    przed = _z_wiersza_ubezpieczonego(wiersz)
    with transakcja(conn):
        conn.execute(
            "UPDATE ubezpieczony SET imie = ?, nazwisko = ? WHERE id = ?",
            (imie.strip(), nazwisko.strip(), ubezpieczony_id),
        )
    return przed


def przywroc_osobe(conn: sqlite3.Connection, *, ubezpieczony_id: int) -> Ubezpieczony:
    """Ustawia `aktywny = 1` osobie dezaktywowanej i zwraca ją sprzed zmiany. Okresy, umowy i rozliczenia zostają,
    więc przywrócenie niczego nie przelicza. Odmawia, gdy osoba jest już aktywna, a dla właściciela także wtedy,
    gdy inna osoba w tej roli jest aktywna: program nie wybiera między dwoma właścicielami."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma osoby nr {ubezpieczony_id}.", kod="podatki.ubezpieczony")
    przed = _z_wiersza_ubezpieczonego(wiersz)
    if przed.aktywny:
        raise NieprawidloweDaneError(
            f"Osoba nr {ubezpieczony_id} jest już aktywna, więc nie ma czego przywracać.",
            kod="podatki.ubezpieczony_aktywny",
        )
    if przed.rola == "wlasciciel":
        _wymagaj_braku_innego_wlasciciela(conn, ubezpieczony_id)
    with transakcja(conn):
        conn.execute("UPDATE ubezpieczony SET aktywny = 1 WHERE id = ?", (ubezpieczony_id,))
    return przed


#: Wpłaty za miesiąc okresu: składka społeczna właściciela, zdrowotna i składki płatnika z DRA (właściciel
#: JDG wchodzi do tych sum jako osoba za siebie). Każda z nich oznacza rozliczony miesiąc.
_RODZAJE_WPLAT_SKLADEK: tuple[str, ...] = (
    wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
    wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
    wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
)


def miesiace_rozliczone(conn: sqlite3.Connection, *, okres: OkresUbezpieczenia) -> tuple[str, ...]:
    """Miesiące okresu (`RRRR-MM`), za które jest już wpłata składek albo złożona DRA (rejestr złożeń,
    bez odrzuconych). Okres otwarty obejmuje każdy miesiąc od swojego początku w górę, więc
    sprawdza się wszystkie wpłaty i złożenia od tego miesiąca."""
    od = okres.obowiazuje_od.strftime("%Y-%m")
    do = okres.obowiazuje_do.strftime("%Y-%m") if okres.obowiazuje_do else None
    return _rozliczone_osoby(conn, ubezpieczony_id=okres.ubezpieczony_id, od=od, do=do)


def _rozliczone_w_zakresie(conn: sqlite3.Connection, *, od: str, do: str | None) -> tuple[str, ...]:
    """Miesiące `RRRR-MM` z przedziału od..do (`do=None` bez końca), za które jest wpłata składek
    albo złożona DRA. Wspólne dla okresu (`miesiace_rozliczone`) i dla roku podstawy MZP."""
    zaplacone = wplaty.okresy_z_wplata(conn, rodzaje=_RODZAJE_WPLAT_SKLADEK, od=od, do=do)
    zlozone = zlozenia_model.okresy_zlozone_warunkiem(
        conn, zlozenia_model.WARUNEK_DRA, od=od, do=do
    )
    return tuple(sorted(zaplacone | zlozone))


def _miesiac_nastepny(miesiac: str) -> str:
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    rok, mies = (rok, mies + 1) if mies < 12 else (rok + 1, 1)
    return f"{rok:04d}-{mies:02d}"


def _pierwszy_dzien(miesiac: str) -> date:
    return date(int(miesiac[:4]), int(miesiac[5:7]), 1)


def _ostatni_dzien(miesiac: str) -> date:
    rok, numer = int(miesiac[:4]), int(miesiac[5:7])
    return date(rok, numer, calendar.monthrange(rok, numer)[1])


def _rozliczone_osoby(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, od: str, do: str | None
) -> tuple[str, ...]:
    """Rozliczone miesiące `od`..`do` dla tej osoby. Wpłaty i złożenia DRA w programie nie niosą osoby,
    więc należą do właściciela; osoba innej roli (współpracująca, pracownik) nie ma tu rozliczonych miesięcy."""
    wiersz = conn.execute("SELECT rola FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone()
    if wiersz is None or wiersz[0] != "wlasciciel":
        return ()
    return _rozliczone_w_zakresie(conn, od=od, do=do)


def _odmowa_bez_potwierdzenia_korekty(miesiace: tuple[str, ...], zmiana: str) -> NieprawidloweDaneError:
    """Zmiana, która przelicza rozliczone miesiące, idzie tylko z potwierdzeniem korekty DRA za nie.
    Bez potwierdzenia nic w bazie się nie zmienia."""
    return NieprawidloweDaneError(
        f"{zmiana} rozliczone miesiące {', '.join(miesiace)} (wpłacona składka albo złożona DRA), więc zmiana "
        "wymaga potwierdzenia korekty DRA za te miesiące (`--potwierdzam-korekte-dra` w CLI; pole potwierdzenia "
        "w oknie i na stronie). Bez potwierdzenia nic się nie zmienia.",
        kod="podatki.korekta_dra_bez_potwierdzenia",
    )


def miesiace_do_korekty_zamkniecia(
    conn: sqlite3.Connection, *, okres_id: int, obowiazuje_do: date
) -> tuple[str, ...]:
    """Rozliczone miesiące, które ustawienie końca okresu na `obowiazuje_do` przelicza: te, które wypadają po
    nowym końcu, i te w zakresie zmienianym przy poprawie już ustawionego końca (między starym a nowym). Miesiąc
    rozliczony w całości po nowym końcu też wymaga potwierdzenia korekty DRA: program nie cofa złożonej DRA, a
    zmiana końca zostaje, więc korektę składa się w ZUS."""
    przed = okres_o_id(conn, okres_id)
    stary = przed.obowiazuje_do
    granica = obowiazuje_do if stary is None else min(stary, obowiazuje_do)
    koniec_zakresu = None if stary is None else max(stary, obowiazuje_do)
    rozliczone = _rozliczone_osoby(
        conn,
        ubezpieczony_id=przed.ubezpieczony_id,
        od=przed.obowiazuje_od.strftime("%Y-%m"),
        do=None if koniec_zakresu is None else koniec_zakresu.strftime("%Y-%m"),
    )
    return tuple(m for m in rozliczone if _ostatni_dzien(m) > granica)


def miesiace_do_korekty_poprawy(conn: sqlite3.Connection, *, okres_id: int) -> tuple[str, ...]:
    """Rozliczone miesiące okresu, które zmiana jego podstawy przelicza: podstawa dotyczy całego okresu."""
    return miesiace_rozliczone(conn, okres=okres_o_id(conn, okres_id))


def miesiace_rozliczone_wspolnika(conn: sqlite3.Connection, *, od: date, do: date | None) -> tuple[str, ...]:
    """Rozliczone miesiące okresu wspólnika od `od` do `do` (`None` = okres trwa). Wpłaty i DRA w programie
    nie niosą osoby, więc liczą się całe, tak jak przy składkach właściciela."""
    return _rozliczone_w_zakresie(conn, od=od.strftime("%Y-%m"), do=do.strftime("%Y-%m") if do else None)


def miesiace_do_korekty_mzp(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, rok: int, kwota: Decimal
) -> tuple[str, ...]:
    """Rozliczone miesiące roku, które zmiana podstawy MZP na `kwotę` przelicza: tylko te, w których osoba
    ma okres Małego ZUS Plus. Pierwszy wpis na rok i zapis tej samej kwoty nic nie przeliczają."""
    poprzednia = podstawa_mzp_roku(conn, ubezpieczony_id=ubezpieczony_id, rok=rok)
    if poprzednia is None or poprzednia == kwota:
        return ()
    rozliczone = _rozliczone_osoby(conn, ubezpieczony_id=ubezpieczony_id, od=f"{rok}-01", do=f"{rok}-12")
    objete = _miesiace_mzp_roku(conn, ubezpieczony_id=ubezpieczony_id, rok=rok)
    return tuple(m for m in rozliczone if m in objete)


def _miesiace_mzp_roku(conn: sqlite3.Connection, *, ubezpieczony_id: int, rok: int) -> frozenset[str]:
    """Miesiące roku `rok`, w których osoba ma okres Małego ZUS Plus (kod 05 90 albo 05 92)."""
    objete: set[str] = set()
    for okres in okresy_osoby(conn, ubezpieczony_id):
        if okres.kod_tytulu[:4] not in KODY_MZP:
            continue
        for numer in range(1, 13):
            miesiac = f"{rok}-{numer:02d}"
            if okres.obowiazuje_od <= _ostatni_dzien(miesiac) and (
                okres.obowiazuje_do is None or okres.obowiazuje_do >= _pierwszy_dzien(miesiac)
            ):
                objete.add(miesiac)
    return frozenset(objete)


def popraw_podstawe_okresu(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    podstawa_deklarowana: str | None,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[OkresUbezpieczenia, OkresUbezpieczenia]:
    """Poprawia zadeklarowaną podstawę okresu (art. 18 ust. 8, 18a u.s.u.s.). Dla Małego ZUS Plus
    podstawa jest na rok, więc tu odmowa. Okres obejmujący miesiące rozliczone (wpłata albo złożona
    DRA) zmienia się tylko z `potwierdzam_korekte_dra`. Zwraca (przed, po)."""
    przed = okres_o_id(conn, okres_id)
    if przed.kod_tytulu[:4] in KODY_MZP:
        raise NieprawidloweDaneError(
            "Podstawę Małego ZUS Plus poprawia się na rok kalendarzowy: "
            "`podatki mzp-zapisz --ubezpieczony ID --rok RRRR --kwota KWOTA`.",
            kod="podatki.podstawa_mzp",
        )
    rozliczone = miesiace_rozliczone(conn, okres=przed)
    if rozliczone and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(rozliczone, "Nowa podstawa zmienia")
    podstawa_baza = _zweryfikuj_podstawe_deklarowana(podstawa_deklarowana)
    with transakcja(conn):
        conn.execute(
            "UPDATE okres_ubezpieczenia SET podstawa_deklarowana = ? WHERE id = ?",
            (podstawa_baza, okres_id),
        )
    return przed, okres_o_id(conn, okres_id)


def ulga_o_id(conn: sqlite3.Connection, ulga_id: int) -> UlgaSkladkowa:
    """Ulga składkowa o `ulga_id`. Brak wiersza to odmowa, nie domyślna ulga."""
    wiersz = conn.execute(
        "SELECT okres_ubezpieczenia_id FROM ulga_skladkowa WHERE id = ?", (ulga_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Ulga składkowa nr {ulga_id} nie istnieje.", kod="podatki.ulga")
    for ulga in ulgi_okresu(conn, wiersz[0]):
        if ulga.id == ulga_id:
            return ulga
    raise NieprawidloweDaneError(f"Ulga składkowa nr {ulga_id} nie istnieje.", kod="podatki.ulga")


def _miesiace_rozliczone_w_przedziale(
    conn: sqlite3.Connection, *, okres: OkresUbezpieczenia, od: date, do: date | None
) -> tuple[str, ...]:
    """Rozliczone miesiące okresu, które wypadają w przedziale `od`..`do` (`do=None` to brak końca). Wspólny filtr
    dla usunięcia ulgi i dla dopisania ulgi: zmiana przelicza tylko miesiące, które ulga pokrywa."""
    return tuple(
        miesiac
        for miesiac in miesiace_rozliczone(conn, okres=okres)
        if _ostatni_dzien(miesiac) >= od and (do is None or _pierwszy_dzien(miesiac) <= do)
    )


def miesiace_do_korekty_ulgi(
    conn: sqlite3.Connection, *, okres_ubezpieczenia_id: int, od: date, do: date | None
) -> tuple[str, ...]:
    """Rozliczone miesiące (wpłata albo złożona DRA), które zapis ulgi od `od` do `do` przelicza. Tylko czyta."""
    return _miesiace_rozliczone_w_przedziale(
        conn, okres=okres_o_id(conn, okres_ubezpieczenia_id), od=od, do=do
    )


def miesiace_do_korekty_usuniecia(conn: sqlite3.Connection, *, ulga: UlgaSkladkowa) -> tuple[str, ...]:
    """Rozliczone miesiące (wpłata albo złożona DRA), które usunięcie ulgi przelicza: te, które ulga pokrywała."""
    return miesiace_do_korekty_ulgi(
        conn, okres_ubezpieczenia_id=ulga.okres_ubezpieczenia_id, od=ulga.obowiazuje_od, do=ulga.obowiazuje_do
    )


def usun_ulge(
    conn: sqlite3.Connection, *, ulga_id: int, potwierdzam_korekte_dra: bool = False
) -> UlgaSkladkowa:
    """Usuwa błędnie zapisaną ulgę składkową i zwraca ją. Ulga pokrywająca miesiące rozliczone zmienia
    te miesiące, więc usunięcie idzie tylko z `potwierdzam_korekte_dra`. Brak ulgi nie ma domyślnego skutku."""
    ulga = ulga_o_id(conn, ulga_id)
    rozliczone = miesiace_do_korekty_usuniecia(conn, ulga=ulga)
    if rozliczone and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(rozliczone, "Usunięcie ulgi zmienia")
    with transakcja(conn):
        conn.execute("DELETE FROM ulga_skladkowa WHERE id = ?", (ulga_id,))
    return ulga


def podstawa_mzp_roku(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, rok: int
) -> Decimal | None:
    """Podstawa Małego ZUS Plus osoby na rok `rok` albo `None`, gdy nie wpisano. Brak wpisu nie
    jest zerem ani podstawą z roku poprzedniego: tryb składek odmawia."""
    wiersz = conn.execute(
        "SELECT kwota FROM podstawa_mzp_roku WHERE ubezpieczony_id = ? AND rok = ?",
        (ubezpieczony_id, rok),
    ).fetchone()
    return None if wiersz is None else Decimal(wiersz[0])


def zapisz_podstawe_mzp(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    rok: int,
    kwota: Decimal,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, Decimal | None]:
    """Zapisuje albo poprawia podstawę Małego ZUS Plus na rok `rok`. Zwraca (id wpisu,
    poprzednia kwota albo None). Widełki art. 18c ust. 2 pilnuje tryb składek, nie zapis."""
    if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        raise NieprawidloweDaneError(
            f"Podstawa Małego ZUS Plus {kwota} zł musi być kwotą dodatnią do grosza.",
            kod="podatki.podstawa_mzp",
        )
    if not 2000 <= rok <= 2100:
        raise NieprawidloweDaneError(f"Rok {rok} nie jest rokiem podstawy.", kod="podatki.podstawa_mzp")
    if conn.execute("SELECT 1 FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone() is None:
        raise NieprawidloweDaneError(
            f"Nie ma osoby o numerze {ubezpieczony_id} w kartotece.", kod="podatki.podstawa_mzp"
        )
    poprzednia = podstawa_mzp_roku(conn, ubezpieczony_id=ubezpieczony_id, rok=rok)
    if poprzednia is not None:
        # Pierwszy wpis na rok przechodzi. Zmiana kwoty przelicza tylko rozliczone miesiące roku, w których
        # osoba ma okres MZP; za nie zmiana idzie wyłącznie z potwierdzeniem korekty DRA.
        do_korekty = miesiace_do_korekty_mzp(conn, ubezpieczony_id=ubezpieczony_id, rok=rok, kwota=kwota)
        if do_korekty and not potwierdzam_korekte_dra:
            raise _odmowa_bez_potwierdzenia_korekty(do_korekty, f"Zmiana kwoty na {kwota:.2f} zł zmienia")
    with transakcja(conn):
        conn.execute(
            "INSERT INTO podstawa_mzp_roku (ubezpieczony_id, rok, kwota) VALUES (?, ?, ?) "
            "ON CONFLICT (ubezpieczony_id, rok) DO UPDATE SET kwota = excluded.kwota",
            (ubezpieczony_id, rok, f"{kwota:.2f}"),
        )
        wiersz = conn.execute(
            "SELECT id FROM podstawa_mzp_roku WHERE ubezpieczony_id = ? AND rok = ?",
            (ubezpieczony_id, rok),
        ).fetchone()
    return int(wiersz[0]), poprzednia


def okresy_osoby(
    conn: sqlite3.Connection, ubezpieczony_id: int
) -> tuple[OkresUbezpieczenia, ...]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM okres_ubezpieczenia WHERE ubezpieczony_id = ? "
        "ORDER BY obowiazuje_od DESC",
        (ubezpieczony_id,),
    ).fetchall()
    return tuple(_z_wiersza_okresu(conn, w) for w in wiersze)


def obowiazujacy_okres(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, na_dzien: date
) -> OkresUbezpieczenia:
    """Okres ubezpieczenia tej osoby obowiązujący `na_dzien` —
    odpowiednik `podatki.profil.obowiazujacy`, dla podlegania ubezpieczeniu
    zamiast formy opodatkowania. Podnosi `podatki.brak_okresu_ubezpieczenia`
    zamiast zwrócić `None` albo podstawić stałą `KOD_TYTULU_UBEZPIECZENIA
    _DRA` — warunku niepotwierdzonego nie wolno policzyć jako
    spełniony."""
    conn.row_factory = sqlite3.Row
    dzien = na_dzien.isoformat()
    wiersz = conn.execute(
        "SELECT * FROM okres_ubezpieczenia "
        "WHERE ubezpieczony_id = ? AND obowiazuje_od <= ? "
        "AND COALESCE(obowiazuje_do, '9999-12-31') >= ? "
        "ORDER BY obowiazuje_od DESC LIMIT 1",
        (ubezpieczony_id, dzien, dzien),
    ).fetchone()
    if wiersz is None:
        raise PodatkiError(
            f"Osoba #{ubezpieczony_id} nie ma okresu ubezpieczenia obejmującego "
            f"dzień {na_dzien.isoformat()} — program nie zna kodu tytułu ani "
            "podstawy zdrowotnej na ten dzień.", kod="podatki.brak_okresu_ubezpieczenia"
        )
    return _z_wiersza_okresu(conn, wiersz)


def zbieg_tytulow_w_roku(conn: sqlite3.Connection, rok: int) -> bool:
    """Prawda, gdy właściciel ma w roku `rok` okres 05 10 xx, który jest
    zbiegiem tytułów: działalność obok umowy o pracę. Taki okres to albo
    zapisana podstawa z etatu (art. 9 ust. 1a u.s.u.s.), albo zakres bez
    emerytalnego, bez zadeklarowanej podstawy, czyli składki z działalności
    tylko zdrowotne. Sam kod 05 10 nie wystarcza: pełny ZUS z tym kodem to
    nie zbieg i nie wymaga PIT-11 z umowy o pracę. Zbieg daniny wymaga
    informacji PIT-11 z tej umowy (art. 30h ust. 2 ustawy o PIT).

    Nie odmawia: brak właściciela albo okresu daje `False`. Odmowy za braki
    w okresach daje `obowiazujacy_okres`.
    Czyta bazę bez zmiany `conn.row_factory`."""
    wiersze = conn.execute(
        "SELECT o.ubezpieczony_id, o.kod_tytulu, o.obowiazuje_od, o.obowiazuje_do, "
        "o.podstawa_deklarowana, "
        "(SELECT COUNT(*) FROM zakres_skladek_okresu z "
        "WHERE z.okres_ubezpieczenia_id = o.id AND z.skladka = 'emerytalne') "
        "FROM okres_ubezpieczenia o "
        "JOIN ubezpieczony u ON u.id = o.ubezpieczony_id "
        "WHERE u.rola = 'wlasciciel' AND u.aktywny = 1"
    ).fetchall()
    okna_etatu = conn.execute(
        "SELECT p.ubezpieczony_id, p.miesiac_od, p.miesiac_do FROM podstawa_etatu p "
        "JOIN ubezpieczony u ON u.id = p.ubezpieczony_id "
        "WHERE u.rola = 'wlasciciel' AND u.aktywny = 1"
    ).fetchall()
    poczatek = f"{rok}-01-01"
    koniec = f"{rok}-12-31"
    for uid, kod, od, do, podstawa, ma_emerytalne in wiersze:
        if str(kod)[:4] != KOD_ZBIEGU_TYTULOW or str(od) > koniec:
            continue
        if do is not None and str(do) < poczatek:
            continue
        if _ma_podstawe_etatu_w_okresie(okna_etatu, uid, od, do, rok):
            return True
        if podstawa is None and not ma_emerytalne:
            return True
    return False


def _ma_podstawe_etatu_w_okresie(okna, uid: int, od: object, do: object, rok: int) -> bool:
    """Czy okres osoby `uid` nachodzi miesiącem na okno podstawy z etatu w roku `rok`.
    Okna i okres porównuje się jako 'RRRR-MM', tak jak zapisuje je kartoteka podstaw."""
    start = max(str(od)[:7], f"{rok}-01")
    koniec_okresu = f"{rok}-12" if do is None else min(str(do)[:7], f"{rok}-12")
    return any(
        ubezpieczony == uid and str(m_od) <= koniec_okresu and (m_do is None or str(m_do) >= start)
        for ubezpieczony, m_od, m_do in okna
    )


def _z_wiersza_ulgi(r: sqlite3.Row) -> UlgaSkladkowa:
    return UlgaSkladkowa(
        id=int(r["id"]),
        okres_ubezpieczenia_id=int(r["okres_ubezpieczenia_id"]),
        rodzaj=r["rodzaj"],
        obowiazuje_od=date.fromisoformat(r["obowiazuje_od"]),
        obowiazuje_do=date.fromisoformat(r["obowiazuje_do"]) if r["obowiazuje_do"] else None,
        podstawa_prawna=r["podstawa_prawna"],
        byly_pracodawca=None if r["byly_pracodawca"] is None else bool(r["byly_pracodawca"]),
        liczona_od=None if r["liczona_od"] is None else date.fromisoformat(r["liczona_od"]),
    )


def okres_ma_pelne_skladki(okres: OkresUbezpieczenia) -> bool:
    """Czy okres niesie pełne składki społeczne, więc wakacje składkowe (art. 17a) mają czego zwalniać.
    Kody preferencyjne i Małego ZUS Plus liczą się po zakresie z emerytalną, także przy zapisanej podstawie.
    Pozostałe kody wystarczy zapisana podstawa albo emerytalna w zakresie."""
    if okres.kod_tytulu[:4] in KODY_PREFERENCYJNE or okres.kod_tytulu[:4] in KODY_MZP:
        return "emerytalne" in okres.zakres_skladek
    return okres.podstawa_deklarowana is not None or "emerytalne" in okres.zakres_skladek


def zapisz_ulge(
    conn: sqlite3.Connection,
    *,
    okres_ubezpieczenia_id: int,
    rodzaj: str,
    obowiazuje_od: date,
    obowiazuje_do: date | None,
    podstawa_prawna: str,
    byly_pracodawca: bool | None = None,
    data_rozpoczecia: date | None = None,
    potwierdzam_korekte_dra: bool = False,
) -> int:
    """Zapisuje ulgę składkową i zwraca jej `id`.

    Ulga pokrywająca miesiące rozliczone (wpłata albo złożona DRA) zmienia je, więc zapis idzie tylko z
    `potwierdzam_korekte_dra`; bez niego odmawia przed INSERT.

    `byly_pracodawca=None` to brak odpowiedzi: dla ulg z tym pytaniem odmawia, a dla pozostałych jest bez znaczenia.

    `data_rozpoczecia` to początek działalności z configu. Okres, który trwał w tym dniu albo później, jest tą samą
    działalnością, więc 60 miesięcy przerwy liczy się przed tym dniem, a składki preferencyjne liczą 24 miesiące od
    niego (`liczona_od`), gdy działalność zaczęła się przed nimi. `None` znaczy brak daty: program nie zgaduje, czy
    przylegający okres to ta sama działalność, więc odmawia tak jak dotąd, z komunikatem o braku daty.

    Dla `rodzaj='ulga_na_start'` wymaga podanej daty końca i odmawia,
    gdy okres przekracza limit z `rejestr_regul.ULGA_NA_START_LIMIT
    _MIESIECY` (art. 18 ust. 1 ustawy — Prawo przedsiębiorców) — stan
    7(b) ekranu Profile ubezpieczeniowe. Limit jest odczytywany na dzień
    `obowiazuje_od` ulgi; brak reguły na ten dzień (ulga sprzed
    30.04.2018) kończy się `podatki.brak_reguly`, nie cichym domyślnym
    „6". Schemat tego CELOWO nie sprawdza (migracja 0026: „to jest
    przepis, a przepisy mieszkają w rejestrze reguł, nie w CHECK-u").

    Ulga na start i składki preferencyjne wymagają odpowiedzi, czy działalność jest wykonywana na
    rzecz byłego pracodawcy (`byly_pracodawca`): bez odpowiedzi odmowa, „tak” też odmowa. Okres
    kończący się mniej niż 60 miesięcy przed `obowiazuje_od` także odmawia. Przy Małym ZUS Plus
    odpowiedzi nie przyjmuje."""
    if rodzaj not in RODZAJE_ULG:
        raise NieprawidloweDaneError(
            f"Rodzaj ulgi „{rodzaj}” jest nieznany. Dopuszczalne: "
            + ", ".join(RODZAJE_ULG) + ".", kod="podatki.ulga"
        )
    if not podstawa_prawna.strip():
        raise NieprawidloweDaneError("Podstawa prawna nie może być pusta.", kod="podatki.ulga")
    if obowiazuje_do is not None and obowiazuje_do < obowiazuje_od:
        raise NieprawidloweDaneError(
            f"Data końca {obowiazuje_do.isoformat()} jest wcześniejsza niż data "
            f"początku {obowiazuje_od.isoformat()}.", kod="podatki.ulga"
        )

    if rodzaj in _ULGI_Z_ODPOWIEDZIA_O_PRACODAWCE:
        if byly_pracodawca is None:
            raise NieprawidloweDaneError(
                f"Ulga „{rodzaj}” wymaga odpowiedzi, czy działalność jest wykonywana na rzecz byłego "
                "pracodawcy, u którego przed rozpoczęciem działalności wykonywano pracę w bieżącym lub "
                "poprzednim roku kalendarzowym. Bez tej odpowiedzi program nie zapisze ulgi (art. 18 ust. 1 "
                "ustawy Prawo przedsiębiorców, art. 18a ust. 2 pkt 2 u.s.u.s.).",
                kod="podatki.ulga_bez_odpowiedzi",
            )
        if byly_pracodawca:
            raise NieprawidloweDaneError(
                f"Ulga „{rodzaj}” nie przysługuje, gdy działalność jest wykonywana na rzecz byłego "
                "pracodawcy z bieżącego lub poprzedniego roku kalendarzowego (art. 18 ust. 1 ustawy "
                "Prawo przedsiębiorców, art. 18a ust. 2 pkt 2 u.s.u.s.).",
                kod="podatki.ulga_byly_pracodawca",
            )
        if rodzaj == "preferencyjne_skladki":
            _wymagaj_ciaglosci_preferencji(conn, okres_ubezpieczenia_id, obowiazuje_od)
        _wymagaj_przerwy_60_miesiecy(conn, okres_ubezpieczenia_id, rodzaj, obowiazuje_od, data_rozpoczecia)
    elif byly_pracodawca is not None:
        raise NieprawidloweDaneError(
            f"Odpowiedź o byłego pracodawcę dotyczy ulgi na start i składek preferencyjnych, a ulga "
            f"„{rodzaj}” jej nie ma. Zostaw ją pustą.",
            kod="podatki.ulga",
        )
    if rodzaj == "wakacje_skladkowe":
        # Zwolnienie z art. 17a dotyczy wskazanego miesiąca kalendarzowego i
        # tylko takiego: zapis obejmujący część miesiąca albo dwa miesiące
        # nie ma odpowiednika w przepisie, więc odmowa zamiast domysłu.
        koniec_miesiaca = _dodaj_miesiace(obowiazuje_od.replace(day=1), 1) - timedelta(days=1)
        if obowiazuje_od.day != 1 or obowiazuje_do != koniec_miesiaca:
            raise NieprawidloweDaneError(
                "Wakacje składkowe (art. 17a ustawy o systemie ubezpieczeń społecznych) "
                "dotyczą jednego pełnego miesiąca kalendarzowego: podaj pierwszy i ostatni "
                "dzień tego samego miesiąca. Każdy miesiąc zgłasza się osobno.", kod="podatki.ulga"
            )
        # Zwolnienie przysługuje za jeden miesiąc kalendarzowy w danym roku kalendarzowym, więc drugi
        # wpis tej osoby w tym roku odmawia, zanim trafi do ulga_skladkowa i do DRA.
        ubezpieczony = conn.execute(
            "SELECT ubezpieczony_id FROM okres_ubezpieczenia WHERE id = ?", (okres_ubezpieczenia_id,)
        ).fetchone()
        if ubezpieczony is None:
            raise NieprawidloweDaneError(
                f"Okres ubezpieczenia nr {okres_ubezpieczenia_id} nie istnieje.", kod="podatki.ulga"
            )
        okres = okres_o_id(conn, okres_ubezpieczenia_id)
        if not okres_ma_pelne_skladki(okres):
            raise NieprawidloweDaneError(
                "Wakacje składkowe (art. 17a ustawy o systemie ubezpieczeń społecznych) wymagają okresu z pełnymi "
                "składkami społecznymi: zakresu z emerytalną albo zapisanej podstawy dla kodu 05 10. Okres z samą "
                "zdrowotną nie ma czego zwalniać. Błędny okres usuwa się przyciskiem „Usuń okres” (`podatki okres-usun`) "
                "i wpisuje ponownie z pełnym zakresem składek.",
                kod="podatki.ulga",
            )
        inny = conn.execute(
            "SELECT u.obowiazuje_od FROM ulga_skladkowa u "
            "JOIN okres_ubezpieczenia o ON o.id = u.okres_ubezpieczenia_id "
            "WHERE o.ubezpieczony_id = ? AND u.rodzaj = 'wakacje_skladkowe' AND substr(u.obowiazuje_od, 1, 4) = ? "
            "ORDER BY u.obowiazuje_od LIMIT 1",
            (ubezpieczony[0], f"{obowiazuje_od.year:04d}"),
        ).fetchone()
        if inny is not None:
            raise NieprawidloweDaneError(
                f"Wakacje składkowe są już zapisane za {str(inny[0])[:7]}. Zwolnienie przysługuje za jeden "
                f"miesiąc kalendarzowy w roku {obowiazuje_od.year}, więc drugiego miesiąca program nie zapisze.",
                kod="podatki.ulga_wakacje_drugi_miesiac",
            )

    if rodzaj == "ulga_na_start":
        # Brak reguły na `obowiazuje_od` (np. ulga zgłoszona przed
        # 30.04.2018, kiedy przepis jeszcze nie obowiązywał) podnosi
        # `podatki.brak_reguly` i to jest zamierzone — program
        # odmawia zamiast policzyć limitem, który wtedy nie istniał.
        limit_miesiecy = int(
            rejestr_regul.wartosc(
                rejestr_regul.ULGA_NA_START_LIMIT_MIESIECY, obowiazuje_od
            )
        )
        if obowiazuje_do is None:
            raise NieprawidloweDaneError(
                "„Ulga na start” nie może być otwarta bezterminowo — trwa "
                f"najwyżej {limit_miesiecy} miesięcy od dnia podjęcia "
                "działalności (art. 18 ust. 1 ustawy — Prawo przedsiębiorców); "
                "podaj datę końca.", kod="podatki.ulga_przekracza_limit"
            )
        granica = _koniec_ulgi_na_start(obowiazuje_od, limit_miesiecy)
        if obowiazuje_do > granica:
            raise NieprawidloweDaneError(
                f"„Ulga na start” od {obowiazuje_od.isoformat()} do "
                f"{obowiazuje_do.isoformat()} trwa dłużej niż "
                f"{limit_miesiecy} miesięcy (art. 18 ust. 1 ustawy — "
                f"Prawo przedsiębiorców) — najpóźniejsza dopuszczalna data końca to "
                f"{granica.isoformat()}.", kod="podatki.ulga_przekracza_limit"
            )

    liczona_od = None
    if rodzaj == "preferencyjne_skladki":
        liczona_od = _liczona_od_preferencji(conn, okres_ubezpieczenia_id, obowiazuje_od, data_rozpoczecia)
    if rodzaj in ("ulga_na_start", "preferencyjne_skladki"):
        _wymagaj_limitu_ulgi(
            conn, okres_ubezpieczenia_id, rodzaj, obowiazuje_od, liczona_od or obowiazuje_od, obowiazuje_do
        )
    rozliczone = miesiace_do_korekty_ulgi(
        conn, okres_ubezpieczenia_id=okres_ubezpieczenia_id, od=obowiazuje_od, do=obowiazuje_do
    )
    if rozliczone and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(rozliczone, f"Ulga „{rodzaj}” zmienia")
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO ulga_skladkowa "
            "(okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, "
            "podstawa_prawna, byly_pracodawca, liczona_od) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                okres_ubezpieczenia_id,
                rodzaj,
                obowiazuje_od.isoformat(),
                obowiazuje_do.isoformat() if obowiazuje_do else None,
                podstawa_prawna.strip(),
                None if byly_pracodawca is None else int(byly_pracodawca),
                liczona_od.isoformat() if liczona_od else None,
            ),
        )
        return wymagany_lastrowid(kursor)


def _wymagaj_ciaglosci_preferencji(conn: sqlite3.Connection, okres_ubezpieczenia_id: int, od: date) -> None:
    """Składki preferencyjne liczą 24 miesiące od pierwszej ulgi „preferencyjne_skladki” (art. 18a ust. 1
    u.s.u.s.), nie od każdego okresu. Nowa ulga, która ciągnie się bez przerwy z ulgą sprzed `od`, zaczyna
    się od daty tamtej ulgi: inaczej licznik ruszyłby od nowa i składki wyszłyby zaniżone. Ciągłość to
    poprzednia ulga i jej okres kończące się najpóźniej dzień przed `od` albo później."""
    wiersz = conn.execute(
        "SELECT ubezpieczony_id FROM okres_ubezpieczenia WHERE id = ?", (okres_ubezpieczenia_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Okres ubezpieczenia nr {okres_ubezpieczenia_id} nie istnieje.", kod="podatki.ulga"
        )
    dzien_przed = (od - timedelta(days=1)).isoformat()
    poczatek = conn.execute(
        "SELECT MIN(u.obowiazuje_od) FROM ulga_skladkowa u "
        "JOIN okres_ubezpieczenia o ON o.id = u.okres_ubezpieczenia_id "
        "WHERE o.ubezpieczony_id = ? AND u.okres_ubezpieczenia_id <> ? "
        "AND u.rodzaj = 'preferencyjne_skladki' AND u.obowiazuje_od < ? "
        "AND (u.obowiazuje_do IS NULL OR u.obowiazuje_do >= ?) "
        "AND (o.obowiazuje_do IS NULL OR o.obowiazuje_do >= ?)",
        (wiersz[0], okres_ubezpieczenia_id, od.isoformat(), dzien_przed, dzien_przed),
    ).fetchone()[0]
    if poczatek is None:
        return
    raise NieprawidloweDaneError(
        f"Ulga „preferencyjne_skladki” od {od.isoformat()} nie zaczyna nowego liczenia: poprzednia ulga tej osoby "
        f"ciągnie się bez przerwy od {poczatek}. Składki preferencyjne liczą 24 miesiące od pierwszej ulgi "
        f"(art. 18a ust. 1 u.s.u.s.), więc zapisz ją z datą {poczatek}, a nie {od.isoformat()}.",
        kod="podatki.ulga_ciaglosc_preferencji",
    )


def _koniec_ulgi_na_start(obowiazuje_od: date, limit_miesiecy: int) -> date:
    """Ostatni dzień ulgi na start. Liczy się od pierwszego pełnego miesiąca: od 1. dnia miesiąca albo,
    gdy działalność zaczęła się w trakcie miesiąca, od kolejnego (ZUS, „Ulga na start, preferencyjna
    podstawa”: „okres ulgi liczysz od kolejnego miesiąca kalendarzowego”; start 7.05.2022 daje koniec
    30.11.2022)."""
    pierwszy = obowiazuje_od if obowiazuje_od.day == 1 else _dodaj_miesiace(obowiazuje_od.replace(day=1), 1)
    return _dodaj_miesiace(pierwszy, limit_miesiecy) - timedelta(days=1)


def ciagla_dzialalnosc(conn: sqlite3.Connection, okres_ubezpieczenia_id: int) -> tuple[int, date, frozenset[int]]:
    """Osoba, początek ciągłej działalności i id jej okresów, do której należy okres `okres_ubezpieczenia_id`.

    Poprzedni okres przylega, gdy kończy się nie wcześniej niż dzień przed początkiem albo nachodzi.
    Okres 05 40, potem 05 70 bez przerwy to jedna działalność: art. 18a ust. 2 pkt 1 u.s.u.s. liczy 60
    miesięcy przed dniem rozpoczęcia wykonywania działalności, a nie przed początkiem kolejnego okresu.
    Łańcuch idzie tylko przez okresy ulgowe (`KODY_ULGOWE`). Przylegający 05 10 albo 05 90 to działalność
    prowadzona: nie przedłuża ulgi, więc kontrola 60 miesięcy liczy od niego."""
    wiersz = conn.execute(
        "SELECT ubezpieczony_id FROM okres_ubezpieczenia WHERE id = ?", (okres_ubezpieczenia_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Okres ubezpieczenia nr {okres_ubezpieczenia_id} nie istnieje.", kod="podatki.ulga"
        )
    ubezpieczony_id = int(wiersz[0])
    okresy = okresy_osoby(conn, ubezpieczony_id)
    poczatek = next(o.obowiazuje_od for o in okresy if o.id == okres_ubezpieczenia_id)
    ids = {okres_ubezpieczenia_id}
    zmiana = True
    while zmiana:
        zmiana = False
        for o in okresy:
            if o.id in ids or o.obowiazuje_od >= poczatek:
                continue
            if o.kod_tytulu[:4] not in KODY_ULGOWE:
                continue
            if o.obowiazuje_do is None or o.obowiazuje_do >= poczatek - timedelta(days=1):
                poczatek = o.obowiazuje_od
                ids.add(o.id)
                zmiana = True
    return ubezpieczony_id, poczatek, frozenset(ids)


def _liczona_od_preferencji(
    conn: sqlite3.Connection, okres_ubezpieczenia_id: int, obowiazuje_od: date, data_rozpoczecia: date | None
) -> date | None:
    """Początek liczenia 24 miesięcy składek preferencyjnych (art. 18a ust. 1 u.s.u.s.), gdy działalność zaczęła się
    przed nimi: `data_rozpoczecia`, jeśli jest wcześniej niż `obowiazuje_od`. Gdy wcześniej była ulga na start tej
    działalności, licznik idzie od jej `obowiazuje_od` (art. 18aa ust. 1 i 3 u.s.u.s.), więc NULL. Bez daty NULL."""
    if data_rozpoczecia is None or data_rozpoczecia >= obowiazuje_od:
        return None
    ubezpieczony = conn.execute(
        "SELECT ubezpieczony_id FROM okres_ubezpieczenia WHERE id = ?", (okres_ubezpieczenia_id,)
    ).fetchone()
    ulga_na_start = conn.execute(
        "SELECT 1 FROM ulga_skladkowa u JOIN okres_ubezpieczenia o ON o.id = u.okres_ubezpieczenia_id "
        "WHERE o.ubezpieczony_id = ? AND u.rodzaj = 'ulga_na_start' "
        "AND u.obowiazuje_od >= ? AND u.obowiazuje_od < ? LIMIT 1",
        (ubezpieczony[0], data_rozpoczecia.isoformat(), obowiazuje_od.isoformat()),
    ).fetchone()
    return None if ulga_na_start is not None else data_rozpoczecia


def _wymagaj_przerwy_60_miesiecy(
    conn: sqlite3.Connection,
    okres_ubezpieczenia_id: int,
    rodzaj: str,
    obowiazuje_od: date,
    data_rozpoczecia: date | None,
) -> None:
    """Ulga na start i składki preferencyjne nie przysługują, gdy poprzedni okres ubezpieczenia tej
    osoby spoza ciągłej działalności skończył się mniej niż 60 miesięcy przed jej rozpoczęciem:
    art. 18 ust. 1 ustawy Prawo przedsiębiorców (ponownie po upływie co najmniej 60 miesięcy od
    ostatniego zawieszenia lub zakończenia) i art. 18a ust. 2 pkt 1 u.s.u.s. (w ostatnich 60 miesiącach
    przed dniem rozpoczęcia). Okresy tej samej działalności (np. 05 40, potem 05 70) nie są poprzednią
    działalnością."""
    ubezpieczony_id, poczatek_ciagly, dzialalnosc = ciagla_dzialalnosc(conn, okres_ubezpieczenia_id)
    # Z datą rozpoczęcia działalności liczy się od niej. Bez niej od początku ciągłej działalności, jak dotąd.
    poczatek = poczatek_ciagly if data_rozpoczecia is None else data_rozpoczecia
    dopisek = (
        "" if data_rozpoczecia is not None else
        " Program nie zna daty rozpoczęcia działalności (config.toml [dzialalnosc] data_rozpoczecia), więc nie wie, "
        "czy ten okres to ta sama działalność."
    )
    # Składki preferencyjne: 60 miesięcy liczy się pełnymi miesiącami kalendarzowymi (art. 18a ust. 2 pkt 1
    # u.s.u.s.), od pierwszego dnia miesiąca sprzed 60 miesięcy. Okres, który kończy się w tym miesiącu, był
    # prowadzony w jednym z tych 60 miesięcy, więc odmawia.
    granica = _dodaj_miesiace(poczatek.replace(day=1), -60)
    okresy = okresy_osoby(conn, ubezpieczony_id)
    if data_rozpoczecia is not None and rodzaj == "ulga_na_start":
        # Ulga na start przysługuje na początku działalności: okres prowadzonej działalności (np. 05 10) tej samej
        # działalności przed nią odmawia, choć nie jest „poprzednią” działalnością.
        for o in okresy:
            if (
                o.id != okres_ubezpieczenia_id
                and o.kod_tytulu[:4] not in KODY_ULGOWE
                and o.obowiazuje_od < obowiazuje_od
                and (o.obowiazuje_do is None or o.obowiazuje_do >= data_rozpoczecia)
            ):
                raise NieprawidloweDaneError(
                    f"Ulga na start od {obowiazuje_od.isoformat()} nie przysługuje: przed nią w tej działalności "
                    f"(od {data_rozpoczecia.isoformat()}) był okres od {o.obowiazuje_od.isoformat()} bez ulgi na start, "
                    "czyli działalność prowadzona. Ulga na start przysługuje na początku działalności (art. 18 ust. 1 "
                    "ustawy Prawo przedsiębiorców).",
                    kod="podatki.ulga_po_dzialalnosci",
                )
    for poprzedni in okresy:
        if poprzedni.obowiazuje_do is None:
            continue
        if data_rozpoczecia is None:
            if poprzedni.id in dzialalnosc:
                continue
        elif poprzedni.obowiazuje_do >= data_rozpoczecia:
            continue  # ta sama działalność, nie „poprzednia”
        if rodzaj == "ulga_na_start":
            # Ulga na start liczy 60 miesięcy od dnia zakończenia poprzedniego okresu, a nie od pierwszego dnia miesiąca
            # (art. 18 ust. 1 ustawy Prawo przedsiębiorców): po upływie co najmniej 60 miesięcy od tego dnia odmowy nie ma.
            przerwa = poprzedni.obowiazuje_do < poczatek < _dodaj_miesiace(poprzedni.obowiazuje_do, 60)
        else:
            przerwa = granica <= poprzedni.obowiazuje_do < poczatek
        if przerwa:
            raise NieprawidloweDaneError(
                f"Ulga „{rodzaj}” od {obowiazuje_od.isoformat()} nie przysługuje: poprzedni okres ubezpieczenia tej "
                f"osoby skończył się {poprzedni.obowiazuje_do.isoformat()}, mniej niż 60 miesięcy przed "
                "rozpoczęciem działalności (art. 18 ust. 1 ustawy Prawo przedsiębiorców, art. 18a ust. 2 pkt 1 "
                "u.s.u.s.)." + dopisek,
                kod="podatki.ulga_przerwa_60_miesiecy",
            )


def _pierwszy_miesiac_ulgi(od: date) -> int:
    """Numer (`rok * 12 + miesiąc - 1`) pierwszego pełnego miesiąca ulgi: od 1. dnia albo od następnego miesiąca."""
    return od.year * 12 + od.month - 1 + (0 if od.day == 1 else 1)


def _miesiace_ulgi(od: date, poczatek: date, do: date | None, limit: int) -> set[int]:
    """Miesiące objęte ulgą, jako numery `rok * 12 + miesiąc - 1`. Ulga zaczyna się od `od` (pierwszy pełny
    miesiąc, jak `_koniec_ulgi_na_start` i `skladki_spoleczne._miesiac_preferencji`), a licznik limitu od `poczatek`.
    Ulga z końcem obejmuje miesiące do niego. Ulga bez końca zajmuje resztę limitu liczonego od `poczatek`; gdy
    zaczyna się dopiero poza tym oknem, obejmuje swój pierwszy miesiąc, więc odmowa."""
    pierwszy_ulgi = _pierwszy_miesiac_ulgi(od)
    if do is None:
        ostatni = max(pierwszy_ulgi, _pierwszy_miesiac_ulgi(poczatek) + limit - 1)
    else:
        ostatni = do.year * 12 + do.month - 1
    return set(range(pierwszy_ulgi, ostatni + 1))


def _wymagaj_limitu_ulgi(
    conn: sqlite3.Connection,
    okres_ubezpieczenia_id: int,
    rodzaj: str,
    obowiazuje_od: date,
    poczatek_liczenia: date,
    obowiazuje_do: date | None,
) -> None:
    """Ulgi tego rodzaju w ciągłej działalności mieszczą się w `limit` kolejnych miesiącach od pierwszej z nich:
    ulga na start 6 miesięcy (art. 18 ust. 1 ustawy Prawo przedsiębiorców), składki preferencyjne 24 miesiące
    (art. 18a ust. 1 u.s.u.s.). Druga ulga nie zaczyna licznika od nowa: `skladki_spoleczne` liczy od najwcześniejszej
    ulgi nakładającej się na miesiąc. Ulgi liczy się jako zbiór miesięcy, więc nakładanie się nie podwaja czasu.
    `poczatek_liczenia` to `obowiazuje_od` ulgi albo, dla składek preferencyjnych po dacie rozpoczęcia działalności, `liczona_od`."""
    if rodzaj == "ulga_na_start":
        limit = int(rejestr_regul.wartosc(rejestr_regul.ULGA_NA_START_LIMIT_MIESIECY, poczatek_liczenia))
        kod = "podatki.ulga_przekracza_limit"
        podstawa = "art. 18 ust. 1 ustawy Prawo przedsiębiorców"
    else:
        limit = PREFERENCJA_MIESIECY
        kod = "podatki.preferencja_24_miesiace"
        podstawa = "art. 18a ust. 1 u.s.u.s."
    _, _, dzialalnosc = ciagla_dzialalnosc(conn, okres_ubezpieczenia_id)
    odcinki = [(obowiazuje_od, poczatek_liczenia, obowiazuje_do)]
    for okres_id in dzialalnosc:
        for ulga in ulgi_okresu(conn, okres_id):
            if ulga.rodzaj == rodzaj:
                odcinki.append((ulga.obowiazuje_od, ulga.poczatek_liczenia, ulga.obowiazuje_do))
    # Okno liczy się od pierwszego miesiąca pierwszej ulgi tego rodzaju w działalności, a nie z sumy miesięcy:
    # dwie ulgi po 12 miesięcy z przerwą nie mieszczą się w 24 miesiącach, gdy druga wychodzi poza okno.
    pierwszy = min(_pierwszy_miesiac_ulgi(poczatek) for _, poczatek, _ in odcinki)
    miesiace: set[int] = set()
    for od, poczatek, do in odcinki:
        miesiace |= _miesiace_ulgi(od, poczatek, do, limit)
    if any(m >= pierwszy + limit for m in miesiace):
        raise NieprawidloweDaneError(
            f"Ulga „{rodzaj}” razem z już zapisanymi ulgami tej działalności wychodzi poza {limit} kolejnych "
            f"miesięcy od pierwszej ulgi tego rodzaju ({pierwszy // 12:04d}-{pierwszy % 12 + 1:02d}, {podstawa}). "
            "Ulgi tego rodzaju nie sumują się ponad limit: zapisz tylko pozostały czas.",
            kod=kod,
        )


def skladka_reczna(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, miesiac: str
) -> Decimal | None:
    """Kwota składek społecznych za `miesiac` wpisana ręcznie, albo None."""
    wiersz = conn.execute(
        "SELECT kwota FROM skladka_reczna_miesiaca "
        "WHERE ubezpieczony_id = ? AND miesiac = ?",
        (ubezpieczony_id, miesiac),
    ).fetchone()
    return Decimal(wiersz[0]) if wiersz else None


def miesiace_do_korekty_skladki_recznej(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, miesiac: str
) -> tuple[str, ...]:
    """Miesiące (`RRRR-MM`), które zmiana ręcznej kwoty za `miesiac` przelicza: rozliczone wpłatą albo DRA.
    Tylko czyta; odmowę wydaje zapis."""
    return _rozliczone_osoby(conn, ubezpieczony_id=ubezpieczony_id, od=miesiac, do=miesiac)


def zapisz_skladke_reczna(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    miesiac: str,
    kwota: Decimal,
) -> int:
    """Zapisuje albo poprawia kwotę składek za miesiąc i zwraca `id` wpisu.
    Kwota idzie do bazy napisem dziesiętnym z dwoma miejscami (konwencja
    kwot programu: TEXT, nigdy REAL). Walidację miesiąca i zakresu odmowy
    robi `podatki.skladki_spoleczne.zapisz_skladke_reczna`."""
    with transakcja(conn):
        conn.execute(
            "INSERT INTO skladka_reczna_miesiaca (ubezpieczony_id, miesiac, kwota) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT (ubezpieczony_id, miesiac) DO UPDATE SET kwota = excluded.kwota",
            (ubezpieczony_id, miesiac, f"{kwota:.2f}"),
        )
        wiersz = conn.execute(
            "SELECT id FROM skladka_reczna_miesiaca "
            "WHERE ubezpieczony_id = ? AND miesiac = ?",
            (ubezpieczony_id, miesiac),
        ).fetchone()
    return int(wiersz[0])


@dataclass(frozen=True)
class PodstawaEtatu:
    """Okno podstawy emerytalnej i rentowej z etatu (art. 9 ust. 1a u.s.u.s.)
    za miesiące od `miesiac_od` do `miesiac_do` włącznie; `None` znaczy, że
    okno trwa. Miesiące w postaci RRRR-MM."""

    id: int
    ubezpieczony_id: int
    miesiac_od: str
    miesiac_do: str | None
    kwota: Decimal


@dataclass(frozen=True)
class ZapisPodstawyEtatu:
    id: int
    #: Okna osoby przed zapisem i po nim. Zapis może zamknąć okno otwarte
    #: wcześniej, więc dziennik musi pokazać oba stany.
    przed: tuple[PodstawaEtatu, ...]
    po: tuple[PodstawaEtatu, ...]
    #: Rozliczone miesiące, które zapis przelicza (korekta DRA). Puste, gdy nic nie przelicza.
    do_korekty: tuple[str, ...] = ()


def _miesiac_z_tekstu(tekst: str, nazwa: str) -> str:
    dopasowanie = re.fullmatch(r"(\d{4})-(\d{2})", tekst.strip())
    if dopasowanie is None or not 1 <= int(dopasowanie.group(2)) <= 12:
        raise NieprawidloweDaneError(
            f"{nazwa} „{tekst}” nie jest miesiącem w postaci RRRR-MM, np. 2027-01.",
            kod="podatki.podstawa_etatu",
        )
    return f"{dopasowanie.group(1)}-{dopasowanie.group(2)}"


def miesiac_poprzedni(miesiac: str) -> str:
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    rok, mies = (rok, mies - 1) if mies > 1 else (rok - 1, 12)
    return f"{rok:04d}-{mies:02d}"


def _okna_nachodza(od_a: str, do_a: str | None, od_b: str, do_b: str | None) -> bool:
    """Czy dwa okna miesięczne mają wspólny miesiąc (`None` = bez końca)."""
    return od_a <= (do_b or "9999-12") and od_b <= (do_a or "9999-12")


def lista_podstaw_etatu(
    conn: sqlite3.Connection, ubezpieczony_id: int
) -> tuple[PodstawaEtatu, ...]:
    """Okna podstawy z etatu osoby, od najnowszego."""
    wiersze = conn.execute(
        "SELECT id, ubezpieczony_id, miesiac_od, miesiac_do, kwota "
        "FROM podstawa_etatu WHERE ubezpieczony_id = ? ORDER BY miesiac_od DESC",
        (ubezpieczony_id,),
    ).fetchall()
    return tuple(
        PodstawaEtatu(
            id=int(w[0]),
            ubezpieczony_id=int(w[1]),
            miesiac_od=w[2],
            miesiac_do=w[3],
            kwota=Decimal(w[4]),
        )
        for w in wiersze
    )


def podstawa_etatu_miesiaca(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, miesiac: str
) -> Decimal | None:
    """Podstawa z etatu za `miesiac` ('RRRR-MM') albo `None`, gdy żadne okno
    tej osoby miesiąca nie obejmuje. Brak wpisu nie jest zerem: zbiegu bez
    podstawy program nie przyjmuje."""
    wiersz = conn.execute(
        "SELECT kwota FROM podstawa_etatu WHERE ubezpieczony_id = ? "
        "AND miesiac_od <= ? AND COALESCE(miesiac_do, '9999-12') >= ?",
        (ubezpieczony_id, miesiac, miesiac),
    ).fetchone()
    return None if wiersz is None else Decimal(wiersz[0])


def zapisz_podstawe_etatu(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    miesiac_od: str,
    miesiac_do: str | None,
    kwota: Decimal,
    potwierdzam_korekte_dra: bool = False,
) -> ZapisPodstawyEtatu:
    """Dodaje okno podstawy z etatu. Zmiana pensji od `miesiac_od` zamyka
    otwarte okno tej osoby, które zaczęło się wcześniej, na miesiąc przed
    `miesiac_od`. Okno, które w jakimkolwiek miesiącu nachodzi na inne (poza
    zamykanym), to odmowa: jeden miesiąc ma jedną podstawę.

    Rozliczone miesiące (wpłata albo złożona DRA), które nowe okno zmienia, idą tylko z
    `potwierdzam_korekte_dra`. Liczy się przed zapisem: po zamknięciu okna zakres wyszedłby inny."""
    od = _miesiac_z_tekstu(miesiac_od, "Miesiąc od")
    do = None if miesiac_do is None else _miesiac_z_tekstu(miesiac_do, "Miesiąc do")
    if do is not None and do < od:
        raise NieprawidloweDaneError(
            f"Miesiąc końca {do} jest wcześniejszy niż miesiąc początku {od}.",
            kod="podatki.podstawa_etatu",
        )
    if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        raise NieprawidloweDaneError(
            f"Podstawa z etatu {kwota} zł musi być kwotą dodatnią do grosza.",
            kod="podatki.podstawa_etatu",
        )
    if conn.execute("SELECT 1 FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone() is None:
        raise NieprawidloweDaneError(
            f"Nie ma osoby o numerze {ubezpieczony_id} w kartotece.", kod="podatki.podstawa_etatu"
        )

    przed = lista_podstaw_etatu(conn, ubezpieczony_id)
    do_zamkniecia: PodstawaEtatu | None = None
    for w in przed:
        if w.miesiac_do is None and w.miesiac_od < od:
            do_zamkniecia = w
            continue
        if _okna_nachodza(w.miesiac_od, w.miesiac_do, od, do):
            raise PodatkiError(
                f"Podstawa z etatu od {od}{'' if do is None else ' do ' + do} nachodzi na "
                f"okno od {w.miesiac_od} do {w.miesiac_do or 'nadal'} tej osoby. Okna "
                "nie mogą się nakładać: zmiana od miesiąca zamyka tylko otwarte okno, "
                "które zaczęło się wcześniej. Nowe okno zacznij od miesiąca po końcu "
                "istniejącego.",
                kod="podatki.nakladanie_podstaw_etatu",
            )

    do_korekty = _rozliczone_osoby(
        conn, ubezpieczony_id=ubezpieczony_id, od=od, do=None if do_zamkniecia is not None else do
    )
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(
            do_korekty, f"Nowa podstawa z etatu od {od} zmienia"
        )
    with transakcja(conn):
        if do_zamkniecia is not None:
            conn.execute(
                "UPDATE podstawa_etatu SET miesiac_do = ? WHERE id = ?",
                (miesiac_poprzedni(od), do_zamkniecia.id),
            )
        kursor = conn.execute(
            "INSERT INTO podstawa_etatu (ubezpieczony_id, miesiac_od, miesiac_do, kwota) "
            "VALUES (?, ?, ?, ?)",
            (ubezpieczony_id, od, do, f"{kwota:.2f}"),
        )
        id_nowy = wymagany_lastrowid(kursor)
    return ZapisPodstawyEtatu(
        id=id_nowy, przed=przed, po=lista_podstaw_etatu(conn, ubezpieczony_id), do_korekty=do_korekty
    )


def _okno_podstawy_o_id(conn: sqlite3.Connection, okno_id: int) -> PodstawaEtatu:
    wiersz = conn.execute(
        "SELECT ubezpieczony_id FROM podstawa_etatu WHERE id = ?", (okno_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma okna podstawy z etatu nr {okno_id}.", kod="podatki.podstawa_etatu")
    for w in lista_podstaw_etatu(conn, wiersz[0]):
        if w.id == okno_id:
            return w
    raise NieprawidloweDaneError(f"Nie ma okna podstawy z etatu nr {okno_id}.", kod="podatki.podstawa_etatu")


def popraw_podstawe_etatu(
    conn: sqlite3.Connection,
    *,
    okno_id: int,
    miesiac_od: str,
    miesiac_do: str | None,
    kwota: Decimal,
    potwierdzam_korekte_dra: bool = False,
) -> ZapisPodstawyEtatu:
    """Poprawia okno podstawy z etatu: miesiące od–do i kwotę. Zwraca stan przed i po oraz miesiące do korekty DRA.

    Nowy zakres nie może nachodzić na inne okna tej osoby; poprawiane okno się nie liczy, więc można je przesunąć
    o miesiąc bez kolizji z samym sobą. Zamknięte poprzednie okno nie otwiera się samo przy zmianie początku,
    o czym mówi usługa. Rozliczone miesiące, które przelicza stary albo nowy zakres, idą tylko z potwierdzeniem.
    Gdy nic się nie zmienia, nie ma potwierdzenia ani korekty."""
    od = _miesiac_z_tekstu(miesiac_od, "Miesiąc od")
    do = None if miesiac_do is None else _miesiac_z_tekstu(miesiac_do, "Miesiąc do")
    if do is not None and do < od:
        raise NieprawidloweDaneError(
            f"Miesiąc końca {do} jest wcześniejszy niż miesiąc początku {od}.",
            kod="podatki.podstawa_etatu",
        )
    if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        raise NieprawidloweDaneError(
            f"Podstawa z etatu {kwota} zł musi być kwotą dodatnią do grosza.",
            kod="podatki.podstawa_etatu",
        )
    okno = _okno_podstawy_o_id(conn, okno_id)
    przed = lista_podstaw_etatu(conn, okno.ubezpieczony_id)
    for w in przed:
        if w.id != okno_id and _okna_nachodza(w.miesiac_od, w.miesiac_do, od, do):
            raise PodatkiError(
                f"Podstawa z etatu od {od}{'' if do is None else ' do ' + do} nachodzi na okno od "
                f"{w.miesiac_od} do {w.miesiac_do or 'nadal'} tej osoby. Okna nie mogą się nakładać: "
                "popraw zakres tak, żeby nie zachodził na inne okno.",
                kod="podatki.nakladanie_podstaw_etatu",
            )
    zmiana = (od, do, kwota) != (okno.miesiac_od, okno.miesiac_do, okno.kwota)
    do_korekty: tuple[str, ...] = ()
    if zmiana:
        rozliczone: set[str] = set()
        for z_od, z_do in ((okno.miesiac_od, okno.miesiac_do), (od, do)):
            rozliczone |= set(
                _rozliczone_osoby(conn, ubezpieczony_id=okno.ubezpieczony_id, od=z_od, do=z_do)
            )
        do_korekty = tuple(sorted(rozliczone))
        if do_korekty and not potwierdzam_korekte_dra:
            raise _odmowa_bez_potwierdzenia_korekty(
                do_korekty,
                f"Zmiana podstawy z etatu nr {okno_id} na od {od} do {do or 'nadal'}, {kwota:.2f} zł, zmienia",
            )
        with transakcja(conn):
            conn.execute(
                "UPDATE podstawa_etatu SET miesiac_od = ?, miesiac_do = ?, kwota = ? WHERE id = ?",
                (od, do, f"{kwota:.2f}", okno_id),
            )
    return ZapisPodstawyEtatu(
        id=okno_id, przed=przed, po=lista_podstaw_etatu(conn, okno.ubezpieczony_id), do_korekty=do_korekty
    )


def miesiace_do_korekty_okna_etatu(
    conn: sqlite3.Connection, *, okno_id: int, okno: PodstawaEtatu | None = None
) -> tuple[str, ...]:
    """Rozliczone miesiące (wpłata albo złożona DRA), które okno podstawy z etatu obejmuje. Tylko czyta; `okno`
    podaje się, gdy okno już zmieniono w tej samej transakcji, bo wtedy szuka się go po zapisie."""
    if okno is None:
        okno = _okno_podstawy_o_id(conn, okno_id)
    return _rozliczone_osoby(
        conn, ubezpieczony_id=okno.ubezpieczony_id, od=okno.miesiac_od, do=okno.miesiac_do
    )


def usun_podstawe_etatu(
    conn: sqlite3.Connection,
    *,
    okno_id: int,
    potwierdzam_korekte_dra: bool = False,
) -> PodstawaEtatu:
    """Usuwa okno podstawy z etatu wpisane przez pomyłkę i zwraca je sprzed usunięcia. Rozliczone miesiące, które
    okno obejmuje, znikają z podstawy, więc zmieniają się tylko z `potwierdzam_korekte_dra`. Usunięcie nie przywraca
    końca poprzedniego okna: poprzednie okno zostaje tak, jak zapisało je ostatnie zamknięcie."""
    przed = _okno_podstawy_o_id(conn, okno_id)
    do_korekty = _rozliczone_osoby(
        conn, ubezpieczony_id=przed.ubezpieczony_id, od=przed.miesiac_od, do=przed.miesiac_do
    )
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(
            do_korekty, f"Usunięcie okna podstawy z etatu od {przed.miesiac_od} zmienia"
        )
    with transakcja(conn):
        conn.execute("DELETE FROM podstawa_etatu WHERE id = ?", (okno_id,))
    return przed


def miesiace_do_korekty_zamkniecia_etatu(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, miesiac_do: str
) -> tuple[str, ...]:
    """Rozliczone miesiące (wpłata składek albo złożona DRA) po ostatnim miesiącu okna `miesiac_do`. Zamknięcie okna
    z tym końcem wycofuje je z podstawy, więc zmiana za nie to korekta DRA. Tylko czyta: odmowę wydaje zamknięcie."""
    do = _miesiac_z_tekstu(miesiac_do, "Miesiąc do")
    return _rozliczone_osoby(conn, ubezpieczony_id=ubezpieczony_id, od=_miesiac_nastepny(do), do=None)


def zamknij_podstawe_etatu(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, miesiac_do: str, potwierdzam_korekte_dra: bool = False
) -> tuple[PodstawaEtatu, str]:
    """Zamyka otwarte okno podstawy z etatu osoby: `miesiac_do` to ostatni miesiąc okna, włącznie.
    Zwraca (okno przed zamknięciem, miesiąc końca). Brak otwartego okna to odmowa, bo nie ma czego zamknąć.
    Miesiąc rozliczony po końcu okna (wpłata składek albo złożona DRA) zmienia się tylko z `potwierdzam_korekte_dra`:
    bez niego odmawia i nic nie zapisuje, a zmiana za ten miesiąc to korekta DRA, której program nie składa."""
    do = _miesiac_z_tekstu(miesiac_do, "Miesiąc do")
    otwarte = [w for w in lista_podstaw_etatu(conn, ubezpieczony_id) if w.miesiac_do is None]
    if not otwarte:
        raise NieprawidloweDaneError(
            f"Osoba nr {ubezpieczony_id} nie ma otwartej podstawy z etatu, więc nie ma czego zamknąć.",
            kod="podatki.podstawa_etatu",
        )
    okno = otwarte[0]
    if do < okno.miesiac_od:
        raise NieprawidloweDaneError(
            f"Miesiąc końca {do} jest wcześniejszy niż początek okna podstawy z etatu od {okno.miesiac_od}.",
            kod="podatki.podstawa_etatu",
        )
    do_korekty = miesiace_do_korekty_zamkniecia_etatu(conn, ubezpieczony_id=ubezpieczony_id, miesiac_do=do)
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_potwierdzenia_korekty(do_korekty, f"Zamknięcie okna podstawy z etatu na {do} zmienia")
    with transakcja(conn):
        conn.execute("UPDATE podstawa_etatu SET miesiac_do = ? WHERE id = ?", (do, okno.id))
    return okno, do


def ulgi_okresu(
    conn: sqlite3.Connection, okres_ubezpieczenia_id: int
) -> tuple[UlgaSkladkowa, ...]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM ulga_skladkowa WHERE okres_ubezpieczenia_id = ? "
        "ORDER BY obowiazuje_od DESC",
        (okres_ubezpieczenia_id,),
    ).fetchall()
    return tuple(_z_wiersza_ulgi(w) for w in wiersze)
