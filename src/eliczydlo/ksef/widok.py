"""Widok listy faktur zakupu pobranych z KSeF — ekran Faktury zakupu GUI
(lista pobranych z KSeF, pobranie na żądanie, zaksięgowanie).

Ten moduł NIE zapisuje niczego (funkcja czysto odczytowa) — ten sam wzorzec
co `faktury.widok` i `kpir.widok`: GUI odbiera gotowe
struktury z gotowym `Decimal` i gotowym opisem statusu, nigdy nie
interpretuje kodu statusu ani nie liczy sum samo."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.faktury.odtworz import ZakupXmlError
from eliczydlo.rejestr_vat import model as rv_model


def data_operacji_zakupu(data_wystawienia: date, data_wykonania: date | None) -> date:
    """Dzień operacji zakupu: wcześniejszy z dnia wykonania i dnia wystawienia.

    Bez dnia wykonania operacja datuje się dniem wystawienia. Koszt należy do okresu wykonania
    (art. 6 ust. 1 ustawy o rachunkowości), ale dekret nie wyprzedza dowodu, więc wykonanie po
    wystawieniu nie przesuwa operacji. Dekret zakupu i obie kontrole zamknięcia (okresu i miesiąca)
    biorą dzień operacji stąd, a zamknięty okres przesuwa go na wystawienie w `data_ksiegowa_zakupu`.
    """
    if data_wykonania is None:
        return data_wystawienia
    return min(data_wystawienia, data_wykonania)


def przesuwa_na_wystawienie(conn: sqlite3.Connection, *, data_wystawienia: date, data_operacji: date) -> bool:
    """Czy zakup, którego dzień operacji leży w okresie obrotowym już zamkniętym, wchodzi dniem wystawienia.

    Dotyczy złotych i walut tak samo: przesunięcie zmienia tylko dzień zapisu w księgach. Kurs waluty zostaje
    z dnia operacji (`ksiegi_dokumenty._kurs_zakupu_w_walucie`), więc przy walucie program nie zgaduje kursu.
    Dekret odmawia takiej faktury bez `--w-biezacym-okresie`, a z tą decyzją datuje ją wystawieniem. Kontrole
    zamknięcia (okresu i miesiąca) liczą ją w tym samym okresie, w którym dekret ją postawi. Dzień spoza
    żadnego okresu nie jest zamknięty."""
    if data_operacji == data_wystawienia:
        return False
    okres = ksiegi_model.okres_dla_daty(conn, data_operacji)
    return okres is not None and okres.status == "zamkniety"


#: (status_walidacji_xsd, status_ksiegowania) -> opis dla użytkownika.
#: Kwarantanna (błąd XSD) ma pierwszeństwo w opisie — faktura zapisana z
#: `status_walidacji_xsd='blad'` wymaga uwagi niezależnie od stanu
#: księgowania. `status_ksiegowania` jest ustawiane na 'zaksiegowana'
#: przez `kpir.model.zaksieguj_fakture_zakupu`:
#: kolumna istniała w schemacie od migracji 0002, ale żadna funkcja
#: jej dotąd nie ustawiała, patrz odmowa `kpir.faktura_zakupu_juz_zaksiegowana`.
#: Jedyne miejsce tłumaczące statusy na tekst — GUI wyświetla wyłącznie
#: `status_opis`, nigdy nie interpretuje kodów samo.
_OPIS_KSIEGOWANIA: dict[str, str] = {
    "niezaksiegowana": "niezaksięgowana",
    "zaksiegowana": "zaksięgowana",
}


def _opis_statusu(
    status_walidacji_xsd: str,
    status_ksiegowania: str,
    powod_pominiecia: str = "",
    zrodlo: str = "ksef",
    wycofana: bool = False,
) -> str:
    """Kolejność gałęzi jest regułą, nie przypadkiem: kwarantanna XSD
    WYGRYWA z pominięciem. Faktura, której XML nie przeszedł walidacji,
    wymaga uwagi niezależnie od tego, co właściciel postanowił z jej
    księgowaniem — pokazanie „pominięta" zamiast „kwarantanna" ukryłoby
    wadę dowodu za decyzją o dowodzie. Pominięcie wygrywa dopiero
    z „niezaksięgowana", bo tam zastępuje stan, który przestał być
    prawdą o oczekiwaniu."""
    if wycofana:
        # Dostawa wycofana po zapisie (art. 17) nie wchodzi już do ewidencji, więc ten stan wygrywa z pozostałymi.
        return "wycofana"
    if zrodlo == "poza_ksef":
        # Faktura spoza KSeF nie ma XML, więc nie ma czego walidować; jest
        # księgowana razem z dodaniem (`uslugi.zakupy_zagraniczne`).
        return f"{_OPIS_KSIEGOWANIA.get(status_ksiegowania, status_ksiegowania)} (poza KSeF)"
    if status_walidacji_xsd == "blad":
        return "kwarantanna — błąd walidacji XSD"
    if status_walidacji_xsd == "nieznany":
        return "status walidacji XSD nieznany"
    if powod_pominiecia:
        return f"pominięta — {powod_pominiecia}"
    return _OPIS_KSIEGOWANIA.get(status_ksiegowania, status_ksiegowania)


@dataclass(frozen=True)
class WierszFakturyZakupu:
    id: int
    nr_ksef: str
    numer_faktury: str
    sprzedawca_nip: str | None
    sprzedawca_nazwa: str | None
    data_wystawienia: str
    data_trwalego_zapisu: str
    netto: Decimal
    vat: Decimal
    brutto: Decimal
    status_walidacji_xsd: str
    status_ksiegowania: str
    status_opis: str
    sciezka_xml: str
    #: `True` wyłącznie, gdy faktura przeszła XSD, nie jest jeszcze
    #: zaksięgowana I nie jest pominięta — jedyny stan, w którym przycisk
    #: "Zaksięguj" ekranu ma sens kliknąć (kwarantanna wymaga decyzji
    #: człowieka poza tym ekranem, już zaksięgowana nie może być
    #: zaksięgowana drugi raz, pominięta czeka na `ksef cofnij-pominiecie`).
    mozna_zaksiegowac: bool
    # „nie księguję tej faktury" (migracja 0039,
    #: tabela `pominiecie_faktury_zakupu`). Wartości DOMYŚLNE są tu
    #: świadome: dataklasa jest konstruowana jawnie także poza tym
    #: modułem (`src/tests/test_gui_faktury_zakup.py:138`), a dwa pola
    #: bez domyślnych wywróciłyby tamtą konstrukcję na `TypeError`.
    pominieta: bool = False
    #: Powód pominięcia, pusty gdy `pominieta` jest fałszem. Idzie do
    #: `status_opis` i do eksportu `dane/eksport/faktury-zakup.csv` —
    #: odpowiedź dla urzędu ma istnieć poza plikiem `.db`.
    powod_pominiecia: str = ""
    #: Faktura wycofana po zapisie (art. 17): `status_opis` to „wycofana”, a znacznik idzie też do eksportu CSV.
    wycofana: bool = False
    #: 'ksef' albo 'poza_ksef' (import usług, migracja 0050): druga nie ma
    #: pliku XML, więc ekran nie pokazuje „Pobierz XML".
    zrodlo: str = "ksef"
    #: Waluta faktury (`PLN` albo kod ISO). Pusta tylko w starych wierszach bez kolumny.
    waluta: str = "PLN"
    #: Kurs NBP z kolumny `kurs_nbp` (migracja 0050), `None` gdy brak. Dla PLN zawsze `None`.
    kurs_nbp: str | None = None
    #: Czy faktura w walucie czeka na kurs z NBP: kurs PIT (`kurs_nbp`) albo kurs VAT z innego dnia
    #: (art. 31a ustawy o VAT). Ekran i strona pokazują uzupełnienie tylko wtedy; ta sama reguła co usługa
    #: `uslugi.kursy.uzupelnij_kurs_zakupu`.
    potrzebuje_kursu: bool = False
    #: Zapisany kurs w walucie, który wolno poprawić ręcznie (`rejestr_vat.model.zakup_kurs_mozna_poprawic`):
    #: zakup nie jest zaksięgowany, nie ma wiersza rejestru VAT ani różnicy kursowej. Ekran pokazuje "Popraw kurs".
    kurs_do_poprawy: bool = False
    #: Czynny dekret w księgach handlowych (`ksiegi.dekretacja.dekret_dokumentu`). Dekretacja nie zmienia
    #: `status_ksiegowania` (to pole należy do KPiR), więc bez tej flagi ekran oferowałby zadekretowaną fakturę ponownie.
    ujeta_w_ksiegach: bool = False
    #: Faktura spoza KSeF bez adresu dostawcy (K_5B). Przycisk „Adres dostawcy” ekranu jest aktywny tylko wtedy.
    adres_dostawcy_brak: bool = False
    #: Data wykonania (ISO), `None` gdy brak. Z niej liczy się `data_operacji`. Dla starego zakupu z KSeF bez kolumny
    #: to dzień z XML (P_6 albo koniec OkresFa), a gdy XML go nie niesie, dzień wystawienia. Zakup ujęty w księgach
    #: i spoza KSeF zostaje z kolumną. Brak albo zły XML daje `None`, a księgowanie i tak odmawia.
    data_wykonania: str | None = None
    #: Rodzaj faktury z KSeF (`ZAL`, `KOR_ZAL`, ...), pusty w starych wierszach. Zaliczka datuje się wystawieniem.
    rodzaj_faktury: str = ""

    @property
    def data_operacji(self) -> date:
        """Dzień operacji zakupu, ta sama data, którą datuje dekret (`data_operacji_zakupu`)."""
        wykonanie = self.data_wykonania
        return data_operacji_zakupu(
            date.fromisoformat(self.data_wystawienia[:10]),
            date.fromisoformat(wykonanie[:10]) if wykonanie else None,
        )

    @property
    def mozna_pominac(self) -> bool:
        """Pominąć wolno tylko fakturę niezaksięgowaną w KPiR, bez czynnego dekretu. Ta sama reguła
        co `uslugi.ksef.pomin_fakture_zakupu`, która i tak odmówi."""
        return not self.pominieta and self.status_ksiegowania == "niezaksiegowana" and not self.ujeta_w_ksiegach


def data_ksiegowa_zakupu(conn: sqlite3.Connection, faktura: WierszFakturyZakupu) -> date:
    """Dzień, którym spółka ujmie zakup w księgach: ten sam, którym datuje go dekret.

    Zaliczka (ZAL) idzie zawsze dniem wystawienia, bo jej dekret tak ją datuje. Pozostała faktura idzie dniem
    operacji, a gdy ten leży w okresie zamkniętym, dniem wystawienia (`przesuwa_na_wystawienie`). Obie kontrole
    zamknięcia (okresu i miesiąca) biorą datę stąd, żeby żadna nie liczyła zakupu według innej daty niż dekret."""
    wystawienie = date.fromisoformat(faktura.data_wystawienia[:10])
    if faktura.rodzaj_faktury == "ZAL" or przesuwa_na_wystawienie(
        conn, data_wystawienia=wystawienie, data_operacji=faktura.data_operacji
    ):
        return wystawienie
    return faktura.data_operacji


def ujete_faktury_zakupu(conn: sqlite3.Connection) -> set[int]:
    """Identyfikatory faktur zakupu, które mają czynny dekret w księgach.

    Ta sama reguła co `ksiegi.dekretacja.dekret_dokumentu`: dekret nie storno i nie anulowany. Lista zakupów
    i plik indeksu zakupów czytają status z tej jednej funkcji, żeby nie liczyły go dwa razy."""
    return {
        int(w[0])
        for w in conn.execute(
            """
            SELECT DISTINCT dk.encja_id
              FROM dokument AS dk
              JOIN dekret AS d ON d.dokument_id = dk.id
             WHERE dk.encja_typ = 'faktura_zakupu'
               AND d.storno_do_dekretu_id IS NULL
               AND d.status IN ('roboczy', 'zatwierdzony')
            """
        ).fetchall()
    }


def _status_ksiegowania(w: sqlite3.Row) -> str:
    """Czy faktura zakupu jest ujęta w księgach.

    Spółka dekretuje zakup w dzienniku (`uslugi.ksiegi_dokumenty`), a kolumna `status_ksiegowania`
    należy do KPiR, który spółka nie prowadzi. Dlatego liczy się czynny dekret. Stan jest czytany
    przy każdym odczycie, a nie zapisywany: storno dekretu, także poleceniem `ksiegi dekret storno`,
    cofa go bez żadnego dodatkowego zapisu."""
    return "zaksiegowana" if w["w_ksiegach"] else w["status_ksiegowania"]


def _potrzebuje_kursu(conn: sqlite3.Connection, w: sqlite3.Row) -> bool:
    """Faktura w walucie obcej bez kursu PIT albo z brakującym kursem VAT (dzień tabeli VAT inny niż PIT).

    Brak albo zły XML, z którego zależy dzień kursu VAT, to „potrzebuje”: listy i zamknięcie miesiąca czytają
    ten widok, więc jeden brakujący plik nie może ich przerwać. Kurs uzupełniany poleceniem odmawia z powodem,
    a księgowanie odmawia przed zapisem."""
    if w["waluta"] == "PLN":
        return False
    if w["kurs_nbp"] is None:
        return True
    try:
        return rv_model.kurs_vat_brakuje(conn, w)
    except ZakupXmlError:
        return True


def _kurs_do_poprawy(conn: sqlite3.Connection, w: sqlite3.Row) -> bool:
    """Faktura w walucie z zapisanym kursem PIT, którego jeszcze nie wzięły rozliczenia. Ta sama reguła co
    `uslugi.kursy.uzupelnij_kurs_zakupu`, która przy poprawce odmawia dla pozostałych."""
    return w["waluta"] != "PLN" and w["kurs_nbp"] is not None and rv_model.zakup_kurs_mozna_poprawic(conn, int(w["id"]))


def _data_wykonania_do_listy(conn: sqlite3.Connection, w: sqlite3.Row) -> str | None:
    """Data wykonania wiersza listy. Stary zakup z KSeF bez kolumny czyta dzień z XML tą samą funkcją co rejestr VAT
    i kurs, więc lista, dekret i zamknięcie liczą z jednej daty. Zakup już ujęty w księgach i spoza KSeF zostaje przy
    kolumnie, bo jego dzień został zapisany. Brak albo zły XML zostawia `None`: lista nie może się przez to przerwać."""
    if w["data_wykonania"] is not None or w["zrodlo"] != "ksef" or w["w_ksiegach"]:
        return w["data_wykonania"]
    try:
        return rv_model.data_wykonania_zakupu(conn, int(w["id"])).isoformat()
    except ZakupXmlError:
        return None


def _kwoty_zakupu_widoku(conn: sqlite3.Connection, w: sqlite3.Row) -> tuple[Decimal, Decimal, Decimal]:
    """Netto, VAT i brutto wiersza listy zakupów. Faktura VAT RR pokazuje stan po korektach bez korekt z własnym
    wierszem VATRRK, bo tę różnicę lista ma w wierszu korekty (`rv_model.stan_rr_zakupu`). Suma listy jest wtedy raz."""
    stan = rv_model.stan_rr_zakupu(conn, w["id"])
    if stan is None:
        return Decimal(w["netto"]), Decimal(w["vat"]), Decimal(w["brutto"])
    return stan.netto, stan.zwrot, stan.brutto


def wykonanie_nieustalone(faktura: WierszFakturyZakupu) -> bool:
    """Zakup z KSeF, którego dnia wykonania nie da się odczytać (brak pliku XML albo plik nieczytelny), jeszcze w księgach.

    Dzień operacji takiego zakupu nie jest znany, więc nie wiadomo, w którym okresie leży koszt. Dzień wystawienia to
    tylko górna granica (`data_operacji_zakupu`), więc zakup może leżeć w każdym okresie zaczynającym się nie później
    niż wystawienie. Kontrole zamknięcia zgłaszają go, zamiast datować go wystawieniem.

    Zaliczka (ZAL) nie należy tu: jej dekret datuje ją zawsze dniem wystawienia (`data_ksiegowa_zakupu`), więc brak
    XML nie zmienia okresu, do którego wchodzi."""
    return (
        faktura.zrodlo == "ksef"
        and faktura.data_wykonania is None
        and not faktura.ujeta_w_ksiegach
        and faktura.rodzaj_faktury != "ZAL"
    )


def zakupy_bez_wykonania_od(conn: sqlite3.Connection, od: date) -> tuple[WierszFakturyZakupu, ...]:
    """Zakupy z `wykonanie_nieustalone` i `mozna_zaksiegowac`, wystawione nie wcześniej niż `od`.

    Wstępny SELECT bierze numery tylko kandydatów (z KSeF, bez daty wykonania w kolumnie, wystawionych nie wcześniej niż
    `od`), a wiersze czyta tylko dla nich. Pełne listy lat nie są ładowane, więc zamknięcie okresu nie czyta każdego roku
    od `od` osobno. Zegar systemowy nie wchodzi do wyniku."""
    kandydaci = [
        int(w[0])
        for w in conn.execute(
            "SELECT id FROM faktura_zakupu "
            "WHERE zrodlo = 'ksef' AND data_wykonania IS NULL AND substr(data_wystawienia, 1, 10) >= ? ORDER BY id",
            (od.isoformat(),),
        ).fetchall()
    ]
    if not kandydaci:
        return ()
    znaki = ", ".join("?" for _ in kandydaci)
    return tuple(
        z
        for z in _wiersze_zakupu(conn, f"f.id IN ({znaki})", tuple(kandydaci))
        if z.mozna_zaksiegowac and wykonanie_nieustalone(z)
    )


def _opis_wiersza(w: sqlite3.Row, wykonanie: str | None) -> str:
    """Opis statusu wiersza listy. Niezaksięgowany zakup z KSeF bez daty wykonania dostaje to w opisie, bo jego dzień
    wykonania nie jest znany: lista nie może pokazać go jak zwykły niezaksięgowany zakup z pełnymi danymi."""
    opis = _opis_statusu(
        w["status_walidacji_xsd"],
        _status_ksiegowania(w),
        w["powod_pominiecia"] or "",
        w["zrodlo"],
        wycofana=w["anulowany_powod"] is not None,
    )
    if opis == _OPIS_KSIEGOWANIA["niezaksiegowana"] and w["zrodlo"] == "ksef" and wykonanie is None and not w["w_ksiegach"]:
        return f"{opis}, bez daty wykonania: plik XML nie daje się odczytać"
    return opis


def faktury_zakupu_roku(conn: sqlite3.Connection, rok: int) -> tuple[WierszFakturyZakupu, ...]:
    """Wszystkie faktury zakupu wystawione w `rok`, najnowsza data trwałego zapisu pierwsza (wiersze z `_wiersze_zakupu`)."""
    return _wiersze_zakupu(conn, "substr(f.data_wystawienia, 1, 4) = ?", (str(rok),))


def faktury_zakupu_miesiaca(conn: sqlite3.Connection, okres: str) -> tuple[WierszFakturyZakupu, ...]:
    """Faktury zakupu wystawione w miesiącu `okres` (RRRR-MM), ta sama kolejność co `faktury_zakupu_roku`."""
    return _wiersze_zakupu(conn, "substr(f.data_wystawienia, 1, 7) = ?", (okres,))


def _wiersze_zakupu(
    conn: sqlite3.Connection, warunek: str, parametry: tuple[object, ...]
) -> tuple[WierszFakturyZakupu, ...]:
    """Wiersze listy zakupów dla `warunek` (SQL na aliasie `f`) wg `data_wystawienia`
    — `faktura_zakupu` nie ma kolumny `rok`, w przeciwieństwie do
    `faktura_sprzedazy`, bo numeracja dostawcy nie jest naszą numeracją),
    najnowsza data trwałego zapisu pierwsza — świeżo pobrane na górze,
    tak jak `faktury.widok.faktury_roku` dla sprzedaży.

    Faktura POMINIĘTA (migracja 0039) zostaje na tej liście — z widocznym
    statusem i powodem, ale bez `mozna_zaksiegowac`. Zniknięcie jej
    z ekranu byłoby ukryciem dowodu, który w KSeF istnieje dalej.

    JAWNA LISTA KOLUMN, nie `SELECT *`: obie złączane tabele mają
    kolumny `id` i `entity_id`, a `sqlite3.Row` odczytany po nazwie ich
    nie rozróżnia — `w["id"]` przy `SELECT *` z `LEFT JOIN` brałby
    którąkolwiek, milcząco."""
    conn.row_factory = sqlite3.Row
    ujete = ujete_faktury_zakupu(conn)
    wiersze = conn.execute(
        f"""
        SELECT f.id AS id, f.nr_ksef, f.numer_faktury, f.sprzedawca_nip,
               f.sprzedawca_nazwa, f.data_wystawienia, f.data_trwalego_zapisu,
               f.netto, f.vat, f.brutto, f.status_walidacji_xsd,
               f.status_ksiegowania, f.sciezka_xml,
               f.zrodlo, f.waluta, f.kurs_nbp, f.kurs_vat, f.data_wykonania, f.data_zaplaty,
               f.data_obowiazku, f.sprzedawca_adres, f.anulowany_powod, f.rodzaj_faktury,
               p.powod AS powod_pominiecia,
               EXISTS (
                   SELECT 1
                     FROM dokument AS dok
                     JOIN dekret AS d ON d.dokument_id = dok.id
                    WHERE dok.encja_typ = 'faktura_zakupu'
                      AND dok.encja_id = f.id
                      AND d.storno_do_dekretu_id IS NULL
                      AND d.status IN ('roboczy', 'zatwierdzony')
               ) AS w_ksiegach
          FROM faktura_zakupu AS f
          LEFT JOIN pominiecie_faktury_zakupu AS p
                 ON p.faktura_zakupu_id = f.id
         WHERE {warunek}
         ORDER BY f.data_trwalego_zapisu DESC, f.id DESC
        """,
        parametry,
    ).fetchall()
    kwoty = {w["id"]: _kwoty_zakupu_widoku(conn, w) for w in wiersze}
    wykonania = {w["id"]: _data_wykonania_do_listy(conn, w) for w in wiersze}
    return tuple(
        WierszFakturyZakupu(
            id=w["id"],
            nr_ksef=w["nr_ksef"],
            numer_faktury=w["numer_faktury"],
            sprzedawca_nip=w["sprzedawca_nip"],
            sprzedawca_nazwa=w["sprzedawca_nazwa"],
            data_wystawienia=w["data_wystawienia"],
            data_trwalego_zapisu=w["data_trwalego_zapisu"],
            netto=kwoty[w["id"]][0],
            vat=kwoty[w["id"]][1],
            brutto=kwoty[w["id"]][2],
            status_walidacji_xsd=w["status_walidacji_xsd"],
            status_ksiegowania=_status_ksiegowania(w),
            status_opis=_opis_wiersza(w, wykonania[w["id"]]),
            sciezka_xml=w["sciezka_xml"],
            wycofana=w["anulowany_powod"] is not None,
            mozna_zaksiegowac=(
                w["status_walidacji_xsd"] == "ok"
                and _status_ksiegowania(w) == "niezaksiegowana"
                and not w["w_ksiegach"]
                and not w["powod_pominiecia"]
                and w["id"] not in ujete
            ),
            pominieta=bool(w["powod_pominiecia"]),
            powod_pominiecia=w["powod_pominiecia"] or "",
            zrodlo=w["zrodlo"],
            waluta=w["waluta"],
            kurs_nbp=w["kurs_nbp"],
            potrzebuje_kursu=_potrzebuje_kursu(conn, w),
            kurs_do_poprawy=_kurs_do_poprawy(conn, w),
            ujeta_w_ksiegach=w["id"] in ujete,
            adres_dostawcy_brak=w["zrodlo"] == "poza_ksef" and not (w["sprzedawca_adres"] or "").strip(),
            data_wykonania=wykonania[w["id"]],
            rodzaj_faktury=w["rodzaj_faktury"] or "",
        )
        for w in wiersze
    )
