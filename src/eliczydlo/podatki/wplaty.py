"""Ewidencja FAKTYCZNYCH wpłat podatków i składki zdrowotnej.

Rodzaje: składka zdrowotna, zaliczka PIT-36L, VAT (migracja 0029) i —
od migracja 0037 — zaliczka CIT. Moduł nie wie, która forma
prawna płaci który rodzaj i wiedzieć nie ma; pyta o to warstwa usług.


Powód istnienia tego modułu: do
czasu jego powstania program liczył składkę i zaliczki NALEŻNE z księgi i
traktował je jak zapłacone. Od podstawy zaliczki wolno odliczyć wyłącznie
składkę faktycznie ZAPŁACONĄ (art. 30c ust. 2 ustawy o PIT), więc przy
niezapłaconej składce i dodatnim dochodzie odliczenie było zawyżone, a
zaliczka do wpłaty zaniżona.

**Odliczenie działa kasowo.** Rozstrzyga dzień, w którym pieniądze wyszły
z rachunku (`data_wplaty`), a nie miesiąc, za który składka się należy
(`okres`). Składka za grudzień zapłacona w styczniu odlicza się w roku
NASTĘPNYM. Dlatego `suma_zaplacona_do_miesiaca` filtruje po `data_wplaty`,
a `sumy_po_okresach` (uzgodnienie „za co nie zapłacono") po `okres` — to
są dwa różne pytania i mylenie ich kosztuje pieniądze.

**Ten rejestr nie jest księgą.** Składka zdrowotna liniowca nie jest
kosztem uzyskania przychodu i nie wchodzi do KPIR; zaliczka na PIT tym
bardziej. Stąd — inaczej niż w `kpir` — wolno tu wiersz USUNĄĆ zamiast
stornować: pomyłka w kwocie przelewu jest błędem zapisu w rejestrze
pomocniczym, nie zdarzeniem gospodarczym, które trzeba zachować w
historii. Sama księga pozostaje dopisywalna.

**Program zna wyłącznie wpłaty tutaj wpisane.** Nie pobiera salda z PUE
ZUS ani stanu mikrorachunku podatkowego. Pusty rejestr znaczy „nic nie
zapłacono" i tak jest interpretowany — świadomie, bo błąd w tę stronę
(program każe zapłacić drugi raz) jest widoczny od razu, a błąd w drugą
stronę (program milcząco zaniża zaliczkę) wychodzi dopiero przy kontroli.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.podatki import profil as podatki_profil

#: Kod odmowy, gdy zaliczka CIT za miesiąc dzielący granicę okresów nie wskazuje okresu.
KOD_WPLATA_NA_GRANICY = "podatki.cit_wplata_na_granicy_okresow"

#: Składka na ubezpieczenie zdrowotne z działalności (ZUS, rachunek
#: składkowy). Jedyna składka, jaką działalność płaci przy zbiegu tytułów z
#: umową o pracę (kod 05 10), jedynym przypadku, który program liczy.
RODZAJ_SKLADKA_ZDROWOTNA = "skladka_zdrowotna"

#: Zaliczka na podatek dochodowy PIT-36L (mikrorachunek podatkowy).
RODZAJ_ZALICZKA_PIT = "zaliczka_pit"

#: VAT z deklaracji JPK_V7M (mikrorachunek podatkowy) — migracja
#: 0029. Do tej migracji CHECK tabeli `wplata` tej wartości nie
#: dopuszczał; program NIE odczytuje stąd kwoty należnego VAT (to robi
#: `jpk.dane.zbierz`, patrz `uslugi/rozliczenie.py`) — ten rodzaj wyłącznie pozwala
#: zaewidencjonować FAKT wpłaty.
RODZAJ_VAT = "vat"

#: Zaliczka na podatek dochodowy od osób prawnych (mikrorachunek
# podatkowy) — migracja 0037. `[WIEDZA]` mikrorachunek
#: podatkowy obsługuje także CIT, więc rachunek docelowy jest ten sam,
#: co dla zaliczki PIT; różny jest podatnik i symbol formularza.
#:
#: Ten rodzaj płaci WYŁĄCZNIE spółka, ale ten moduł o formach prawnych
#: nie wie i wiedzieć nie ma — rozgałęzienie mieszka w warstwie usług
#: Tabela `wplata` jest jedna dla obu
#: torów, tak jak jeden jest `RODZAJ_VAT`, który płacą obie formy.
#:
#: Ta sama zasada obowiązuje tu, co dla
#: PIT: PUSTY REJESTR ZNACZY „NIE ZAPŁACONO". Program nie pobiera
#: stanu mikrorachunku i nie zgaduje, że zaliczkę zapłacono w terminie.
RODZAJ_ZALICZKA_CIT = "zaliczka_cit"

#: Składki płatnika z deklaracji DRA (IX.02: ubezpieczonych, płatnika, zdrowotna,
#: FP, FS, FGŚP) wpłacone na rachunek składkowy ZUS — migracja 0084. Okres to
#: miesiąc DRA (miesiąc wypłaty listy), nie miesiąc należności.
RODZAJ_SKLADKI_ZUS_PLATNIKA = "skladki_zus_platnika"

#: Zaliczka na PIT-4 płatnika (mikrorachunek podatkowy) — migracja 0084. Sam
#: zapis wpłaty; rozliczenie zaliczek płatnika jest w osobnym etapie.
RODZAJ_ZALICZKA_PIT4 = "zaliczka_pit4"

#: Zryczałtowany podatek od zleceń 12 % (wiersz 6 PIT-8AR, art. 30 ust. 1 pkt 5a i art. 42 ust. 1 ustawy
#: o PIT) na mikrorachunek podatkowy — migracja 0284. Osobne zobowiązanie, nie składnik PIT-4. Okres to
#: miesiąc wypłaty, jak przy zaliczce PIT-4.
RODZAJ_ZALICZKA_PIT8AR = "zaliczka_pit8ar"

#: Dopłata z zeznania rocznego (PIT-36L, PIT-36 albo PIT-28, zależnie od formy)
#: na mikrorachunek (migracja 0112). Okres to rok zeznania zapisany jako
#: `RRRR-12`: ewidencja liczy okresy po miesiącach, a dopłata nie należy do
#: żadnego miesiąca.
RODZAJ_DOPLATA_Z_ZEZNANIA = "doplata_z_zeznania"
#: Składki na ubezpieczenie społeczne właściciela JDG (emerytalne, rentowe,
#: chorobowe, wypadkowe) wpłacone na rachunek składkowy ZUS. Odliczenie w
#: zeznaniu rocznym działa kasowo (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT),
#: więc liczy się dzień wpłaty; okres to miesiąc, za który składka się należy.
#: Migracja 0135.
RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA = "skladki_spoleczne_wlasciciela"
#: Zaliczka na podatek ryczałtowy (art. 21 ust. 1 i 1a ustawy o zryczałtowanym podatku dochodowym),
#: wpłacona na mikrorachunek. Okres to miesiąc, za który zaliczka się należy: wpłata kwartalna to jeden
#: wpis na dowolny miesiąc kwartału, a PIT-28 sumuje kwartał do poz. 241, 244, 247 i 250. Migracja 0252.
RODZAJ_ZALICZKA_RYCZALTU = "zaliczka_ryczaltu"
#: Odsetki za zwłokę od zaliczek PIT niezapłaconych w terminie, wpłacone po złożeniu zeznania (art. 53a OP, art. 55 § 1 OP).
#: Nie wchodzą ani do zeznania (`_zeznanie_obejmujace_wplate` ich nie liczy), ani do sumy zaliczek PIT, bo są odsetkami, nie podatkiem.
#: Okres to rok zaliczek, zapisany jako `RRRR-12`, tak jak dopłata: odsetki nie należą do miesiąca.
RODZAJ_ODSETKI_ZALICZEK_PIT = "odsetki_zaliczek_pit"
#: Dopłata CIT-8 za rok obrotowy po terminie CIT-8 (art. 27 ust. 1 i art. 53a OP). Okres to miesiąc końca okresu,
#: bo zobowiązanie jest roczne, a wpłata idzie na mikrorachunek.
RODZAJ_DOPLATA_CIT8 = "doplata_cit8"
#: Odsetki od zaliczek CIT wpłacane po złożeniu CIT-8 (art. 53a OP). Nie wchodzą do zaliczek miesiąca.
RODZAJ_ODSETKI_ZALICZEK_CIT = "odsetki_zaliczek_cit"

RODZAJE = (
    RODZAJ_SKLADKA_ZDROWOTNA,
    RODZAJ_ZALICZKA_PIT,
    RODZAJ_VAT,
    RODZAJ_ZALICZKA_CIT,
    RODZAJ_SKLADKI_ZUS_PLATNIKA,
    RODZAJ_ZALICZKA_PIT4,
    RODZAJ_ZALICZKA_PIT8AR,
    RODZAJ_DOPLATA_Z_ZEZNANIA,
    RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
    RODZAJ_ZALICZKA_RYCZALTU,
    RODZAJ_ODSETKI_ZALICZEK_PIT,
    RODZAJ_DOPLATA_CIT8,
    RODZAJ_ODSETKI_ZALICZEK_CIT,
)

#: Rodzaje należące do TORU PIT — czyli te, o które w ogóle może
#: zapytać ekran i wyliczenie podatku dochodowego osoby fizycznej.
#: VAT jest w obu torach, bo płacą go obie formy prawne.
#:
#: To NIE JEST podział po formie prawnej i ten moduł o formach prawnych
#: nie wie: zaliczka PIT-36L jest pojęciem podatku dochodowego OSOBY
#: FIZYCZNEJ, a zaliczka CIT — osoby prawnej, niezależnie od tego, kto
#: akurat prowadzi którą księgę. `RODZAJE` (komplet) zostaje jedynym
#: zbiorem, którym waliduje się ZAPIS: tabela `wplata` jest jedna i
#: przyjmuje każdy rodzaj, a zawężenie dotyczy wyłącznie tego, co dany
#: ekran POKAZUJE.
#: Dopłata z zeznania do tego toru nie należy: tor składa zobowiązania MIESIĄCA
#: (krok 6 czeka na każdy rodzaj z toru w okresie), a dopłata ma okres roczny.
RODZAJE_TORU_PIT = (RODZAJ_SKLADKA_ZDROWOTNA, RODZAJ_ZALICZKA_PIT, RODZAJ_VAT)

#: Tor miesiąca na ryczałcie: zaliczkę płaci `zaliczka_ryczaltu` (PPE, art. 21 ust. 1), a nie
#: `zaliczka_pit` (PIT-36L). Składka zdrowotna i VAT są te same co w torze PIT.
RODZAJE_TORU_RYCZALT = (RODZAJ_SKLADKA_ZDROWOTNA, RODZAJ_ZALICZKA_RYCZALTU, RODZAJ_VAT)

#: To samo dla toru CIT. Składki zdrowotnej przedsiębiorcy tu nie ma —
#: spółka jej nie płaci, płaci ją osoba fizyczna prowadząca działalność.
RODZAJE_TORU_CIT = (RODZAJ_VAT, RODZAJ_ZALICZKA_CIT)

#: Rodzaje, które ekran „Podatki” pokazuje w wyborze wpłaty i zlicza w ewidencji
#: roku. Składki społeczne właściciela nie wchodzą do `RODZAJE_TORU_PIT`, bo
#: ten zbiór to krok zaliczki każdego miesiąca: przy zbiegu z etatem składki
#: są zerowe i krok nie może na nie czekać.
RODZAJE_EWIDENCJI_PIT = RODZAJE_TORU_PIT + (RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,)

#: Nazwy pod odbiorcę w oknie i w wydruku — GUI nie ma tłumaczyć kodów
#: technicznych na polszczyznę własnym słownikiem.
NAZWY_RODZAJOW = {
    RODZAJ_SKLADKA_ZDROWOTNA: "składka zdrowotna (ZUS)",
    RODZAJ_ZALICZKA_PIT: "zaliczka PIT-36L (mikrorachunek)",
    RODZAJ_VAT: "VAT (JPK_V7M, mikrorachunek)",
    RODZAJ_ZALICZKA_CIT: "zaliczka CIT (mikrorachunek)",
    RODZAJ_SKLADKI_ZUS_PLATNIKA: "składki ZUS płatnika (DRA, rachunek składkowy)",
    RODZAJ_ZALICZKA_PIT4: "zaliczka PIT-4 (mikrorachunek)",
    RODZAJ_ZALICZKA_RYCZALTU: "zaliczka ryczałtu (mikrorachunek)",
    RODZAJ_ZALICZKA_PIT8AR: "zryczałtowany podatek z zleceń 12 %, PIT-8AR (mikrorachunek)",
    RODZAJ_DOPLATA_Z_ZEZNANIA: "dopłata z zeznania (mikrorachunek)",
    RODZAJ_ODSETKI_ZALICZEK_PIT: "odsetki od zaliczek PIT po zeznaniu (mikrorachunek)",
    RODZAJ_DOPLATA_CIT8: "dopłata CIT-8 (mikrorachunek)",
    RODZAJ_ODSETKI_ZALICZEK_CIT: "odsetki od zaliczek CIT po CIT-8 (mikrorachunek)",
    RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA: "składki społeczne właściciela (ZUS, rachunek składkowy)",
}


@dataclass(frozen=True)
class Wplata:
    id: int
    rodzaj: str
    #: Dzień obciążenia rachunku — rozstrzyga o roku odliczenia.
    data_wplaty: date
    #: Miesiąc 'YYYY-MM', ZA KTÓRY zapłacono — rozstrzyga o tym, czy
    #: któryś okres jest nieopłacony. To NIE jest to samo co rok
    #: `data_wplaty`.
    okres: str
    kwota: Decimal
    uwagi: str | None
    #: Wiersz `dokument` z kopią potwierdzenia przelewu (migracja 0045);
    #: `None` — wpłata wpisana bez pliku.
    dokument_id: int | None = None
    #: Wiązanie z księgami (migracja 0112): dekret zapłaty składek spółki albo wpis KPiR
    #: kol. 15 JDG. Wpłata z któymkolwiek z nich jest zaksięgowana i nie wolno jej usunąć.
    dekret_id: int | None = None
    kpir_wpis_id: int | None = None
    #: Okres obrotowy wskazany przez właściciela (migracja 0287). Tylko zaliczka CIT za
    #: miesiąc dzielący granicę okresów; `None` znaczy, że okres ustala program z miesiąca.
    okres_obrotowy_id: int | None = None

    @property
    def rodzaj_nazwa(self) -> str:
        return NAZWY_RODZAJOW[self.rodzaj]


def _sprawdz_rodzaj(rodzaj: str) -> None:
    if not rodzaj:
        raise NieprawidloweDaneError(
            "Nie wybrano rodzaju wpłaty. Wybierz jeden z: " + ", ".join(RODZAJE) + ".",
            kod="podatki.wplata_bez_rodzaju",
        )
    if rodzaj not in RODZAJE:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj wpłaty „{rodzaj}”. Dopuszczalne: "
            + ", ".join(RODZAJE)
            + ".", kod="podatki.wplata"
        )


def _sprawdz_okres_zaliczki_cit(
    conn: sqlite3.Connection, *, miesiac: str, okres_obrotowy_id: int | None
) -> None:
    """Wpłata zaliczki CIT za `miesiac` musi wskazać okres, gdy miesiąc dzieli granicę okresów.

    Bez wskazania przy takim miesiącu program nie wie, który okres ją rozlicza, więc odmawia
    zamiast liczyć ją w obu. Wskazany okres musi mieć dzień w tym miesiącu."""
    okresy = ksiegi_model.okresy_miesiaca(conn, miesiac)
    opis = " albo ".join(f"nr {o.id} („{o.nazwa}”)" for o in okresy)
    if okres_obrotowy_id is None:
        if len(okresy) >= 2:
            raise NieprawidloweDaneError(
                f"Miesiąc {miesiac} dzieli granicę okresów obrotowych: {opis}. Wpłata CIT za ten "
                "miesiąc musi wskazać okres, którego dotyczy, bo program nie zgaduje i nie liczy "
                "jej w obu. CO ZROBIĆ: zapisz ją z `--okres-obrotowy N`, gdzie N to numer okresu, "
                "którego dotyczy.",
                kod=KOD_WPLATA_NA_GRANICY,
            )
        return
    if okres_obrotowy_id not in {o.id for o in okresy}:
        raise NieprawidloweDaneError(
            f"Okres obrotowy nr {okres_obrotowy_id} nie ma dnia w miesiącu {miesiac}. "
            + (
                f"Miesiąc obejmują okresy: {opis}."
                if okresy
                else "Miesiąc nie należy do żadnego okresu obrotowego."
            ),
            kod="podatki.cit_okres_nie_dotyczy_miesiaca",
        )


def sprawdz_okres(okres: str) -> None:
    """Okres wpłaty to miesiąc `RRRR-MM`. Wołany też przed bramką zeznania, która
    wyciąga z niego rok, więc format sprawdza się przed każdym dalszym odczytem."""
    czesci = okres.split("-")
    if len(czesci) != 2 or len(czesci[0]) != 4 or len(czesci[1]) != 2:
        raise NieprawidloweDaneError(
            f"Okres „{okres}” ma zły format. Wpisz miesiąc jako RRRR-MM, np. 2026-07.", kod="podatki.wplata"
        )
    try:
        rok, miesiac = int(czesci[0]), int(czesci[1])
    except ValueError:
        raise NieprawidloweDaneError(
            f"Okres „{okres}” ma zły format. Wpisz miesiąc jako RRRR-MM, np. 2026-07.", kod="podatki.wplata"
        )
    if not 1 <= miesiac <= 12:
        raise NieprawidloweDaneError(
            f"Okres „{okres}” wskazuje miesiąc {miesiac} — musi być od 01 do 12.", kod="podatki.wplata"
        )
    if rok < 2000:
        raise NieprawidloweDaneError(f"Okres „{okres}” wskazuje rok sprzed 2000.", kod="podatki.wplata")


def parsuj_date_wplaty(tekst: str) -> date:
    """Napis z okna/wiersza poleceń na `date`, z komunikatem pod odbiorcę.

    `date.fromisoformat` rzuca `ValueError: Invalid isoformat string` —
    komunikat pod programistę, nie pod właściciela firmy wpisującego datę
    przelewu. Granica cienkiego klienta przebiega tu tak samo jak w
    `core.kwoty.parsuj_kwote`: okno podaje napis i dostaje gotowy typ."""
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą. Wpisz dzień przelewu jako "
            "RRRR-MM-DD, np. 2026-08-20.", kod="podatki.wplata"
        )


def zapisz(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data_wplaty: date,
    okres: str,
    kwota: Decimal,
    uwagi: str | None = None,
    dokument_id: int | None = None,
    dekret_id: int | None = None,
    kpir_wpis_id: int | None = None,
    okres_obrotowy_id: int | None = None,
) -> int:
    """Zapisuje jedną wpłatę i zwraca jej `id`. `dekret_id` wiąże wpłatę z dekretem
    zapłaty (spółka), `kpir_wpis_id` z wpisem kol. 15 (JDG); migracja 0084 nie pozwala
    na oba naraz.

    `okres_obrotowy_id` wskazuje okres, którego dotyczy zaliczka CIT. Przy miesiącu dzielącym
    granicę okresów jest wymagany (`_sprawdz_okres_zaliczki_cit`); poza granicą program ustala
    okres sam, więc wtedy wolno go nie podać.

    Kwota musi być dodatnia. Zwrot nadpłaty z ZUS albo z urzędu NIE jest
    wpłatą ujemną — gdyby kiedyś trzeba go było ewidencjonować, będzie to
    osobny rodzaj z własną regułą, a nie minus w tej kolumnie, bo ujemna
    „wpłata” cicho weszłaby do odliczenia i je zaniżyła."""
    _sprawdz_rodzaj(rodzaj)
    sprawdz_okres(okres)
    if rodzaj == RODZAJ_ODSETKI_ZALICZEK_PIT and okres[5:] != "12":
        raise NieprawidloweDaneError(
            f"Odsetki od zaliczek PIT dotyczą roku, więc okres zapisuje się jako RRRR-12, podano „{okres}”.",
            kod="podatki.wplata_odsetki_okres",
        )
    if rodzaj == RODZAJ_DOPLATA_Z_ZEZNANIA and okres[5:] != "12":
        raise NieprawidloweDaneError(
            f"Dopłata z zeznania dotyczy roku, więc okres zapisuje się jako RRRR-12, "
            f"podano „{okres}”.",
            kod="podatki.wplata",
        )
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Kwota wpłaty musi być dodatnia, podano {kwota} zł.", kod="podatki.wplata"
        )
    if rodzaj == RODZAJ_ZALICZKA_CIT:
        _sprawdz_okres_zaliczki_cit(conn, miesiac=okres, okres_obrotowy_id=okres_obrotowy_id)
    elif okres_obrotowy_id is not None:
        raise NieprawidloweDaneError(
            f"Okres obrotowy wskazuje się tylko przy zaliczce CIT, a wpłata to "
            f"{NAZWY_RODZAJOW[rodzaj]}.",
            kod="podatki.wplata_okres_obrotowy",
        )

    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, uwagi, dokument_id, dekret_id, "
            "kpir_wpis_id, okres_obrotowy_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rodzaj,
                data_wplaty.isoformat(),
                okres,
                str(kwota),
                uwagi,
                dokument_id,
                dekret_id,
                kpir_wpis_id,
                okres_obrotowy_id,
            ),
        )
        id_nowej = wymagany_lastrowid(kursor)
    return id_nowej


def usun(conn: sqlite3.Connection, id_wplaty: int) -> None:
    """Usuwa wpis z rejestru wpłat — patrz docstring modułu: to rejestr
    pomocniczy, nie księga. Brak wiersza o tym `id` jest błędem, nie
    cichym powodzeniem: inaczej literówka w numerze wyglądałaby jak
    udane usunięcie i użytkownik zostałby z niepoprawionym wpisem.

    Sprawdzenie `rowcount` jest wewnątrz transakcji, bo pyta o stan bazy:
    czy wiersz o tym `id` w ogóle istniał. Wyjątek podniesiony w bloku
    wycofuje operację — dokładnie to, co robił tu wcześniej jawny
    `conn.rollback`."""
    with transakcja(conn):
        kursor = conn.execute("DELETE FROM wplata WHERE id = ?", (id_wplaty,))
        if kursor.rowcount == 0:
            raise NieprawidloweDaneError(
                f"Nie ma wpłaty o numerze {id_wplaty} — nic nie usunięto.", kod="podatki.wplata"
            )


def zmien_rodzaj(conn: sqlite3.Connection, id_wplaty: int, rodzaj: str) -> None:
    """Zmienia tylko rodzaj wpisu (przeklasyfikowanie). Kwota, data, okres i dokument zostają.
    Brak wiersza to błąd, jak przy `usun`."""
    _sprawdz_rodzaj(rodzaj)
    with transakcja(conn):
        kursor = conn.execute("UPDATE wplata SET rodzaj = ? WHERE id = ?", (rodzaj, id_wplaty))
        if kursor.rowcount == 0:
            raise NieprawidloweDaneError(
                f"Nie ma wpłaty o numerze {id_wplaty} — nic nie zmieniono.", kod="podatki.wplata"
            )


def _z_wiersza(r) -> Wplata:
    return Wplata(
        id=int(r[0]),
        rodzaj=r[1],
        data_wplaty=date.fromisoformat(r[2]),
        okres=r[3],
        kwota=Decimal(r[4]),
        uwagi=r[5],
        dokument_id=None if r[6] is None else int(r[6]),
        dekret_id=None if r[7] is None else int(r[7]),
        kpir_wpis_id=None if r[8] is None else int(r[8]),
        okres_obrotowy_id=None if r[9] is None else int(r[9]),
    )


def lista(
    conn: sqlite3.Connection,
    *,
    rodzaj: str | None = None,
    rok: int | None = None,
) -> list[Wplata]:
    """Wpłaty posortowane chronologicznie po dacie wpłaty.

    `rok`, jeśli podany, filtruje po ROKU WPŁATY (`data_wplaty`), nie po
    roku okresu — bo tak samo filtruje odliczenie i lista ma pokazywać
    dokładnie to, co weszło do wyliczenia."""
    warunki = []
    parametry: list[object] = []
    if rodzaj is not None:
        _sprawdz_rodzaj(rodzaj)
        warunki.append("rodzaj = ?")
        parametry.append(rodzaj)
    if rok is not None:
        warunki.append("data_wplaty >= ? AND data_wplaty <= ?")
        parametry.extend([f"{rok:04d}-01-01", f"{rok:04d}-12-31"])

    sql = (
        "SELECT id, rodzaj, data_wplaty, okres, kwota, uwagi, dokument_id, dekret_id, kpir_wpis_id, okres_obrotowy_id "
        "FROM wplata"
    )
    if warunki:
        sql += " WHERE " + " AND ".join(warunki)
    sql += " ORDER BY data_wplaty, id"

    return [_z_wiersza(r) for r in conn.execute(sql, parametry).fetchall()]


def _ostatni_dzien_miesiaca(miesiac: str) -> str:
    rok, mies = (int(x) for x in miesiac.split("-"))
    if mies == 12:
        nastepny = date(rok + 1, 1, 1)
    else:
        nastepny = date(rok, mies + 1, 1)
    return (nastepny - date.resolution).isoformat()


def _forma_okresu(conn: sqlite3.Connection, okres: str) -> str:
    """Forma opodatkowania okresu: z profilu obowiązującego pierwszego dnia `okres`. Okres bez
    profilu odmawia: bez formy nie wiadomo, czy wpłata wchodzi do odliczenia. Składka zdrowotna
    liniowca odlicza się na podstawie art. 30c ust. 2 ustawy o PIT, a ryczałtowca na podstawie art. 11
    ust. 1a ustawy o zryczałtowanym podatku dochodowym.

    Miesiąc startu działalności: profil zaczyna się w jego trakcie, więc pierwszego dnia go nie ma.
    Forma tego miesiąca to forma działalności od startu, czyli ta z ostatniego dnia miesiąca."""
    rok, mies = (int(x) for x in okres.split("-"))
    try:
        return podatki_profil.obowiazujacy(conn, date(rok, mies, 1)).forma_opodatkowania
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        pierwszy_bez_profilu = blad
    try:
        ostatni = date.fromisoformat(_ostatni_dzien_miesiaca(okres))
        return podatki_profil.obowiazujacy(conn, ostatni).forma_opodatkowania
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        raise PodatkiError(
            f"Wpłata składki za okres {okres} nie ma profilu ani na pierwszy, ani na ostatni dzień tego okresu, "
            "więc nie wiadomo, czy wchodzi do odliczenia tej formy. Odliczenie liniowca to art. 30c ust. 2 "
            "ustawy o PIT, ryczałtowca art. 11 ust. 1a ustawy o zryczałtowanym podatku. " f"{pierwszy_bez_profilu}",
            kod="podatki.brak_profilu",
        ) from blad


def suma_zaplacona_do_miesiaca(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int, do_miesiaca: str, forma: str | None = None
) -> Decimal:
    """Suma wpłat danego rodzaju, których DZIEŃ WPŁATY mieści się w roku
    `rok` i nie jest późniejszy niż ostatni dzień `do_miesiaca`.

    To jest wielkość, która wchodzi do odliczenia (art. 30c ust. 2 ustawy
    o PIT — składka zapłacona w roku podatkowym) i do rozliczenia zaliczek.
    Filtr po roku jest tu istotny, nie kosmetyczny: składka za grudzień
    zapłacona w styczniu należy do odliczenia roku NASTĘPNEGO, a nie tego,
    którego okresu dotyczy.

    `do_miesiaca` bywa spoza `rok` (np. wyliczenie za 2026-08 z wpłatami
    filtrowanymi do roku 2026) — granica roku i tak przycina wynik, więc
    późniejszy `do_miesiaca` nie wciągnie wpłat z następnego roku.

    `forma` (`liniowy`, `skala` albo `ryczalt`) zostawia tylko wpłaty za okresy, których pierwszy
    dzień ma profil tej formy. Składka za okres na innej formie nie należy do odliczenia tej formy:
    składka za grudzień zapłacona w styczniu liczy się do ryczałtu roku tylko wtedy, gdy grudzień
    był na ryczałcie. Okres bez profilu odmawia (`podatki.brak_profilu`)."""
    _sprawdz_rodzaj(rodzaj)
    sprawdz_okres(do_miesiaca)
    if forma is not None and forma not in podatki_profil.FORMY_OPODATKOWANIA:
        raise NieprawidloweDaneError(
            f"Forma „{forma}” nie istnieje. Dopuszczalne: "
            + ", ".join(podatki_profil.FORMY_OPODATKOWANIA) + ".",
            kod="podatki.wplata_forma",
        )
    granica_gorna = min(_ostatni_dzien_miesiaca(do_miesiaca), f"{rok:04d}-12-31")
    rows = conn.execute(
        "SELECT okres, kwota FROM wplata "
        "WHERE rodzaj = ? AND data_wplaty >= ? AND data_wplaty <= ?",
        (rodzaj, f"{rok:04d}-01-01", granica_gorna),
    ).fetchall()
    if forma is not None:
        rows = [r for r in rows if _forma_okresu(conn, r[0]) == forma]
    return sum((Decimal(r[1]) for r in rows), Decimal("0"))


def ostatni_miesiac_wplat(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int, do_miesiaca: str, forma: str | None = None
) -> int:
    """Numer ostatniego miesiąca roku, w którym wpłata tego rodzaju ma DZIEŃ WPŁATY nie
    późniejszy niż `do_miesiaca` (0, gdy takiej wpłaty nie ma). Ta sama granica i ten sam
    filtr `forma` co w `suma_zaplacona_do_miesiaca`: ten miesiąc liczy się do zużycia jako wpisany."""
    _sprawdz_rodzaj(rodzaj)
    sprawdz_okres(do_miesiaca)
    granica_gorna = min(_ostatni_dzien_miesiaca(do_miesiaca), f"{rok:04d}-12-31")
    rows = conn.execute(
        "SELECT okres, data_wplaty FROM wplata "
        "WHERE rodzaj = ? AND data_wplaty >= ? AND data_wplaty <= ?",
        (rodzaj, f"{rok:04d}-01-01", granica_gorna),
    ).fetchall()
    if forma is not None:
        rows = [r for r in rows if _forma_okresu(conn, r[0]) == forma]
    dni = [r[1] for r in rows]
    return int(max(dni)[5:7]) if dni else 0


def sumy_po_okresach(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int
) -> dict[str, Decimal]:
    """Ile zapłacono ZA każdy miesiąc roku `rok` — klucz to `okres`, nie
    miesiąc wpłaty. Do uzgodnienia „za które miesiące nie zapłacono";
    NIE do odliczenia (do tego służy `suma_zaplacona_do_miesiaca`)."""
    _sprawdz_rodzaj(rodzaj)
    rows = conn.execute(
        "SELECT okres, kwota FROM wplata WHERE rodzaj = ? AND okres LIKE ? ORDER BY okres",
        (rodzaj, f"{rok:04d}-%"),
    ).fetchall()
    wynik: dict[str, Decimal] = {}
    for okres, kwota in rows:
        wynik[okres] = wynik.get(okres, Decimal("0")) + Decimal(kwota)
    return wynik


def okresy_z_wplata(
    conn: sqlite3.Connection, *, rodzaje: tuple[str, ...], od: str, do: str | None
) -> frozenset[str]:
    """Miesiące (`RRRR-MM`) z przedziału od `od` do `do` włącznie (`do=None` bez końca), za które
    jest jakakolwiek wpłata jednego z `rodzaje`. Pytanie brzmi, czy za miesiąc coś już zapłacono,
    więc kwota nie ma znaczenia."""
    wynik: set[str] = set()
    for rodzaj in rodzaje:
        _sprawdz_rodzaj(rodzaj)
        granica = "" if do is None else " AND okres <= ?"
        parametry = (rodzaj, od) if do is None else (rodzaj, od, do)
        wiersze = conn.execute(
            f"SELECT DISTINCT okres FROM wplata WHERE rodzaj = ? AND okres >= ?{granica}",
            parametry,
        ).fetchall()
        wynik.update(w[0] for w in wiersze)
    return frozenset(wynik)


def sumy_za_okresy_wplaconych_w_roku(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int
) -> dict[str, Decimal]:
    """Ile z wpłat danego rodzaju, których DZIEŃ WPŁATY mieści się w roku `rok`,
    poszło ZA każdy okres (klucz to `okres`). To jest wejście odliczenia kasowego:
    wpłata za grudzień zrobiona w styczniu wchodzi do roku wpłaty, nie okresu."""
    return sumy_za_okresy_zaplaconych_do_miesiaca(
        conn, rodzaj=rodzaj, rok=rok, do_miesiaca=f"{rok:04d}-12"
    )


def sumy_za_okresy_wplaconych_przed_rokiem(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int
) -> dict[str, Decimal]:
    """Ile z wpłat danego rodzaju, których DZIEŃ WPŁATY jest przed 1 stycznia `rok`, poszło ZA każdy okres.
    Tę kwotę odliczyły już lata wcześniejsze, więc drugi raz nie wchodzi do odliczenia roku `rok`."""
    _sprawdz_rodzaj(rodzaj)
    rows = conn.execute(
        "SELECT okres, kwota FROM wplata WHERE rodzaj = ? AND data_wplaty < ? ORDER BY okres",
        (rodzaj, f"{rok:04d}-01-01"),
    ).fetchall()
    wynik: dict[str, Decimal] = {}
    for okres, kwota in rows:
        wynik[okres] = wynik.get(okres, Decimal("0")) + Decimal(kwota)
    return wynik


def sumy_za_okresy_zaplaconych_do_miesiaca(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int, do_miesiaca: str
) -> dict[str, Decimal]:
    """Jak `sumy_za_okresy_wplaconych_w_roku`, tylko wpłaty z DNIEM WPŁATY nie późniejszym niż
    ostatni dzień `do_miesiaca` (ta sama granica co w `suma_zaplacona_do_miesiaca`)."""
    _sprawdz_rodzaj(rodzaj)
    sprawdz_okres(do_miesiaca)
    granica_gorna = min(_ostatni_dzien_miesiaca(do_miesiaca), f"{rok:04d}-12-31")
    rows = conn.execute(
        "SELECT okres, kwota FROM wplata "
        "WHERE rodzaj = ? AND data_wplaty >= ? AND data_wplaty <= ? ORDER BY okres",
        (rodzaj, f"{rok:04d}-01-01", granica_gorna),
    ).fetchall()
    wynik: dict[str, Decimal] = {}
    for okres, kwota in rows:
        wynik[okres] = wynik.get(okres, Decimal("0")) + Decimal(kwota)
    return wynik


def suma_zaplacona_za_okresy_do(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    rok: int,
    do_miesiaca: str,
    do_dnia: date | None = None,
    forma: str | None = None,
    od_miesiaca: str | None = None,
    okres_obrotowy_id: int | None = None,
) -> Decimal:
    """Suma wpłat ZA okresy od stycznia `rok` do `do_miesiaca` włącznie —
    niezależnie od tego, kiedy pieniądze wyszły z rachunku.

    `od_miesiaca` (RRRR-MM) zastępuje styczeń `rok` jako początek, gdy okres
    rozliczeniowy nie zaczyna się w styczniu (rok obrotowy spółki). Wtedy
    `rok` jest tylko domyślnym początkiem i nic więcej nie wnosi.

    To NIE jest zamiennik `suma_zaplacona_do_miesiaca`, tylko odpowiedź na
    inne pytanie. Dwie reguły obowiązują naraz i mylenie ich kosztuje
    pieniądze:

    * **Odliczenie składki zdrowotnej działa KASOWO** (art. 30c ust. 2
      ustawy o PIT — składka zapłacona w roku podatkowym). Składka za
      grudzień zapłacona w styczniu odlicza się w roku NASTĘPNYM. Do tego
      służy `suma_zaplacona_do_miesiaca`, filtrująca po `data_wplaty`.
    * **Rozliczenie zaliczek działa PER OKRES.** Zaliczka za grudzień jest
      płatna do 20 stycznia roku następnego i mimo to należy do rozliczenia
      roku, którego dotyczy — inaczej każde zeznanie roczne pokazywałoby
      jedenaście zaliczek zamiast dwunastu. Do tego służy ta funkcja.

    Ta sama funkcja odpowiada też na pytanie „za które miesiące jeszcze nie
    zapłacono" dla składki zdrowotnej — bo to również pytanie o okres, nie
    o dzień przelewu.

    `do_dnia` (opcjonalnie) zawęża do wpłat z datą nie późniejszą niż ten
    dzień (włącznie): „ile było wpłacone na dzień terminu” — obowiązek
    ustala się na dzień terminu, a wpłata po terminie go nie cofa. Bez
    `do_dnia` liczą się wszystkie wpłaty ZA te okresy.

    `okres_obrotowy_id` (tylko zaliczka CIT) liczy wpłaty wskazane temu okresowi oraz te bez
    wskazania, których miesiąc leży w całości w jednym okresie. Wpłata wskazana innemu okresowi
    się nie liczy, więc miesiąc graniczny nie wchodzi do obu okresów naraz."""
    _sprawdz_rodzaj(rodzaj)
    sprawdz_okres(do_miesiaca)
    if forma is not None and forma not in podatki_profil.FORMY_OPODATKOWANIA:
        raise NieprawidloweDaneError(
            f"Forma „{forma}” nie istnieje. Dopuszczalne: "
            + ", ".join(podatki_profil.FORMY_OPODATKOWANIA) + ".",
            kod="podatki.wplata_forma",
        )
    poczatek = f"{rok:04d}-01" if od_miesiaca is None else od_miesiaca
    if od_miesiaca is not None:
        sprawdz_okres(od_miesiaca)
    zapytanie = "SELECT okres, kwota FROM wplata WHERE rodzaj = ? AND okres >= ? AND okres <= ?"
    parametry: list[object] = [rodzaj, poczatek, do_miesiaca]
    if do_dnia is not None:
        zapytanie += " AND data_wplaty <= ?"
        parametry.append(do_dnia.isoformat())
    if okres_obrotowy_id is not None:
        zapytanie += " AND (okres_obrotowy_id IS NULL OR okres_obrotowy_id = ?)"
        parametry.append(okres_obrotowy_id)
    rows = conn.execute(zapytanie, parametry).fetchall()
    if forma is not None:
        rows = [r for r in rows if _forma_okresu(conn, r[0]) == forma]
    return sum((Decimal(r[1]) for r in rows), Decimal("0"))


def wplata_bez_okresu_cit(conn: sqlite3.Connection, *, miesiac: str) -> int | None:
    """Numer wpłaty zaliczki CIT za `miesiac`, która nie niesie okresu obrotowego, albo `None`.

    Taka wpłata może istnieć tylko sprzed podziału okresów (zapis przy miesiącu jeszcze w jednym
    okresie). Odczyt zaliczki i ewidencji CIT odmawia, dopóki właściciel jej nie wskaże."""
    sprawdz_okres(miesiac)
    wiersz = conn.execute(
        "SELECT id FROM wplata WHERE rodzaj = ? AND okres = ? AND okres_obrotowy_id IS NULL "
        "ORDER BY id LIMIT 1",
        (RODZAJ_ZALICZKA_CIT, miesiac),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def ustal_okres_zaliczki_cit(conn: sqlite3.Connection, *, id_wplaty: int, okres_obrotowy_id: int) -> None:
    """Uzupełnia okres obrotowy wpłaty zaliczki CIT, która go jeszcze nie niesie.

    Odmowa, gdy wpłata nie jest zaliczką CIT, ma już wskazany okres (zmiana to usunięcie i
    ponowny zapis), albo jej miesiąc nie dzieli granicy okresów. Wskazany okres musi mieć dzień
    w tym miesiącu. Nic poza kolumną wpłaty nie zmienia się."""
    wiersz = conn.execute(
        "SELECT rodzaj, okres, okres_obrotowy_id FROM wplata WHERE id = ?", (id_wplaty,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nie ma wpłaty o numerze {id_wplaty}, więc nie ma czego uzupełnić.", kod="podatki.wplata"
        )
    rodzaj, miesiac, obecny = str(wiersz[0]), str(wiersz[1]), wiersz[2]
    if rodzaj != RODZAJ_ZALICZKA_CIT:
        raise NieprawidloweDaneError(
            f"Okres obrotowy uzupełnia się tylko przy zaliczce CIT, a wpłata nr {id_wplaty} to "
            f"{NAZWY_RODZAJOW[rodzaj]}.",
            kod="podatki.wplata_okres_obrotowy",
        )
    if obecny is not None:
        raise NieprawidloweDaneError(
            f"Wpłata nr {id_wplaty} ma już wskazany okres obrotowy nr {int(obecny)}. Zmiana wymaga "
            "usunięcia wpłaty i zapisania jej ponownie.",
            kod="podatki.cit_okres_juz_wskazany",
        )
    if len(ksiegi_model.okresy_miesiaca(conn, miesiac)) < 2:
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac} nie dzieli granicy okresów, więc okres wpłaty ustala program. "
            "Nie ma czego uzupełniać.",
            kod="podatki.cit_okres_nie_do_uzupelnienia",
        )
    _sprawdz_okres_zaliczki_cit(conn, miesiac=miesiac, okres_obrotowy_id=okres_obrotowy_id)
    with transakcja(conn):
        conn.execute(
            "UPDATE wplata SET okres_obrotowy_id = ? WHERE id = ?", (okres_obrotowy_id, id_wplaty)
        )
