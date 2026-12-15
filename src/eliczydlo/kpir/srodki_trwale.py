"""Ewidencja środków trwałych i WNiP — amortyzacja liniowa, miesięczne
odpisy księgowane do KPIR kol. 15.

Ewidencja OSOBNA od remanentu — 
: "środki trwałe (sprzęt, maszyny, samochód) NIE wchodzą do
spisu z natury. To dwie różne ewidencje."
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import KpirError

from eliczydlo.core import db, dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.dokumenty.model import Dokument
from eliczydlo.kpir import kst as kst_slownik
from eliczydlo.kpir import model as kpir_model

_GROSZ = Decimal("0.01")


#: Słownik `TNabycia` ze schemy `JPK_ST(1)` (G_6) — kody i ich znaczenie.
#: Trzymany tutaj, przy ewidencji, a nie tylko w generatorze: to jest
#: pytanie zadawane przy PRZYJĘCIU środka, a nie przy generowaniu pliku
#: rok później.
SPOSOBY_NABYCIA = {
    "S": "umowa sprzedaży",
    "D": "darowizna",
    "N": "wkład niepieniężny",
    "W": "wytworzenie",
    "F": "faktura VAT",
    "I": "inne",
}

#: Wybór między G_2 (środek trwały) a G_3 (wartość niematerialna i
#: prawna) w `xsd:choice` schemy — patrz `jpk/st.py`.
RODZAJE_SKLADNIKA = {
    "srodek_trwaly": "środek trwały",
    "wnip": "wartość niematerialna i prawna",
}


def _waliduj_dane_jpk_st(
    rodzaj_skladnika: str | None,
    sposob_nabycia: str | None,
) -> None:
    """Kody muszą pochodzić ze słowników schemy — literówka wychwycona
    przy przyjęciu środka jest darmowa, ta sama literówka wychwycona rok
    później przez walidację XSD kosztuje szukanie, skąd się wzięła."""
    if rodzaj_skladnika is not None and rodzaj_skladnika not in RODZAJE_SKLADNIKA:
        raise ValueError(
            f"Nieznany rodzaj składnika {rodzaj_skladnika!r}. Dozwolone: "
            f"{', '.join(RODZAJE_SKLADNIKA)}."
        )
    if sposob_nabycia is not None and sposob_nabycia not in SPOSOBY_NABYCIA:
        opis = ", ".join(f"{k} ({v})" for k, v in SPOSOBY_NABYCIA.items())
        raise ValueError(f"Nieznany sposób nabycia {sposob_nabycia!r}. Dozwolone: {opis}.")


def przyjmij_srodek_trwaly(
    conn: sqlite3.Connection,
    nazwa: str,
    kst: str,
    data_przyjecia: date,
    wartosc_poczatkowa: Decimal,
    stawka_amortyzacji_roczna: Decimal,
    *,
    rodzaj_skladnika: str | None = None,
    data_nabycia: date | None = None,
    sposob_nabycia: str | None = None,
    dokument_przyjecia: str | None = None,
    faktura_zakupu_id: int | None = None,
) -> int:
    """Przyjmuje środek trwały albo WNiP do ewidencji.

    `faktura_zakupu_id`: faktura zakupu, której ten środek jest kosztem
    (migracja 0068). Zamyka pozycję skrzynki tej faktury. Sprawdzenie, czy
    faktura istnieje i czy wartość nie jest za niska, robi usługa przed
    wywołaniem; tu tylko zapis klucza.

    Cztery ostatnie parametry są danymi, których wymaga `JPK_ST(1)`
    (migracja 0022) — `rodzaj_skladnika`, `data_nabycia` i
    `sposob_nabycia` są w strukturze WYMAGANE, `dokument_przyjecia`
    (G_5) opcjonalny. Tutaj wszystkie cztery są opcjonalne, bo ewidencja
    działa też bez nich — brak ujawnia się dopiero przy generowaniu
    JPK_ST, które wtedy odmawia (kod `jpk.brak_danych_srodka_trwalego`).
    Powód tej asymetrii jest praktyczny: środek trzeba dało się przyjąć i
    amortyzować także wtedy, gdy dokument nabycia jest jeszcze w drodze —
    ale nigdy kosztem zmyślenia daty w deklaracji."""
    if wartosc_poczatkowa <= 0:
        raise ValueError("Wartość początkowa musi być dodatnia.")
    if not (Decimal("0") < stawka_amortyzacji_roczna <= Decimal("1")):
        raise ValueError("Stawka amortyzacji roczna musi być w przedziale (0, 1].")
    _waliduj_dane_jpk_st(rodzaj_skladnika, sposob_nabycia)

    with transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO srodek_trwaly (
                nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna,
                rodzaj_skladnika, data_nabycia, sposob_nabycia, dokument_przyjecia,
                faktura_zakupu_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                nazwa,
                kst,
                data_przyjecia.isoformat(),
                str(wartosc_poczatkowa),
                str(stawka_amortyzacji_roczna),
                rodzaj_skladnika,
                data_nabycia.isoformat() if data_nabycia is not None else None,
                sposob_nabycia,
                dokument_przyjecia,
                faktura_zakupu_id,
            ),
        )
        srodek_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="przyjecie_srodka_trwalego",
            encja="srodek_trwaly",
            encja_id=srodek_id,
            dane_po={
                "id": srodek_id,
                "nazwa": nazwa,
                "wartosc_poczatkowa": str(wartosc_poczatkowa),
                "stawka_amortyzacji_roczna": str(stawka_amortyzacji_roczna),
                "rodzaj_skladnika": rodzaj_skladnika,
                "data_nabycia": data_nabycia.isoformat() if data_nabycia is not None else None,
                "sposob_nabycia": sposob_nabycia,
                "dokument_przyjecia": dokument_przyjecia,
                "faktura_zakupu_id": faktura_zakupu_id,
            },
        )
    return srodek_id


def uzupelnij_dane_jpk_st(
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    *,
    rodzaj_skladnika: str | None = None,
    data_nabycia: date | None = None,
    sposob_nabycia: str | None = None,
    dokument_przyjecia: str | None = None,
) -> None:
    """Uzupełnia dane wymagane przez `JPK_ST(1)` dla środka już
    przyjętego — środki przyjęte przed migracją 0022 mają je puste, bo
    ewidencja ich wtedy nie zbierała.

    Zmienia WYŁĄCZNIE te pola, które podano; `None` znaczy „nie ruszaj",
    nie „wyczyść". Nie da się tym poleceniem zmienić wartości
    początkowej, stawki ani daty przyjęcia — to są dane, na których
    stoją już zaksięgowane odpisy, a ich cicha zmiana rozjechałaby
    księgę z ewidencją.

    Każda zmiana idzie do dziennika ze stanem PRZED i PO: uzupełnienie
    danych deklaracji po fakcie musi zostawiać ślad, kto i kiedy je
    wpisał."""
    _waliduj_dane_jpk_st(rodzaj_skladnika, sposob_nabycia)

    zmiany: dict[str, str | None] = {}
    if rodzaj_skladnika is not None:
        zmiany["rodzaj_skladnika"] = rodzaj_skladnika
    if data_nabycia is not None:
        zmiany["data_nabycia"] = data_nabycia.isoformat()
    if sposob_nabycia is not None:
        zmiany["sposob_nabycia"] = sposob_nabycia
    if dokument_przyjecia is not None:
        zmiany["dokument_przyjecia"] = dokument_przyjecia
    if not zmiany:
        raise ValueError("Nie podano żadnej danej do uzupełnienia.")

    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        przed = conn.execute(
            "SELECT rodzaj_skladnika, data_nabycia, sposob_nabycia, dokument_przyjecia "
            "FROM srodek_trwaly WHERE id = ?",
            (srodek_trwaly_id,),
        ).fetchone()
        if przed is None:
            raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")

        ustawienia = ", ".join(f"{kolumna} = ?" for kolumna in zmiany)
        conn.execute(
            f"UPDATE srodek_trwaly SET {ustawienia} WHERE id = ?",
            (*zmiany.values(), srodek_trwaly_id),
        )
        dziennik.zapisz(
            conn,
            operacja="uzupelnienie_danych_jpk_st",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed={
                "id": srodek_trwaly_id,
                **{kolumna: przed[kolumna] for kolumna in zmiany},
            },
            dane_po={"id": srodek_trwaly_id, **zmiany},
        )


def odpis_miesieczny(
    wartosc_poczatkowa: Decimal, stawka_amortyzacji_roczna: Decimal
) -> Decimal:
    """Amortyzacja liniowa: odpis roczny = wartość początkowa * stawka
    roczna; odpis miesięczny = odpis roczny / 12, zaokrąglony do pełnych
    groszy (ROUND_HALF_UP)."""
    odpis_roczny = wartosc_poczatkowa * stawka_amortyzacji_roczna
    return (odpis_roczny / Decimal("12")).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def zaksieguj_odpis(conn: sqlite3.Connection, srodek_trwaly_id: int, miesiac: str) -> int:
    """Księguje odpis amortyzacyjny za `miesiac` ('YYYY-MM') do KPIR
    kol. 15 (pozostałe wydatki). Wymaga remanentu roku i otwartego
    miesiąca — te same reguły co pozostałe wpisy KPIR."""
    # Kontrola duplikatu odpisu, remanent i otwartość miesiąca czytają stan
    # bazy — poza transakcją dwa równoległe wywołania dla tego samego
    # środka i miesiąca przeszłyby kontrolę duplikatu jednocześnie.
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        srodek = conn.execute(
            "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
        ).fetchone()
        if srodek is None:
            raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")

        istniejacy = conn.execute(
            "SELECT 1 FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = ?",
            (srodek_trwaly_id, miesiac),
        ).fetchone()
        if istniejacy:
            raise KpirError(
                f"Odpis za {miesiac} dla środka trwałego id={srodek_trwaly_id} "
                "już istnieje.", kod="kpir.odpis_juz_istnieje")

        # Kwota bierze się Z PLANU, nie z samej stawki. Rata liczona wprost
        # ze stawki jest równa dla wszystkich miesięcy, a ostatnia ma być
        # RESZTĄ — inaczej suma odpisów przebija wartość początkową, czego
        # art. 22h ust. 1 pkt 1 nie dopuszcza („do końca tego miesiąca, w
        # którym następuje zrównanie sumy odpisów z wartością początkową").
        # Plan pilnuje też obu granic okresu: pierwszej raty miesiąc po
        # przyjęciu i ostatniej raty w miesiącu zbycia składnika.
        #
        # Ta kontrola idzie PRZED remanentem i otwartością miesiąca
        # świadomie: „ten miesiąc w ogóle nie ma raty" jest odmową
        # mocniejszą i bardziej pomocną niż „brak remanentu za 2031 rok".
        plan = plan_odpisow(conn, srodek_trwaly_id)
        pozycja_planu = next((p for p in plan if p.miesiac == miesiac), None)
        if pozycja_planu is None:
            zakres = (
                f"{plan[0].miesiac} – {plan[-1].miesiac}"
                if plan
                else "brak (składnik nie ma ani jednej raty)"
            )
            raise KpirError(
                f"Miesiąc {miesiac} leży poza planem amortyzacji składnika "
                f"id={srodek_trwaly_id}. Plan obejmuje: {zakres}.", kod="kpir.odpis_poza_planem")
        kwota = pozycja_planu.kwota

        rok = int(miesiac[:4])
        kpir_model.wymagaj_remanent(conn, rok)
        kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)

        lp = kpir_model._nastepny_lp(conn, rok)
        zero = str(Decimal("0"))
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'odpis_amortyzacyjny', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                date.fromisoformat(f"{miesiac}-01").isoformat(),
                f"Odpis amortyzacyjny — {srodek['nazwa']}",
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                str(kwota),
                str(kwota),
                zero,
                srodek_trwaly_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        conn.execute(
            """
            INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id)
            VALUES (?, ?, ?, ?)
            """,
            (srodek_trwaly_id, miesiac, str(kwota), wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="odpis_amortyzacyjny",
            encja="kpir_wpis",
            dane_po={
                "kpir_wpis_id": wpis_id,
                "srodek_trwaly_id": srodek_trwaly_id,
                "miesiac": miesiac,
                "kwota": str(kwota),
            },
        )
    return wpis_id


#: Słownik `TWykreslenie` ze schemy `JPK_ST(1)` (G_19) — kody i ich
#: znaczenie. Kody schemy, nie własne nazwy, z tego samego powodu co
#: `SPOSOBY_NABYCIA` wyżej: to jest pytanie zadawane przy ZBYCIU
#: składnika, a nie przy generowaniu pliku rok później. Własny słownik
#: („likwidacja", „wycofanie na cele osobiste") wyglądałby bogaciej, ale
#: nie mapowałby się na schemę i przy generowaniu JPK_ST trzeba by
#: zgadywać.
#:
#: Od przyczyny zależy też los wartości niezamortyzowanej — patrz
#: `zbadz_skladnik`.
PRZYCZYNY_ZBYCIA = {
    "S": "sprzedaż (odpłatne zbycie)",
    "X": "stwierdzenie niedoboru",
    "K": "kradzież",
    "D": "darowizna",
    "N": "wkład niepieniężny",
    "I": "inne (w tym likwidacja i wycofanie na cele osobiste)",
}

#: Jedyna przyczyna, przy której wartość niezamortyzowana jest kosztem
#: uzyskania przychodu — art. 23 ust. 1 pkt 1 in fine ustawy o PIT mówi o
#: „odpłatnym zbyciu".
PRZYCZYNA_ODPLATNE_ZBYCIE = "S"


@dataclass(frozen=True)
class WynikZbycia:
    srodek_trwaly_id: int
    #: Miesiąc zbycia ('YYYY-MM') — ostatni z pełną ratą amortyzacji.
    miesiac: str
    #: Wartość początkowa minus suma zaksięgowanych odpisów.
    wartosc_niezamortyzowana: Decimal
    #: Przychód ze zbycia: albo zaksięgowany tym samym wpisem (kol. 10),
    #: albo odczytany z wpisu faktury wskazanej przez wołającego.
    przychod: Decimal
    #: Wpis KPiR utworzony przez to zbycie; `None`, gdy nie było czego
    #: księgować (składnik w pełni zamortyzowany, przychód na fakturze).
    kpir_wpis_id: int | None
    #: Wiersz `wylaczenie_ze_skladki`; `None`, gdy nie ma czego wyłączać.
    wylaczenie_id: int | None
    #: Wypełnione, gdy program ŚWIADOMIE nie zaksięgował kosztu, bo
    #: przyczyna zbycia rządzi się innym przepisem niż art. 23 ust. 1
    #: pkt 1 (odpłatne zbycie).
    koszt_pominiety_powod: str | None


def zbadz_skladnik(
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    *,
    data_zbycia: date,
    przyczyna: str,
    dokument: str,
    przychod: Decimal = Decimal("0"),
    przychod_z_kpir_wpisu_id: int | None = None,
) -> WynikZbycia:
    """Zapisuje wyjście składnika majątku z firmy: zatrzymuje
    amortyzację, księguje skutki i wyłącza je z podstawy składki
    zdrowotnej.

    TRZY REGUŁY, KAŻDA Z INNEGO PRZEPISU.

    1. Amortyzacja kończy się z miesiącem zbycia WŁĄCZNIE — art. 22h
       ust. 1 pkt 1 ustawy o PIT („do końca tego miesiąca, w którym
       [...] zbyto"). Dlatego funkcja odmawia, dopóki wszystkie raty do
       tego miesiąca nie są zaksięgowane: policzona wcześniej wartość
       niezamortyzowana byłaby zawyżona o brakujące odpisy.
    2. Przy ODPŁATNYM zbyciu wartość niezamortyzowana jest kosztem —
       art. 23 ust. 1 pkt 1 in fine. Przy likwidacji, darowiźnie i
       wycofaniu na cele osobiste rządzą inne przepisy i inne warunki;
       program ich nie zna, więc kosztu NIE KSIĘGUJE i mówi o tym wprost
       zamiast wpisać kwotę na wyczucie.
    3. Przychód ze zbycia i odpowiadający mu koszt NIE wchodzą do
       podstawy wymiaru składki zdrowotnej — art. 81 ust. 2zd pkt 3
       u.ś.o.z. Obie kwoty lądują w `wylaczenie_ze_skladki`.

    PRZYCHÓD MA DWIE DROGI. Sprzedaż udokumentowana fakturą z tego
    programu jest już zaksięgowana wpisem faktury — wtedy podaje się
    `przychod_z_kpir_wpisu_id`, a funkcja odczyta z niego kwotę i nie
    zaksięguje przychodu drugi raz. Sprzedaż bez faktury (np. osobie
    prywatnej, na umowę) idzie przez `przychod`, który trafia do kol. 10
    („pozostałe przychody" — pkt 8 objaśnień do wzoru księgi, Dz.U. 2025
    poz. 1299). Wpis faktury MUSI być z tego samego miesiąca co zbycie,
    inaczej wyłączenie trafiłoby do innego okresu niż przychód, który
    wyłącza.

    Przy `przychod_z_kpir_wpisu_id` wolno podać RÓWNIEŻ `przychod` — jako
    część wpisu przypadającą na ten składnik. Faktura bywa i za sprzedany
    sprzęt, i za usługę; bywa też za dwa składniki naraz. Bez podania
    kwoty wyłączana jest cała kolumna 11 wpisu, a suma wyłączeń
    przypisanych do jednego wpisu nigdy nie może jej przekroczyć."""
    if przyczyna not in PRZYCZYNY_ZBYCIA:
        opis = ", ".join(PRZYCZYNY_ZBYCIA)
        raise ValueError(f"Nieznana przyczyna zbycia {przyczyna!r}. Dozwolone: {opis}.")
    if przychod < 0:
        raise ValueError("Przychód ze zbycia nie może być ujemny.")
    if not dokument.strip():
        raise ValueError("Dokument zbycia jest wymagany — bez niego nie ma śladu.")

    miesiac = f"{data_zbycia.year:04d}-{data_zbycia.month:02d}"

    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        srodek = conn.execute(
            "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
        ).fetchone()
        if srodek is None:
            raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")
        if srodek["data_zbycia"]:
            raise KpirError(
                f"Składnik id={srodek_trwaly_id} jest już zbyty "
                f"({srodek['data_zbycia']}). Ewidencja nie zna cofania zbycia.", kod="kpir.zbycie_niemozliwe")
        if data_zbycia < date.fromisoformat(srodek["data_przyjecia"]):
            raise KpirError(
                f"Data zbycia {data_zbycia.isoformat()} jest wcześniejsza niż "
                f"data przyjęcia {srodek['data_przyjecia']}.", kod="kpir.zbycie_niemozliwe")

        kpir_model.wymagaj_remanent(conn, data_zbycia.year)
        kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)

        brakujace = [
            p.miesiac
            for p in plan_odpisow(conn, srodek_trwaly_id)
            if p.miesiac <= miesiac and not p.zaksiegowany
        ]
        if brakujace:
            raise KpirError(
                f"Do miesiąca zbycia ({miesiac}) brakuje odpisów za: "
                f"{', '.join(brakujace)}. Amortyzacja biegnie do końca miesiąca "
                "zbycia włącznie (art. 22h ust. 1 pkt 1), więc bez tych rat "
                "wartość niezamortyzowana wyszłaby zawyżona.", kod="kpir.zbycie_niemozliwe")

        # Straż symetryczna do `brakujace`: odpis za miesiąc PO zbyciu jest
        # kosztem składnika, którego w firmie już nie ma. Nic go wcześniej nie
        # blokowało (miesiąc przyszły nie jest zamknięty), a po zbyciu
        # `plan_odpisow` ucina plan i taki odpis znika z widoku, zostając w
        # księdze. Zbycie musi odmówić, dopóki ktoś tego nie wystornuje.
        po_zbyciu = [
            w["miesiac"]
            for w in conn.execute(
                "SELECT miesiac FROM odpis_amortyzacyjny "
                "WHERE srodek_trwaly_id = ? AND miesiac > ? ORDER BY miesiac",
                (srodek_trwaly_id, miesiac),
            ).fetchall()
        ]
        if po_zbyciu:
            raise KpirError(
                f"W księdze są odpisy tego składnika za miesiące PO zbyciu "
                f"({miesiac}): {', '.join(po_zbyciu)}. Amortyzacja kończy się z "
                "miesiącem zbycia włącznie (art. 22h ust. 1 pkt 1), więc te raty "
                "są kosztem składnika, którego już nie ma — wystornuj je w "
                "bieżącym otwartym miesiącu, zanim zapiszesz zbycie.", kod="kpir.zbycie_niemozliwe")

        # Suma WYŁĄCZNIE do miesiąca zbycia. Straż wyżej i tak nie przepuści
        # późniejszych rat, ale wartość niezamortyzowana jest kwotą kosztu
        # wpisywaną do księgi i nie może zależeć od tego, czy druga straż
        # kiedyś zostanie poluzowana.
        suma_odpisow = sum(
            (
                Decimal(w["kwota"])
                for w in conn.execute(
                    "SELECT kwota FROM odpis_amortyzacyjny "
                    "WHERE srodek_trwaly_id = ? AND miesiac <= ?",
                    (srodek_trwaly_id, miesiac),
                ).fetchall()
            ),
            Decimal("0"),
        )
        wartosc_niezamortyzowana = Decimal(srodek["wartosc_poczatkowa"]) - suma_odpisow

        if przychod_z_kpir_wpisu_id is not None:
            wpis_przychodu = conn.execute(
                "SELECT miesiac, kol11_razem_przychod FROM kpir_wpis WHERE id = ?",
                (przychod_z_kpir_wpisu_id,),
            ).fetchone()
            if wpis_przychodu is None:
                raise KpirError(
                    f"Nie ma wpisu księgi id={przychod_z_kpir_wpisu_id}.", kod="kpir.zbycie_niemozliwe")
            if wpis_przychodu["miesiac"] != miesiac:
                raise KpirError(
                    f"Wpis id={przychod_z_kpir_wpisu_id} jest z miesiąca "
                    f"{wpis_przychodu['miesiac']}, a zbycie z {miesiac}. Wyłączenie "
                    "z podstawy składki musi trafić w ten sam miesiąc co przychód, "
                    "który wyłącza.", kod="kpir.zbycie_niemozliwe")
            kol11 = Decimal(wpis_przychodu["kol11_razem_przychod"])
            # Kwota wyłączana może być MNIEJSZA niż cały wpis: jedna faktura
            # bywa i za sprzedany sprzęt, i za usługę, a bywa też za dwa
            # składniki naraz. Bez tego rozróżnienia dwa zbycia z jednej
            # faktury dawały dwa pełne wyłączenia, czyli wyłączenie kwoty,
            # której w księdze nigdy nie było.
            przychod_zbycia = przychod if przychod > 0 else kol11
            juz_wylaczone = sum(
                (
                    Decimal(w["przychod"])
                    for w in conn.execute(
                        "SELECT przychod FROM wylaczenie_ze_skladki WHERE kpir_wpis_id = ?",
                        (przychod_z_kpir_wpisu_id,),
                    ).fetchall()
                ),
                Decimal("0"),
            )
            if juz_wylaczone + przychod_zbycia > kol11:
                raise KpirError(
                    f"Wpis id={przychod_z_kpir_wpisu_id} ma przychód {kol11} zł, "
                    f"z czego {juz_wylaczone} zł jest już wyłączone z podstawy "
                    f"składki. Wyłączenie kolejnych {przychod_zbycia} zł "
                    "przekroczyłoby kwotę, która w ogóle jest w księdze. Podaj "
                    "część przypadającą na ten składnik przez `--przychod`.", kod="kpir.zbycie_niemozliwe")
        else:
            przychod_zbycia = przychod

        if przyczyna == PRZYCZYNA_ODPLATNE_ZBYCIE:
            koszt = wartosc_niezamortyzowana
            koszt_pominiety_powod = None
        else:
            koszt = Decimal("0")
            koszt_pominiety_powod = (
                f"Przyczyna zbycia to {PRZYCZYNY_ZBYCIA[przyczyna]!r}, a kosztem "
                "uzyskania przychodu wartość niezamortyzowana jest z mocy art. 23 "
                "ust. 1 pkt 1 ustawy o PIT WYŁĄCZNIE przy odpłatnym zbyciu. "
                f"Wartość niezamortyzowana {wartosc_niezamortyzowana} zł została "
                "zapisana w ewidencji, ale NIE trafiła do księgi — rozstrzygnięcie "
                "należy do właściciela."
            )

        kwota_do_kol10 = przychod_zbycia if przychod_z_kpir_wpisu_id is None else Decimal("0")
        kpir_wpis_id: int | None = None
        if kwota_do_kol10 > 0 or koszt > 0:
            rok = data_zbycia.year
            lp = kpir_model._nastepny_lp(conn, rok)
            zero = str(Decimal("0"))
            cur = conn.execute(
                """
                INSERT INTO kpir_wpis (
                    rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol8_opis,
                    kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                    kol11_razem_przychod, kol12_zakup_towarow,
                    kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                    kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                    zrodlo_typ, zrodlo_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dowod_wewnetrzny', ?)
                """,
                (
                    rok,
                    lp,
                    miesiac,
                    data_zbycia.isoformat(),
                    dokument,
                    f"Zbycie składnika majątku — {srodek['nazwa']}",
                    zero,
                    str(kwota_do_kol10),
                    str(kwota_do_kol10),
                    zero,
                    zero,
                    zero,
                    str(koszt),
                    str(koszt),
                    zero,
                    srodek_trwaly_id,
                ),
            )
            kpir_wpis_id = db.wymagany_lastrowid(cur)

        wylaczenie_id: int | None = None
        if przychod_zbycia > 0 or koszt > 0:
            cur_wyl = conn.execute(
                """
                INSERT INTO wylaczenie_ze_skladki (
                    rok, miesiac, przychod, koszt, podstawa_prawna, opis,
                    srodek_trwaly_id, kpir_wpis_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data_zbycia.year,
                    miesiac,
                    str(przychod_zbycia),
                    str(koszt),
                    "art. 81 ust. 2zd pkt 3 u.ś.o.z.",
                    f"Zbycie składnika majątku — {srodek['nazwa']} ({dokument})",
                    srodek_trwaly_id,
                    # Wskazuje wpis, z którego pochodzi WYŁĄCZANY PRZYCHÓD —
                    # przy sprzedaży fakturą jest to wpis faktury, nie wpis
                    # kosztowy utworzony tutaj. Po tym kluczu chodzi straż
                    # „ile z tego wpisu zostało już wyłączone"; wpis kosztowy
                    # i tak wiąże `srodek_trwaly.kpir_wpis_zbycia_id`.
                    przychod_z_kpir_wpisu_id
                    if przychod_z_kpir_wpisu_id is not None
                    else kpir_wpis_id,
                ),
            )
            wylaczenie_id = db.wymagany_lastrowid(cur_wyl)

        # Ostatnia straż, na całym miesiącu: nie da się wyłączyć z podstawy
        # składki więcej przychodu, niż go w tym miesiącu w księdze jest.
        # Przekroczenie oznacza podstawę zaniżoną o kwotę, której nigdzie nie
        # widać — i tak właśnie wyglądał błąd z dwoma zbyciami z jednej
        # faktury, zanim doszła kontrola per wpis wyżej.
        przychod_ksiegi = sum(
            (
                Decimal(w["kol11_razem_przychod"])
                for w in conn.execute(
                    "SELECT kol11_razem_przychod FROM kpir_wpis WHERE miesiac = ?",
                    (miesiac,),
                ).fetchall()
            ),
            Decimal("0"),
        )
        przychod_wylaczony = sum(
            (
                Decimal(w["przychod"])
                for w in conn.execute(
                    "SELECT przychod FROM wylaczenie_ze_skladki WHERE miesiac = ?",
                    (miesiac,),
                ).fetchall()
            ),
            Decimal("0"),
        )
        if przychod_wylaczony > przychod_ksiegi:
            raise KpirError(
                f"Po tym zbyciu wyłączony przychód miesiąca {miesiac} wyniósłby "
                f"{przychod_wylaczony} zł przy {przychod_ksiegi} zł przychodu w "
                "księdze. Nie da się wyłączyć z podstawy składki więcej, niż w "
                "tym miesiącu w ogóle zaksięgowano.", kod="kpir.zbycie_niemozliwe")

        conn.execute(
            """
            UPDATE srodek_trwaly SET
                data_zbycia = ?, przyczyna_zbycia = ?, dokument_zbycia = ?,
                kpir_wpis_zbycia_id = ?
            WHERE id = ?
            """,
            (
                data_zbycia.isoformat(),
                przyczyna,
                dokument,
                kpir_wpis_id,
                srodek_trwaly_id,
            ),
        )
        dziennik.zapisz(
            conn,
            operacja="zbycie_skladnika_majatku",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed={"id": srodek_trwaly_id, "data_zbycia": None},
            dane_po={
                "id": srodek_trwaly_id,
                "data_zbycia": data_zbycia.isoformat(),
                "przyczyna": przyczyna,
                "dokument": dokument,
                "wartosc_niezamortyzowana": str(wartosc_niezamortyzowana),
                "przychod": str(przychod_zbycia),
                "koszt_zaksiegowany": str(koszt),
                "kpir_wpis_id": kpir_wpis_id,
                "wylaczenie_id": wylaczenie_id,
            },
        )

    return WynikZbycia(
        srodek_trwaly_id=srodek_trwaly_id,
        miesiac=miesiac,
        wartosc_niezamortyzowana=wartosc_niezamortyzowana,
        przychod=przychod_zbycia,
        kpir_wpis_id=kpir_wpis_id,
        wylaczenie_id=wylaczenie_id,
        koszt_pominiety_powod=koszt_pominiety_powod,
    )


# --- widok (ewidencja: nazwa, data przyjęcia, wartość początkowa, KŚT,
# metoda i stawka amortyzacji, dotychczasowe odpisy, wartość netto; plan
# odpisów i informacja, które odpisy trafiły już do księgi) — funkcje
# czysto odczytowe, ten
# sam wzorzec co `kpir.widok` i `faktury.widok`: GUI odbiera gotowe
# struktury z gotowym `Decimal`, nigdy nie liczy netto ani odpisu samo
# ---


@dataclass(frozen=True)
class WierszSrodkaTrwalego:
    id: int
    nazwa: str
    kst: str
    data_przyjecia: str
    wartosc_poczatkowa: Decimal
    metoda_amortyzacji: str
    stawka_amortyzacji_roczna: Decimal
    odpis_miesieczny: Decimal
    dotychczasowe_odpisy: Decimal
    wartosc_netto: Decimal
    #: Data zbycia ('YYYY-MM-DD') albo `None`, gdy składnik nadal jest w
    #: firmie. Składnik zbyty zostaje w ewidencji — wykreślenie zabrałoby
    #: podstawę zaksięgowanym już odpisom.
    data_zbycia: str | None = None
    przyczyna_zbycia: str | None = None


def wszystkie_srodki_trwale(conn: sqlite3.Connection) -> tuple[WierszSrodkaTrwalego, ...]:
    """Cała ewidencja środków trwałych, posortowana po dacie przyjęcia —
    NIGDY wpisów z tabeli `remanent` (
: "środki trwałe [...] NIE wchodzą do spisu z natury. To
    dwie różne ewidencje" — ten widok czyta wyłącznie `srodek_trwaly` i
    `odpis_amortyzacyjny`, nigdy `remanent`)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM srodek_trwaly ORDER BY data_przyjecia, id"
    ).fetchall()

    wynik: list[WierszSrodkaTrwalego] = []
    for w in wiersze:
        wartosc = Decimal(w["wartosc_poczatkowa"])
        stawka = Decimal(w["stawka_amortyzacji_roczna"])
        odpisy = conn.execute(
            "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (w["id"],)
        ).fetchall()
        # Suma w Pythonie, nie `SUM` SQL — SQLite liczyłby SUM na TEXT
        # przez konwersję do REAL (float), dokładnie ten błąd reprezentacji,
        # który migracja 0009 naprawiła dla `faktura_zakupu`. Kwoty pieniężne
        # sumujemy WYŁĄCZNIE przez `Decimal`.
        dotychczasowe = sum((Decimal(o["kwota"]) for o in odpisy), Decimal("0"))
        wynik.append(
            WierszSrodkaTrwalego(
                id=w["id"],
                nazwa=w["nazwa"],
                kst=w["kst"],
                data_przyjecia=w["data_przyjecia"],
                wartosc_poczatkowa=wartosc,
                metoda_amortyzacji=w["metoda_amortyzacji"],
                stawka_amortyzacji_roczna=stawka,
                odpis_miesieczny=odpis_miesieczny(wartosc, stawka),
                dotychczasowe_odpisy=dotychczasowe,
                wartosc_netto=wartosc - dotychczasowe,
                data_zbycia=w["data_zbycia"],
                przyczyna_zbycia=w["przyczyna_zbycia"],
            )
        )
    return tuple(wynik)


def liczba_rat(wartosc_poczatkowa: Decimal, stawka_amortyzacji_roczna: Decimal) -> int:
    """Liczba miesięcy do pełnego zamortyzowania środka — ostatnia rata
    bywa mniejsza niż `odpis_miesieczny` (reszta, żeby suma odpisów nie
    przekroczyła wartości początkowej), więc liczba rat to pełne raty
    plus jedna niepełna, jeśli reszta zostaje."""
    rata = odpis_miesieczny(wartosc_poczatkowa, stawka_amortyzacji_roczna)
    if rata <= 0:
        return 0
    pelne_raty = int(wartosc_poczatkowa // rata)
    reszta = wartosc_poczatkowa - (rata * pelne_raty)
    return pelne_raty + (1 if reszta > 0 else 0)


def _nastepny_miesiac(rok: int, miesiac: int) -> tuple[int, int]:
    return (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)


def miesiac_pierwszego_odpisu(data_przyjecia: date) -> str:
    """'YYYY-MM' pierwszego miesiąca, za który wolno zrobić odpis.

    Amortyzacji dokonuje się „począwszy od pierwszego miesiąca
    NASTĘPUJĄCEGO po miesiącu, w którym ten środek lub wartość
    wprowadzono do ewidencji" — art. 22h ust. 1 pkt 1 ustawy o podatku
    dochodowym od osób fizycznych (t.j. Dz.U. 2026 poz. 592). Miesiąc
    przyjęcia odpisu NIE MA, choćby przyjęcie wypadło pierwszego dnia.

    Program liczył plan od miesiąca przyjęcia i przez to przesuwał całą
    amortyzację o miesiąc do przodu — łącznie z ratą ostatnią."""
    rok, miesiac_nr = _nastepny_miesiac(data_przyjecia.year, data_przyjecia.month)
    return f"{rok:04d}-{miesiac_nr:02d}"


@dataclass(frozen=True)
class PozycjaPlanuOdpisow:
    miesiac: str
    kwota: Decimal
    #: `True`, gdy ten miesiąc ma już odpowiadający wpis w
    #: `odpis_amortyzacyjny` (a więc i w KPIR) — `False` dla rat dopiero
    #: zaplanowanych.
    zaksiegowany: bool
    kpir_wpis_id: int | None


def plan_odpisow(conn: sqlite3.Connection, srodek_trwaly_id: int) -> tuple[PozycjaPlanuOdpisow, ...]:
    """Pełny harmonogram odpisów miesięcznych od miesiąca przyjęcia do
    pełnego zamortyzowania środka `srodek_trwaly_id`, z oznaczeniem,
    które raty mają już wpis w księdze (`zaksiegowany=True`,
    `kpir_wpis_id` ustawione) a które są dopiero planem."""
    conn.row_factory = sqlite3.Row
    srodek = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if srodek is None:
        raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")

    wartosc = Decimal(srodek["wartosc_poczatkowa"])
    stawka = Decimal(srodek["stawka_amortyzacji_roczna"])
    rata = odpis_miesieczny(wartosc, stawka)
    liczba = liczba_rat(wartosc, stawka)

    juz_zaksiegowane = {
        w["miesiac"]: w
        for w in conn.execute(
            "SELECT miesiac, kwota, kpir_wpis_id FROM odpis_amortyzacyjny "
            "WHERE srodek_trwaly_id = ?",
            (srodek_trwaly_id,),
        ).fetchall()
    }

    # Pierwsza rata przypada MIESIĄC PO przyjęciu — art. 22h ust. 1 pkt 1,
    # patrz `miesiac_pierwszego_odpisu`.
    pierwszy = miesiac_pierwszego_odpisu(date.fromisoformat(srodek["data_przyjecia"]))
    rok, miesiac_nr = int(pierwszy[:4]), int(pierwszy[5:7])

    pozycje: list[PozycjaPlanuOdpisow] = []
    suma = Decimal("0")
    for i in range(liczba):
        miesiac_str = f"{rok:04d}-{miesiac_nr:02d}"
        kwota_planowana = wartosc - suma if i == liczba - 1 else rata
        suma += kwota_planowana

        wpis = juz_zaksiegowane.get(miesiac_str)
        if wpis is not None:
            pozycje.append(
                PozycjaPlanuOdpisow(
                    miesiac=miesiac_str,
                    kwota=Decimal(wpis["kwota"]),
                    zaksiegowany=True,
                    kpir_wpis_id=wpis["kpir_wpis_id"],
                )
            )
        else:
            pozycje.append(
                PozycjaPlanuOdpisow(
                    miesiac=miesiac_str,
                    kwota=kwota_planowana,
                    zaksiegowany=False,
                    kpir_wpis_id=None,
                )
            )
        rok, miesiac_nr = _nastepny_miesiac(rok, miesiac_nr)

    # Zbycie ucina plan na miesiącu zbycia WŁĄCZNIE — art. 22h ust. 1
    # pkt 1: odpisów dokonuje się „do końca tego miesiąca, w którym [...]
    # zbyto". Reszta wartości początkowej nie amortyzuje się dalej; przy
    # odpłatnym zbyciu wychodzi z firmy jako koszt (art. 23 ust. 1 pkt 1),
    # patrz `zbadz_skladnik`.
    if srodek["data_zbycia"]:
        miesiac_zbycia = str(srodek["data_zbycia"])[:7]
        pozycje = [p for p in pozycje if p.miesiac <= miesiac_zbycia]

    return tuple(pozycje)


# --- karta składnika majątku (kartoteka środków trwałych) ---
#
# `WierszSrodkaTrwalego` opisuje składnik od strony AMORTYZACJI i to mu
# wystarcza w dziale Księgowość. Kartoteka pyta o co innego: pod jakim
# numerem inwentarzowym składnik widnieje na spisie, gdzie stoi, kto za
# niego odpowiada i jakie papiery za nim stoją. Tych danych nie było
# gdzie trzymać do migracji 0026 i nie było czym odczytać: jedyną
# funkcją zwracającą `data_nabycia` i `dokument_przyjecia` była
# `jpk.st.zbierz(conn, rok)`, która pracuje na całym roku i ODMAWIA przy
# brakach JPK_ST — czyli dla kartoteki jest bezużyteczna podwójnie.


@dataclass(frozen=True)
class WierszWykazu:
    """Jeden składnik wykazu na dzień zakończenia działalności (art. 24 ust. 3a ustawy o PIT)."""

    lp: int
    nazwa: str
    data_nabycia: date
    #: Wydatki na nabycie: program nie zapisuje ich osobno od wartości początkowej.
    wydatki: Decimal
    wartosc_poczatkowa: Decimal
    metoda_amortyzacji: str
    #: Suma odpisów zaksięgowanych do dnia zakończenia włącznie (miesiąc dnia).
    suma_odpisow: Decimal


def wykaz_skladnikow_na_dzien(conn: sqlite3.Connection, dzien: date) -> tuple[WierszWykazu, ...]:
    """Wykaz składników majątku na dzień `dzien` (zakończenie działalności): środki trwałe
    przyjęte do tego dnia, z sumą odpisów zaksięgowanych do końca miesiąca `dzien`.
    Składniki liczone z ewidencji środków trwałych, a nie z tekstu; kolejność po dacie przyjęcia."""
    odpisy: dict[int, Decimal] = {}
    for srodek_id, kwota in conn.execute(
        "SELECT srodek_trwaly_id, kwota FROM odpis_amortyzacyjny WHERE miesiac <= ?",
        (dzien.strftime("%Y-%m"),),
    ).fetchall():
        odpisy[srodek_id] = odpisy.get(srodek_id, Decimal("0")) + Decimal(kwota)
    wiersze = conn.execute(
        "SELECT id, nazwa, data_przyjecia, wartosc_poczatkowa, metoda_amortyzacji "
        "FROM srodek_trwaly WHERE data_przyjecia <= ? ORDER BY data_przyjecia, id",
        (dzien.isoformat(),),
    ).fetchall()
    return tuple(
        WierszWykazu(
            lp=lp,
            nazwa=nazwa,
            data_nabycia=date.fromisoformat(data_przyjecia),
            wydatki=Decimal(wartosc),
            wartosc_poczatkowa=Decimal(wartosc),
            metoda_amortyzacji=metoda,
            suma_odpisow=odpisy.get(srodek_id, Decimal("0")),
        )
        for lp, (srodek_id, nazwa, data_przyjecia, wartosc, metoda) in enumerate(wiersze, start=1)
    )


def _procent_tekst(stawka: Decimal) -> str:
    """'0.20' -> '20%'. Bez zer nieznaczących, bez zaokrąglania w dół."""
    procent = (stawka * Decimal("100")).normalize()
    return f"{procent:f}%"


@dataclass(frozen=True)
class KartaSkladnikaMajatku:
    """Pełna karta jednego składnika — wszystko, co pokazuje kartoteka.

    Kwoty i stawki są GOTOWYMI NAPISAMI, bo `gui/**` nie importuje
    `decimal` (reguła 3 testu architektury) i nie ma prawa niczego
    formatować samo. Struktury o kwotach w `Decimal` (np.
    `WierszSrodkaTrwalego`) służą działowi Księgowość, nie kartotece.

    TRZY POLA MAJĄ TYPY INNE, NIŻ PODPOWIADA EKRAN, i jest to świadome:

    * `numer_inwentarzowy` jest `str | None`, a nie `str`. Składniki
      przyjęte przed migracją 0026 numeru nie mają, bo nikt go nie
      zbierał; pusty napis udawałby numer, którego nie ma.
    * `miesiac_ostatniego_odpisu` jest `str | None`. Plan odpisów bywa
      PUSTY — gdy odpis miesięczny wychodzi zerowy albo gdy zbycie
      wypadło przed pierwszą ratą — i wtedy nie ma miesiąca ostatniej
      raty do pokazania.
    * `historia` to `tuple[sqlite3.Row, ...]`, jak w całym dzienniku;
      warstwa usług przerabia to na napisy dla GUI.
    """

    srodek_trwaly_id: int
    numer_inwentarzowy: str | None
    nazwa: str
    opis: str | None
    #: 'aktywny' albo 'zbyty' — wprost z obecności `data_zbycia`.
    status: str
    data_przyjecia: str
    data_nabycia: str | None
    metoda_amortyzacji: str
    stawka_amortyzacji_roczna_tekst: str
    kst: str
    kst_nazwa_grupy: str | None
    okres_amortyzacji_rat: int
    odpis_miesieczny_tekst: str
    #: 'RRRR-MM' — kartoteka operuje miesiącami, bo miesiącami operuje
    #: art. 22h ust. 1 pkt 1 ustawy o PIT. Dnia rozpoczęcia amortyzacji
    #: program nie zna i nie zgaduje.
    miesiac_pierwszego_odpisu: str
    miesiac_ostatniego_odpisu: str | None
    dokument_przyjecia: str | None
    sposob_nabycia: str | None
    lokalizacja: str | None
    miejsce_uzytkowania: str | None
    osoba_odpowiedzialna: str | None
    stan_techniczny: str | None
    numer_rejestracyjny: str | None
    numer_vin: str | None
    dokumenty_powiazane: tuple[Dokument, ...]
    historia: tuple[sqlite3.Row, ...]


def karta_skladnika(
    conn: sqlite3.Connection, srodek_trwaly_id: int
) -> KartaSkladnikaMajatku:
    """Karta jednego składnika majątku — dane kartotekowe, dokumenty,
    historia zmian.

    Podnosi `ValueError`, gdy składnika nie ma. NIE podstawia wartości
    domyślnych za brakujące dane kartotekowe: pole niewypełnione wraca
    jako `None`, a ekran pokazuje brak. Tak samo zachowuje się generator
    JPK_ST (migracja 0022) — dla ewidencji, którą się kontroluje,
    zgadnięta treść jest gorsza niż widoczna luka.
    """
    conn.row_factory = sqlite3.Row
    srodek = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if srodek is None:
        raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")

    wartosc = Decimal(srodek["wartosc_poczatkowa"])
    stawka = Decimal(srodek["stawka_amortyzacji_roczna"])
    plan = plan_odpisow(conn, srodek_trwaly_id)

    # `plan_odpisow` przestawia `row_factory`, a `Dokument` i wpisy
    # dziennika czyta się dalej tym samym połączeniem — kolejność
    # wywołań nie ma tu znaczenia, ale ustawienie jest jawne, żeby nie
    # zależeć od tego, co zostawił poprzedni odczyt.
    conn.row_factory = sqlite3.Row

    return KartaSkladnikaMajatku(
        srodek_trwaly_id=srodek["id"],
        numer_inwentarzowy=srodek["numer_inwentarzowy"],
        nazwa=srodek["nazwa"],
        opis=srodek["opis"],
        status="zbyty" if srodek["data_zbycia"] else "aktywny",
        data_przyjecia=srodek["data_przyjecia"],
        data_nabycia=srodek["data_nabycia"],
        metoda_amortyzacji=srodek["metoda_amortyzacji"],
        stawka_amortyzacji_roczna_tekst=_procent_tekst(stawka),
        kst=srodek["kst"],
        kst_nazwa_grupy=kst_slownik.nazwa_grupy(srodek["kst"]),
        okres_amortyzacji_rat=liczba_rat(wartosc, stawka),
        odpis_miesieczny_tekst=str(odpis_miesieczny(wartosc, stawka)),
        miesiac_pierwszego_odpisu=miesiac_pierwszego_odpisu(
            date.fromisoformat(srodek["data_przyjecia"])
        ),
        miesiac_ostatniego_odpisu=plan[-1].miesiac if plan else None,
        dokument_przyjecia=srodek["dokument_przyjecia"],
        sposob_nabycia=srodek["sposob_nabycia"],
        lokalizacja=srodek["lokalizacja"],
        miejsce_uzytkowania=srodek["miejsce_uzytkowania"],
        osoba_odpowiedzialna=srodek["osoba_odpowiedzialna"],
        stan_techniczny=srodek["stan_techniczny"],
        numer_rejestracyjny=srodek["numer_rejestracyjny"],
        numer_vin=srodek["numer_vin"],
        dokumenty_powiazane=tuple(
            dokumenty_model.po_encji(
                conn, encja_typ="srodek_trwaly", encja_id=srodek_trwaly_id
            )
        ),
        historia=tuple(
            dziennik.wpisy_encji(
                conn, encja="srodek_trwaly", encja_id=srodek_trwaly_id
            )
        ),
    )
