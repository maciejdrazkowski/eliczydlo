"""Amortyzacja bilansowa: druga stawka, plan odpisów, miesięczny dekret.

Zakres:

    1. **Jedna stawka.** Program zna amortyzację podatkową i tylko ją.
       Rozróżnienie bilansowa/podatkowa nie ma gdzie zamieszkać.
    2. **Odpis wskazuje na wpis KPiR.** Dla spółki musiałby wskazywać na
       dekret.

    Decyzja rekomenduje zrównanie amortyzacji bilansowej z podatkową
    jako politykę — ale **model danych musi mieć obie kolumny od
    pierwszej migracji**, nawet gdy niosą tę samą liczbę.

## Polityka „bilansowa = podatkowa" jest DANĄ, nie zachowaniem kodu

Decyzja jest ratyfikowana i brzmi: dla małej spółki amortyzacja
bilansowa równa się podatkowej. Tego zdania NIE MA w tym module i nie ma
go być. Stawka bilansowa jest osobną kolumną (`srodek_trwaly.stawka_
amortyzacji_bilansowa`, migracja 0035), którą wpisuje właściciel — a to,
że zwykle wpisze tę samą liczbę, co w stawce podatkowej, jest jego
polityką rachunkowości, a nie regułą programu.

Różnica jest mierzalna: gdyby program podstawiał stawkę podatkową jako
bilansową, rozjazd obu stawek wymagałby ZMIANY KODU, a wtedy „polityka
rachunkowości" mieszkałaby w `if`-ie zamiast w danych — dokładnie to, co
 nazywa uproszczeniem rozsianym po kodzie jako domyślne zachowanie.
Tutaj rozjazd jest scenariuszem DANYCH: dwie różne liczby w dwóch
kolumnach i ani jednej gałęzi więcej.

Składnik bez ustalonej stawki bilansowej ODMAWIA zaksięgowania odpisu i
mówi, czego brakuje — tak samo, jak generator JPK_ST odmawia przy
brakach danych z migracji 0022. Wartość zastępcza byłaby tu polityką
rachunkowości ustaloną przez program.

## Dlaczego ten moduł nie importuje `kpir.srodki_trwale`

Bo tor KPiR i tor ksiąg rachunkowych są rozłączne i żaden nie importuje
drugiego (`ksiegi/__init__.py`). Arytmetyka liniowego rozkładu (rata,
reszta w ostatnim miesiącu, zmiana stawki na rok) jest wspólna, ale leży
w `podatki.amortyzacja_stawki`, nie w KPiR: ten moduł nie ma nic wspólnego
z ewidencją podatkową, a jej ścieżka księgowania (`kpir_model.wymagaj_remanent`)
spółce nie wolno. Wspólna byłaby wtedy tylko liczba, nie ścieżka księgowania.

Ta sama tabela `srodek_trwaly` obsługuje oba tory i to NIE jest sprzeczne
z rozłącznością: ewidencja środków trwałych jest jedna, bo składnik
majątku jest jeden. Rozłączne są KSIĘGI, do których trafia jego odpis —
i to właśnie rozdziela `CHECK` z migracji 0035: `kpir_wpis_id` ALBO
`dekret_id`, dokładnie jeden.

## Miesiąc pierwszego odpisu jest wspólny dla obu stawek

`[WIEDZA]` Ustawa o rachunkowości pozwala rozpocząć amortyzację
bilansową nie wcześniej niż po przyjęciu składnika do używania, a więc
także w miesiącu przyjęcia; ustawa podatkowa każe zacząć miesiąc
później. Program prowadzi JEDEN miesiąc rozpoczęcia — ten podatkowy — i
jest to konsekwencja polityki nie przeoczenie. Rozdzielenie dat
rozpoczęcia wymagałoby trzeciej kolumny, o którą nie prosi, a której
wartość dla spółki równającej obie amortyzacje byłaby zawsze ta sama.
Gdyby właściciel kiedyś tę politykę porzucił, kolumna dojdzie razem z
resztą ewidencji różnic — czyli w paczce, w której różnice zaczną się do
czegoś liczyć (CIT).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import dekretacja
from eliczydlo.ksiegi.dekretacja import KwotyDokumentu
from eliczydlo.podatki import amortyzacja_stawki, rejestr_regul

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")

#: Konto umorzenia dla rodzaju składnika (`srodek_trwaly.rodzaj_
#: skladnika`, migracja 0022). Mapowanie, nie rozgałęzienie: dopisanie
#: trzeciego rodzaju składnika jest dopisaniem wiersza.
#:
#: `None` — składnik przyjęty przed migracją 0022, której nikt nie
#: uzupełnił — dostaje konto ŚRODKÓW TRWAŁYCH. To nie jest wartość
#: zastępcza wstawiona za człowieka, tylko odczytanie nazwy tabeli:
#: wiersz `srodek_trwaly` bez oznaczenia JEST środkiem trwałym, a
#: wartością niematerialną i prawną staje się dopiero przez JAWNE
#: oznaczenie. Tym samym oznaczeniem, którego wymaga JPK_ST.
KONTO_UMORZENIA: Mapping[str | None, str] = {
    None: "070",
    "srodek_trwaly": "070",
    "wnip": "075",
}

#: Nazwa schematu dekretacji, którym księguje się odpis. Schemat jest
#: DANYMI (`dekretacja.SCHEMATY`), ten moduł zna wyłącznie jego nazwę.
SCHEMAT_ODPISU = "amortyzacja_miesieczna"


def _skladnik(conn: sqlite3.Connection, srodek_trwaly_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Nie ma składnika majątku o identyfikatorze {srodek_trwaly_id}.", kod="ksiegi.skladnik_nieznany"
        )
    return wiersz


def _pierwszy_miesiac_okresu(conn: sqlite3.Connection) -> str | None:
    """'YYYY-MM' początku pierwszego okresu obrotowego, a `None`, gdy okresu jeszcze nie ma."""
    wiersz = conn.execute("SELECT MIN(data_od) FROM okres_obrotowy").fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return str(wiersz[0])[:7]


def _zaksiegowane_odpisy(conn: sqlite3.Connection, srodek_trwaly_id: int) -> Decimal:
    """Suma odpisów już zaksięgowanych w księgach dla składnika (zero, gdy brak)."""
    wiersze = conn.execute(
        "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_trwaly_id,)
    ).fetchall()
    return sum((Decimal(str(w[0])) for w in wiersze), _ZERO)


def _umorzenie_wymagane(conn: sqlite3.Connection, data_przyjecia: date) -> bool:
    """Czy składnik przyjęty przed pierwszym okresem musi mieć wpisane umorzenie sprzed ksiąg.

    Pierwsza rata wypada w miesiącu po przyjęciu. Gdy ten miesiąc jest przed początkiem pierwszego okresu, odpisy
    z tamtych lat stoją poza księgami i plan bilansowy nie może ich pominąć. Bez okresu nie ma czego porównać."""
    pierwszy_okres = _pierwszy_miesiac_okresu(conn)
    if pierwszy_okres is None:
        return False
    return miesiac_pierwszej_raty(data_przyjecia) < pierwszy_okres


def _wymagaj_umorzenia(conn: sqlite3.Connection, wiersz: sqlite3.Row) -> None:
    """Odmowa przed zapisem, gdy składnik wymaga umorzenia sprzed ksiąg, a pole jest puste.

    Składnik ze stawką wpisaną przed tą zmianą też odmawia odpisu, bo bez umorzenia plan bilansowy zaniża jego
    zużycie w księgach."""
    if wiersz["umorzenie_bilansowe_poczatkowe"] is not None:
        return
    if not _umorzenie_wymagane(conn, date.fromisoformat(str(wiersz["data_przyjecia"]))):
        return
    raise KsiegiError(
        f"Składnik {wiersz['id']} („{wiersz['nazwa']}”) został przyjęty przed pierwszym okresem obrotowym, więc "
        "ma odpisy sprzed ksiąg, których program nie zna. Wpisz umorzenie na dzień przejęcia do ksiąg, "
        "także zero, jeśli nie było odpisów.",
        kod="ksiegi.umorzenie_poczatkowe_brak",
    )


def ustal_stawke_bilansowa(
    conn: sqlite3.Connection,
    *,
    srodek_trwaly_id: int,
    stawka: Decimal,
    umorzenie_poczatkowe: Decimal | None = None,
) -> None:
    """Wpisuje składnikowi roczną stawkę amortyzacji BILANSOWEJ.

    `umorzenie_poczatkowe` to umorzenie składnika na dzień przejęcia do ksiąg (od 0 do wartości początkowej). `None`
    zostawia wpisaną wartość. Gdy składnik przyjęto przed pierwszym okresem i wartości jeszcze nie ma, stawka też
    się nie zapisze: bez umorzenia plan bilansowy byłby zawyżony.

    Osobne polecenie, a nie parametr przyjęcia składnika: przyjęcie do
    ewidencji jest czynnością wspólną obu torów (ta sama tabela, ten sam
    JPK_ST), a ustalenie stawki bilansowej — wyłącznie ksiąg
    rachunkowych. Parametr w przyjęciu kazałby podmiotowi na KPiR
    odpowiadać na pytanie, którego jego księga nie zna.

    Zmiana stawki po zaksięgowaniu pierwszego odpisu jest DOZWOLONA i
    zostawia ślad w dzienniku zdarzeń ze stanem przed i po. Odpisy już
    zaksięgowane zostają nietknięte — są zapisami w księgach, a te
    poprawia się wyłącznie stornem; plan przeliczy się od najbliższej
    raty, a różnica wyjdzie w ostatniej racie, która jest RESZTĄ."""
    if not (_ZERO < stawka <= Decimal("1")):
        # Stawkę wpisuje użytkownik (strona, okno), więc to odmowa z komunikatem, a nie wyjątek programu.
        raise KsiegiError(
            f"Stawka amortyzacji bilansowej {stawka} jest poza przedziałem "
            "(0, 1]. Stawka jest ułamkiem rocznym: 0.20 znaczy 20% rocznie.",
            kod="ksiegi.stawka_poza_przedzialem",
        )
    with transakcja(conn):
        wiersz = _skladnik(conn, srodek_trwaly_id)
        przed = wiersz["stawka_amortyzacji_bilansowa"]
        umorzenie_przed = wiersz["umorzenie_bilansowe_poczatkowe"]
        umorzenie_po = umorzenie_przed
        if umorzenie_poczatkowe is not None:
            wartosc = Decimal(str(wiersz["wartosc_poczatkowa"]))
            zaksiegowane = _zaksiegowane_odpisy(conn, srodek_trwaly_id)
            if not (_ZERO <= umorzenie_poczatkowe and umorzenie_poczatkowe + zaksiegowane <= wartosc):
                raise KsiegiError(
                    f"Umorzenie sprzed ksiąg {umorzenie_poczatkowe} razem z odpisami już zaksięgowanymi "
                    f"({zaksiegowane}) nie może przekroczyć wartości początkowej {wartosc}. Składnik nie może "
                    "zamortyzować się bardziej, niż kosztował.",
                    kod="ksiegi.umorzenie_poczatkowe_poza_przedzialem",
                )
            umorzenie_po = str(umorzenie_poczatkowe)
        if umorzenie_po is None and _umorzenie_wymagane(
            conn, date.fromisoformat(str(wiersz["data_przyjecia"]))
        ):
            raise KsiegiError(
                f"Składnik {srodek_trwaly_id} („{wiersz['nazwa']}”) został przyjęty przed pierwszym okresem obrotowym, "
                "więc stawka nie zapisze się bez umorzenia sprzed ksiąg. Wpisz je, także zero, jeśli nie było odpisów.",
                kod="ksiegi.umorzenie_poczatkowe_brak",
            )
        conn.execute(
            "UPDATE srodek_trwaly SET stawka_amortyzacji_bilansowa = ?, umorzenie_bilansowe_poczatkowe = ? WHERE id = ?",
            (str(stawka), umorzenie_po, srodek_trwaly_id),
        )
        core_dziennik.zapisz(
            conn,
            operacja="ustalenie_stawki_amortyzacji_bilansowej",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed={
                "stawka_amortyzacji_bilansowa": przed,
                "umorzenie_bilansowe_poczatkowe": umorzenie_przed,
            },
            dane_po={
                "stawka_amortyzacji_bilansowa": str(stawka),
                "umorzenie_bilansowe_poczatkowe": umorzenie_po,
            },
        )


def ustaw_dane_samochodu(
    conn: sqlite3.Connection,
    *,
    srodek_trwaly_id: int,
    emisja_co2: int | None,
    naped: str,
    odpisy_ponad_limit: list[dict[str, str | int]],
    miesiace_bez_reguly: list[str],
) -> None:
    """Wpisuje składnikowi rodzaj napędu i emisję CO2 samochodu osobowego.

    Dane są wejściem człowieka: z dokumentu zakupu program ich nie zna, a limit odpisu z
    art. 16 ust. 1 pkt 4 ustawy o CIT zależy od obu. Walidację (samochód, napęd z listy,
    emisja przy spalinowym) robi usługa, która ma dostęp do słownika KŚT. Tu zapis i ślad
    w dzienniku ze stanem przed i po; odpisy już zaksięgowane zostają nietknięte.

    `odpisy_ponad_limit` to miesiące i kwoty nadwyżki, a `miesiace_bez_reguly` miesiące, za które program nie ma
    limitu; usługa policzyła je przed zapisem, dziennik zapisuje je w tej samej operacji. Ta funkcja niczego nie liczy."""
    with transakcja(conn):
        wiersz = _skladnik(conn, srodek_trwaly_id)
        przed = {
            "emisja_co2": None if wiersz["emisja_co2"] is None else str(wiersz["emisja_co2"]),
            "naped_samochodu": wiersz["naped_samochodu"],
            "samochod_osobowy": wiersz["samochod_osobowy"],
        }
        # Napęd oznacza samochód osobowy: KŚT 741 jest osobowy z samego symbolu, a KŚT 745 bez odpowiedzi albo z
        # „nieosobowy” bez odpisów dostaje odpowiedź „osobowy” wprost (usługa odmówiła, gdy były odpisy).
        conn.execute(
            "UPDATE srodek_trwaly SET emisja_co2 = ?, naped_samochodu = ?, samochod_osobowy = 1 WHERE id = ?",
            (emisja_co2, naped, srodek_trwaly_id),
        )
        core_dziennik.zapisz(
            conn,
            operacja="ustawienie_danych_samochodu",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed=przed,
            dane_po={
                "emisja_co2": None if emisja_co2 is None else str(emisja_co2),
                "naped_samochodu": naped,
                "samochod_osobowy": 1,
                "odpisy_ponad_limit": odpisy_ponad_limit,
                "miesiace_bez_reguly": miesiace_bez_reguly,
            },
        )


def rata_miesieczna(wartosc_poczatkowa: Decimal, stawka_roczna: Decimal) -> Decimal:
    """Amortyzacja liniowa: wartość początkowa razy stawka roczna, na
    dwanaście, do pełnych groszy (`ROUND_HALF_UP`).

    Zaokrąglenie jest tu na miejscu — i to jest wyjątek od zasady
    `model.na_grosze`, która ODMAWIA zamiast zaokrąglać. Różnica: tam
    kwota już istnieje i pochodzi z dokumentu, tu kwota POWSTAJE z
    dzielenia przez dwanaście, a rata jest miejscem jej powstania.
    `model` mówi o tym wprost: „Miejsce na zaokrąglenie jest tam, gdzie
    kwota POWSTAJE [...] i wołający ma je zrobić świadomie"."""
    return (wartosc_poczatkowa * stawka_roczna / Decimal("12")).quantize(
        _GROSZ, rounding=ROUND_HALF_UP
    )


def _nastepny_miesiac(rok: int, miesiac: int) -> tuple[int, int]:
    return (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)


def miesiac_pierwszej_raty(data_przyjecia: date) -> str:
    """'YYYY-MM' pierwszego miesiąca z ratą — miesiąc PO przyjęciu.

    Wspólny dla obu stawek; uzasadnienie w docstringu modułu."""
    rok, miesiac = _nastepny_miesiac(data_przyjecia.year, data_przyjecia.month)
    return f"{rok:04d}-{miesiac:02d}"


def _plan_bilansowy(
    wartosc_poczatkowa: Decimal,
    stawka_roczna: Decimal | None,
    pierwszy: str,
    zaksiegowane: Mapping[str, Decimal],
    umorzenie: Decimal | None = None,
) -> dict[str, Decimal]:
    """Miesiąc → rata bilansowa: raty już zaksięgowane z kwotą z ksiąg, a reszta
    wartości rozbłożona stawką bilansową na miesiące bez odpisu.

    Zmiana stawki nie przelicza tego, co już stoi w księgach: nowa stawka dzieli tylko
    resztę `wartość − suma zaksięgowanych`. Rata liczy się od wartości początkowej, bo tak
    stanowi stawka. Ostatnia rata jest RESZTĄ, nie pełną ratą: suma odpisów nie może
    przekroczyć wartości początkowej, bo składnik zamortyzowany ponad swoją wartość jest
    kosztem wziętym z niczego. Stawka `None` (brak polityki bilansowej) nie daje nowych rat,
    ale zaksięgowane odpisy zostają w planie: stoją w księgach niezależnie od stawki.

    `umorzenie` to kwota sprzed ksiąg: odejmuje się ją od wartości, a `pierwszy` wskazuje już pierwszy miesiąc po
    początku ksiąg, bo wcześniejsze raty są w tym umorzeniu."""
    wynik = dict(zaksiegowane)
    if stawka_roczna is None:
        return wynik
    sprzed_ksiag = _ZERO if umorzenie is None else umorzenie
    pozostalo = wartosc_poczatkowa - sprzed_ksiag - sum(zaksiegowane.values(), _ZERO)
    if pozostalo <= _ZERO:
        return wynik
    rok, miesiac = int(pierwszy[:4]), int(pierwszy[5:7])
    kwoty = [
        kwota
        for _, kwota in amortyzacja_stawki.rozklad_liniowy(
            wartosc_poczatkowa, stawka_roczna, {}, rok, miesiac, do_rozlozenia=pozostalo
        )
    ]
    # Kwoty idą na kolejne miesiące bez odpisu: zaksięgowany miesiąc nie zjada raty.
    r, m = rok, miesiac
    for kwota in kwoty:
        while f"{r:04d}-{m:02d}" in zaksiegowane:
            r, m = _nastepny_miesiac(r, m)
        wynik[f"{r:04d}-{m:02d}"] = kwota
        r, m = _nastepny_miesiac(r, m)
    return wynik


@dataclass(frozen=True)
class RataAmortyzacji:
    """Jeden miesiąc planu, w OBU wymiarach naraz.

    Dwie kwoty w jednym wierszu, a nie dwa plany obok siebie: pytanie,
    które ten plan ma obsłużyć, brzmi „o ile amortyzacja bilansowa
    rozjeżdża się z podatkową w tym miesiącu", a odpowiedź rozsypana na
    dwie listy wymagałaby zszywania po miesiącu u każdego czytelnika.
    Przy polityce (stawki równe) `roznica` jest zerem w każdym
    wierszu — i to jest wynik pomiaru, a nie założenie kodu.

    Harmonogramy bywają RÓŻNEJ DŁUGOŚCI: przy stawce bilansowej 10% i
    podatkowej 20% składnik amortyzuje się bilansowo dwa razy dłużej.
    Miesiąc, w którym jedna ze stawek już skończyła, ma po tej stronie
    zero — kwotę prawdziwą, bo raty wtedy naprawdę nie ma."""

    miesiac: str
    kwota_bilansowa: Decimal
    kwota_podatkowa: Decimal
    #: `True`, gdy odpis tego miesiąca jest już w księgach (tabela
    #: `odpis_amortyzacyjny`).
    zaksiegowany: bool
    #: Dekret, którym odpis wszedł do ksiąg rachunkowych; `None` dla rat
    #: dopiero zaplanowanych ORAZ dla odpisów podmiotu na KPiR, które
    #: wskazują wpis księgi, a nie dekret.
    dekret_id: int | None

    @property
    def roznica(self) -> Decimal:
        """Bilansowa minus podatkowa. Materiał dla ewidencji różnic przy
        CIT; tutaj wyłącznie pokazywany."""
        return self.kwota_bilansowa - self.kwota_podatkowa


def _stawki(wiersz: sqlite3.Row) -> tuple[Decimal, Decimal | None]:
    podatkowa = Decimal(str(wiersz["stawka_amortyzacji_roczna"]))
    surowa = wiersz["stawka_amortyzacji_bilansowa"]
    bilansowa = None if surowa is None else Decimal(str(surowa))
    return podatkowa, bilansowa


def plan_amortyzacji(
    conn: sqlite3.Connection, srodek_trwaly_id: int
) -> tuple[RataAmortyzacji, ...]:
    """Harmonogram odpisów składnika — bilansowy i podatkowy w jednym
    zestawieniu, z oznaczeniem, które raty są już w księgach.

    Plan jest LICZONY, nie przechowywany. Tabeli planu nie ma i to jest
    decyzja: plan wynika z wartości początkowej, dwóch stawek, metody, daty przyjęcia i
    daty zbycia oraz z kwot już zaksięgowanych odpisów (raty zaksięgowane biorą kwotę z
    ksiąg, nie z planu). Zapisany obok nich byłby drugim źródłem prawdy, które rozjeżdża
    się przy pierwszej zmianie stawki — a zmiana stawki bilansowej jest dozwolona (patrz
    `ustal_stawke_bilansowa`).

    Zbycie ucina plan na miesiącu zbycia WŁĄCZNIE — ta sama granica, co
    w torze podatkowym, i z tego samego powodu rzeczowego: składnik,
    którego w firmie nie ma, nie zużywa się dalej.
    """
    wiersz = _skladnik(conn, srodek_trwaly_id)
    wartosc = Decimal(str(wiersz["wartosc_poczatkowa"]))
    podatkowa, bilansowa = _stawki(wiersz)
    data_przyjecia = date.fromisoformat(str(wiersz["data_przyjecia"]))
    pierwszy = miesiac_pierwszej_raty(data_przyjecia)
    metoda = str(wiersz["metoda_amortyzacji"])
    # Jednorazowy odpis podatkowy nie wcześniej niż w miesiącu wprowadzenia (art. 22k ust. 8 PIT);
    # plan podatkowy liczy się tak samo jak w torze KPiR, z tą samą funkcją metod.
    pierwszy_podatkowy = (
        f"{data_przyjecia.year:04d}-{data_przyjecia.month:02d}" if metoda == "jednorazowa" else pierwszy
    )

    zaksiegowane = {
        str(w["miesiac"]): w
        for w in conn.execute(
            "SELECT miesiac, kwota, dekret_id FROM odpis_amortyzacyjny "
            "WHERE srodek_trwaly_id = ?",
            (srodek_trwaly_id,),
        ).fetchall()
    }
    # Umorzenie sprzed ksiąg zdejmuje z planu lata przed początkiem ksiąg: raty zaczynają się od pierwszego miesiąca
    # pierwszego okresu, a jeśli składnik przyjęto później, od jego pierwszej raty.
    umorzenie_sprzed = wiersz["umorzenie_bilansowe_poczatkowe"]
    pierwszy_bilansowy = pierwszy
    umorzenie: Decimal | None = None
    if umorzenie_sprzed is not None:
        umorzenie = Decimal(str(umorzenie_sprzed))
        pierwszy_okres = _pierwszy_miesiac_okresu(conn)
        if pierwszy_okres is not None:
            pierwszy_bilansowy = max(pierwszy, pierwszy_okres)
    plan_bilansowy = _plan_bilansowy(
        wartosc,
        bilansowa,
        pierwszy_bilansowy,
        {m: Decimal(str(w["kwota"])) for m, w in zaksiegowane.items()},
        umorzenie,
    )
    # Zmiana stawki na rok (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT) dotyczy wyłącznie
    # podatkowej; bilansowa stawka roku nie ma wyjątków.
    plan_podatkowy = dict(
        amortyzacja_stawki.rozklad_metody(
            metoda,
            wartosc,
            podatkowa,
            amortyzacja_stawki.stawki_roczne(conn, srodek_trwaly_id),
            int(pierwszy_podatkowy[:4]),
            int(pierwszy_podatkowy[5:7]),
            rejestr_regul.AMORT_DEGRESYWNA_WSPOLCZYNNIK_CIT,
        )
    )

    miesiace = sorted(set(plan_bilansowy) | set(plan_podatkowy))
    if wiersz["data_zbycia"]:
        miesiac_zbycia = str(wiersz["data_zbycia"])[:7]
        miesiace = [m for m in miesiace if m <= miesiac_zbycia]

    return tuple(
        RataAmortyzacji(
            miesiac=m,
            kwota_bilansowa=plan_bilansowy.get(m, _ZERO),
            kwota_podatkowa=plan_podatkowy.get(m, _ZERO),
            zaksiegowany=m in zaksiegowane,
            dekret_id=(
                None
                if m not in zaksiegowane or zaksiegowane[m]["dekret_id"] is None
                else int(zaksiegowane[m]["dekret_id"])
            ),
        )
        for m in miesiace
    )


def _ostatni_dzien(miesiac: str) -> date:
    rok, numer = int(miesiac[:4]), int(miesiac[5:7])
    nastepny_rok, nastepny = _nastepny_miesiac(rok, numer)
    return date.fromordinal(date(nastepny_rok, nastepny, 1).toordinal() - 1)


@dataclass(frozen=True)
class WynikOdpisu:
    """Co powstało z zaksięgowania jednej raty."""

    odpis_id: int
    dekret_id: int
    srodek_trwaly_id: int
    miesiac: str
    kwota: Decimal
    konto_umorzenia: str
    #: Ostrzeżenie z zapisu nkup z limitu samochodu (ustawia uslugi.ksiegi), `None`, gdy nic nie trzeba sprawdzić.
    ostrzezenie: str | None = None


def zaksieguj_odpis(
    conn: sqlite3.Connection,
    *,
    srodek_trwaly_id: int,
    miesiac: str,
    data_zaksiegowania: date | None = None,
) -> WynikOdpisu:
    """Księguje ratę amortyzacji BILANSOWEJ za `miesiac` ('YYYY-MM').

    Dekret powstaje ze schematu `amortyzacja_miesieczna` — czyli z tych
    samych danych, z których powstaje dekret faktury sprzedaży. Ten
    moduł nie zna numerów kont poza podstawieniem konta umorzeń, które
    zależy od rodzaju składnika.

    DATA OPERACJI to OSTATNI DZIEŃ miesiąca, którego rata dotyczy. Nie
    pierwszy: odpis odzwierciedla zużycie, które w tym miesiącu już
    zaszło, a dekret datowany pierwszym dniem przypisywałby okresowi
    koszt, który się jeszcze nie wydarzył. Przy racie za grudzień
    pierwszego roku obrotowego różnica przestaje być estetyczna —
    decyduje o tym, do którego okresu koszt trafi.

    Wszystko w JEDNEJ transakcji: dekret bez wiersza w
    `odpis_amortyzacyjny` byłby kosztem, którego ewidencja środków
    trwałych nie zna (wartość netto składnika wyszłaby zawyżona), a
    wiersz bez dekretu odbije się od `CHECK`-a migracji 0035.
    """
    with transakcja(conn):
        wiersz = _skladnik(conn, srodek_trwaly_id)
        _wymagaj_umorzenia(conn, wiersz)
        _, bilansowa = _stawki(wiersz)
        if bilansowa is None:
            raise KsiegiError(
                f"Składnik {srodek_trwaly_id} („{wiersz['nazwa']}”) nie ma "
                "ustalonej stawki amortyzacji bilansowej. Program nie "
                "podstawia jej ze stawki podatkowej: równość obu stawek jest "
                "polityką rachunkowości spółki, a nie regułą programu — "
                "wpisz ją poleceniem ustalenia stawki bilansowej, choćby "
                "była tą samą liczbą.", kod="ksiegi.stawka_bilansowa_nieustalona"
            )

        istniejacy = conn.execute(
            "SELECT id FROM odpis_amortyzacyjny "
            "WHERE srodek_trwaly_id = ? AND miesiac = ?",
            (srodek_trwaly_id, miesiac),
        ).fetchone()
        if istniejacy is not None:
            raise KsiegiError(
                f"Odpis składnika {srodek_trwaly_id} za {miesiac} jest już w "
                f"księgach (odpis {istniejacy['id']}). Drugi zdjąłby z "
                "wartości składnika kwotę, której zużycia w tym miesiącu nie "
                "było. Poprawkę wprowadza się stornem dekretu.", kod="ksiegi.odpis_juz_zaksiegowany"
            )

        rata = next(
            (r for r in plan_amortyzacji(conn, srodek_trwaly_id) if r.miesiac == miesiac),
            None,
        )
        if rata is None or rata.kwota_bilansowa <= _ZERO:
            plan = plan_amortyzacji(conn, srodek_trwaly_id)
            zakres = (
                f"{plan[0].miesiac} – {plan[-1].miesiac}"
                if plan
                else "brak (składnik nie ma ani jednej raty)"
            )
            raise KsiegiError(
                f"Miesiąc {miesiac} nie ma raty amortyzacji bilansowej "
                f"składnika {srodek_trwaly_id}. Plan obejmuje: {zakres}.", kod="ksiegi.odpis_poza_planem"
            )

        konto_umorzenia = KONTO_UMORZENIA[wiersz["rodzaj_skladnika"]]
        data_operacji = _ostatni_dzien(miesiac)
        wynik = dekretacja.zadekretuj(
            conn,
            wzor=dekretacja.schemat(SCHEMAT_ODPISU),
            kwoty=KwotyDokumentu(
                netto=rata.kwota_bilansowa, vat=_ZERO, brutto=rata.kwota_bilansowa
            ),
            data_operacji=data_operacji,
            data_zaksiegowania=data_operacji
            if data_zaksiegowania is None
            else data_zaksiegowania,
            opis=f"Odpis amortyzacyjny {miesiac} — {wiersz['nazwa']}",
            konta={"umorzenie": konto_umorzenia},
        )

        cur = conn.execute(
            """
            INSERT INTO odpis_amortyzacyjny (
                srodek_trwaly_id, miesiac, kwota, kpir_wpis_id, dekret_id
            ) VALUES (?, ?, ?, NULL, ?)
            """,
            (srodek_trwaly_id, miesiac, str(rata.kwota_bilansowa), wynik.dekret_id),
        )
        odpis_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="odpis_amortyzacyjny_bilansowy",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_po={
                "odpis_id": odpis_id,
                "dekret_id": wynik.dekret_id,
                "miesiac": miesiac,
                "kwota": str(rata.kwota_bilansowa),
                "konto_umorzenia": konto_umorzenia,
            },
        )

    return WynikOdpisu(
        odpis_id=odpis_id,
        dekret_id=wynik.dekret_id,
        srodek_trwaly_id=srodek_trwaly_id,
        miesiac=miesiac,
        kwota=rata.kwota_bilansowa,
        konto_umorzenia=konto_umorzenia,
    )
