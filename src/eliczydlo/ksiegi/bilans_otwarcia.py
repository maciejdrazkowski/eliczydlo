"""Bilans otwarcia spółki — pierwszy dekret, kapitał zakładowy, kapitały.

Zakres:

    Uwaga na kolejność, którą łatwo przeoczyć: **spółka zaczyna od
    bilansu otwarcia, nie od zera**. `uslugi/inicjacja.py:350-355`
    przypomina dziś o remanencie początkowym jako pozycji 1 KPiR —
    analogiczna czynność dla spółki to wprowadzenie bilansu otwarcia, i
    musi wejść do listy czynności właściciela w tym samym miejscu.

## Dekret otwarcia, nie konto techniczne

Rozstrzygnięcie: bilans otwarcia wchodzi JEDNYM dekretem, oznaczonym
`dekret.rodzaj = 'bilans_otwarcia'` (migracja 0035), i nie ma w tym
programie konta technicznego bilansu otwarcia (013 / „konto
przeciwstawne BO"). Powód jest mierzalny, nie estetyczny, i ma dwie
połowy.

**Dlaczego nie konto techniczne.** Konto przeciwstawne jest w systemach
księgowych KONIECZNE wtedy, gdy salda otwarcia wprowadza się konto po
koncie — jednostronnie; bez niego żaden taki zapis nie miałby drugiej
strony. W tym programie taki zapis nie ma jak powstać: zapis bez pary
odbija się od `trg_dekret_bilans_przy_zatwierdzeniu` (migracja 0033), a
`ksiegi.dziennik` nie ma funkcji, która księgowałaby jedną stronę.
Bilans otwarcia jest bilansem — aktywa równają się pasywom — więc dekret
z niego zbudowany jest zbilansowany sam z siebie. Konto techniczne
byłoby tu kontem, na którym po wprowadzeniu całości zostaje zero, a
które właściciel ogląda w planie kont i w każdym zestawieniu do końca
życia spółki.

**Dlaczego oznaczenie dekretu, a nie sama data.** `obroty_salda`
rozdziela bilans otwarcia od obrotów granicą okresu: BO to netto ruchów
sprzed `okres.data_od`. Dla drugiego i każdego następnego roku to
działa. Dla PIERWSZEGO okresu spółki przed granicą nie ma ani jednego
zapisu, a dekret otwarcia datowany dniem rozpoczęcia wpadłby do
OBROTÓW — zestawienie za pierwszy rok pokazywałoby kapitał zakładowy
jako obrót konta 800 i bilans otwarcia pusty. Obie liczby nieprawdziwe,
przy sumach, które nadal się domykają, więc błąd byłby cichy. Datowanie
dekretu dniem WCZEŚNIEJSZYM niż początek okresu rozwiązałoby to samo
bez nowej kolumny i zostało odrzucone: `dziennik.utworz_dekret_roboczy`
wybiera okres po dacie operacji, a dzień przed początkiem pierwszego
okresu nie należy do żadnego okresu — dekret nie miałby gdzie
zamieszkać, a `wymagaj_okres_otwarty` odmówiłby słusznie.

## Czego ten moduł NIE robi

Kapitał zapasowy, wynik roku bieżącego i wynik lat ubiegłych mają w
planie kont swoje miejsca (801, 860, 820) i wolno je wprowadzić
bilansem otwarcia jak każdą inną pozycję — ten moduł nie zna ich z
nazwy i nie musi. Czym on nie jest, to PRZEKSIĘGOWANIEM WYNIKU na
koniec roku: przeniesienie salda 860 na 820 albo 801 jest czynnością
zamknięcia roku i należy do, razem z bilansem otwarcia
drugiego okresu — który nie jest wpisem, tylko konsekwencją zamknięcia
pierwszego.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.bledy import KsiegiError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import dziennik, model, plan_kont
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.model import Strona

#: Kapitał zakładowy — konto, na którym stoi kwota z aktu
#: założycielskiego (`plan_kont_wzorcowy.csv`). Stała jest tu po to,
#: żeby wołający miał ją skąd wziąć, a nie po to, żeby ten moduł
#: sprawdzał, czy bilans otwarcia ją zawiera: spółka przejmowana z
#: zewnętrznych ksiąg wprowadza bilans otwarcia, w którym kapitał
#: zakładowy siedzi w saldzie sprzed lat, i taki bilans jest prawdziwy.
KONTO_KAPITAL_ZAKLADOWY = "800"

#: Kapitał zapasowy i konta wyniku — wymienione dla tego samego powodu
#: i z tym samym zastrzeżeniem, co wyżej.
KONTO_KAPITAL_ZAPASOWY = "801"
KONTO_ROZLICZENIE_WYNIKU = "820"
KONTO_WYNIK_FINANSOWY = "860"


@dataclass(frozen=True)
class PozycjaBilansuOtwarcia:
    """Jedna pozycja bilansu otwarcia: konto, strona, kwota.

    Świadomie ta sama treść, co `PozycjaDekretu`, a jednak osobny typ:
    pozycja bilansu otwarcia nie ma pola `opis`, bo opisem każdej z nich
    jest nazwa konta, a dekret otwarcia ma jeden opis na całość. Typ
    własny odmawia też wołającemu ustawienia opisu wiersza, którego
    potem nikt nigdzie nie zobaczy."""

    konto_numer: str
    strona: Strona
    kwota: Decimal


def dekret_otwarcia(conn: sqlite3.Connection, okres_id: int) -> sqlite3.Row | None:
    """Czynny dekret bilansu otwarcia tego okresu — albo `None`.

    „Czynny" znaczy to samo, co przy `dekretacja.dekret_dokumentu`: nie
    jest stornem i sam nie został stornowany. Oba warunki osobno, bo
    storno dziedziczy rodzaj po dekrecie pierwotnym."""
    conn.row_factory = sqlite3.Row
    return conn.execute(
        """
        SELECT * FROM dekret
         WHERE okres_id = ?
           AND rodzaj = 'bilans_otwarcia'
           AND storno_do_dekretu_id IS NULL
           AND status IN ('roboczy', 'zatwierdzony')
         ORDER BY id DESC
         LIMIT 1
        """,
        (okres_id,),
    ).fetchone()


def _wymagaj_okres_pierwszy(conn: sqlite3.Connection, okres: model.OkresObrotowy) -> None:
    wczesniejszy = conn.execute(
        "SELECT nazwa FROM okres_obrotowy WHERE data_od < ? ORDER BY data_od LIMIT 1",
        (okres.data_od.isoformat(),),
    ).fetchone()
    if wczesniejszy is None:
        return
    raise KsiegiError(
        f"Okres „{okres.nazwa}” nie jest pierwszym okresem obrotowym tego "
        f"podmiotu — wcześniejszy to „{wczesniejszy[0]}”. Bilans otwarcia "
        "wpisuje się wyłącznie do okresu pierwszego; bilans otwarcia "
        "każdego następnego jest saldem zamknięcia poprzedniego i przenosi "
        "się sam. Wpisany ręcznie zdublowałby salda, które już tam są.", kod="ksiegi.okres_nie_pierwszy"
    )


def wprowadz_bilans_otwarcia(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    pozycje: list[PozycjaBilansuOtwarcia],
    opis: str = "Bilans otwarcia",
) -> int:
    """Wprowadza bilans otwarcia jako pierwszy dekret spółki.

    Data operacji i data zaksięgowania to PIERWSZY DZIEŃ okresu — nie
    argument. Bilans otwarcia opisuje stan NA początek okresu i każda
    inna data znaczyłaby, że część okresu przebiegła bez sald, które w
    nim od początku były.

    Dekret jest zwykłym dekretem dziennika: zbilansowany (`Wn = Ma`
    sprawdzane dwa razy, jak dla każdego innego), nieodwracalny po
    zatwierdzeniu, poprawiany wyłącznie stornem. Jedyne, co go wyróżnia,
    to `rodzaj` — i jedyne, co ten rodzaj rozstrzyga, to po której
    stronie granicy okresu stoją jego kwoty w zestawieniu obrotów i
    sald.
    """
    with transakcja(conn):
        okres = model.okres_po_id(conn, okres_id)
        if okres.status == "zamkniety":
            raise KsiegiError(
                f"Okres obrotowy „{okres.nazwa}” jest zamknięty — nie da się "
                "w nim wprowadzić bilansu otwarcia.", kod="ksiegi.okres_zamkniety"
            )
        _wymagaj_okres_pierwszy(conn, okres)

        istniejacy = dekret_otwarcia(conn, okres_id)
        if istniejacy is not None:
            raise KsiegiError(
                f"Okres „{okres.nazwa}” ma już bilans otwarcia (dekret "
                f"{istniejacy['id']}, nr {istniejacy['numer']}). Drugi "
                "zaksięgowałby te same salda po raz drugi — kapitał zakładowy "
                "wyszedłby podwójny. Poprawkę wprowadza się stornem; po "
                "stornie bilans otwarcia wolno wprowadzić od nowa.", kod="ksiegi.bilans_otwarcia_juz_istnieje"
            )

        for p in pozycje:
            konto = plan_kont.wymagaj_konto_czynne(conn, p.konto_numer, okres.data_od)
            if konto.rodzaj == "wynikowe":
                raise KsiegiError(
                    f"Konto „{konto.numer}” ({konto.nazwa}) jest wynikowe. Bilans "
                    "otwarcia wpisuje stan na początek okresu, a konta wynikowe "
                    "zaczynają każdy rok od zera: ich saldo z roku poprzedniego "
                    "jest już przeniesione na konto 860 przez zamknięcie. Wpisane "
                    "tutaj wróciłoby do RZiS i dochodu CIT nowego roku jako "
                    "przychód albo koszt, którego w tym roku nie było.",
                    kod="ksiegi.bilans_otwarcia_konto_wynikowe",
                )

        return dziennik.zaksieguj(
            conn,
            data_operacji=okres.data_od,
            data_zaksiegowania=okres.data_od,
            opis=opis,
            pozycje=[
                PozycjaDekretu(
                    konto_numer=p.konto_numer,
                    strona=p.strona,
                    kwota=p.kwota,
                    opis=None,
                )
                for p in pozycje
            ],
            rodzaj="bilans_otwarcia",
        )
