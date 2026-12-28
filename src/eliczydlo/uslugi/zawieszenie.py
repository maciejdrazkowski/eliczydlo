"""Zawieszenie działalności wpisane do CEIDG albo do KRS (tabela `okres_zawieszenia`,
migracje 0185 i 0198).

Ta warstwa zapisuje i odczytuje okresy oraz odmawia zapisu, gdy program
wie, że zawieszenie byłoby nieważne: krótsze niż 30 dni (art. 23 ust. 1
ustawy Prawo przedsiębiorców; wyjątek dla pełnego lutego z art. 23 ust. 3),
nakładające się na inny okres, albo w czasie, gdy przedsiębiorca ma pracownika
w umowie placowej bez potwierdzonego urlopu z art. 22 ust. 2 tej ustawy.
Skutki zawieszenia (JPK, składki, zaliczki, faktury, odpis) liczą moduły
domenowe przez `podatki.profil.czy_zawieszona` i `zawieszony_caly_okres`.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul, skladka_roczna
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place.zasilki import URLOPY_ART_22, WARUNEK_ART_22
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi.wejscie import operacja


#: Kod kraju i identyfikator, tak jak kol. 5 KPiR (dla PL: „PL” + NIP).
_IDENTYFIKATOR_KONTRAHENTA = re.compile(r"[A-Z]{2}[0-9A-Z]+")


def minimalny_okres_dni(na_dzien: date) -> int:
    """Najkrótsze zawieszenie wpisywane do CEIDG (art. 23 ust. 1) i do KRS (art. 23 ust. 2), z rejestru reguł."""
    return int(rejestr_regul.wartosc(rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI, na_dzien))


def _pelny_luty(od: date, do: date) -> bool:
    """Art. 23 ust. 3 ustawy Prawo przedsiębiorców: zawieszenie obejmujące wyłącznie
    pełny miesiąc luty danego roku ma minimum równe liczbie dni lutego, czyli zawsze
    przechodzi, gdy zaczyna się 1 lutego i kończy ostatnim dniem lutego."""
    koniec_lutego = date(od.year, 3, 1) - timedelta(days=1)
    return od == date(od.year, 2, 1) and do == koniec_lutego

#: Najdłuższe zawieszenie w KRS: 24 miesiące (art. 23 ust. 2 ustawy Prawo przedsiębiorców).
#: W KRS zawieszenie nie bywa bezterminowe, więc ten limit obowiązuje zawsze.
MAKSYMALNY_OKRES_KRS_MIESIECY = 24

REJESTR_CEIDG = "ceidg"
REJESTR_KRS = "krs"

@dataclass(frozen=True)
class Zawieszenie:
    id: int
    od: date
    #: `None` = zawieszenie bezterminowe (tylko w CEIDG).
    do: date | None
    podstawa: str
    rejestr: str
    #: Metoda kasowa PIT (art. 14c) dla przychodów i kosztów tego okresu: `True`
    #: zostają w podstawie składki, `False` wyłączone, `None` = nie odpowiedziano.
    przychody_kasowe: bool | None


def _parsuj_date(tekst: str, nazwa_pola: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą dla pola „{nazwa_pola}”, wpisz jako "
            "RRRR-MM-DD, np. 2027-02-01."
        )


def _z_wiersza(w: sqlite3.Row) -> Zawieszenie:
    return Zawieszenie(
        id=int(w[0]),
        od=date.fromisoformat(w[1]),
        do=date.fromisoformat(w[2]) if w[2] else None,
        podstawa=w[3],
        rejestr=w[4],
        przychody_kasowe=None if w[5] is None else bool(w[5]),
    )


def lista(conn: sqlite3.Connection) -> list[Zawieszenie]:
    """Wszystkie okresy zawieszenia, od najwcześniejszego."""
    wiersze = conn.execute(
        "SELECT id, od, do, podstawa, rejestr, przychody_kasowe FROM okres_zawieszenia ORDER BY od"
    ).fetchall()
    return [_z_wiersza(w) for w in wiersze]


def _nakladajace(
    conn: sqlite3.Connection, od: date, do: date | None
) -> list[Zawieszenie]:
    koniec = do.isoformat() if do else "9999-12-31"
    wiersze = conn.execute(
        "SELECT id, od, do, podstawa, rejestr, przychody_kasowe FROM okres_zawieszenia "
        "WHERE od <= ? AND COALESCE(do, '9999-12-31') >= ? ORDER BY od",
        (koniec, od.isoformat()),
    ).fetchall()
    return [_z_wiersza(w) for w in wiersze]


def nachodzace_na_okres(
    conn: sqlite3.Connection, od: date, do: date | None
) -> Zawieszenie | None:
    """Pierwsze zawieszenie nachodzące na okres od `od` do `do` (`None` = bezterminowo) albo `None`."""
    nakladajace = _nakladajace(conn, od, do)
    return nakladajace[0] if nakladajace else None


def opis_zakresu(zawieszenie: Zawieszenie) -> str:
    """„od 1.03.2027 do 31.03.2027” albo „bezterminowo”, do komunikatów odmowy."""
    koniec = f"do {zawieszenie.do.isoformat()}" if zawieszenie.do else "bezterminowo"
    return f"od {zawieszenie.od.isoformat()} {koniec}"


def _pracownicy_w_okresie(
    conn: sqlite3.Connection, od: date, do: date | None
) -> list[place_kartoteka.UmowaPlacowa]:
    """Umowy o pracę nachodzące na okres. Art. 22 ustawy Prawo przedsiębiorców
    dotyczy pracowników, a umowy zlecenia i powołania pracownikami nie są."""
    koniec = do or date(9999, 12, 31)
    return [
        u
        for u in place_kartoteka.lista_umow(conn)
        if u.rodzaj == "umowa_o_prace"
        and u.obowiazuje_od <= koniec
        and (u.obowiazuje_do or date(9999, 12, 31)) >= od
    ]


def _dodaj_miesiace(dzien: date, miesiace: int) -> date:
    """`dzien` przesunięty o `miesiace` miesięcy, dzień przycięty do długości miesiąca
    (31.01 + 1 miesiąc = 28.02 albo 29.02)."""
    indeks = dzien.month - 1 + miesiace
    rok, miesiac = dzien.year + indeks // 12, indeks % 12 + 1
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(dzien.day, ostatni))


def _wymagaj_rejestru(cfg: Konfiguracja) -> str:
    """Rejestr wpisu zawieszenia: KRS dla spółki, CEIDG dla jednoosobowej działalności.
    Forma z configu wybiera gałąź; nieznana forma odmawia tam, gdzie ją czyta
    `ksiegi_dokumenty.prowadzi_ksiegi_handlowe`."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return REJESTR_KRS
    uslugi_kpir.wymagaj_kpir(cfg)
    return REJESTR_CEIDG


def sprawdz(
    conn: sqlite3.Connection,
    od: date,
    do: date | None,
    podstawa: str,
    rejestr: str = REJESTR_CEIDG,
    urlopy: dict[int, str] | None = None,
) -> None:
    """Odmowy przed wpisem. Każda nazywa przyczynę i to, co zrobić.

    Wywołuje ją `dodaj` przed zapisem, a `dodaj` jest jedyną drogą zapisu,
    więc odmowa nie zostawia wiersza."""
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj podstawę zawieszenia, np. numer wniosku albo wpis do KRS. Program nie "
            "przyjmuje zawieszenia bez wskazania, skąd wiadomo o jego dacie."
        )
    if do is not None:
        if do < od:
            raise NieprawidloweDaneError(
                f"Koniec zawieszenia {do.isoformat()} jest przed jego początkiem "
                f"{od.isoformat()}."
            )
        dni = (do - od).days + 1
        minimum = minimalny_okres_dni(od)
        # Wyjątek art. 23 ust. 3 (zawieszenie wyłącznie na pełny luty) obowiązuje dla każdego rejestru.
        wyjatek_luty = _pelny_luty(od, do)
        if dni < minimum and not wyjatek_luty:
            podstawa_ustawy = "art. 23 ust. 1" if rejestr == REJESTR_CEIDG else "art. 23 ust. 2"
            raise NieprawidloweDaneError(
                f"Zawieszenie od {od.isoformat()} do {do.isoformat()} trwa {dni} dni. "
                f"Najkrótsze zawieszenie wpisywane do {_nazwa_rejestru(rejestr)} to {minimum} dni: "
                f"„niekrótszy jednak niż {minimum} dni” ({podstawa_ustawy} ustawy Prawo "
                "przedsiębiorców). Wpisz dłuższy okres albo, gdy zawieszenie ma objąć cały luty, "
                "okres od 1.02 do ostatniego dnia lutego: art. 23 ust. 3 mówi o zawieszeniu "
                "„wyłącznie pełny miesiąc luty danego roku kalendarzowego”."
            )
    if rejestr == REJESTR_KRS:
        if do is None:
            raise NieprawidloweDaneError(
                "Zawieszenie spółki w KRS ma koniec: podaj ostatni dzień zawieszenia (dzień przed wznowieniem), najdalej "
                f"{MAKSYMALNY_OKRES_KRS_MIESIECY} miesięcy od początku (art. 23 ust. 2 "
                "ustawy Prawo przedsiębiorców). Bezterminowe zawieszenie spółki nie istnieje."
            )
        najdalej = _dodaj_miesiace(od, MAKSYMALNY_OKRES_KRS_MIESIECY) - timedelta(days=1)
        if do > najdalej:
            raise NieprawidloweDaneError(
                f"Zawieszenie spółki w KRS trwa najdłużej {MAKSYMALNY_OKRES_KRS_MIESIECY} miesięcy "
                f"(art. 23 ust. 2 ustawy Prawo przedsiębiorców). Koniec {do.isoformat()} jest po "
                f"{najdalej.isoformat()}. Wpisz wcześniejszy ostatni dzień zawieszenia."
            )
    nakladajace = _nakladajace(conn, od, do)
    if nakladajace:
        wiersz = nakladajace[0]
        zakres = f"od {wiersz.od.isoformat()} " + (
            f"do {wiersz.do.isoformat()}" if wiersz.do else "bezterminowo"
        )
        raise NieprawidloweDaneError(
            f"Ten okres nachodzi na zawieszenie {zakres} (nr {wiersz.id}). "
            "Okresy zawieszenia nie mogą się nakładać."
        )
    umowy = _pracownicy_w_okresie(conn, od, do)
    potwierdzone = urlopy or {}
    nieznane = [id_umowy for id_umowy in potwierdzone if id_umowy not in {u.id for u in umowy}]
    if nieznane:
        raise NieprawidloweDaneError(
            f"Potwierdzono urlop dla umowy nr {nieznane[0]}, a w tym okresie nie ma takiej umowy o pracę. "
            "Wpisz numer umowy z listy pracowników z komunikatu albo usuń to potwierdzenie."
        )
    bez_potwierdzenia = [u for u in umowy if u.id not in potwierdzone]
    if bez_potwierdzenia:
        opis = ", ".join(
            f"nr {u.id} {u.imie} {u.nazwisko} (umowa od {u.obowiazuje_od.isoformat()})"
            for u in bez_potwierdzenia
        )
        raise NieprawidloweDaneError(
            f"W tym okresie są zatrudnieni pracownicy: {opis}. {WARUNEK_ART_22} Przykład: 3=wychowawczy "
            f"(rodzaje: {', '.join(URLOPY_ART_22)}). Pracownik bez takiego urlopu blokuje zawieszenie: "
            "wtedy zakończ umowę w kartotece placowej albo wybierz okres bez zatrudnienia."
        )
    for umowa in umowy:
        zasilek = _zasilek_319_z_praca(conn, umowa.id, od)
        if zasilek is not None:
            okres_od, okres_do, wymiar = zasilek
            raise NieprawidloweDaneError(
                f"Pracownik nr {umowa.id} {umowa.imie} {umowa.nazwisko} ma zasiłek 319 (urlop rodzicielski) "
                f"z wymiarem pracy {wymiar} za okres od {okres_od} do {okres_do}, a ten okres obejmuje początek "
                f"zawieszenia. Pracownik, który łączy urlop rodzicielski z pracą u tego pracodawcy, nie "
                "daje podstawy do zawieszenia (art. 22 ust. 2 ustawy Prawo przedsiębiorców). Wybierz okres poza "
                "tym zasiłkiem albo popraw zasiłek w kartotece (wymiar 0, gdy pracownik nie pracuje)."
            )


def _zasilek_319_z_praca(
    conn: sqlite3.Connection, umowa_id: int, od: date
) -> tuple[str, str, str] | None:
    """Zasiłek 319 z wymiarem pracy powyżej 0, który obejmuje początek zawieszenia (`od`): `(okres_od,
    okres_do, wymiar)`. Taki zasiłek znaczy, że pracownik łączy urlop rodzicielski z pracą u tego pracodawcy,
    więc art. 22 ust. 2 nie pozwala zawiesić działalności."""
    wiersz = conn.execute(
        "SELECT okres_od, okres_do, wymiar_pracy FROM nieobecnosc_zus_rsa "
        "WHERE umowa_placowa_id = ? AND kod_swiadczenia = '319' "
        "AND CAST(COALESCE(wymiar_pracy, '0') AS REAL) > 0 "
        "AND okres_od <= ? AND okres_do >= ? ORDER BY okres_od LIMIT 1",
        (umowa_id, od.isoformat(), od.isoformat()),
    ).fetchone()
    return None if wiersz is None else (wiersz[0], wiersz[1], wiersz[2])


def _nazwa_rejestru(rejestr: str) -> str:
    return "KRS" if rejestr == REJESTR_KRS else "CEIDG"


def parsuj_urlopy(tekst: str) -> dict[int, str]:
    """Potwierdzenia urlopów z art. 22 ust. 2: `numer umowy=rodzaj`, rozdzielone przecinkami,
    np. `3=wychowawczy,4=rodzicielski`. Pusty tekst to brak potwierdzeń."""
    wynik: dict[int, str] = {}
    for czesc in tekst.split(","):
        czesc = czesc.strip()
        if not czesc:
            continue
        numer, znak, rodzaj = czesc.partition("=")
        numer = numer.strip()
        rodzaj = rodzaj.strip()
        if not znak or not numer.isdigit() or rodzaj not in URLOPY_ART_22:
            raise NieprawidloweDaneError(
                f"„{czesc}” nie jest potwierdzeniem urlopu. Wpisz numer umowy, znak = i rodzaj "
                f"urlopu, np. 3=wychowawczy. Rodzaje: {', '.join(URLOPY_ART_22)}."
            )
        id_umowy = int(numer)
        if id_umowy in wynik:
            raise NieprawidloweDaneError(f"Umowa nr {id_umowy} jest potwierdzona dwa razy.")
        wynik[id_umowy] = rodzaj
    return wynik


def dodaj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    od_tekst: str,
    do_tekst: str | None,
    podstawa: str,
    urlopy_tekst: str = "",
) -> int:
    """Wpisuje zawieszenie do CEIDG albo KRS i zwraca jego id. `do_tekst` to ostatni
    dzień zawieszenia, włącznie; dzień wznowienia do niego się nie wlicza. Pusty `do_tekst`
    znaczy zawieszenie bezterminowe (tylko JDG; spółka musi podać koniec). `urlopy_tekst`
    to potwierdzenia urlopów pracowników (`parsuj_urlopy`); bez nich zatrudnienie blokuje zawieszenie."""
    rejestr = _wymagaj_rejestru(cfg)
    od = _parsuj_date(od_tekst, "Od")
    do = _parsuj_date(do_tekst, "Do") if do_tekst and do_tekst.strip() else None
    urlopy = parsuj_urlopy(urlopy_tekst)
    with operacja(conn, kontekst), transakcja(conn):
        sprawdz(conn, od, do, podstawa, rejestr, urlopy)
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES (?, ?, ?, ?)",
                (od.isoformat(), do.isoformat() if do else None, podstawa.strip(), rejestr),
            )
        )
        # Rodzaj `rodzicielski` to oświadczenie, że pracownik nie łączy urlopu z pracą u tego pracodawcy.
        # Zapisujemy je osobno, żeby z dziennika widać było, kto je złożył i na jakiej podstawie.
        nie_laczy = sorted(id_umowy for id_umowy, rodzaj in urlopy.items() if rodzaj == "rodzicielski")
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_zapisane",
            encja="okres_zawieszenia",
            encja_id=id_nowy,
            dane_po={
                "od": od.isoformat(),
                "do": do.isoformat() if do else None,
                "podstawa": podstawa.strip(),
                "rejestr": rejestr,
                # Potwierdzenie z art. 22 ust. 2 zapisane wprost: kto i na jakim urlopie.
                "urlopy": {str(id_umowy): rodzaj for id_umowy, rodzaj in urlopy.items()},
                "oswiadczenie_nie_laczy_z_praca": nie_laczy,
            },
        )
    return id_nowy


def usun(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, zawieszenie_id: int
) -> None:
    """Usuwa błędnie wpisany okres. Zapis zostaje w dzienniku zdarzeń."""
    _wymagaj_rejestru(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT od, do, podstawa, rejestr FROM okres_zawieszenia WHERE id = ?",
            (zawieszenie_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma okresu zawieszenia nr {zawieszenie_id}.")
        conn.execute("DELETE FROM okres_zawieszenia WHERE id = ?", (zawieszenie_id,))
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_usuniete",
            encja="okres_zawieszenia",
            encja_id=zawieszenie_id,
            dane_przed={"od": wiersz[0], "do": wiersz[1], "podstawa": wiersz[2], "rejestr": wiersz[3]},
        )


def wznow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    zawieszenie_id: int,
    *,
    data_wznowienia_tekst: str,
) -> None:
    """Wznowienie wykonywania działalności w zawieszeniu wpisanym do rejestru (art. 24 ust. 2-3
    ustawy Prawo przedsiębiorców). Dzień wznowienia do okresu się nie wlicza, więc `do` staje się
    dniem przed nim. Zawieszenie bezterminowe dostaje koniec, a okres tylko się skraca. Zmiana trafia
    do dziennika z wartością poprzednią; przychody kasowe zostają bez zmian."""
    _wymagaj_rejestru(cfg)
    wznowienie = _parsuj_date(data_wznowienia_tekst, "Data wznowienia")
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT od, do, rejestr FROM okres_zawieszenia WHERE id = ?", (zawieszenie_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma okresu zawieszenia nr {zawieszenie_id}.")
        od = date.fromisoformat(wiersz[0])
        stary_do = date.fromisoformat(wiersz[1]) if wiersz[1] else None
        nowy_do = wznowienie - timedelta(days=1)
        if nowy_do < od:
            raise NieprawidloweDaneError(
                f"Wznowienie {wznowienie.isoformat()} nie może być w dniu początku zawieszenia "
                f"{od.isoformat()} ani przed nim. Wpisz dzień po {od.isoformat()}."
            )
        if stary_do is not None and nowy_do > stary_do:
            raise NieprawidloweDaneError(
                f"Wznowienie {wznowienie.isoformat()} jest po końcu zawieszenia nr {zawieszenie_id} "
                f"({stary_do.isoformat()}). Wznowienie tylko skraca zawieszenie."
            )
        dni = (nowy_do - od).days + 1
        minimum = minimalny_okres_dni(od)
        if dni < minimum and not _pelny_luty(od, nowy_do):
            podstawa_ustawy = "art. 23 ust. 2" if wiersz[2] == REJESTR_KRS else "art. 23 ust. 1"
            raise NieprawidloweDaneError(
                f"Zawieszenie od {od.isoformat()} do wznowienia trwałoby {dni} dni, a najkrótsze "
                f"to {minimum} dni ({podstawa_ustawy} ustawy Prawo przedsiębiorców). Najwcześniejsze "
                f"wznowienie: {(od + timedelta(days=minimum)).isoformat()}."
            )
        conn.execute(
            "UPDATE okres_zawieszenia SET do = ? WHERE id = ?", (nowy_do.isoformat(), zawieszenie_id)
        )
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_wznowione",
            encja="okres_zawieszenia",
            encja_id=zawieszenie_id,
            dane_przed={"do": wiersz[1]},
            dane_po={"do": nowy_do.isoformat(), "wznowienie": wznowienie.isoformat()},
        )


def ustaw_przychody_kasowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    zawieszenie_id: int,
    *,
    kasowe: bool,
) -> None:
    """Odpowiedź na pytanie z art. 14c PIT dla przychodów i kosztów okresu zawieszenia.

    `kasowe=True`: rozliczane metodą kasową, zostają w podstawie składki (art. 81 ust.
    2zd pkt 1 ustawy o świadczeniach opieki zdrowotnej). `kasowe=False`: wyłączane z
    podstawy. Od tej odpowiedzi zależy roczne rozliczenie składki, więc zmiana trafia
    do dziennika zdarzeń z wartością poprzednią."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT przychody_kasowe FROM okres_zawieszenia WHERE id = ?",
            (zawieszenie_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma okresu zawieszenia nr {zawieszenie_id}.")
        conn.execute(
            "UPDATE okres_zawieszenia SET przychody_kasowe = ? WHERE id = ?",
            (int(kasowe), zawieszenie_id),
        )
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_przychody_kasowe",
            encja="okres_zawieszenia",
            encja_id=zawieszenie_id,
            dane_przed={"przychody_kasowe": wiersz[0]},
            dane_po={"przychody_kasowe": int(kasowe)},
        )


def ustaw_wpis_kasowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    kpir_wpis_id: int,
    kasowy: bool,
) -> str:
    """Odpowiedź o metodzie kasowej (art. 14c PIT) dla jednego wpisu KPiR w okresie zawieszenia. Dotyczy
    korekty albo faktury zaliczkowej, której seria nie mówi o metodzie, więc odpowiedź rozstrzyga, czy
    przychód zostaje w podstawie składki. Wpis musi mieć datę w okresie zawieszenia: poza nim odpowiedź
    nie ma znaczenia dla podstawy. Zmiana trafia do dziennika z wartością poprzednią.

    Zwraca zdanie o zapisie. CLI, okno i strona pokazują je tak samo."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wpis = conn.execute(
            "SELECT w.data_zdarzenia, w.lp, w.kol5_id_podatkowy_kraj, w.kol11_razem_przychod, "
            "w.zrodlo_typ, f.seria "
            "FROM kpir_wpis AS w LEFT JOIN faktura_sprzedazy AS f "
            "ON w.zrodlo_typ = 'faktura_sprzedazy' AND f.id = w.zrodlo_id "
            "WHERE w.id = ?",
            (kpir_wpis_id,),
        ).fetchone()
        if wpis is None:
            raise NieprawidloweDaneError(f"Nie ma wpisu KPiR nr {kpir_wpis_id}.")
        if conn.execute(
            "SELECT 1 FROM okres_zawieszenia WHERE ? BETWEEN od AND COALESCE(do, '9999-12-31')",
            (wpis[0],),
        ).fetchone() is None:
            raise NieprawidloweDaneError(
                f"Wpis KPiR nr {kpir_wpis_id} z dnia {wpis[0]} nie jest w żadnym okresie zawieszenia. "
                "Odpowiedź o metodzie kasowej wpisu dotyczy tylko wpisów z datą w zawieszeniu."
            )
        # Odpowiedź dotyczy dokładnie tego, o co pyta roczne rozliczenie (`skladka_roczna.wymaga_odpowiedzi_o_metodzie`).
        # Każdy inny wpis dostaje odmowę przed zapisem, bo „tak” albo „nie” nie zmieniłoby jego podstawy.
        if not skladka_roczna.wymaga_odpowiedzi_o_metodzie(zrodlo_typ=wpis[4], kol5=wpis[2], seria=wpis[5]):
            raise NieprawidloweDaneError(
                f"Wpis KPiR nr {kpir_wpis_id} z dnia {wpis[0]} nie jest sprzedażą, którą rozstrzyga ta odpowiedź: "
                "rozstrzyga ją tylko korekta, faktura zaliczkowa albo rozliczenie od kontrahenta z identyfikatorem "
                "podatkowym. Dla tego wpisu program o metodę nie pyta, więc odpowiedź nie zmieni podstawy składki."
            )
        poprzednio = conn.execute(
            "SELECT kasowy FROM zawieszenie_wpis_kasowy WHERE kpir_wpis_id = ?", (kpir_wpis_id,)
        ).fetchone()
        conn.execute(
            "INSERT INTO zawieszenie_wpis_kasowy (kpir_wpis_id, kasowy) VALUES (?, ?) "
            "ON CONFLICT(kpir_wpis_id) DO UPDATE SET kasowy = excluded.kasowy",
            (kpir_wpis_id, int(kasowy)),
        )
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_wpis_kasowy",
            encja="zawieszenie_wpis_kasowy",
            encja_id=kpir_wpis_id,
            dane_przed={"kasowy": None if poprzednio is None else poprzednio[0]},
            dane_po={"kasowy": int(kasowy)},
        )
    data_wpisu, lp, kontrahent, kwota = wpis
    return (
        f"Zapisano metodę kasową wpisu KPiR nr {kpir_wpis_id} (Lp. {lp}, {data_wpisu}, "
        f"kontrahent {kontrahent or ''}, przychód {kwota} zł): {'tak' if kasowy else 'nie'}."
    )


def ustaw_podmiot_powiazany(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    identyfikator: str,
    podmiot_powiazany: bool,
) -> None:
    """Odpowiedź, czy kontrahent jest podmiotem powiązanym (art. 23m ust. 1 pkt 4 ustawy o
    PIT). Bez niej program nie wie, czy przychód od tego kontrahenta jest z metody kasowej
    (art. 14c ust. 5 pkt 1), więc przy odpowiedzi „tak” w okresie zawieszenia odmawia.
    Zmiana trafia do dziennika z wartością poprzednią."""
    uslugi_kpir.wymagaj_kpir(cfg)
    klucz = identyfikator.strip().upper()
    if not _IDENTYFIKATOR_KONTRAHENTA.fullmatch(klucz):
        raise NieprawidloweDaneError(
            f"„{identyfikator}” nie jest identyfikatorem kontrahenta. Wpisz kod kraju i numer "
            "tak jak w KPiR, np. PL1234567890."
        )
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT podmiot_powiazany FROM kontrahent_powiazany WHERE identyfikator = ?",
            (klucz,),
        ).fetchone()
        conn.execute(
            "INSERT INTO kontrahent_powiazany (identyfikator, podmiot_powiazany) VALUES (?, ?) "
            "ON CONFLICT(identyfikator) DO UPDATE SET podmiot_powiazany = excluded.podmiot_powiazany",
            (klucz, int(podmiot_powiazany)),
        )
        dziennik.zapisz(
            conn,
            operacja="kontrahent_podmiot_powiazany",
            encja="kontrahent_powiazany",
            dane_przed={"podmiot_powiazany": None if wiersz is None else wiersz[0]},
            dane_po={"podmiot_powiazany": int(podmiot_powiazany), "identyfikator": klucz},
        )

