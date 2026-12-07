"""Kalendarz roczny publikacji, od których program zależy, i potwierdzenia
ich przeglądu.

Czujka przepisów (GitHub Actions, `src/scripts/sprawdz_przepisy.py`) pilnuje
ŚWIATA: zgłasza nowelizacje i nowości w Dzienniku Ustaw. Ten moduł pilnuje
REJESTRU: roczne publikacje mają zwyczajowe okna (rozporządzenie o
minimalnym wynagrodzeniu do 15 września, komunikat ZUS do października,
obwieszczenie o kwocie zdrowotnej do końca grudnia), a ich brak widać
wyłącznie tu, na instancji użytkownika. Gdy okno minęło, a `podatki.
rejestr_regul` nadal nie zna wartości na rok, do którego program je
potrzebuje, skrzynka pracy dostaje pozycję „brak publikacji" z podstawą
prawną terminu.

Program NICZEGO tu nie pobiera z sieci: czyta tylko rejestr reguł i tabelę
potwierdzeń (migracja 0064). Pozycja znika sama, gdy rejestr dostanie
regułę, albo na potwierdzenie przeglądu (`potwierdz`), które zostawia ślad
w dzienniku zdarzeń. Rok następny dostaje własny identyfikator, więc
potwierdzenie ucisza wyłącznie rok, którego dotyczyło.

Kalendarz prowadzi wyłącznie publikacje zasilaące KLUCZE REJESTRU.
Kwoty ZUS składkowe, progi ryczałtu, 30-krotność i wskaźnik waloryzacji
kluczy w rejestrze nie mają, więc ich braku ten moduł nie widzi: pilnuje
ich czujka i kart gotowości roku (`podatki.stawki.gotowosc_roku`)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.core.transakcja import transakcja

__all__ = [
    "Brak",
    "BrakujacyKlucz",
    "KALENDARZ",
    "PREFIKS_POZYCJI",
    "Publikacja",
    "StanPublikacji",
    "braki",
    "naprawa_braku",
    "potwierdz",
    "raport_kalendarza",
    "stan_kalendarza",
    "tytul_braku",
    "zdanie_braku",
]

#: Przedrostek identyfikatora pozycji skrzynki (kształt `rodzaj:…`) i zarazem
#: początek identyfikatora potwierdzenia w tabeli `monitoring_potwierdzenia`.
PREFIKS_POZYCJI = "monitoring:"

#: Operacja dziennika zdarzeń dla potwierdzenia przeglądu.
OPERACJA_POTWIERDZENIA = "monitoring_potwierdzony"


@dataclass(frozen=True)
class KluczPublikacji:
    """Jeden klucz rejestru, którego brak ta publikacja potrafi zamknąć.

    `odmowa` to (miesiąc, dzień) w roku NASTĘPNYM po roku publikacji: od
    tego dnia program odmawia liczenia z braku tej wartości."""

    klucz: str
    odmowa: tuple[int, int]
    co: str


@dataclass(frozen=True)
class Publikacja:
    """Jedna roczna publikacja: okno, w którym się zwykle ukazuje, przepis
    wyznaczający termin (albo jego brak) i klucze rejestru, które zasila."""

    identyfikator: str
    nazwa_krotka: str
    nazwa: str
    #: (miesiąc, dzień) początku i końca okna w roku publikacji.
    od: tuple[int, int]
    do: tuple[int, int]
    #: Podstawa prawna terminu; dla publikacji bez terminu ustawowego zdanie
    #: o zwyczajowym oknie.
    przepis_terminu: str
    klucze: tuple[KluczPublikacji, ...]


KALENDARZ: tuple[Publikacja, ...] = (
    Publikacja(
        identyfikator="rozporzadzenie-minimalne-wynagrodzenie",
        nazwa_krotka="rozporządzenie o minimalnym wynagrodzeniu",
        nazwa=(
            "rozporządzenie Rady Ministrów w sprawie wysokości minimalnego "
            "wynagrodzenia za pracę oraz wysokości minimalnej stawki "
            "godzinowej"
        ),
        od=(9, 1),
        do=(9, 15),
        przepis_terminu=(
            "art. 2 ust. 5 ustawy z 10.10.2002 r. o minimalnym wynagrodzeniu "
            "za pracę (Dz.U. 2002 nr 200 poz. 1679): ogłoszenie do 15 "
            "września roku poprzedzającego (promulgacje 2022-2026: 15.09, "
            "15.09, 13.09, 15.09, 15.09)"
        ),
        klucze=(
            KluczPublikacji(
                klucz=rejestr_regul.MINIMALNE_WYNAGRODZENIE,
                odmowa=(1, 1),
                co="progu odsetek za zwłokę w ZUS",
            ),
            KluczPublikacji(
                klucz=rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
                odmowa=(2, 1),
                co="minimalnej podstawy wymiaru składki zdrowotnej",
            ),
            KluczPublikacji(
                klucz=rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
                odmowa=(2, 1),
                co="minimalnej składki zdrowotnej",
            ),
        ),
    ),
    Publikacja(
        identyfikator="komunikat-zus-zdrowotna",
        nazwa_krotka="komunikat ZUS o składce zdrowotnej",
        nazwa=(
            "komunikat ZUS o podstawie wymiaru i kwocie składki na "
            "ubezpieczenie zdrowotne"
        ),
        od=(8, 1),
        do=(10, 31),
        przepis_terminu=(
            "art. 81 ust. 2 i 2d oraz art. 79a ust. 1 ustawy o "
            "świadczeniach opieki zdrowotnej finansowanych ze środków "
            "publicznych (t.j. Dz.U. 2025 poz. 1461); samej daty komunikatu "
            "ustawa nie wyznacza, okno sierpień-październik jest zwyczajowe "
            "(2026: 25 sierpnia), a alarm trwa do 31 stycznia, bo rok "
            "składkowy zaczyna się 1 lutego"
        ),
        klucze=(
            KluczPublikacji(
                klucz=rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
                odmowa=(2, 1),
                co="minimalnej składki zdrowotnej",
            ),
            KluczPublikacji(
                klucz=rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
                odmowa=(2, 1),
                co="minimalnej podstawy wymiaru składki zdrowotnej",
            ),
        ),
    ),
    Publikacja(
        identyfikator="obwieszczenie-kwota-zdrowotna",
        nazwa_krotka="obwieszczenie o kwocie zdrowotnej",
        nazwa=(
            "obwieszczenie Ministra Finansów w sprawie wysokości kwoty "
            "składki na ubezpieczenie zdrowotne zaliczanej do kosztów "
            "uzyskania przychodów lub odliczanej od dochodu"
        ),
        od=(11, 1),
        do=(12, 31),
        przepis_terminu=(
            "art. 30c ust. 2c ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "ogłoszenie do końca roku poprzedzającego (2027: M.P. 2026 poz. "
            "1163 z 16.11.2026; 2026: M.P. 2025 poz. 1274 z 12.12.2025)"
        ),
        klucze=(
            KluczPublikacji(
                klucz=rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
                odmowa=(1, 1),
                co="rocznego limitu odliczenia składki zdrowotnej",
            ),
        ),
    ),
)


@dataclass(frozen=True)
class BrakujacyKlucz:
    """Klucz rejestru, którego program nie zna na dzień odmowy."""

    klucz: str
    #: Dzień, od którego program odmówi liczenia z braku tej wartości.
    odmowa: date
    co: str


@dataclass(frozen=True)
class Brak:
    """Oczekiwana publikacja nie nadeszła po dacie granicznej."""

    #: Kształt `monitoring:<publikacja>:<rok_graniczny>` — identyfikator
    #: pozycji skrzynki i potwierdzenia.
    identyfikator: str
    publikacja: Publikacja
    #: Rok, którego okno publikacji minęło bez reguły na rok następny.
    rok_graniczny: int
    brakujace: tuple[BrakujacyKlucz, ...]

    @property
    def termin_odmowy(self) -> date:
        """Najwcześniejszy dzień, od którego program odmówi — termin
        pozycji skrzynki, po którym lista się sortuje."""
        return min(k.odmowa for k in self.brakujace)


@dataclass(frozen=True)
class StanPublikacji:
    """Stan JEDNEJ publikacji kalendarza na zadany dzień — dla wydruku
    `monitoring stan` i dla odmowy `potwierdz`."""

    identyfikator: str
    publikacja: Publikacja
    rok_graniczny: int
    #: "ok": rejestr zna wartości na rok odmowy. "brak": nie zna i nikt
    #: nie potwierdził przeglądu. "potwierdzony": nie zna, a przegląd
    #: potwierdzono (pozycji w skrzynce nie ma).
    stan: str
    brakujace: tuple[BrakujacyKlucz, ...]
    potwierdzone_ts: str | None


def _rok_graniczny(dzisiaj: date, koniec_okna: tuple[int, int]) -> int:
    """Rok, którego data graniczna okna ostatnio minęła.

    Wymiar kalendarzowy, nie "rok bieżący": w listopadzie 2026 okno
    obwieszczenia (grudzień) jeszcze trwa, więc ostatnio minęła granica
    roku 2025 i pytamy o rok 2026; w połowie września okno rozporządzenia
    (15.09) dopiero co minęło i pytamy już o rok następny."""

    miesiac, dzien = koniec_okna
    granica = date(dzisiaj.year, miesiac, dzien)
    return dzisiaj.year if dzisiaj > granica else dzisiaj.year - 1


def _znane_klucze(na_dzien: date) -> frozenset[str]:
    """Klucze rejestru z wartością obowiązywającą `na_dzien` — ten sam
    `REGULY`, którym program liczy, więc zestarzeć się nie może."""
    return frozenset(
        s.klucz for s in rejestr_regul.inwentarz(na_dzien) if s.znana
    )


def _potwierdzone(conn: sqlite3.Connection) -> dict[str, str]:
    """Identyfikator -> data potwierdzenia, dla deduplikacji pozycji."""
    wiersze = conn.execute(
        "SELECT identyfikator, potwierdzone_ts FROM monitoring_potwierdzenia"
    ).fetchall()
    return {str(w[0]): str(w[1]) for w in wiersze}


def stan_kalendarza(
    conn: sqlite3.Connection, *, dzisiaj: date
) -> tuple[StanPublikacji, ...]:
    """Stan CAŁEGO kalendarza: każda publikacja z jednym z trzech stanów.

    Publikacje "ok" i "potwierdzony" nie dają pozycji skrzynki, ale wydruk
    stanu bez nich udawałby, że kalendarz jest krótszy, niż jest."""
    potwierdzone = _potwierdzone(conn)
    wynik: list[StanPublikacji] = []
    for pub in KALENDARZ:
        rok = _rok_graniczny(dzisiaj, pub.do)
        granica = date(rok, *pub.do)
        identyfikator = f"{PREFIKS_POZYCJI}{pub.identyfikator}:{rok}"
        if dzisiaj <= granica:
            wynik.append(
                StanPublikacji(
                    identyfikator=identyfikator,
                    publikacja=pub,
                    rok_graniczny=rok,
                    stan="ok",
                    brakujace=(),
                    potwierdzone_ts=None,
                )
            )
            continue
        # Każdy klucz sprawdzany w swój dzień odmowy: publikacja może zasilać
        # klucze o różnych terminach, a znane na jeden dzień nie znaczy znane
        # na drugi.
        brakujace = tuple(
            BrakujacyKlucz(
                klucz=k.klucz, odmowa=date(rok + 1, *k.odmowa), co=k.co
            )
            for k in pub.klucze
            if k.klucz not in _znane_klucze(date(rok + 1, *k.odmowa))
        )
        if not brakujace:
            wynik.append(
                StanPublikacji(
                    identyfikator=identyfikator,
                    publikacja=pub,
                    rok_graniczny=rok,
                    stan="ok",
                    brakujace=(),
                    potwierdzone_ts=None,
                )
            )
            continue
        ts = potwierdzone.get(identyfikator)
        wynik.append(
            StanPublikacji(
                identyfikator=identyfikator,
                publikacja=pub,
                rok_graniczny=rok,
                stan="potwierdzony" if ts else "brak",
                brakujace=brakujace,
                potwierdzone_ts=ts,
            )
        )
    return tuple(wynik)


def braki(conn: sqlite3.Connection, *, dzisiaj: date) -> tuple[Brak, ...]:
    """Oczekiwane publikacje, których brak po dacie granicznej jest widoczny
    w rejestrze i niepotwierdzony — dane pozycji skrzynki pracy."""
    return tuple(
        Brak(
            identyfikator=s.identyfikator,
            publikacja=s.publikacja,
            rok_graniczny=s.rok_graniczny,
            brakujace=s.brakujace,
        )
        for s in stan_kalendarza(conn, dzisiaj=dzisiaj)
        if s.stan == "brak"
    )


def _data_odmowy_napis(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def tytul_braku(brak: Brak) -> str:
    rok_odmowy = brak.brakujace[0].odmowa.year
    return f"Brak publikacji: {brak.publikacja.nazwa_krotka} na {rok_odmowy} r."


def zdanie_braku(brak: Brak) -> str:
    """„Brak publikacji X na rok R, program odmówi Y od D" z przepisem —
    jedno zdanie o skutku, jedno o podstawie terminu."""
    czesci = " oraz ".join(
        f"{k.co} od {_data_odmowy_napis(k.odmowa)}" for k in brak.brakujace
    )
    return (
        f"Oczekiwana publikacja nie nadeszła po dacie granicznej, a rejestr "
        f"reguł nie zna jej wartości: program odmówi {czesci}. Podstawa "
        f"terminu: {brak.publikacja.przepis_terminu}."
    )


def naprawa_braku(brak: Brak) -> str:
    """Czym pozycję zdjąć: reguła w rejestrze (program liczy dalej) albo
    potwierdzenie przeglądu (człowiek przyjął do wiadomości)."""
    return (
        "Dopisz reguły do rejestru (podatki/rejestr_regul.py i moduł "
        f"stawki) albo potwierdź przegląd: python -m eliczydlo monitoring "
        f"potwierdz --pozycja {brak.identyfikator}"
    )


def potwierdz(
    conn: sqlite3.Connection,
    identyfikator: str,
    *,
    dzisiaj: date | None = None,
    kontekst: Kontekst,
) -> int:
    """Potwierdzenie przeglądu JEDNEJ pozycji kalendarza.

    Odmowa, gdy pozycja o takim identyfikatorze dziś nie istnieje: rok bez
    okna, rok z regułami w rejestrze albo pozycja już potwierdzona. Bez tej
    odmowy `potwierdz` z dowolnym napisem uciszałby przyszłe lata, których
    nikt jeszcze nie przejrzał. Ślad przeglądu zostaje w dzienniku."""
    stan = {
        s.identyfikator: s
        for s in stan_kalendarza(conn, dzisiaj=dzisiaj or date.today())
    }
    biezacy = stan.get(identyfikator)
    if biezacy is None or biezacy.stan != "brak":
        raise NieprawidloweDaneError(
            f"Pozycja {identyfikator} nie jest dziś w skrzynce: rok bez "
            "okna, rok już znany rejestrowi albo przegląd już potwierdzony.",
            kod="monitoring.pozycja_nieaktualna",
        )
    with operacja(conn, kontekst), transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO monitoring_potwierdzenia (identyfikator) VALUES (?)",
            (identyfikator,),
        )
        wiersz_id = int(kursor.lastrowid or 0)
        dziennik.zapisz(
            conn,
            operacja=OPERACJA_POTWIERDZENIA,
            encja="monitoring_potwierdzenia",
            encja_id=wiersz_id,
            dane_po={"identyfikator": identyfikator},
        )
    return wiersz_id


def raport_kalendarza(
    conn: sqlite3.Connection, *, dzisiaj: date
) -> tuple[str, ...]:
    """Gotowe wiersze `monitoring stan` — każdy stan ma własną treść, bo
    „ok" bez uzasadnienia wyglądałoby jak ozdobnik."""
    wiersze = [
        f"Kalendarz publikacji na dzień {dzisiaj.isoformat()}"
    ]
    for s in stan_kalendarza(conn, dzisiaj=dzisiaj):
        granica = date(s.rok_graniczny, *s.publikacja.do)
        okno = (
            f"{date(s.rok_graniczny, *s.publikacja.od).strftime('%d.%m')}"
            f"-{granica.strftime('%d.%m.%Y')}"
        )
        if s.stan == "ok":
            rok_odmowy = s.rok_graniczny + 1
            wiersze.append(
                f"[ok]           {s.publikacja.nazwa_krotka} (okno {okno}): "
                f"rejestr zna wartości na {rok_odmowy} r."
            )
        elif s.stan == "potwierdzony":
            assert s.potwierdzone_ts is not None
            wiersze.append(
                f"[potwierdzony] {s.publikacja.nazwa_krotka} "
                f"({s.identyfikator}): brak przyjęty do wiadomości "
                f"{s.potwierdzone_ts}"
            )
        else:
            brak = Brak(
                identyfikator=s.identyfikator,
                publikacja=s.publikacja,
                rok_graniczny=s.rok_graniczny,
                brakujace=s.brakujace,
            )
            wiersze.append(
                f"[brak]         {s.publikacja.nazwa_krotka} (okno {okno}): "
                + zdanie_braku(brak)
            )
            wiersze.append(f"               {naprawa_braku(brak)}")
    return tuple(wiersze)
