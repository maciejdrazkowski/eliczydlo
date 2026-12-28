"""Warstwa usług podatku dochodowego od osób prawnych — jedyna brama do
ewidencji CIT.


## Dlaczego to jest OSOBNY moduł, a nie gałąź w `uslugi/podatki.py`

`uslugi/podatki.py` liczy PIT osoby fizycznej i składkę zdrowotną
przedsiębiorcy: 2299 linii, w których każde wyliczenie czyta KPiR,
profil podatkowy z formą `liniowy/skala/ryczalt` i stawki PIT. Gałąź
CIT-owa w tym pliku byłaby warunkiem „czy to spółka" postawionym w
module, który obsługuje jednoosobową działalność — dokładnie to, czego
zakazuje decyzja i czego pilnuje reguła architektury 
(`test_uslugi_ksiegi_dokumenty.test_moduly_domenowe_nie_pytaja_o_forme_
prawna`).

Symetria jest ta sama, co przy parze `uslugi.kpir` ↔ `uslugi.ksiegi`:
dwa tory, dwie bramy, żadnego wspólnego `if`. Rozgałęzienie po formie
prawnej mieszka TUTAJ, w jednej funkcji `wymagaj_cit`, i pyta o
`cfg.rodzaj_ksiegi` — czyli o odpowiedź WYPROWADZONĄ z formy prawnej
(`core.config.RODZAJ_KSIEGI`), nie o samą formę. Dopisanie trzeciej
formy prawnej prowadzącej pełne księgi nie wymaga zmiany ani jednej
linii tego pliku.

## Co tu jest, czego nie ma w `podatki/cit.py`

Koperta kontekstu i sprawdzenie podmiotu (`uslugi.wejscie.operacja`)
przy każdej mutacji oraz wydruk do `20_BIEZACE/`. Sama arytmetyka
dochodu, stawki i zaliczek zostaje w module domenowym — tak samo jak
`uslugi.ksiegi` nie liczy sald, tylko je udostępnia.

## Czego ten moduł nie robi

Nie księguje podatku. Dekret Wn 870 „Podatek dochodowy" / Ma 223
„Rozrachunki z tytułu podatku dochodowego od osób prawnych" jest
zapisem w księgach i idzie przez `uslugi.ksiegi.zaksieguj_dekret` — tą
samą drogą, co każdy inny dekret. Osobne polecenie „zaksięguj CIT"
byłoby drugą drogą do dziennika, która wygląda inaczej niż wszystkie
pozostałe, a robi to samo.
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import httpx

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, kwota_groszy, parsuj_kwote
from eliczydlo.core.pliki import pisarz_csv
from eliczydlo.kpir import kst as kpir_kst
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.podatki import rejestr_regul
from eliczydlo.kursy import nbp
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi.model import OkresObrotowy, RecznyNkup
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki.cit import (
    CzestotliwoscZaliczek,
    DochodPodatkowy,
    EwidencjaRoczna,
    KorektaDochodu,
    KursRokuPodatkowego,
    PotwierdzenieStawki,
    ProfilCit,
    RodzajRoznicy,
    RoznicaPodatkowa,
    StatusPodatnika,
    Zaliczka,
)
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import zdarzenia_podmiotu
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "CzestotliwoscZaliczek",
    "KandydatZlegoDlugu",
    "kandydaci_zlych_dlugow",
    "ujmij_nkup_samochodu",
    "ujmij_zly_dlug",
    "DochodPodatkowy",
    "EwidencjaRoczna",
    "KorektaDochodu",
    "ProfilCit",
    "PodatkiError",
    "RodzajRoznicy",
    "RoznicaPodatkowa",
    "StatusPodatnika",
    "Zaliczka",
    "dochod_podatkowy",
    "eksportuj_ewidencje_roczna",
    "ewidencja_roczna",
    "historia_profili",
    "kurs_roku_art38ae",
    "miesiace_do_zaksiegowania",
    "miesiace_zaliczek",
    "podatek_do_poprzedniej_zaliczki",
    "PotwierdzenieStawki",
    "potwierdz_stawke",
    "potwierdzenie_stawki",
    "KursRokuPodatkowego",
    "ustaw_dzialalnosc_art38ae",
    "zapisz_kurs_roku_art38ae",
    "profil",
    "profil_lub_brak",
    "RecznyNkup",
    "reczne_nkupy_bez_dekretu",
    "roznice",
    "ustal_profil",
    "usun_roznice",
    "wiersze_ewidencji",
    "wymagaj_cit",
    "zaliczka",
    "uzupelnij_roznice",
    "zapisz_roznice",
]

#: Rodzaj księgi, przy którym CIT ma sens. Ten sam napis, co
#: `uslugi.ksiegi_dokumenty.RODZAJ_KSIEGI_DEKRETOWANEJ`, i celowo NIE
#: importowany stamtąd: tamten moduł opisuje dekretację dokumentów, a
#: ten podatek dochodowy — wspólny import zawiązałby zależność między
#: dwoma torami, których jedynym punktem styku jest wartość napisu.
RODZAJ_KSIEGI_CIT = "ksiegi_handlowe"


def wymagaj_cit(cfg: Konfiguracja) -> None:
    """Odmawia ewidencji CIT podmiotowi, który płaci PIT.

    To jest CAŁE rozgałęzienie po formie prawnej w tym torze. Odmowa, a
    nie puste zestawienie: dochód podatkowy jednoosobowej działalności
    ISTNIEJE, tylko liczy się z KPiR i wchodzi do PIT-36L — pokazanie
    zera CIT-u byłoby zdaniem fałszywym, a nie brakiem danych."""
    if cfg.rodzaj_ksiegi == RODZAJ_KSIEGI_CIT:
        return
    raise KonfiguracjaError(
        f"Podmiot o forma_prawna = {cfg.forma_prawna!r} prowadzi "
        f"{cfg.rodzaj_ksiegi!r} i płaci podatek dochodowy od osób "
        "FIZYCZNYCH — CIT-u nie płaci wcale.\n"
        "CO ZROBIĆ: podatek dochodowy jednoosobowej działalności liczą "
        "`podatki zaliczka` i `podatki pit36l`. Forma prawna jest "
        "tożsamością podmiotu i nie zmienia się przełącznikiem — spółka to "
        "osobny podmiot, założony `podmiot zaloz --forma sp_zoo`.", kod="konfiguracja.forma_prawna_bez_cit"
    )


# ---------------------------------------------------------------------
# Kartoteka podatkowa
# ---------------------------------------------------------------------


def ustal_profil(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    status_podatnika: StatusPodatnika,
    czestotliwosc_zaliczek: CzestotliwoscZaliczek,
    podstawa: str,
) -> int:
    """Zapisuje kartotekę podatkową spółki obowiązującą od danego dnia.
    Poprzednia zostaje domknięta, nie nadpisana."""
    with operacja(conn, kontekst):
        return podatki_cit.ustal_profil(
            conn,
            obowiazuje_od=obowiazuje_od,
            status_podatnika=status_podatnika,
            czestotliwosc_zaliczek=czestotliwosc_zaliczek,
            podstawa=podstawa,
        )


def profil_lub_brak(conn: sqlite3.Connection, *, na_dzien: date) -> ProfilCit | None:
    """Kartoteka obowiązująca danego dnia albo `None`. Czysty odczyt, i
    świadomie ten, który NIE odmawia — ekran ma prawo zapytać „czy
    jest?" bez łapania wyjątku."""
    return podatki_cit.profil_lub_brak(conn, na_dzien)


def profil(conn: sqlite3.Connection, *, na_dzien: date) -> ProfilCit:
    """Kartoteka obowiązująca danego dnia — albo odmowa."""
    return podatki_cit.profil(conn, na_dzien)


def historia_profili(conn: sqlite3.Connection) -> list[ProfilCit]:
    """Wszystkie kartoteki, od najstarszej. Czysty odczyt."""
    return podatki_cit.historia_profili(conn)


# ---------------------------------------------------------------------
# Ewidencja różnic
# ---------------------------------------------------------------------


def zapisz_roznice(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    data_ujecia: date,
    rodzaj: RodzajRoznicy,
    kwota: Decimal,
    opis: str,
    podstawa_prawna: str,
    dekret_id: int | None = None,
    charakter: str | None = None,
    rok_ujecia_w_ksiegach: int | None = None,
    potwierdzenie_innego_kosztu: bool = False,
) -> int:
    """Zapisuje jedną korektę dochodu podatkowego i zwraca jej `id`. Przychód niepodatkowy wymaga
    `charakter`, a rok ujęcia w księgach dotyczy kosztu spoza ksiąg (`podatki.cit.zapisz_roznice`).
    `potwierdzenie_innego_kosztu` trafia do dziennika zdarzeń wpisu, gdy człowiek potwierdził, że nkup bez numeru
    dekretu to inny koszt niż limit odpisu samochodu."""
    with operacja(conn, kontekst):
        return podatki_cit.zapisz_roznice(
            conn,
            okres_id=okres_id,
            data_ujecia=data_ujecia,
            rodzaj=rodzaj,
            kwota=kwota,
            opis=opis,
            podstawa_prawna=podstawa_prawna,
            dekret_id=dekret_id,
            charakter=charakter,
            rok_ujecia_w_ksiegach=rok_ujecia_w_ksiegach,
            potwierdzenie_innego_kosztu=potwierdzenie_innego_kosztu,
        )


def zapisz_nkup_bez_dra(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    data_ujecia: date,
    kwota: Decimal,
    opis: str,
    podstawa_prawna: str,
    dekret_id: int | None = None,
    potwierdzenie_innego_kosztu: bool = False,
) -> int:
    """Nkup spółki spoza składek płatnika (np. kara, mandat, reprezentacja zaliczona w koszty w
    księgach): zwykła korekta dochodu, bez wiązania z DRA."""
    return zapisz_roznice(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        data_ujecia=data_ujecia,
        rodzaj="nkup",
        kwota=kwota,
        opis=opis,
        podstawa_prawna=podstawa_prawna,
        dekret_id=dekret_id,
        potwierdzenie_innego_kosztu=potwierdzenie_innego_kosztu,
    )


#: Ile dekretów odpisów odmowa wymienia z numerem, miesiącem i nazwą składnika. Reszta idzie liczbą,
#: żeby zdanie nie rosło z każdym miesiącem.
_ILE_DEKRETOW_ODPISU_W_ODMOWIE = 5


def _dekrety_odpisow_samochodu(
    conn: sqlite3.Connection, okres_id: int, data_ujecia: date
) -> list[tuple[int, str, str]]:
    """Dekrety odpisów samochodu osobowego okresu jako (numer dekretu, miesiąc odpisu, nazwa składnika).
    Dekret stornowany i storno odpadają, bo po stornie odpisu w księgach go nie ma. Rodzaj składnika sprawdza
    `_dekret_odpisu_samochodu_osobowego`. Kolejność: najpierw odpisy z miesiąca daty ujęcia, potem najnowsze."""
    wiersze = conn.execute(
        "SELECT DISTINCT o.dekret_id, o.miesiac, s.nazwa FROM odpis_amortyzacyjny o "
        "JOIN srodek_trwaly s ON s.id = o.srodek_trwaly_id "
        "JOIN dekret d ON d.id = o.dekret_id "
        "WHERE d.okres_id = ? AND d.status <> 'stornowany' AND d.storno_do_dekretu_id IS NULL",
        (okres_id,),
    ).fetchall()
    odpisy = [
        (int(dekret_id), str(miesiac), str(nazwa))
        for dekret_id, miesiac, nazwa in wiersze
        if _dekret_odpisu_samochodu_osobowego(conn, int(dekret_id))
    ]
    najnowsze = sorted(odpisy, key=lambda o: (o[1], o[0]), reverse=True)
    # Sortowanie jest stabilne: odpisy z miesiąca daty ujęcia idą przed resztą,
    # a w obu grupach zostaje kolejność najnowszych.
    return sorted(najnowsze, key=lambda o: o[1] != data_ujecia.strftime("%Y-%m"))


def _wymien_odpisy(odpisy: list[tuple[int, str, str]]) -> str:
    """Numery dekretów odpisów z miesiącem i nazwą składnika, najwyżej `_ILE_DEKRETOW_ODPISU_W_ODMOWIE`.
    Reszta idzie liczbą i wskazaniem, gdzie jej szukać."""
    pokazane = "; ".join(
        f"nr {dekret_id} ({miesiac}, {nazwa})"
        for dekret_id, miesiac, nazwa in odpisy[:_ILE_DEKRETOW_ODPISU_W_ODMOWIE]
    )
    reszta = len(odpisy) - _ILE_DEKRETOW_ODPISU_W_ODMOWIE
    if reszta > 0:
        pokazane += (
            f" i jeszcze {reszta}. Pozostałe są na karcie składnika w ekranie „Środki trwałe” "
            "i w ekranie „Dziennik” (Księgowość)"
        )
    return pokazane


def _sprawdz_nkup_bez_dekretu(
    conn: sqlite3.Connection, *, okres_id: int, data_ujecia: date, podstawa_prawna: str, inny_koszt: bool
) -> None:
    """Ręczny nkup bez numeru dekretu i bez DRA. Limit odpisu bez dekretu nie ma do czego się wiązać, a w okresie
    z odpisem samochodu osobowego program nie zgaduje po opisie, czy wpis jest kosztem tego odpisu."""
    if podstawa_prawna == ksiegi_model.PODSTAWA_NKUP_LIMIT_ODPISU:
        raise NieprawidloweDaneError(
            "Nkup z limitu odpisu samochodu wiąże się z dekretem odpisu: podaj jego numer (`--dekret`). "
            "Bez numeru program nie wie, którego odpisu dotyczy limit, więc nic nie zapisuje.",
            kod="cit.roznica",
        )
    odpisy = _dekrety_odpisow_samochodu(conn, okres_id, data_ujecia)
    # Bez odpisu w okresie nie ma pytania, a potwierdzenie innego kosztu zapisuje się w dzienniku jak każde inne.
    if not odpisy or inny_koszt:
        return
    raise NieprawidloweDaneError(
        f"Dekrety odpisów samochodu osobowego w tym okresie: {_wymien_odpisy(odpisy)}. Program nie rozstrzyga nkup "
        "po opisie, więc odpowiedz wprost. Jeżeli to koszt ponad limit samochodu, podaj numer dekretu odpisu "
        "(`--dekret`), który go dotyczy. Jeżeli to inny koszt, "
        f"{ksiegi_model.TEKST_POTWIERDZENIA_INNEGO_KOSZTU}.",
        kod="cit.roznica",
    )


def sprawdz_dekret_reczny(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    rodzaj: RodzajRoznicy,
    dekret_id: int | None,
    podstawa_prawna: str,
    dra: bool,
    inny_koszt_niz_limit_samochodu: bool,
    data_ujecia: date,
) -> None:
    """Odmowa ręcznej korekty, zanim cokolwiek trafi do ewidencji. Są dwie drogi.

    Z numerem dekretu: nkup musi wskazywać dekret odpisu samochodu osobowego (także takiego, którego napęd jeszcze nie
    znamy). Zwykły dekret, stornowany, storno, z innego okresu albo nieistniejący odmawiają. Dekret odpisu przyjmuje jeden
    nkup: drugi, z tą samą albo inną podstawą, dodałby koszt ponad limit drugi raz.

    Bez numeru dekretu, dla ręcznego nkup bez DRA: podstawa limitu odmawia, a w okresie z odpisem samochodu osobowego
    program wymaga jawnej odpowiedzi, czy to koszt ponad limit (wtedy numer dekretu), czy inny koszt (wtedy potwierdzenie
    `inny_koszt_niz_limit_samochodu`). Bez takiego odpisu w okresie potwierdzenie jest przyjmowane i zapisywane w dzienniku.

    Potwierdzenie nie idzie razem z numerem dekretu, z innym rodzajem ani z DRA, bo sobie przeczy. Automatyczne ścieżki
    (odpis, płace, DRA) tej funkcji nie wołają. `data_ujecia` decyduje, które odpisy odmowa wymienia najpierw."""
    if inny_koszt_niz_limit_samochodu and dekret_id is not None:
        raise NieprawidloweDaneError(
            "Numer dekretu odpisu i potwierdzenie innego kosztu wykluczają się: z numerem dekretu nkup jest limitem "
            "odpisu, a potwierdzenie mówi, że to inny koszt. Wpisz jedno z nich: numer dekretu albo, dla innego kosztu, "
            "odznacz pole „To inny koszt niż limit odpisu samochodu” (w CLI usuń flagę "
            "`--inny-koszt-niz-limit-samochodu`).",
            kod="cit.roznica",
        )
    if inny_koszt_niz_limit_samochodu and (rodzaj != "nkup" or dra):
        raise NieprawidloweDaneError(
            "Potwierdzenie innego kosztu dotyczy wyłącznie ręcznego nkup bez DRA: tylko taki wpis może być kosztem "
            "spoza limitu odpisu. Dla innego rodzaju albo okresu DRA odznacz pole „To inny koszt niż limit odpisu samochodu” "
            "(w CLI usuń flagę `--inny-koszt-niz-limit-samochodu`).",
            kod="cit.roznica",
        )
    if dekret_id is None:
        if rodzaj == "nkup" and not dra:
            _sprawdz_nkup_bez_dekretu(
                conn,
                okres_id=okres_id,
                data_ujecia=data_ujecia,
                podstawa_prawna=podstawa_prawna,
                inny_koszt=inny_koszt_niz_limit_samochodu,
            )
        return
    if rodzaj != "nkup":
        raise NieprawidloweDaneError(
            "Numer dekretu odpisu dotyczy wyłącznie rodzaju nkup: tylko nkup z limitu odpisu wiąże się z dekretem. "
            "Dla innego rodzaju pole dekretu zostaje puste.",
            kod="cit.roznica",
        )
    dekret = ksiegi_dziennik.dekret(conn, dekret_id)
    if dekret is None:
        raise NieprawidloweDaneError(
            f"Nie ma dekretu o numerze {dekret_id}, więc nkup nie ma do czego się wiązać.", kod="cit.roznica"
        )
    if dekret["status"] == "stornowany" or dekret["storno_do_dekretu_id"] is not None:
        raise NieprawidloweDaneError(
            f"Dekret nr {dekret_id} jest stornowany albo sam jest stornem, więc nkup nie ma do czego się wiązać.",
            kod="cit.roznica",
        )
    if dekret["okres_id"] != okres_id:
        raise NieprawidloweDaneError(
            f"Dekret nr {dekret_id} należy do innego okresu obrotowego niż wybrany, a nkup wchodzi do ewidencji "
            "okresu, w którym jest dekret.",
            kod="cit.roznica",
        )
    if not _dekret_odpisu_samochodu_osobowego(conn, dekret_id):
        raise NieprawidloweDaneError(
            f"Dekret nr {dekret_id} nie jest odpisem samochodu osobowego, więc nkup nie ma do czego się wiązać. "
            "Podaj numer dekretu odpisu albo wpisz koszt bez numeru dekretu; gdy w okresie jest odpis samochodu osobowego, "
            f"{ksiegi_model.TEKST_POTWIERDZENIA_INNEGO_KOSZTU}.",
            kod="cit.roznica",
        )
    istniejacy = conn.execute(
        "SELECT id, kwota_grosze, podstawa_prawna FROM roznica_podatkowa "
        "WHERE dekret_id = ? AND rodzaj = 'nkup' ORDER BY id LIMIT 1",
        (dekret_id,),
    ).fetchone()
    if istniejacy is None:
        return
    id_roznicy, kwota_grosze, podstawa_istniejacego = istniejacy
    kwota = formatuj_kwote(Decimal(int(kwota_grosze)) / 100)
    poczatek = f"Dekret nr {dekret_id} to odpis samochodu i ma już nkup"
    # Zdanie zależy od tego, co już jest na dekrecie i czym jest nowy wpis, bo dwa różne błędy wymagają innej kolejności.
    if podstawa_istniejacego == ksiegi_model.PODSTAWA_NKUP_LIMIT_ODPISU:
        zdanie = (
            f"{poczatek} z limitu odpisu (wiersz nr {id_roznicy}, {kwota} zł). "
            "Limitu nie wpisuj drugi raz. Koszt z innego tytułu wpisz bez numeru dekretu, "
            f"{ksiegi_model.TEKST_POTWIERDZENIA_INNEGO_KOSZTU}."
        )
    elif podstawa_prawna == ksiegi_model.PODSTAWA_NKUP_LIMIT_ODPISU:
        zdanie = (
            f"{poczatek} z innym tytułem (wiersz nr {id_roznicy}, {kwota} zł). "
            f"Jeżeli wiersz nr {id_roznicy} to ten sam limit zapisany innymi słowami, usuń go "
            f"(`cit roznica usun --id {id_roznicy}`) i wpisz limit tylko raz, z numerem dekretu. "
            f"Jeżeli to inny koszt, po usunięciu (`cit roznica usun --id {id_roznicy}`) wpisz go ponownie bez numeru "
            f"dekretu, {ksiegi_model.TEKST_POTWIERDZENIA_INNEGO_KOSZTU}, a limit z numerem dekretu dopisz po nim."
        )
    else:
        zdanie = (
            f"{poczatek} z innym tytułem (wiersz nr {id_roznicy}, {kwota} zł). "
            "Kolejny koszt z innego tytułu wpisz bez numeru dekretu, "
            f"{ksiegi_model.TEKST_POTWIERDZENIA_INNEGO_KOSZTU}."
        )
    raise NieprawidloweDaneError(zdanie, kod="cit.roznica")


def _dekret_odpisu_samochodu_osobowego(conn: sqlite3.Connection, dekret_id: int) -> bool:
    """Czy dekret jest odpisem samochodu, który ma limit albo może go mieć. Odpowiedź `None` (KŚT 745 bez napędu)
    liczy się jak „osobowy”: napęd można podać po odpisie, a wtedy limit obowiązuje. Sam `odpis_amortyzacyjny` nie
    wystarcza, bo o samochodzie mówi `srodek_trwaly`, a o tym, czy to osobowy, odpowiedź z symbolu KŚT."""
    return any(
        kpir_kst.odpowiedz_samochod_osobowy(kst, kategoria, odpowiedz) is not False
        for kst, kategoria, odpowiedz in conn.execute(
            "SELECT s.kst, s.kategoria_samochodu, s.samochod_osobowy FROM odpis_amortyzacyjny o "
            "JOIN srodek_trwaly s ON s.id = o.srodek_trwaly_id WHERE o.dekret_id = ?",
            (dekret_id,),
        ).fetchall()
    )


#: Rodzaje kosztu samochodu osobowego, którego program nie policzy bez danych człowieka:
#: `leasing` (pkt 49a, także najem i dzierżawa) i `uzywanie` (pkt 51).
RODZAJE_KOSZTU_SAMOCHODU = ("leasing", "uzywanie")

PODSTAWA_NKUP_LEASING = (
    "art. 16 ust. 1 pkt 49a i ust. 5c\u20135e ustawy o CIT: opłata za samochód osobowy "
    "w części przewyższającej limit z pkt 4 lit. a\u2013c nie jest kosztem uzyskania przychodów"
)
PODSTAWA_NKUP_UZYWANIE = (
    "art. 16 ust. 1 pkt 51 ustawy o CIT: 25 % wydatków na używanie samochodu osobowego, "
    "który służy także celom niezwiązanym z działalnością, nie jest kosztem uzyskania przychodów"
)


def ujmij_nkup_samochodu(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    data_ujecia: date,
    rodzaj: str,
    kwota: Decimal,
    opis: str,
    naped: str | None = None,
    emisja_co2: int | None = None,
    wartosc_samochodu: Decimal | None = None,
    czesc_objeta_limitem: Decimal | None = None,
) -> int:
    """Nkup z limitu kosztu samochodu osobowego, liczący się z danych wpisanych przez człowieka.

    `leasing` (pkt 49a, także najem i dzierżawa): program nie zna umowy, więc podaje się
    wartość samochodu, jego napęd, emisję CO2 (z tego kategoria z pkt 4) i część opłaty
    objętą limitem (spłatę wartości z harmonogramu, ust. 5c; przy najmie całą opłatę).
    `uzywanie` (pkt 51): sama decyzja, że samochód służy też celom prywatnym, stoi za wywołaniem,
    a program odejmuje 25 %; wartości samochodu nie potrzebuje, bo limit pkt 51 jej nie zna.

    `kwota` to koszt netto w złotych, w tym VAT nieodliczony (ust. 5a); to wołający go podaje.
    Odmowa bez zapisu: brak danych, kwota poza okresem, a także opłata mieszcząca się w limicie,
    bo wtedy nkup wynosi zero."""
    if rodzaj not in RODZAJE_KOSZTU_SAMOCHODU:
        raise NieprawidloweDaneError(
            f"Rodzaj kosztu samochodu „{rodzaj}” nie istnieje. Dozwolone: "
            + ", ".join(RODZAJE_KOSZTU_SAMOCHODU) + ".",
            kod="cit.samochod_rodzaj",
        )
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Kwota kosztu samochodu musi być dodatnia, podano {kwota} zł.", kod="cit.samochod_kwota"
        )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    if not okres.data_od <= data_ujecia <= okres.data_do:
        raise NieprawidloweDaneError(
            f"Data ujecia {data_ujecia.isoformat()} nie leży w okresie obrotowym „{okres.nazwa}”, "
            "więc nkup nie ma tam gdzie wejść.",
            kod="cit.samochod_okres",
        )
    if rodzaj == "uzywanie":
        if any(x is not None for x in (naped, emisja_co2, wartosc_samochodu, czesc_objeta_limitem)):
            raise NieprawidloweDaneError(
                "Przy używaniu samochodu program nie przyjmuje danych leasingu ani napędu: "
                "udział z pkt 51 nie zależy od wartości samochodu.",
                kod="cit.samochod_dane_zbedne",
            )
        koszt = kpir_srodki_trwale.koszt_uzywania_samochodu_mieszany(
            kwota, data_ujecia, rejestr_regul.CIT_SAMOCHOD_UDZIAL_WYLACZONY_51
        )
        podstawa = PODSTAWA_NKUP_UZYWANIE
    else:
        if naped is None or wartosc_samochodu is None or czesc_objeta_limitem is None:
            raise NieprawidloweDaneError(
                "Leasing (pkt 49a) wymaga trzech danych: wartości samochodu, rodzaju napędu i części "
                "opłaty objętej limitem. Program nie zgaduje ich z umowy.",
                kod="cit.leasing_dane_niepelne",
            )
        kategoria = podatki_cit.kategoria_limitu_samochodu(naped, emisja_co2)
        leasing = kpir_srodki_trwale.LeasingSamochodu(
            wartosc_samochodu=wartosc_samochodu,
            kategoria=kategoria,
            czesc_objeta_limitem=czesc_objeta_limitem,
        )
        try:
            koszt = kpir_srodki_trwale.koszt_leasingu_samochodu(
                kwota, leasing, data_ujecia, podatki_cit.KLUCZE_LIMITU_CIT
            )
        except ValueError as blad:
            raise NieprawidloweDaneError(str(blad), kod="cit.leasing_dane") from blad
        podstawa = PODSTAWA_NKUP_LEASING
    nkup = kwota - koszt
    if nkup <= 0:
        raise NieprawidloweDaneError(
            "Opłata mieści się w limicie, więc nkup wynosi zero i nie ma czego ujmować.",
            kod="cit.samochod_bez_nkup",
        )
    return zapisz_roznice(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        data_ujecia=data_ujecia,
        rodzaj="nkup",
        kwota=nkup,
        opis=opis,
        podstawa_prawna=podstawa,
    )


#: Korekty z art. 18f CIT według strony wierzytelności i etapu. Każdy etap to osobny wiersz
#: `roznica_podatkowa`, a jego rodzaj niesie kierunek. Dłużnik zwiększa podstawę po 90 dniach i
#: zmniejsza ją po zapłacie, wierzyciel robi odwrotnie.
def _charakter_zle_dlugu(rodzaj: RodzajRoznicy) -> str | None:
    """Przychód z ulgi na złe długi (art. 18f) wraca, gdy dłużnik zapłaci, więc jest przejściowy (K_2),
    a nie trwały. Koszt nie ma charakteru: `podatki.cit` oznacza go tylko dla przychodu."""
    return "przejsciowy" if rodzaj == "przychod_niepodatkowy" else None


_ZLE_DLUGI_KOREKTY: dict[tuple[str, str], tuple[RodzajRoznicy, str]] = {
    ("zobowiazanie", "dzien_90"): (
        "nkup",
        "art. 18f ust. 1 pkt 2 i ust. 6 ustawy o CIT: zobowiązanie niezapłacone po 90 dniach od "
        "terminu zwiększa podstawę opodatkowania w zeznaniu za rok, w którym upłynęło 90 dni; "
        "w zaliczkach art. 25 ust. 19 pkt 2 i ust. 22",
    ),
    ("zobowiazanie", "rozliczenie"): (
        "koszt_podatkowy_spoza_ksiag",
        "art. 18f ust. 8 ustawy o CIT: po zapłacie zobowiązania podstawę zmniejsza się w zeznaniu "
        "za rok zapłaty; w zaliczkach art. 25 ust. 24",
    ),
    ("naleznosc", "dzien_90"): (
        "przychod_niepodatkowy",
        "art. 18f ust. 1 pkt 1 i ust. 5 ustawy o CIT: wierzytelność nieuregulowana po 90 dniach od "
        "terminu zmniejsza podstawę w zeznaniu za rok, w którym upłynęło 90 dni; "
        "w zaliczkach art. 25 ust. 19 pkt 1 i ust. 21",
    ),
    ("naleznosc", "rozliczenie"): (
        "przychod_podatkowy_spoza_ksiag",
        "art. 18f ust. 7 ustawy o CIT: po uregulowaniu wierzytelności, której zmniejszenie odliczono, "
        "podstawę zwiększa się w zeznaniu za rok uregulowania; w zaliczkach art. 25 ust. 23",
    ),
}


@dataclass(frozen=True)
class KandydatZlegoDlugu:
    """Rozrachunek, przy którym program widzi ulgę z art. 18f do ujęcia człowiekiem."""

    rozrachunek_id: int
    rodzaj: str  # 'zobowiazanie' (dłużnik) albo 'naleznosc' (wierzyciel)
    kontrahent_nip: str
    opis: str
    termin: date
    dzien_90: date
    pozostalo: Decimal
    etap: str  # 'dzien_90' albo 'rozliczenie': co trzeba ująć teraz
    #: Suma korekt odwrotnych za wpłaty po wpisie, które czekają na ujęcie (etap 'rozliczenie'). Przy
    #: 'dzien_90' `None`: kwotę zwiększenia ustala człowiek (koszt zobowiązania), a saldo nią nie jest.
    kwota_do_ujecia: Decimal | None


def _dzien_90(rozrachunek: ksiegi_rozrachunki.Rozrachunek) -> date:
    dni = int(rejestr_regul.wartosc(rejestr_regul.CIT_ZLE_DLUGI_DNI, rozrachunek.termin))
    return rozrachunek.termin + timedelta(days=dni)


def _w_okresie_ulgi(data_faktury: date, na_dzien: date) -> bool:
    """Art. 18f ust. 10 pkt 2: od wystawienia faktury nie mogą upłynąć 2 lata, licząc od końca roku.

    Liczbê lat bierze z rejestru obowiązującego na dzień wpisu (`na_dzien`): to tego dnia sprawdza się warunek,
    a rejestr nie zna przepisu sprzed swojego początku. Od daty faktury liczy się tylko termin."""
    lat = int(rejestr_regul.wartosc(rejestr_regul.CIT_ZLE_DLUGI_LAT_OD_FAKTURY, na_dzien))
    return na_dzien <= date(data_faktury.year + lat, 12, 31)


def _etapy_ujete(conn: sqlite3.Connection, rozrachunek_id: int) -> dict[str, int]:
    """Etap -> id wiersza korekty, który już ujmońno dla tego rozrachunku."""
    return {
        str(etap): int(roznica_id)
        for etap, roznica_id in conn.execute(
            "SELECT etap, roznica_id FROM zly_dlug_cit WHERE rozrachunek_id = ?",
            (rozrachunek_id,),
        ).fetchall()
    }


def _etapy_ujete_wszystkie(conn: sqlite3.Connection) -> dict[int, dict[str, int]]:
    """Jak `_etapy_ujete`, dla wszystkich rozrachunków naraz: jedno zapytanie zamiast jednego na rozrachunek."""
    wynik: dict[int, dict[str, int]] = {}
    for rozrachunek_id, etap, roznica_id in conn.execute(
        "SELECT rozrachunek_id, etap, roznica_id FROM zly_dlug_cit"
    ).fetchall():
        wynik.setdefault(int(rozrachunek_id), {})[str(etap)] = int(roznica_id)
    return wynik


_GROSZ = Decimal("0.01")


def _baza_kosztowa_zobowiazania(conn: sqlite3.Connection, rozrachunek_id: int) -> tuple[Decimal, Decimal]:
    """Brutto faktury zakupu rozrachunku i jego baza kosztowa w złotych: brutto minus VAT naliczony odliczony.

    Zobowiązanie wchodzi do kosztów bez VAT naliczonego, który podatnik odliczył (art. 12 ust. 4 pkt 9
    wyłącza go z przychodów i kosztów). Gdy VAT był kosztem, baza to brutto. Faktura spoza zakupów
    albo brak wpisu w rejestrze VAT to odmowa. Faktura w walucie obcej przelicza się na złote jak dekret
    (kurs z `dekret_kurs_waluty`, ta sama funkcja), więc baza zgadza się z księgami."""
    wiersz = conn.execute(
        """
        SELECT f.waluta, f.netto, f.vat, f.brutto, rv.prawo_do_odliczenia, rv.proporcja_odliczenia,
               k.kurs, k.netto_waluty, k.vat_waluty
          FROM rozrachunek AS r
          JOIN zapis AS z ON z.id = r.zapis_id
          JOIN dekret AS d
            ON d.id = z.dekret_id
           AND d.storno_do_dekretu_id IS NULL
           AND d.status = 'zatwierdzony'
          JOIN dokument AS dok ON dok.id = d.dokument_id AND dok.encja_typ = 'faktura_zakupu'
          JOIN faktura_zakupu AS f ON f.id = dok.encja_id
          LEFT JOIN rejestr_vat_zakup AS rv ON rv.faktura_zakupu_id = f.id
          LEFT JOIN dekret_kurs_waluty AS k ON k.dekret_id = d.id
         WHERE r.id = ?
         ORDER BY d.id DESC
         LIMIT 1
        """,
        (rozrachunek_id,),
    ).fetchone()
    if wiersz is None or wiersz[4] is None:
        raise NieprawidloweDaneError(
            f"Nie da się ustalić, która część zobowiązania rozrachunku {rozrachunek_id} jest kosztem: "
            "brak faktury zakupu z dekretem i wpisu w rejestrze VAT. Zadekretuj fakturę zakupu, a potem "
            "wpisz ulgę.",
            kod="cit.zly_dlug_koszt_brak",
        )
    if str(wiersz[0]) == "PLN":
        vat = Decimal(str(wiersz[2]))
        brutto = Decimal(str(wiersz[3]))
    elif wiersz[6] is None:
        raise NieprawidloweDaneError(
            f"Faktura rozrachunku {rozrachunek_id} jest w walucie {wiersz[0]}, a dekret nie ma kursu, więc nie da "
            "się przeliczyć jej na złote. Zadekretuj fakturę zakupu z kursem, a potem wpisz ulgę.",
            kod="cit.zly_dlug_kurs_brak",
        )
    else:
        kurs = Decimal(str(wiersz[6]))
        vat = nbp.przelicz_na_zlote(Decimal(str(wiersz[8])), kurs)
        brutto = nbp.przelicz_na_zlote(Decimal(str(wiersz[7])), kurs) + vat
    if brutto <= 0:
        raise NieprawidloweDaneError(
            f"Faktura rozrachunku {rozrachunek_id} ma kwotę brutto {brutto}; nie ma od czego liczyć proporcji.",
            kod="cit.zly_dlug_koszt_brutto",
        )
    prawo = str(wiersz[4])
    if prawo == "pelne":
        vat_odliczony = vat
    elif prawo == "czesciowe":
        vat_odliczony = vat * Decimal(str(wiersz[5]))
    else:
        vat_odliczony = Decimal(0)
    return brutto, (brutto - vat_odliczony).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _kwota_kosztowa_zle_dlugu(
    conn: sqlite3.Connection, rozrachunek_id: int, pozostalo: Decimal, koszt_tekst: str | None
) -> Decimal:
    """Część niezapłaconego salda brutto, która jest kosztem zobowiązania (art. 18f ust. 1 pkt 2 CIT).

    Część kosztową wpisuje człowiek w złotych: kwota z całej faktury zakupu zaliczona do kosztów, od 0,01
    do bazy kosztowej w złotych. Program nie zgaduje udziału kosztowego: reprezentacja, 25 % wydatków na
    auto i nadwyżka nad limit nie są kosztem, a nieodliczony VAT bywa. Proporcja to salda do brutto faktury
    (w złotych), więc saldo złożone z kosztem 600,00 zł z faktury 1230,00 zł (baza 1000,00 zł) daje
    615 × 600 / 1230 = 300,00 zł."""
    brutto, baza = _baza_kosztowa_zobowiazania(conn, rozrachunek_id)
    if koszt_tekst is None:
        raise NieprawidloweDaneError(
            f"Podaj w złotych, jaka część faktury zakupu rozrachunku {rozrachunek_id} jest kosztem uzyskania "
            f"przychodów, od 0,01 do {baza} zł (brutto w złotych minus VAT odliczony). Gdy cała baza jest kosztem, "
            f"wpisz {baza}.",
            kod="cit.zly_dlug_koszt_nie_podano",
        )
    koszt = parsuj_kwote(koszt_tekst)
    if koszt <= 0 or koszt > baza or koszt != koszt.quantize(_GROSZ):
        raise NieprawidloweDaneError(
            f"Kwota kosztowa {koszt} zł jest poza zakresem od 0,01 do {baza} zł z dokładnością do grosza. "
            "Zerowy koszt to brak wpisu: ta część zobowiązania nie wchodzi do ulgi.",
            kod="cit.zly_dlug_koszt_zakres",
        )
    kwota = (pozostalo * koszt / brutto).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Ulga z kosztu {koszt} zł przy saldzie {pozostalo} zł wynosi 0,00 zł; nie ma czego ujmować.",
            kod="cit.zly_dlug_koszt_zero",
        )
    return kwota


def _kwota_bez_faktury(rozrachunek: ksiegi_rozrachunki.Rozrachunek, koszt_tekst: str | None) -> Decimal:
    """Ulga z kwoty wpisanej przez człowieka, gdy rozrachunek nie ma faktury z dekretem (bilans otwarcia).

    Program nie zna tu VAT ani udziału kosztowego, więc niczego nie przelicza: kwota to część niezapłaconego
    salda, od 0,01 do salda, z dokładnością do grosza. Zobowiązanie: część kosztowa. Należność: przychód netto."""
    if koszt_tekst is None:
        znaczenie = "częścią kosztową (kosztem uzyskania przychodów)" if rozrachunek.rodzaj == "zobowiazanie" else "przychodem netto"
        raise NieprawidloweDaneError(
            f"Podaj w złotych, jaka część niezapłaconego salda rozrachunku {rozrachunek.id} jest {znaczenie}: "
            f"od 0,01 do {rozrachunek.pozostalo} zł, z dokładnością do grosza.",
            kod="cit.zly_dlug_koszt_nie_podano",
        )
    kwota = parsuj_kwote(koszt_tekst)
    if kwota <= 0 or kwota > rozrachunek.pozostalo or kwota != kwota.quantize(_GROSZ):
        raise NieprawidloweDaneError(
            f"Kwota {kwota} zł jest poza zakresem od 0,01 do {rozrachunek.pozostalo} zł z dokładnością do grosza. "
            "Zerowa kwota to brak wpisu: ta część salda nie wchodzi do ulgi.",
            kod="cit.zly_dlug_koszt_zakres",
        )
    return kwota


def _kwota_przychodowa_zle_dlugu(conn: sqlite3.Connection, rozrachunek_id: int, pozostalo: Decimal) -> Decimal:
    """Część niezapłaconego salda brutto należności, która jest przychodem (art. 18f ust. 1 pkt 1 CIT).

    VAT należny nie jest przychodem, więc przychodem jest netto faktury sprzedaży. Proporcja netto do
    brutto z faktury stosuje się do salda. Bez faktury sprzedaży z dekretem odmowa: program nie zgaduje."""
    wiersz = conn.execute(
        """
        SELECT f.netto, f.brutto
          FROM rozrachunek AS r
          JOIN zapis AS z ON z.id = r.zapis_id
          JOIN dekret AS d
            ON d.id = z.dekret_id
           AND d.storno_do_dekretu_id IS NULL
           AND d.status = 'zatwierdzony'
          JOIN dokument AS dok ON dok.id = d.dokument_id AND dok.encja_typ = 'faktura_sprzedazy'
          JOIN faktura_sprzedazy AS f ON f.id = dok.encja_id
         WHERE r.id = ?
         ORDER BY d.id DESC
         LIMIT 1
        """,
        (rozrachunek_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] is None or wiersz[1] is None:
        raise NieprawidloweDaneError(
            f"Nie da się ustalić przychodu z należności rozrachunku {rozrachunek_id}: brak faktury sprzedaży "
            "z dekretem. Zadekretuj fakturę sprzedaży, a potem wpisz ulgę.",
            kod="cit.zly_dlug_przychod_brak",
        )
    netto, brutto = Decimal(wiersz[0]), Decimal(wiersz[1])
    if brutto <= 0:
        raise NieprawidloweDaneError(
            f"Faktura sprzedaży rozrachunku {rozrachunek_id} ma kwotę brutto {brutto}; nie ma od czego liczyć proporcji.",
            kod="cit.zly_dlug_koszt_brutto",
        )
    return (pozostalo * netto / brutto).quantize(_GROSZ, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class _WplataZlegoDlugu:
    """Wpłata po wpisie 90. dnia, której korekta odwrotna czeka na ujęcie."""

    rozliczenie_id: int
    data_wplaty: date  # dzień wpłaty z rozrachunku, zanim trafi do ujęcia
    data_ujecia: date  # dzień wpłaty, nie wcześniej niż 90. dzień
    kwota_grosze: int  # przyrost korekty przypadający na tę wpłatę


def _korekty_odwrotne_oczekujace(
    conn: sqlite3.Connection, rozrachunek_id: int, dzien_90: date
) -> tuple[int, list[_WplataZlegoDlugu]]:
    """Wpłaty po wpisie 90. dnia i te z nich, których korekta odwrotna jeszcze nie jest ujęta.

    Zwraca liczbę wpłat po wpisie i listę oczekujących. Korekta z wpisu (K w groszach) rozkłada się
    na wpłaty proporcjonalnie do salda w chwili wpisu (podstawa): skumulowana wpłata `cum` daje cel
    K × cum / podstawa z zaokrągleniem połówkowym w górę, a korekta wpłaty to przyrost celu. Przy
    pełnej spłacie suma równa się K, także gdy pojedyncze części dają ułamki grosza. Wpłata bez
    przyrostu nie tworzy wiersza. Wpłaty o id nie większym od granicy były przed wpisem i nie wchodzą.
    Ujęcie pilnuje się przez `rozliczenie_id`, więc ponowne wywołanie nie dubluje korekty.
    """
    wpis = conn.execute(
        """
        SELECT rp.kwota_grosze, z.podstawa_grosze, z.granica_rozliczenia_id
          FROM zly_dlug_cit AS z
          JOIN roznica_podatkowa AS rp ON rp.id = z.roznica_id
         WHERE z.rozrachunek_id = ? AND z.etap = 'dzien_90'
        """,
        (rozrachunek_id,),
    ).fetchone()
    if wpis is None:
        return 0, []
    korekta_g, podstawa_g, granica = int(wpis[0]), int(wpis[1]), int(wpis[2])
    wplaty = conn.execute(
        """
        SELECT rr.id, rr.kwota_grosze, d.data_operacji,
               EXISTS (SELECT 1 FROM zly_dlug_cit AS o WHERE o.rozliczenie_id = rr.id) AS ujeta
          FROM rozliczenie_rozrachunku AS rr
          JOIN zapis AS z ON z.id = rr.zapis_id
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE rr.rozrachunek_id = ? AND rr.id > ?
         ORDER BY rr.id
        """,
        (rozrachunek_id, granica),
    ).fetchall()
    if podstawa_g <= 0:
        return len(wplaty), []
    oczekujace: list[_WplataZlegoDlugu] = []
    cum = 0
    poprzedni_cel = 0
    for rozliczenie_id, kwota_wplaty_g, data_operacji, ujeta in wplaty:
        cum = min(cum + int(kwota_wplaty_g), podstawa_g)
        cel = (2 * korekta_g * cum + podstawa_g) // (2 * podstawa_g)
        przyrost = cel - poprzedni_cel
        poprzedni_cel = cel
        if przyrost > 0 and not ujeta:
            data_wplaty = date.fromisoformat(str(data_operacji)[:10])
            oczekujace.append(
                _WplataZlegoDlugu(
                    rozliczenie_id=int(rozliczenie_id),
                    data_wplaty=data_wplaty,
                    data_ujecia=max(data_wplaty, dzien_90),
                    kwota_grosze=przyrost,
                )
            )
    return len(wplaty), oczekujace


def kandydaci_zlych_dlugow(
    conn: sqlite3.Connection, *, na_dzien: date
) -> tuple[KandydatZlegoDlugu, ...]:
    """Rozrachunki, przy których ulga z art. 18f czeka na wpis człowieka na dzień `na_dzien`.

    Etap 'dzien_90': rozrachunek nadal niezapłacony, a 90. dzień od terminu już minął. Etap
    'rozliczenie': ulga z etapu pierwszego już ujęta, a po wpisie wpłynęła wpłata, której korekta
    odwrotna nie jest jeszcze ujęta (częściowa też). Program niczego nie zapisuje; wskazuje tylko to,
    co człowiek powinien rozstrzygnąć.
    """
    wynik: list[KandydatZlegoDlugu] = []
    ujete_wszystkie = _etapy_ujete_wszystkie(conn)
    for r in ksiegi_rozrachunki.rozrachunki(conn, na_dzien=na_dzien):
        ujete = ujete_wszystkie.get(r.id, {})
        do_ujecia: Decimal | None
        if "dzien_90" not in ujete:
            if not _w_okresie_ulgi(r.data_operacji, na_dzien):
                continue
            etap = "dzien_90"
            do_ujecia = None
            gotowe = not r.rozliczony and _dzien_90(r) <= na_dzien
        else:
            _, oczekujace = _korekty_odwrotne_oczekujace(conn, r.id, _dzien_90(r))
            if not oczekujace:
                continue
            etap = "rozliczenie"
            do_ujecia = kwota_groszy(sum(w.kwota_grosze for w in oczekujace))
            gotowe = True
        if gotowe:
            wynik.append(
                KandydatZlegoDlugu(
                    rozrachunek_id=r.id,
                    rodzaj=r.rodzaj,
                    kontrahent_nip=r.kontrahent_nip,
                    opis=r.opis,
                    termin=r.termin,
                    dzien_90=_dzien_90(r),
                    pozostalo=r.pozostalo,
                    etap=etap,
                    kwota_do_ujecia=do_ujecia,
                )
            )
    return tuple(wynik)


def ujmij_zly_dlug(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rozrachunek_id: int,
    na_dzien: date,
    dzisiaj: date,
    potwierdzam_warunki: bool,
    koszt_tekst: str | None = None,
    data_faktury: date | None = None,
    zlozenie_zeznania: date | None = None,
) -> int:
    """Wpis korekty z art. 18f CIT dla jednego rozrachunku i zwraca id różnicy.

    Pierwszy wpis ujmuje zwiększenie (dłużnik, część kosztową zobowiązania) albo zmniejszenie
    (wierzyciel, netto faktury sprzedaży) na 90. dzień od terminu, o część niezapłaconą. Kolejne wywołanie
    ujmuje korektę odwrotną za każdą wpłatę po wpisie, w okresie jej dnia (nie wcześniej niż 90. dzień),
    proporcjonalnie do salda z chwili wpisu.
    Program ustala etap sam, a człowiek potwierdza warunki, których sam nie sprawdzi.

    Rozrachunek bez faktury z dekretem (bilans otwarcia) nie ma podstawy do proporcji: człowiek podaje
    w `koszt_tekst` kwotę ulgi, a w `data_faktury` datę wystawienia faktury, od której liczy się limit.
    Gdy faktura z dekretem jest, `data_faktury` nie jest brana pod uwagę.

    Odmowa bez zapisu: warunki niepotwierdzone, dzień wpisu w przyszłości, minęły 2 lata, 90 dni jeszcze
    nie minęło, zobowiązanie już zapłacone przed 90. dniem, okres zamknięty, brak daty faktury bez faktury z dekretem.

    `dzisiaj` podaje wołający (CLI, okno i strona podają dzień z zegara). Art. 18f ust. 1 CIT ujmuje
    zmniejszenie w roku, w którym upłynęło 90 dni, więc wpis z przyszłą datą zapisałby ulgę przed czasem.
    Przyszła data zostaje tylko w podglądzie `kandydaci_zlych_dlugow`.
    """
    # Pusty napis z okna albo strony to brak kwoty, nie kwota.
    if koszt_tekst is not None and not koszt_tekst.strip():
        koszt_tekst = None
    if na_dzien > dzisiaj:
        raise NieprawidloweDaneError(
            f"Dzień wpisu {na_dzien.isoformat()} jest po dzisiejszym dniu {dzisiaj.isoformat()}. Ulga z art. 18f "
            "ujmuje się w roku, w którym upłynęło 90 dni od terminu zapłaty, więc wpis z przyszłą datą odmawiam. "
            "Podaj dzień nie późniejszy niż dziś.",
            kod="cit.zly_dlug_przyszla_data",
        )
    if not potwierdzam_warunki:
        raise NieprawidloweDaneError(
            "Ulgi z art. 18f CIT nie wpisuje się bez potwierdzenia warunków, których program nie sprawdzi "
            "sam: dłużnik nie jest w restrukturyzacji, upadłości ani likwidacji (ust. 10 pkt 1), transakcja "
            "jest handlowa w działalności obu stron opodatkowanych w Polsce (ust. 9 i 10 pkt 3), a strony nie "
            "są podmiotami powiązanymi (ust. 18). Potwierdź je i wpisz ponownie.",
            kod="cit.zly_dlug_warunki",
        )
    with operacja(conn, kontekst):
        r = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id)
        ujete = _etapy_ujete(conn, rozrachunek_id)
        kwota: Decimal
        if "dzien_90" not in ujete:
            # Limit dwóch lat dotyczy tylko pierwszej korekty. Odwrotna po zapłacie (ust. 7 i 8) nie ma
            # terminu i jest obowiązkowa także po jego upływie.
            faktura = ksiegi_rozrachunki.faktura_zapisu(conn, r.zapis_id)
            data_wystawienia: date
            if faktura is None:
                if data_faktury is None:
                    raise NieprawidloweDaneError(
                        f"Rozrachunek {r.id} nie ma faktury z dekretem, więc program nie zna daty jej wystawienia. "
                        "Podaj datę wystawienia faktury: od niej liczy się limit dwóch lat z art. 18f ust. 10 pkt 2.",
                        kod="cit.zly_dlug_data_faktury",
                    )
                data_wystawienia = data_faktury
            else:
                data_wystawienia = r.data_operacji
            if not _w_okresie_ulgi(data_wystawienia, na_dzien):
                raise NieprawidloweDaneError(
                    f"Od wystawienia faktury rozrachunku {r.id} minęły 2 lata, licząc od końca roku "
                    "wystawienia, więc ulga z art. 18f ust. 10 pkt 2 nie przysługuje.",
                    kod="cit.zly_dlug_2_lata",
                )
            if r.rozliczony:
                raise NieprawidloweDaneError(
                    f"Rozrachunek {r.id} jest już zapłacony. Ulga z art. 18f przysługuje tylko od kwoty "
                    "niezapłaconej po 90 dniach, więc nie ma czego wpisać.",
                    kod="cit.zly_dlug_zaplacony",
                )
            if _dzien_90(r) > na_dzien:
                raise NieprawidloweDaneError(
                    f"90. dzień od terminu rozrachunku {r.id} przypada na {_dzien_90(r).isoformat()}, "
                    "więc ulga jeszcze nie przysługuje.",
                    kod="cit.zly_dlug_przed_90",
                )
            etap = "dzien_90"
            data_ujecia = _dzien_90(r)
            if faktura is None:
                kwota = _kwota_bez_faktury(r, koszt_tekst)
            elif r.rodzaj == "naleznosc":
                if koszt_tekst is not None:
                    raise NieprawidloweDaneError(
                        "Kwota kosztowa dotyczy tylko zobowiązania (dłużnika). Dla należności program liczy "
                        "przychód z faktury sprzedaży, więc pole kosztu zostaw puste.",
                        kod="cit.zly_dlug_koszt_nie_dotyczy",
                    )
                kwota = _kwota_przychodowa_zle_dlugu(conn, rozrachunek_id, r.pozostalo)
            else:
                kwota = _kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, r.pozostalo, koszt_tekst)
        else:
            return _ujmij_korekty_odwrotne(cfg, conn, r, koszt_tekst, zlozenie_zeznania)
        okres = ksiegi_model.okres_dla_daty(conn, data_ujecia)
        if okres is None:
            raise NieprawidloweDaneError(
                f"Dzień {data_ujecia.isoformat()} nie należy do żadnego okresu obrotowego, "
                "więc korekta nie ma gdzie wejść.",
                kod="cit.zly_dlug_okres",
            )
        if _cit8_zlozony_dla_okresu(conn, okres):
            raise NieprawidloweDaneError(
                f"Za rok okresu „{okres.nazwa}” złożono CIT-8, a korekta z art. 18f wchodzi do zeznania za ten "
                "rok. Zeznanie już złożone wymaga korekty, której program nie wystawia.",
                kod="cit.zly_dlug_okres_zamkniety",
            )
        rodzaj, podstawa = _ZLE_DLUGI_KOREKTY[(r.rodzaj, etap)]
        opis = (
            f"Ulga na złe długi (art. 18f): {r.opis or 'rozrachunek'}, "
            f"NIP {r.kontrahent_nip}, rozrachunek {r.id}, etap {etap}"
        )
        with transakcja(conn):
            roznica_id = podatki_cit.zapisz_roznice(
                conn,
                okres_id=okres.id,
                data_ujecia=data_ujecia,
                rodzaj=rodzaj,
                kwota=kwota,
                opis=opis,
                podstawa_prawna=podstawa,
                charakter=_charakter_zle_dlugu(rodzaj),
            )
            granica = int(
                conn.execute(
                    "SELECT COALESCE(MAX(id), 0) FROM rozliczenie_rozrachunku WHERE rozrachunek_id = ?",
                    (rozrachunek_id,),
                ).fetchone()[0]
            )
            conn.execute(
                "INSERT INTO zly_dlug_cit (rozrachunek_id, etap, roznica_id, data_ujecia, entity_id, "
                "podstawa_grosze, granica_rozliczenia_id) "
                "VALUES (?, 'dzien_90', ?, ?, COALESCE((SELECT entity_id FROM podmiot LIMIT 1), ''), ?, ?)",
                (
                    rozrachunek_id,
                    roznica_id,
                    data_ujecia.isoformat(),
                    ksiegi_model.na_grosze(r.pozostalo),
                    granica,
                ),
            )
    return roznica_id


def _cit8_zlozony_dla_okresu(conn: sqlite3.Connection, okres: OkresObrotowy) -> bool:
    """Czy za rok początku okresu złożono CIT-8: ta sama reguła co przy `zapisz_roznice`. Po złożeniu korekta
    art. 18f nie wchodzi do zeznania, a pieczęć okresu tego nie przesądza."""
    return zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(okres.data_od.year))


def _termin_zaliczki_dla_dnia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: OkresObrotowy, dzien: date
) -> date:
    """Termin płatności zaliczki CIT, w której zmniejszenie z dnia `dzien` może jeszcze obowiązywać
    (art. 25 ust. 21 i 22).

    Zaliczka miesięczna płaci się do 20. dnia miesiąca następnego po miesiącu `dzien` (ust. 1a), a kwartalna
    do 20. dnia miesiąca następnego po kwartale, w którym wypada `dzien` (ust. 1c). Okres zaliczkowy, do którego
    należy `dzien`, kończy się pierwszym miesiącem kalendarza zaliczek od `dzien` włącznie: przy zaliczkach
    kwartalnych to koniec kwartału, a ostatni miesiąc okresu zawsze jest na liście. Termin przesuwa się na
    dzień roboczy jak każdy termin w terminarzu."""
    miesiac = f"{dzien.year:04d}-{dzien.month:02d}"
    kalendarz = [m for m in miesiace_zaliczek(cfg, conn, okres_id=okres.id) if m >= miesiac]
    if not kalendarz:
        raise NieprawidloweDaneError(
            f"Okres „{okres.nazwa}” nie ma zaliczek CIT (ryczałt od dochodów spółek), więc termin zaliczki, "
            "od którego zależy odwrócenie zmniejszenia, nie istnieje. Program tego nie zgaduje.",
            kod="cit.zly_dlug_bez_zaliczek",
        )
    rok, mies = int(kalendarz[0][:4]), int(kalendarz[0][5:7])
    rok, mies = (rok + 1, 1) if mies == 12 else (rok, mies + 1)
    return terminarz_model.przesun_na_dzien_roboczy(date(rok, mies, 20))


def _data_odwrocenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wplata: _WplataZlegoDlugu,
    dzien_90: date,
    zlozenie: date | None,
) -> date:
    """Dzień wiersza, który zdejmuje zmniejszenie z tej jednej wpłaty (art. 18f ust. 5-8, art. 25 ust. 21-23).

    Zmniejszenie wolno utrzymać tylko do dnia złożenia zeznania za okres (ust. 5) i do terminu zaliczki
    za okres zaliczkowy 90. dnia (art. 25 ust. 21): miesiąc przy zaliczkach miesięcznych, kwartał przy
    kwartalnych (ust. 1c). Wpłata przed tym terminem znosi zmniejszenie w okresie 90. dnia, a zeznanie za
    okres nie ma go wtedy wcale. Wpłata w okresie 90. dnia po tym terminie
    odwraca korektę w dniu wpłaty. Wpłata po końcu okresu wymaga dnia złożenia zeznania, którego program
    nie zgaduje: przed nim zeznanie za okres nie mogło mieć zmniejszenia, więc wiersz idzie na ostatni
    dzień okresu; po nim odwraca korektę w dniu wpłaty."""
    okres = ksiegi_model.okres_dla_daty(conn, dzien_90)
    if okres is None:
        raise NieprawidloweDaneError(
            f"Dzień {dzien_90.isoformat()} nie należy do żadnego okresu obrotowego, "
            "więc korekta nie ma gdzie wejść.",
            kod="cit.zly_dlug_okres",
        )
    przed_zaliczka = wplata.data_wplaty <= _termin_zaliczki_dla_dnia(cfg, conn, okres, dzien_90)
    if wplata.data_wplaty <= okres.data_do:
        return dzien_90 if przed_zaliczka else wplata.data_ujecia
    if zlozenie is None:
        raise NieprawidloweDaneError(
            f"Wpłata z {wplata.data_wplaty.isoformat()} wypada po końcu okresu obrotowego "
            f"„{okres.nazwa}” ({okres.data_do.isoformat()}). Czy zmniejszenie zostaje w zeznaniu, zależy od "
            "dnia złożenia zeznania za ten okres: podaj ten dzień.",
            kod="cit.zly_dlug_brak_zlozenia",
        )
    if zlozenie <= okres.data_do:
        raise NieprawidloweDaneError(
            f"Dzień złożenia zeznania ({zlozenie.isoformat()}) musi być po końcu okresu „{okres.nazwa}” "
            f"({okres.data_do.isoformat()}).",
            kod="cit.zly_dlug_zlozenie",
        )
    if wplata.data_wplaty <= zlozenie:
        return dzien_90 if przed_zaliczka else okres.data_do
    return wplata.data_ujecia


def _ujmij_korekty_odwrotne(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    r: ksiegi_rozrachunki.Rozrachunek,
    koszt_tekst: str | None,
    zlozenie_zeznania: date | None,
) -> int:
    """Ujmuje korekty odwrotne (etap 'rozliczenie') za wszystkie wpłaty po wpisie 90. dnia, które ich
    jeszcze nie mają. Każda wpłata daje własny wiersz w okresie swojego dnia (nie wcześniej niż 90. dzień).
    Wpłaty, których korekta wypada w okresie zamkniętym, są pomijane: zostają na liście kandydatów, a ich
    korekta wchodzi do korekty zeznania za ten rok (poza programem). Odmowa przed zapisem, gdy wszystkie
    oczekujące wpłaty wypadają w zamkniętych okresach albo któraś poza okresami obrotowymi.
    Zwraca id ostatniego wiersza."""
    if koszt_tekst is not None:
        raise NieprawidloweDaneError(
            "Etap rozliczenia kopiuje kwotę z pierwszego etapu, więc pole kosztu zostaw puste.",
            kod="cit.zly_dlug_koszt_nie_dotyczy",
        )
    liczba_wplat, oczekujace = _korekty_odwrotne_oczekujace(conn, r.id, _dzien_90(r))
    if not oczekujace:
        if liczba_wplat == 0:
            raise NieprawidloweDaneError(
                f"Od ujęcia ulgi rozrachunku {r.id} nie wpłynęła żadna wpłata, więc nie ma korekty odwrotnej.",
                kod="cit.zly_dlug_niezaplacony",
            )
        raise NieprawidloweDaneError(
            f"Korekty odwrotne rozrachunku {r.id} są już ujęte od wszystkich wpłat po wpisie.",
            kod="cit.zly_dlug_ujeto",
        )
    okresy: list[tuple[_WplataZlegoDlugu, date, OkresObrotowy]] = []
    zlozone_cit8: list[str] = []
    for wplata in oczekujace:
        data = _data_odwrocenia(cfg, conn, wplata, _dzien_90(r), zlozenie_zeznania)
        okres = ksiegi_model.okres_dla_daty(conn, data)
        if okres is None:
            raise NieprawidloweDaneError(
                f"Dzień {data.isoformat()} nie należy do żadnego okresu obrotowego, "
                "więc korekta nie ma gdzie wejść.",
                kod="cit.zly_dlug_okres",
            )
        if _cit8_zlozony_dla_okresu(conn, okres):
            # Wpłata z roku ze złożonym CIT-8 nie blokuje nowszych: te idą normalnie, a ta zostaje do korekty zeznania.
            if okres.nazwa not in zlozone_cit8:
                zlozone_cit8.append(okres.nazwa)
            continue
        okresy.append((wplata, data, okres))
    if not okresy:
        raise NieprawidloweDaneError(
            "Korekty wszystkich wpłat po wpisie wypadają w okresach, za których lata złożono CIT-8: "
            + ", ".join(f"„{nazwa}”" for nazwa in zlozone_cit8)
            + ". Zeznania za te lata wymagają korekty, której program nie wystawia.",
            kod="cit.zly_dlug_okres_zamkniety",
        )
    rodzaj, podstawa = _ZLE_DLUGI_KOREKTY[(r.rodzaj, "rozliczenie")]
    roznica_id = 0
    with transakcja(conn):
        for wplata, data, okres in okresy:
            opis = (
                f"Ulga na złe długi (art. 18f): {r.opis or 'rozrachunek'}, "
                f"NIP {r.kontrahent_nip}, rozrachunek {r.id}, etap rozliczenie, wpłata {wplata.rozliczenie_id}"
            )
            roznica_id = podatki_cit.zapisz_roznice(
                conn,
                okres_id=okres.id,
                data_ujecia=data,
                rodzaj=rodzaj,
                kwota=ksiegi_model.z_groszy(wplata.kwota_grosze),
                opis=opis,
                podstawa_prawna=podstawa,
                charakter=_charakter_zle_dlugu(rodzaj),
            )
            conn.execute(
                "INSERT INTO zly_dlug_cit (rozrachunek_id, etap, roznica_id, data_ujecia, entity_id, "
                "rozliczenie_id) "
                "VALUES (?, 'rozliczenie', ?, ?, COALESCE((SELECT entity_id FROM podmiot LIMIT 1), ''), ?)",
                (r.id, roznica_id, data.isoformat(), wplata.rozliczenie_id),
            )
    return roznica_id


def uzupelnij_roznice(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    roznica_id: int,
    charakter: str | None = None,
    rok_ujecia_w_ksiegach: int | None = None,
    nieujety_w_ksiegach: bool = False,
) -> None:
    """Odpowiedź na pytanie o wpis sprzed migracji 0336: charakter, rok ujęcia albo nieujęcie kosztu w księgach,
    dokładnie jedno z trzech. Działa także po zamknięciu okresu i nie podmienia odpowiedzi, która już jest
    (`podatki.cit.uzupelnij_roznice`)."""
    with operacja(conn, kontekst):
        podatki_cit.uzupelnij_roznice(
            conn,
            roznica_id,
            charakter=charakter,
            rok_ujecia_w_ksiegach=rok_ujecia_w_ksiegach,
            nieujety_w_ksiegach=nieujety_w_ksiegach,
        )


def usun_roznice(
    conn: sqlite3.Connection, *, kontekst: Kontekst, roznica_id: int
) -> None:
    """Usuwa wpis ewidencji różnic — wolno, bo to rejestr podatkowy
    pomocniczy, nie księga. Po złożeniu CIT-8 za rok okresu odmawia zdaniem."""
    with operacja(conn, kontekst):
        wiersz = conn.execute(
            "SELECT rozrachunek_id, etap FROM zly_dlug_cit WHERE roznica_id = ?", (roznica_id,)
        ).fetchone()
        if wiersz is not None and wiersz[1] == "dzien_90":
            odwrocenie = conn.execute(
                "SELECT 1 FROM zly_dlug_cit WHERE rozrachunek_id = ? AND etap = 'rozliczenie' LIMIT 1",
                (wiersz[0],),
            ).fetchone()
            if odwrocenie is not None:
                raise NieprawidloweDaneError(
                    f"Korekta 90. dnia rozrachunku {wiersz[0]} ma ujęte odwrócenia po wpłatach. Najpierw usuń "
                    "te odwrócenia, a potem korektę 90. dnia.",
                    kod="cit.zly_dlug_usun_odwrocenie",
                )
        podatki_cit.usun_roznice(conn, roznica_id)


def roznice(
    conn: sqlite3.Connection, *, okres_id: int, do_dnia: date | None = None
) -> list[RoznicaPodatkowa]:
    """Wpisy ewidencji różnic okresu. Czysty odczyt."""
    return podatki_cit.roznice(conn, okres_id=okres_id, do_dnia=do_dnia)


def reczne_nkupy_bez_dekretu(conn: sqlite3.Connection, *, okres_id: int) -> tuple[RecznyNkup, ...]:
    """Ręczne nkup okresu, które program nie związał z żadnym dekretem ani automatem. Czysty odczyt.

    Wiersz jest ręczny, gdy nie ma `dekret_id` albo wskazuje dekret stornowany (storno zdejmuje tylko nkup z limitu,
    ręczny zostaje), nie jest powiązany z DRA (`nkup_dra`) ani z ulgą na złe długi (`zly_dlug_cit`), a jego podstawa
    to nie stały tekst leasingu albo używania samochodu, który wpisuje program. Odpada też wiersz z potwierdzeniem
    innego kosztu: człowiek już rozstrzygnął, że to nie limit odpisu. Potwierdzenie czyta się z ostatniego zapisu
    `zapis_roznicy_podatkowej` tego wiersza w dzienniku. Brak zapisu albo zapis bez klucza znaczy brak potwierdzenia.
    Wynik idzie od najnowszego wiersza (data ujęcia, potem numer), bo najnowszy jest najczęściej tym, którego
    szuka człowiek po odpisie."""
    wiersze = conn.execute(
        """
        SELECT r.id, r.okres_id, r.data_ujecia, r.kwota_grosze, r.opis
          FROM roznica_podatkowa AS r
         WHERE r.okres_id = ?
           AND r.rodzaj = 'nkup'
           AND (
                 r.dekret_id IS NULL
              OR EXISTS (SELECT 1 FROM dekret AS dk WHERE dk.id = r.dekret_id AND dk.status = 'stornowany')
               )
           AND r.podstawa_prawna NOT IN (?, ?)
           AND NOT EXISTS (SELECT 1 FROM nkup_dra AS n WHERE n.roznica_id = r.id)
           AND NOT EXISTS (SELECT 1 FROM zly_dlug_cit AS z WHERE z.roznica_id = r.id)
           AND COALESCE((
                 SELECT json_extract(d.dane_po, '$.potwierdzenie_innego_kosztu')
                   FROM dziennik_zdarzen AS d
                  WHERE d.operacja = 'zapis_roznicy_podatkowej'
                    AND d.encja = 'roznica_podatkowa'
                    AND d.encja_id = r.id
                  ORDER BY d.id DESC
                  LIMIT 1
               ), 0) = 0
         ORDER BY r.data_ujecia DESC, r.id DESC
        """,
        (okres_id, PODSTAWA_NKUP_LEASING, PODSTAWA_NKUP_UZYWANIE),
    ).fetchall()
    return tuple(
        RecznyNkup(
            roznica_id=int(roznica_id),
            okres_id=int(okres),
            data_ujecia=date.fromisoformat(str(data_ujecia)),
            kwota=Decimal(int(kwota_grosze)) / 100,
            opis=str(opis),
        )
        for roznica_id, okres, data_ujecia, kwota_grosze, opis in wiersze
    )


# ---------------------------------------------------------------------
# Wyliczenia
# ---------------------------------------------------------------------


# ---------------------------------------------------------------------
# Stawka 9%: potwierdzenie warunków
# ---------------------------------------------------------------------


def potwierdz_stawke(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    ust_1a: bool,
    ust_1c: bool,
    zyski_kapitalowe: bool,
    client: httpx.Client | None = None,
) -> PotwierdzenieStawki:
    """Zapisuje odpowiedzi na warunki stawki 9% i kurs NBP z pierwszego dnia
    roboczego roku podatkowego (art. 19 ust. 1 pkt 2 lit. a), i zwraca to, co
    zostało zapisane.

    Kurs bierze się tu, na polecenie człowieka, a nie w czasie liczenia
    zaliczki. Brak kursu (sieć, dzień jeszcze nieogłoszony) odmawia i nic nie
    zapisuje, więc stawka nie opiera się na kursie, którego nie ma."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    dzien = podatki_cit.pierwszy_dzien_roboczy(okres.data_od)
    # Sieć przed zapisem: transakcja nie trzyma blokady bazy przez czas odpowiedzi NBP.
    wynik = nbp.kurs_dnia("EUR", dzien, client=client)
    if wynik.blad is not None or wynik.kurs is None:
        raise PodatkiError(
            wynik.blad or "NBP nie podał kursu.",
            kod="podatki.cit_brak_kursu_nbp",
        )
    assert wynik.tabela is not None
    assert wynik.data_publikacji is not None
    with operacja(conn, kontekst):
        podatki_cit.zapisz_potwierdzenie_stawki(
            conn,
            okres=okres,
            ust_1a=ust_1a,
            ust_1c=ust_1c,
            zyski_kapitalowe=zyski_kapitalowe,
            dzien_kursu=dzien,
            kurs=wynik.kurs,
            tabela=wynik.tabela,
            data_publikacji=wynik.data_publikacji,
        )
    potwierdzenie = podatki_cit.potwierdzenie_stawki(conn, okres)
    assert potwierdzenie is not None
    return potwierdzenie


def zapisz_kurs_roku_art38ae(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    client: httpx.Client | None = None,
) -> KursRokuPodatkowego:
    """Pobiera kurs NBP z ostatniego dnia roboczego roku tego okresu i zapisuje go w dzienniku.

    Próg art. 38ae ust. 4 pkt 3 liczy się z tego kursu. Sieć rusza tylko tu, na polecenie,
    a nie w czasie liczenia stawki. Brak kursu odmawia i nic nie zapisuje."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    dzien = podatki_cit.ostatni_dzien_roboczy(okres.data_do)
    # Sieć przed zapisem: transakcja nie trzyma blokady bazy przez czas odpowiedzi NBP.
    wynik = nbp.kurs_dnia("EUR", dzien, client=client)
    if wynik.blad is not None or wynik.kurs is None:
        raise PodatkiError(
            wynik.blad or "NBP nie podał kursu.",
            kod="podatki.cit_brak_kursu_nbp",
        )
    assert wynik.tabela is not None
    assert wynik.data_publikacji is not None
    with operacja(conn, kontekst):
        podatki_cit.zapisz_kurs_roku_art38ae(
            conn,
            okres=okres,
            dzien_kursu=dzien,
            kurs=wynik.kurs,
            tabela=wynik.tabela,
            data_publikacji=wynik.data_publikacji,
        )
    zapisany = podatki_cit.kurs_roku_art38ae(conn, okres)
    assert zapisany is not None
    return zapisany


def kurs_roku_art38ae(
    conn: sqlite3.Connection, *, okres_id: int
) -> KursRokuPodatkowego | None:
    """Ostatni zapisany kurs roku okresu albo `None`. Czysty odczyt."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.kurs_roku_art38ae(conn, okres)


def ustaw_dzialalnosc_art38ae(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    profil_id: int,
    odpowiedz: str,
) -> None:
    """Odpowiedź spółki „tak” albo „nie” o działalności z art. 38ae ust. 4 pkt 1 w kartotece
    CIT. Bez sieci. Okno, strona i CLI wołają tę samą funkcję."""
    with operacja(conn, kontekst):
        podatki_cit.ustaw_dzialalnosc_art38ae(
            conn, profil_id=profil_id, odpowiedz=odpowiedz
        )


def potwierdzenie_stawki(
    conn: sqlite3.Connection, *, okres_id: int
) -> PotwierdzenieStawki | None:
    """Ostatnie potwierdzenie warunków stawki tego okresu albo `None`. Czysty odczyt."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.potwierdzenie_stawki(conn, okres)


def wymagaj_aktualnego_nkup_limitu(conn: sqlite3.Connection, *, okres_id: int, do_miesiaca: str | None) -> None:
    """Odmowa, gdy nkup z limitu samochodu za miesiące do `do_miesiaca` włącznie (`None` to cały okres) nie jest
    naprawiony. Dochód, zaliczka, ewidencja i JPK liczą podatek z tego nkup, więc bez naprawy wyszłaby zawyżona albo zaniżona
    kwota. Odmowa wymienia składniki, miesiące i polecenie naprawy, a program nic nie zapisuje."""
    # Import w ciele funkcji: `uslugi.ksiegi` ciągnie ten moduł przez łańcuch importów.
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    zalegle = [
        (srodek_id, miesiac)
        for srodek_id, miesiac in uslugi_ksiegi.miesiace_nkup_do_naprawy(conn, okres_id=okres_id)
        if do_miesiaca is None or miesiac <= do_miesiaca
    ]
    if not zalegle:
        return
    szczegoly = ", ".join(f"składnik {srodek_id} za {miesiac}" for srodek_id, miesiac in zalegle)
    podglad = " oraz ".join(
        f"`ksiegi amortyzacja limit-samochodu --srodek {srodek_id}`"
        for srodek_id in sorted({srodek_id for srodek_id, _ in zalegle})
    )
    raise PodatkiError(
        "Nkup z limitu na dekretach odpisów nie zgadza się z wyliczeniem: "
        f"{szczegoly}. Program nie policzy podatku ani nie zamknie okresu z tego nkupu. "
        "CO ZROBIĆ: naprawić trzeba każdy z wymienionych składników. Dla każdego najpierw zobacz podgląd "
        f"poleceniem {podglad}, a potem zatwierdź naprawę tym samym poleceniem z `--zatwierdz KOD`, gdzie KOD to "
        "kod z podglądu. Jeśli w tym okresie stoi ręczny koszt bez numeru dekretu (`cit roznica lista --okres N`), "
        "usuń go przed zatwierdzeniem naprawy, bo inaczej koszt wejdzie dwa razy. "
        "Ten sam podgląd jest w oknie w przycisku „Napraw limit samochodu…” na ekranie Środki trwałe "
        "i na stronie w sekcji „Napraw limit samochodu” na karcie składnika. Po naprawie policz ponownie.",
        kod="podatki.cit_nkup_limitu_nieaktualny",
    )


def dochod_podatkowy(
    conn: sqlite3.Connection, *, okres_id: int, na_dzien: date | None = None
) -> DochodPodatkowy:
    """Rachunek „wynik rachunkowy → dochód podatkowy" narastająco.

    `sprawdz` NIE jest tu wołane — tak samo jak przy
    `uslugi.ksiegi.obroty_i_salda` i `uslugi.ksiegi.sprawozdanie`.
    Wołający dostaje wynik razem z metodą i decyduje, czy niezgodność ma
    zatrzymać jego pracę, czy zostać pokazana jako to, czym jest."""
    wymagaj_aktualnego_nkup_limitu(
        conn,
        okres_id=okres_id,
        do_miesiaca=None if na_dzien is None else f"{na_dzien.year:04d}-{na_dzien.month:02d}",
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.dochod_podatkowy(conn, okres=okres, na_dzien=na_dzien)


def zaliczka(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres_id: int, miesiac: str
) -> Zaliczka:
    """Zaliczka CIT narastająco do wskazanego miesiąca włącznie."""
    wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres_id, do_miesiaca=miesiac)
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.zaliczka(
        conn,
        okres=okres,
        miesiac=miesiac,
        poczatek_dzialalnosci=zdarzenia_podmiotu.poczatek_spolki(cfg, conn),
    )


def _dzien_zaliczki(okres: ksiegi_model.OkresObrotowy, miesiac: str) -> date:
    """Dzień, na który liczy się zaliczka za `miesiac`: wcześniejsza z dat, koniec miesiąca albo koniec okresu."""
    rok, nr_miesiaca = int(miesiac[:4]), int(miesiac[5:7])
    koniec = date(rok, nr_miesiaca, calendar.monthrange(rok, nr_miesiaca)[1])
    return min(koniec, okres.data_do)


def miesiace_do_zaksiegowania(conn: sqlite3.Connection, *, okres_id: int, miesiac: str) -> tuple[str, ...]:
    """Miesiące okresu do `miesiac` włącznie, w których plan ma ratę bilansową, a księgi jej nie mają.
    Dzień liczony jak w `zaliczka`, więc lista pasuje do tej samej zaliczki."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.miesiace_do_zaksiegowania(conn, okres=okres, na_dzien=_dzien_zaliczki(okres, miesiac))


def podatek_do_poprzedniej_zaliczki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres_id: int, miesiac: str, stawka: Decimal
) -> Decimal:
    """Podatek narastająco do końca poprzedniej zaliczki okresu, którą odejmuje się od podatku bieżącej.

    Poprzedni miesiąc to ostatni miesiąc zaliczkowy mniejszy od `miesiac`, a przy kwartalnych zaliczkach koniec
    poprzedniego kwartału (art. 25 ust. 1a i 1c ustawy o CIT). Gdy go nie ma, zero: narastanie zaczyna się od
    początku okresu. Stawka to stawka bieżącej zaliczki, tak jak przy liczeniu podatku bieżącego."""
    poprzednie = [m for m in miesiace_zaliczek(cfg, conn, okres_id=okres_id) if m < miesiac]
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.podatek_do_poprzedniej_zaliczki(
        conn, okres=okres, miesiac=poprzednie[-1] if poprzednie else None, stawka=stawka
    )


def _czestotliwosc_z_kartoteki(karta: podatki_cit.ProfilCit) -> CzestotliwoscZaliczek:
    """Kwartalne zaliczki przysługują tylko rozpoczynającym i małym podatnikom (art. 25 ust. 1b). Wiersz
    „pozostały” zapisany przed zakazem w `ustal_profil` też płaci miesięcznie, więc kalendarz i termin
    nie zależą od tego, kiedy wiersz powstał."""
    if karta.status_podatnika == "pozostaly":
        return "miesieczna"
    return karta.czestotliwosc_zaliczek


def miesiace_zaliczek(cfg: Konfiguracja, conn: sqlite3.Connection, *, okres_id: int) -> tuple[str, ...]:
    """Miesiące, za które okres płaci zaliczkę — wedle częstotliwości z
    kartoteki podatkowej. Odmawia, gdy kartoteki nie ma: kalendarz
    zaliczek zbudowany bez niej byłby zgadywaniem, czy spółka rozlicza
    się miesięcznie, czy kwartalnie. Spółka na ryczałcie od dochodów spółek
    zaliczek z art. 25 ustawy o CIT nie płaci, więc jej lista jest pusta.

    Kwartalne zaliczki rozpoczynającego przysługują tylko w roku rozpoczęcia (art. 25 ust. 1b).
    Poza tym rokiem, albo bez znanej daty rozpoczęcia, program nie przyjmuje tego przywileju
    i liczy miesięcznie, tak jak zwykły płatnik (art. 25 ust. 1a)."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    karta = podatki_cit.profil(conn, okres.data_do)
    if karta.status_podatnika == "ryczalt":
        return ()
    czestotliwosc = _czestotliwosc_z_kartoteki(karta)
    if karta.status_podatnika == "rozpoczynajacy":
        poczatek = zdarzenia_podmiotu.poczatek_spolki(cfg, conn)
        if poczatek is None or not okres.data_od <= poczatek <= okres.data_do:
            czestotliwosc = "miesieczna"
    return podatki_cit.miesiace_zaliczek(okres, czestotliwosc)


def czestotliwosc_zaliczek(conn: sqlite3.Connection, *, okres_id: int) -> str:
    """`miesieczna` albo `kwartalna` z kartoteki podatkowej obowiązującej na koniec okresu. Odmawia, gdy
    kartoteki nie ma. Lista miesięcy (`miesiace_zaliczek`) może z tej wartości odstąpić dla rozpoczynającego.
    „Pozostały” zawsze ma `miesieczna`, bo zakaz kwartalnych zaliczek obejmuje też wiersze sprzed niego."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return _czestotliwosc_z_kartoteki(podatki_cit.profil(conn, okres.data_do))


def ewidencja_roczna(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres_id: int
) -> EwidencjaRoczna:
    """Zestawienie danych do CIT-8 za cały okres obrotowy."""
    wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres_id, do_miesiaca=None)
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.ewidencja_roczna(
        conn, okres=okres, poczatek_dzialalnosci=zdarzenia_podmiotu.poczatek_spolki(cfg, conn)
    )


def wiersze_ewidencji(
    ewidencja: EwidencjaRoczna,
) -> tuple[tuple[str, str, str], ...]:
    """Zestawienie jako gotowe wiersze — dla CLI, okna i CSV. Czysta
    zamiana reprezentacji, wystawiona tu, żeby klient toru CIT miał
    jedną bramę zamiast dwóch (`uslugi.cit` do liczb, `podatki.cit` do
    ich renderowania)."""
    return podatki_cit.wiersze_ewidencji(ewidencja)


def okres_po_id(conn: sqlite3.Connection, okres_id: int) -> OkresObrotowy:
    """Okres obrotowy po identyfikatorze. Czysty odczyt, wystawiony tu,
    żeby CLI toru CIT nie musiał importować `ksiegi.model` wprost."""
    return ksiegi_model.okres_po_id(conn, okres_id)


# ---------------------------------------------------------------------
# Wydruk
# ---------------------------------------------------------------------


def eksportuj_ewidencje_roczna(
    cfg: Konfiguracja, ewidencja: EwidencjaRoczna
) -> Path:
    """Wydruk zestawienia do `20_BIEZACE/{rok}/cit/`.

    `20_BIEZACE/`, a nie `dane/eksport/`, i to jest to samo
    rozstrzygnięcie, co przy sprawozdaniu finansowym
    (`uslugi.ksiegi.eksportuj_sprawozdanie`): `dane/eksport/` trzyma
    zrzuty robocze, którymi sprawdza się stan ksiąg, a `20_BIEZACE/` —
    dokumenty roku, obok JPK i deklaracji. Zestawienie, z którego
    wypełnia się CIT-8, należy do tej drugiej rodziny.

    Rok bierze się z OSTATNIEGO DNIA okresu, nie z jego nazwy: nazwa
    jest etykietą dla człowieka („14.07.2026–31.12.2027”) i nie musi
    być rokiem.

    Nazwa pliku niesie obie granice okresu, bo ten sam rok podatkowy o
    innych granicach jest innym dokumentem, a plik, który go nadpisuje,
    kasuje dowód, w jakim kształcie zestawienie faktycznie powstało."""
    katalog = cfg.sciezka("biezace") / str(ewidencja.okres.data_do.year) / "cit"
    nazwa = (
        f"cit-ewidencja-{ewidencja.okres.data_od.isoformat()}_"
        f"{ewidencja.okres.data_do.isoformat()}.csv"
    )
    sciezka = katalog / nazwa
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = pisarz_csv(f, lineterminator="\n")
        writer.writerow(podatki_cit.POLA_EWIDENCJI)
        for wiersz in podatki_cit.wiersze_ewidencji(ewidencja):
            writer.writerow(wiersz)
    return sciezka
