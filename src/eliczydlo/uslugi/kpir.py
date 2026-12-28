"""Kompozycje KPIR + eksport audytowy (przeniesione z
`eliczydlo/__main__.py`) — cztery z sześciu miejsc, które dotąd
wołały `_eksportuj_po_zmianie` bezpośrednio z funkcji CLI.

Każda funkcja tego modułu robi DOKŁADNIE to, co robiła odpowiadająca
funkcja CLI przed: woła funkcję domenową (`kpir.model`,
`kpir.zamkniecie`, `rejestr_vat.model`), a po udanej mutacji —
`uslugi.eksport.eksportuj_po_zmianie`. Wyjątki domenowe (np.
`KpirError` (kody `kpir.remanent_wymagany`, `kpir.miesiac_zamkniety`),
`PodatkiError` z kodem `podatki.ryzyko_utraty_liniowego`) propagują się bez zmiany typu — CLI (i
przyszłe GUI) łapie je i decyduje, jak pokazać."""

from __future__ import annotations

import json
from collections.abc import Callable
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from eliczydlo.bledy import KpirError, KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import nip as nip_core
from eliczydlo.core import dziennik, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.kursy import nbp as kursy_nbp
from eliczydlo.faktury.odtworz import nr_ksef_korygowanych_zakupu
from eliczydlo.kpir import eksport as kpir_eksport
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import reguly as kpir_reguly
from eliczydlo.kpir.reguly import PropozycjaReguly, RegulaZakupu
from eliczydlo.kpir import kst as kst_slownik
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.podatki import amortyzacja_stawki
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.kpir import stan as kpir_stan
from eliczydlo.kpir import wydruk as kpir_wydruk
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.ksef.numer import WZOR_NUMERU_KSEF
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki.momenty import dzien_w_polsce, okres_miesieczny
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat.model import PrawoDoOdliczenia
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi.zakup_kwarantanna import wymagaj_xsd_zakupu

#: Rodzaj księgi, o którym mówi CAŁY ten moduł. Pytanie idzie o
#: `cfg.rodzaj_ksiegi`, nie o `cfg.forma_prawna` — czyli o odpowiedź
#: WYPROWADZONĄ z formy prawnej (`core.config.RODZAJ_KSIEGI`), dokładnie
#: tak jak w lustrzanym `uslugi.ksiegi_dokumenty
#: .RODZAJ_KSIEGI_DEKRETOWANEJ`. Dzięki temu dopisanie trzeciej formy
#: prawnej prowadzącej KPiR nie wymaga zmiany ani jednej linii tutaj.
RODZAJ_KSIEGI_PODATKOWEJ = "kpir"


def wymagaj_kpir(cfg: Konfiguracja) -> None:
    """Odmawia podatku dochodowego osoby fizycznej podmiotowi, który go nie płaci.

    Rodzaj księgi tu nie wystarcza: spółka cywilna prowadzi tę samą KPiR co JDG
    (`RODZAJ_KSIEGI`), ale PIT za nią płacą wspólnicy od swoich udziałów (art. 8
    ust. 1 ustawy o PIT). Zaliczka, PIT-36L, PIT-37, straty i składka właściciela
    liczą się więc tylko dla JDG. Odmowa spółce cywilnej wskazuje drogę do
    wspólników, a nie wystawia ogólnej odmowy KPiR."""
    if cfg.forma_prawna == "jdg":
        return
    if cfg.forma_prawna == "sp_cywilna":
        raise KonfiguracjaError(
            "Podmiot o forma_prawna = 'sp_cywilna' nie płaci podatku dochodowego: "
            "dochód spółki dzielą wspólnicy według udziałów, a PIT liczy każdy "
            "wspólnik osobno (art. 8 ust. 1 ustawy o PIT).\n"
            "CO ZROBIĆ: udziały wspólników wpisz `spolka wspolnik dodaj`, a zaliczki "
            "`spolka zaliczki policz`. PIT właściciela JDG liczy osobna baza "
            "(`podmiot zaloz --forma jdg`).", kod="konfiguracja.forma_prawna_bez_pit_spolki"
        )
    wymagaj_ksiege_podatkowej(cfg)


def placi_pit_osoby_fizycznej(cfg: Konfiguracja) -> bool:
    """Czy podmiot płaci PIT jako osoba fizyczna, czyli czy ekrany i polecenia PIT-u osoby
    fizycznej (podatki, ryczałt, PIT-36L, straty, profile ubezpieczeniowe) są jego.

    Predykat, a nie porównanie w kliencie: okno, strona i CLI pytają tu, zanim pokażą PIT.
    Spółka cywilna prowadzi tę samą KPiR, ale jej PIT płacą wspólnicy, więc zwraca `False`."""
    return cfg.forma_prawna == "jdg"


def wykaz_zakonczenia_dotyczy(cfg: Konfiguracja) -> bool:
    """Czy likwidacja działalności niesie wykaz składników majątku (art. 24 ust. 3a ustawy o PIT): JDG i spółka
    cywilna. Spółka z o.o. i inne podmioty na księgach handlowych wykazu nie mają."""
    return cfg.forma_prawna in ("jdg", "sp_cywilna")


def wykaz_wymaga_kwoty_wspolnikom(cfg: Konfiguracja) -> bool:
    """Czy wykaz niesie wysokość środków pieniężnych należnych wspólnikom (art. 24 ust. 3a, ostatnia część zdania).
    Dotyczy tylko spółki cywilnej: program nie zna tej wypłaty, więc podaje ją użytkownik."""
    return cfg.forma_prawna == "sp_cywilna"


def wymagaj_ksiege_podatkowej(cfg: Konfiguracja) -> None:
    """Odmawia wpisu do KPiR podmiotowi, który prowadzi księgi rachunkowe.

    Brama dla operacji na KPiR, wspólna dla JDG i spółki cywilnej (obie mają
    `rodzaj_ksiegi == "kpir"`). Dla spółki z o.o. i innych podmiotów na księgach
    handlowych odmawia.

    Lustro `uslugi.ksiegi_dokumenty.wymagaj_ksiegi_handlowe` — ta sama
    para: tam odmowa dekretacji podmiotowi bez ksiąg, tu odmowa KPiR
    (i podatku dochodowego osoby fizycznej) podmiotowi bez KPiR.

    To jest CAŁE rozgałęzienie po formie prawnej w tym torze. Nie ma go
    w `kpir/**` ani w `podatki/**`: granicy pilnuje
    `tests/test_uslugi_ksiegi_dokumenty.test_moduly_domenowe_nie_pytaja_
    o_forme_prawna`, który czyta TEKST tych plików i czerwieni się od
    samego napisu `rodzaj_ksiegi`. Wołającym jest punkt wejścia —
    dyspozytor `__main__.py` — bo to on wie, które polecenie należy do
    którego toru, a moduł domenowy nie ma prawa tego wiedzieć. Jedyny
    wyjątek to odczyt wierszy KPiR (`klienci.polecenia.pobierz_wiersze_ksiegi`,
    MCP i okno księgi): serwer MCP nie może importować usług (reguła 21),
    więc odmowa dla spółki idzie przez adapter, a nie pustą listę.

    Odmowa pada PRZED otwarciem bazy (patrz `__main__._brama_rodzaju_
    ksiegi`), więc podmiot na księgach handlowych nie dostaje ani
    migracji, ani wpisu KPiR — błąd brzmiał dokładnie
    odwrotnie: `kpir remanent --spis-pusty` na spółce kończyło się kodem
    0 i pozycją 1 KPiR w bazie sp. z o.o."""
    if cfg.rodzaj_ksiegi == RODZAJ_KSIEGI_PODATKOWEJ:
        return
    raise KonfiguracjaError(
        f"Podmiot o forma_prawna = {cfg.forma_prawna!r} prowadzi "
        f"{cfg.rodzaj_ksiegi!r}, a nie podatkową księgę przychodów i "
        "rozchodów — nie ma księgi, w której miałby powstać ten wpis, ani "
        "dochodu osoby fizycznej, od którego liczyłoby się PIT.\n"
        "CO ZROBIĆ: fakturę spółki dekretuje `ksiegi dekret sprzedaz` albo "
        "`ksiegi dekret zakup` (w oknie: przycisk „Zadekretuj”), dekret "
        "ręczny zapisuje `ksiegi dekret ksieguj`, a stan ksiąg czyta "
        "`ksiegi obroty` i `ksiegi ksiega`. Forma prawna jest tożsamością "
        "podmiotu i nie zmienia się przełącznikiem — jednoosobowa "
        "działalność to osobny podmiot, założony `podmiot zaloz --forma jdg`.", kod="konfiguracja.forma_prawna_bez_kpir"
    )


def _koniec_kpir(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[date | None, bool]:
    """Ostatni dzień, w którym KPiR przyjmuje wpis, i czy wyznacza go przekształcenie (a nie zakończenie z configu).
    `None`, gdy działalność trwa."""
    koniec = cfg.data_zakonczenia
    przeksztalcenie = None
    if cfg.rodzaj_ksiegi == "kpir":
        wpis = podatki_cit.wpis_przeksztalcenia(conn)
        if wpis is not None:
            przeksztalcenie = wpis - timedelta(days=1)
            koniec = przeksztalcenie if koniec is None else min(koniec, przeksztalcenie)
    return koniec, przeksztalcenie is not None and koniec == przeksztalcenie


def wymagaj_przed_zakonczeniem(cfg: Konfiguracja, conn: sqlite3.Connection, data: date) -> None:
    """Odmawia wpisu KPiR z datą po dniu zakończenia działalności.

    Po zakończeniu zostaje zeznanie i JPK_PKPiR za rok zakończenia; nowy wpis w księdze
    nie ma podstawy. Spis z natury na dzień zakończenia nie jest wpisem KPiR (idzie do
    tabeli remanentów), więc ta bramka go nie dotyczy. Bez daty zakończenia działalność
    trwa i bramka przepuszcza każdą datę.

    Koniec KPiR to dzień zakończenia z configu albo, w bazie JDG po wpisie przekształcenia w spółkę,
    dzień przed wpisem do KRS (wcześniejszy z tych dwóch). Baza spółki KPiR nie prowadzi, więc tam
    wpis przekształcenia tej bramki nie dotyczy."""
    powod = powod_po_zakonczeniu(cfg, conn, data)
    if powod is not None:
        raise KpirError(
            f"{powod}. Po tym dniu nie dopisuje się wpisów do księgi; zostaje zeznanie i JPK_PKPiR za rok zakończenia.",
            kod="kpir.po_zakonczeniu",
        )


def powod_po_zakonczeniu(cfg: Konfiguracja, conn: sqlite3.Connection, data: date) -> str | None:
    """Zdanie, dlaczego wpis KPiR z datą `data` nie wejdzie do księgi, albo `None`, gdy wejdzie.

    Jedna reguła dla odmowy (`wymagaj_przed_zakonczeniem`) i dla ujęć, które po zakończeniu zapisują
    przyczynę zamiast odmawiać (`uslugi.wynagrodzenie_platnika`)."""
    koniec, z_przeksztalcenia = _koniec_kpir(cfg, conn)
    if koniec is not None and data > koniec:
        zrodlo = "dnia przed wpisem przekształcenia w spółkę" if z_przeksztalcenia else "zakończenia działalności"
        return f"Wpis KPiR z datą {data.isoformat()} jest po {zrodlo} ({koniec.isoformat()})"
    return None


@dataclass(frozen=True)
class WynikRemanentu:
    wpis_id: int
    eksport: list[Path]
    #: — zgodność z `remanent(rok-1, 'koncowy')`. Nigdy nie blokuje
    #: zapisu (patrz `kpir.model.CiaglaoscRemanentow`); wołający (CLI,
    #: przyszłe GUI) decyduje, czy i jak pokazać `stan == 'niezgodne'`.
    ciaglosc: kpir_model.CiaglaoscRemanentow


def zapisz_remanent_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    data_spisu: date,
    wartosc: Decimal,
    sciezka_dokumentu: str | None = None,
    #: `None` (domyślne) — wołający nie podał pozycji przy tym
    # wywołaniu, `kpir.model.zapisz_pozycje_remanentu` nic nie sprawdza.
    # Odmowa zapisu remanentu BEZ pozycji jest zadaniem PUNKTU WEJŚCIA
    # (ekran, CLI), nie tej funkcji — patrz docstring `zapisz_pozycje_
    # remanentu`.
    pozycje: list[kpir_model.PozycjaRemanentu] | None = None,
) -> WynikRemanentu:
    wymagaj_ksiege_podatkowej(cfg)
    wymagaj_przed_zakonczeniem(cfg, conn, data_spisu)
    with operacja(conn, kontekst):
        wpis_id = kpir_model.zapisz_remanent_poczatkowy(
            conn,
            rok=rok,
            data_spisu=data_spisu,
            wartosc=wartosc,
            sciezka_dokumentu=sciezka_dokumentu,
            pierwszy_rok_dzialalnosci=cfg.data_rozpoczecia.year,
            pozycje=pozycje,
        )
        # Zapisany wyżej wpis mógł już zostawić ślad w dzienniku
        # (wewnątrz `zapisz_remanent_poczatkowy`) — to drugie wywołanie
        # jest czystym odczytem (bez efektów ubocznych), tylko po to, żeby
        # CLI/GUI dostały ten sam wynik bez ponownego odpytywania bazy.
        ciaglosc = kpir_model.sprawdz_ciaglosc_remanentow(
            conn, rok, pierwszy_rok_dzialalnosci=cfg.data_rozpoczecia.year
        )
        eksport = eksportuj_po_zmianie(cfg, conn, rok)
        return WynikRemanentu(wpis_id=wpis_id, eksport=eksport, ciaglosc=ciaglosc)


@dataclass(frozen=True)
class WynikZaksiegowaniaZakupu:
    #: `None`, gdy nie ma wpisu KPiR: faktura odfiltrowana (sprzedawca testowy api-test, wtedy
    #: `rejestr_vat_id` też pusty), korekta, która zmienia tylko VAT, bo jej oryginał nie był kosztem, albo korekta
    #: środka trwałego (`opis_kosztu` = `OPIS_KOREKTY_SRODKA_TRWALEGO`).
    wpis_id: int | None
    #: Id zaksięgowanej faktury zakupu. Napis o środku trwałym odsyła nim do `srodek-trwaly przyjmij`.
    faktura_zakupu_id: int
    #: `None`, gdy nie ma wiersza rejestru VAT. Przy `wpis_id` `None` i niepustym `opis_kosztu` to korekta środka
    #: trwałego bez wiersza rejestru; przy `opis_kosztu` `None` to odfiltrowana faktura (sprzedawca testowy).
    rejestr_vat_id: int | None
    eksport: list[Path]
    #: Koszt w KPiR (kol. 12–15); zero dla środka powyżej progu.
    koszt_w_kpir: Decimal | None
    #: Netto plus VAT nieodliczony, gdy zakup oznaczono jako środek trwały.
    wartosc_poczatkowa: Decimal | None
    wartosc_powyzej_progu: bool
    #: Jedyny tekst o koszcie dla CLI, okna i strony; `None` przy odfiltrowaniu.
    opis_kosztu: str | None
    #: Propozycja zapisania reguły księgowania po tej decyzji, gdy liczba
    #: identycznych decyzji dla tego NIP osiągnęła `[kpir] prog_reguly_
    #: zakupu`. `None`, gdy progu nie ma, próg nie został osiągnięty, reguła
    #: już istnieje albo propozycję odrzucono. Czysty odczyt po transakcji.
    propozycja_reguly: PropozycjaReguly | None = None
    #: Zdanie o VAT nieodliczonym, który przy środku powyżej progu idzie do
    #: wartości początkowej, a nie do kosztu KPiR, oraz treść błędu progu reguł zakupu, gdy config go nie ma.
    #: `None`, gdy nie ma czego pokazać.
    informacja: str | None = None


@dataclass(frozen=True)
class ZapisZakupu:
    """Wynik zapisu zakupu bez plików (`zaksieguj_zakup`): co weszło do KPiR i rejestru VAT i jak to opisać."""

    faktura_zakupu_id: int
    #: `None`, gdy nie ma wpisu KPiR: korekta tylko VAT albo sprzedawca testowy.
    wpis_id: int | None
    #: `None`, gdy nie ma wiersza rejestru VAT.
    rejestr_vat_id: int | None
    #: Korekta zmieniła tylko VAT, bo jej oryginał nie był kosztem w KPiR (albo był środkiem trwałym).
    tylko_vat: bool
    #: Sprzedawca testowy (api-test): faktura nie wchodzi do KPiR ani do rejestru.
    pominieta_testowa: bool
    #: VAT nieodliczony, który przy środku powyżej progu idzie do wartości początkowej; zero w gałęziach bez KPiR.
    vat_nieodliczony: Decimal
    ksiegowanie: kpir_model.WynikKsiegowaniaFaktury | None
    #: Zdanie o koszcie korekty bez wpisu KPiR; `None` w pozostałych gałęziach.
    opis_bez_wpisu: str | None


def opis_kosztu_zakupu(wynik: kpir_model.WynikKsiegowaniaFaktury, *, zeznanie_zlozone: bool = False) -> str:
    """Zdanie o koszcie zakupu dla CLI, okna i strony (reguła 4: jeden
    tekst, nie trzy). Ponad próg mówi, co zrobić, i nie obiecuje
    cofnięcia księgowania, bo program takiej operacji nie ma."""
    prog = f"{kpir_model.PROG_SRODKA_TRWALEGO:.0f}"
    koszt = f"Koszt w KPiR: {wynik.koszt_w_kpir:.2f} zł."
    if wynik.przychod_w_kpir:
        koszt += (
            f" Nadwyżka korekty ponad koszty miesiąca, {wynik.przychod_w_kpir:.2f} zł, "
            "idzie do przychodu w KPiR (art. 22 ust. 7d ustawy o PIT)."
        )
    if wynik.poprawa_pierwotnego is not None and wynik.poprawa_pierwotnego[1] != 0:
        miesiac_kosztu, kwota = wynik.poprawa_pierwotnego
        skutek = (
            f"zmniejsza koszt za {miesiac_kosztu} o {formatuj_kwote(-kwota)} zł"
            if kwota < 0
            else f"zwiększa koszt za {miesiac_kosztu} o {formatuj_kwote(kwota)} zł"
        )
        if zeznanie_zlozone:
            dalej = (
                f"Zeznanie PIT za {miesiac_kosztu[:4]} jest złożone, więc potrzebna jest korekta zeznania "
                "(art. 81 § 1 Ordynacji podatkowej)."
            )
        else:
            dalej = f"Popraw koszt za {miesiac_kosztu} w rozliczeniu PIT."
        koszt += (
            f" Korekta z błędu rachunkowego {skutek}. Miesiąc {miesiac_kosztu} jest zamknięty, więc program "
            f"go nie zmienia. {dalej}"
        )
    if not wynik.wartosc_powyzej_progu:
        return koszt
    if wynik.wartosc_poczatkowa is not None:
        wartosc = f"{wynik.wartosc_poczatkowa:.2f}"
        return (
            f"{koszt} Wartość początkowa środka {wartosc} zł przekracza {prog} zł "
            "(art. 22d ust. 1 ustawy o PIT): koszt powstanie odpisami, gdy środek "
            "zostanie przyjęty w ewidencji środków trwałych "
            f"(kpir srodek-trwaly przyjmij --wartosc {wartosc} --faktura-id {wynik.faktura_zakupu_id}). Do tego czasu "
            "pozycja zostaje w skrzynce pracy."
        )
    return (
        f"{koszt} Zakup powyżej {prog} zł zaksięgowano w całości, bez oznaczenia "
        "środka trwałego. Jeśli to środek trwały (art. 22a–22b ustawy o PIT), koszt "
        "jest zawyżony. Program nie cofa zaksięgowanej faktury; korektę trzeba "
        "zrobić ręcznie."
    )


@dataclass(frozen=True)
class ZakupSrodkaDoPrzyjecia:
    faktura_zakupu_id: int
    numer_faktury: str
    sprzedawca_nazwa: str | None
    data_wystawienia: str
    #: Netto plus VAT nieodliczony: ta sama liczba, którą zapisano w KPiR.
    wartosc: Decimal


def zakupy_bez_przyjetego_srodka(conn: sqlite3.Connection) -> tuple[ZakupSrodkaDoPrzyjecia, ...]:
    """Zakupy oznaczone jako środek trwały, których wartość przekracza próg,
    a które nie mają powiązanego środka i nie zostały oznaczone jako towar.

    Zamknięcie idzie po powiązaniu (`srodek_trwaly.faktura_zakupu_id`, migracja
    0068) albo po decyzji „to nie środek” w dzienniku (`zakup_nie_srodek`).
    Wartość środka NIE zamyka pozycji: może być wyższa od faktury (koszty
    dodatkowe), a cudzy środek o tej samej kwocie nie jest tym zakupem.
    Funkcja tylko czyta stan bazy."""
    wiersze = conn.execute(
        """
        SELECT f.id, f.numer_faktury, f.sprzedawca_nazwa, f.data_wystawienia,
               COALESCE(r.prawo_do_odliczenia, 'brak'), r.proporcja_odliczenia
          FROM faktura_zakupu f
          LEFT JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = f.id
          JOIN kpir_wpis k ON k.zrodlo_typ = 'faktura_zakupu' AND k.zrodlo_id = f.id
         WHERE COALESCE(r.srodek_trwaly, f.srodek_trwaly_bez_rejestru) = 1
           AND f.anulowany_powod IS NULL
           AND CAST(f.netto AS REAL) > 0
           AND CAST(k.kol12_zakup_towarow AS REAL) = 0
           AND CAST(k.kol13_koszty_uboczne_zakupu AS REAL) = 0
           AND CAST(k.kol14_wynagrodzenia AS REAL) = 0
           AND CAST(k.kol15_pozostale_wydatki AS REAL) = 0
           AND NOT EXISTS (
               SELECT 1 FROM srodek_trwaly s WHERE s.faktura_zakupu_id = f.id)
           AND NOT EXISTS (
               SELECT 1 FROM dziennik_zdarzen d
                WHERE d.operacja = 'zakup_nie_srodek'
                  AND d.encja = 'faktura_zakupu' AND d.encja_id = f.id)
         ORDER BY f.data_wystawienia, f.id
        """
    ).fetchall()
    otwarte: list[ZakupSrodkaDoPrzyjecia] = []
    for faktura_id, numer, sprzedawca, data_wystawienia, prawo, proporcja in wiersze:
        netto, vat = rv_model.netto_i_vat_zakupu_pln(conn, faktura_id)
        netto_korekt, vat_korekt = rv_model.korekty_srodka_w_zlotych(conn, faktura_id)
        netto += netto_korekt
        vat += vat_korekt
        wartosc = netto + rv_model.vat_nieodliczony(
            vat,
            prawo,
            Decimal(proporcja) if proporcja is not None else None,
        )
        otwarte.append(
            ZakupSrodkaDoPrzyjecia(
                faktura_zakupu_id=faktura_id,
                numer_faktury=numer,
                sprzedawca_nazwa=sprzedawca,
                data_wystawienia=data_wystawienia,
                wartosc=wartosc,
            )
        )
    return tuple(otwarte)


def czy_zakup_srodkiem(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Czy zakup jest środkiem trwałym albo WNiP. Rozstrzyga flaga `rejestr_vat_zakup.srodek_trwaly`, a bez wiersza
    rejestru (nieczynny, usługa zwolniona) `faktura_zakupu.srodek_trwaly_bez_rejestru`, zapisywana razem z dekretem
    albo wpisem KPiR. Zerowy koszt w KPiR nie rozstrzyga: zeruje go też środek powyżej progu,
    a decyzja „to nie środek” (`zakup_nie_srodek`) flagi nie zmienia, więc ta funkcja ją odejmuje.
    `zakupy_bez_przyjetego_srodka` stosuje tę samą regułę w zapytaniu zbiorczym."""
    wynik = conn.execute(
        """
        SELECT COALESCE(
                   (SELECT srodek_trwaly FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?),
                   (SELECT srodek_trwaly_bez_rejestru FROM faktura_zakupu WHERE id = ?),
                   0) = 1
           AND NOT EXISTS (
                   SELECT 1 FROM dziennik_zdarzen d
                    WHERE d.operacja = 'zakup_nie_srodek'
                      AND d.encja = 'faktura_zakupu' AND d.encja_id = ?)
        """,
        (faktura_zakupu_id, faktura_zakupu_id, faktura_zakupu_id),
    ).fetchone()
    return int(wynik[0]) == 1


def oznacz_zakup_jako_nie_srodek(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    uzasadnienie: str,
) -> None:
    """Decyzja „to był towar, nie środek trwały” dla zakupu z flagą środka.

    Zamyka pozycję skrzynki wpisem w dzienniku (`zakup_nie_srodek`), bo ten
    stan nie da się odtworzyć z tabel. Koszt w KPiR NIE zmienia się i nie
    może się zmienić: wpis jest zaksięgowany, a program nie ma przeksięgowania
    (decyzja właściciela w NOTATKACH). Uzasadnienie jest obowiązkowe."""
    uzasadnienie = uzasadnienie.strip()
    if not uzasadnienie:
        raise NieprawidloweDaneError(
            "Podaj uzasadnienie, dlaczego zakup nie jest środkiem trwałym.",
            kod="kpir.brak_uzasadnienia",
        )
    wiersz = conn.execute(
        "SELECT f.numer_faktury FROM faktura_zakupu f "
        "LEFT JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = f.id "
        "WHERE f.id = ? AND COALESCE(r.srodek_trwaly, f.srodek_trwaly_bez_rejestru) = 1",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} nie jest oznaczona jako środek trwały.",
            kod="kpir.srodek_bez_faktury",
        )
    if conn.execute(
        "SELECT 1 FROM srodek_trwaly WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone() is not None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} ma przyjęty środek; nie można jej "
            "oznaczyć jako towar.",
            kod="kpir.faktura_juz_przypisana_srodkowi",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja="zakup_nie_srodek",
                encja="faktura_zakupu",
                encja_id=faktura_zakupu_id,
                dane_po={
                    "numer_faktury": wiersz[0],
                    "uzasadnienie": uzasadnienie,
                    "koszt_w_kpir_bez_zmian": True,
                },
            )


def oznacz_zakup_jako_reprezentacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    reprezentacja: bool,
) -> None:
    """Człowiek oznacza zakup jako reprezentację (art. 23 ust. 1 pkt 23 ustawy o PIT)
    albo cofa to oznaczenie. Koszt zakupu oznaczonego zeruje przy księgowaniu.

    Oznaczenie idzie tylko przed zaksięgowaniem: wpis KPiR zapisany z kosztem nie
    ma przeksięgowania, więc zmiana po księgowaniu byłaby rozjazdem z księgą."""
    wymagaj_ksiege_podatkowej(cfg)
    wiersz = conn.execute(
        "SELECT status_ksiegowania, numer_faktury FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Brak faktury zakupu id={faktura_zakupu_id}.", kod="kpir.brak_faktury_zakupu"
        )
    if wiersz[0] == "zaksiegowana":
        raise NieprawidloweDaneError(
            f"Faktura zakupu {wiersz[1]} jest już zaksięgowana. Koszt w KPiR zostaje taki, "
            "jaki był przy księgowaniu, a program nie ma przeksięgowania.",
            kod="kpir.faktura_zakupu_juz_zaksiegowana",
        )
    # Zapłata z różnicą kursową ma już część netto liczoną według tego, czy koszt wchodzi do KPiR. Zmiana
    # oznaczenia po takiej zapłacie rozjechałaby tę część z kosztem w KPiR, więc odmowa idzie przed zapisem.
    if conn.execute(
        "SELECT 1 FROM roznica_kursowa WHERE faktura_zakupu_id = ? LIMIT 1", (faktura_zakupu_id,)
    ).fetchone() is not None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu {wiersz[1]} ma zapłaty z różnicą kursową (art. 24c). Oznaczenia reprezentacji "
            "nie zmienia się przy takich zapłatach. Najpierw cofnij przypisanie zapłat (`bank cofnij-przypisanie`).",
            kod="kpir.reprezentacja_z_roznica_kursowa",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "UPDATE faktura_zakupu SET reprezentacja = ? WHERE id = ?",
                (1 if reprezentacja else 0, faktura_zakupu_id),
            )
            dziennik.zapisz(
                conn,
                operacja="zakup_reprezentacja_ustawiona",
                encja="faktura_zakupu",
                encja_id=faktura_zakupu_id,
                dane_po={"numer_faktury": wiersz[1], "reprezentacja": reprezentacja},
            )


@dataclass(frozen=True)
class ZakupDoKsiegowania:
    faktura_zakupu_id: int
    numer_faktury: str
    reprezentacja: bool


def zakupy_do_ksiegowania(conn: sqlite3.Connection) -> tuple[ZakupDoKsiegowania, ...]:
    """Zakupy jeszcze niezaksięgowane w KPiR, z flagą reprezentacji. Czysty odczyt:
    okno i strona rysują z tego wybór faktury do oznaczenia."""
    wiersze = conn.execute(
        "SELECT id, numer_faktury, reprezentacja FROM faktura_zakupu "
        "WHERE COALESCE(status_ksiegowania, '') != 'zaksiegowana' AND anulowany_powod IS NULL "
        "ORDER BY data_wystawienia, id"
    ).fetchall()
    return tuple(
        ZakupDoKsiegowania(faktura_zakupu_id=int(w[0]), numer_faktury=str(w[1]), reprezentacja=bool(w[2]))
        for w in wiersze
    )


def _miesiac_otrzymania_korekty(data_nadania: str | None, numer: str) -> str:
    """Miesiąc otrzymania korekty z dnia nadania numeru KSeF. Bez tej daty korekta nie ma miesiąca."""
    if not data_nadania:
        raise KpirError(
            f"Faktura korygująca {numer} nie ma daty nadania numeru KSeF, a z niej liczy się "
            "miesiąc otrzymania korekty. Bez tej daty korekta nie zostanie zaksięgowana.",
            kod="kpir.korekta_bez_daty_nadania",
        )
    return okres_miesieczny(dzien_w_polsce(data_nadania))


def _korekta_po_zakonczeniu(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Korekta zakupu z KSeF otrzymana po zakończeniu działalności. Dla niej miesiąc wyznacza
    `_wymagaj_miesiaca_korekty` (ostatni miesiąc działalności), a bramki daty wystawienia i miesiąca nie stosują się."""
    wiersz = conn.execute(
        "SELECT rodzaj_faktury, zrodlo, data_nadania_numeru FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None or wiersz[1] != "ksef" or wiersz[0] not in kpir_model.RODZAJE_KOREKTY_ZAKUPU or not wiersz[2]:
        return False
    koniec, _ = _koniec_kpir(cfg, conn)
    return koniec is not None and dzien_w_polsce(wiersz[2]) > koniec


def _wymagaj_miesiaca_korekty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    miesiac: str,
    przyczyna: str | None,
    *,
    oryginal_spoza_programu: bool,
) -> tuple[bool, str | None] | None:
    """Miesiąc kosztu zakupu w KPiR. `(True, None)`: korekta z błędu wchodzi w otwarty miesiąc kosztu pierwotnego;
    `(True, miesiąc)`: ten miesiąc jest zamknięty (wpis idzie w miesiącu otrzymania z kosztem zero); `(False, None)`:
    pozostałe faktury; `None`: korekta zmienia tylko VAT, bo oryginał nie był kosztem w KPiR (pominięty albo
    reprezentacja). Przyczyna jest wymagana przy każdej korekcie zakupu z KSeF i zabroniona przy innej fakturze,
    bo program nie zgaduje, która z nich obowiązuje.

    Korekta zwiększająca bez błędu rachunkowego wchodzi w miesiąc otrzymania; program sprawdza tylko, czy jej oryginał
    nie jest pominięty ani reprezentacją (`_wymagaj_oryginalu_kosztowego`). Korekta z błędem rachunkowym, zwiększająca
    albo zmniejszająca, idzie w miesiąc kosztu pierwotnego i wymaga oryginału jako kosztu w KPiR
    (`_okres_oryginalu_korekty`). Oryginał spoza programu (NrKSeFN albo ujęty przed programem) program sam nie sprawdzi: idzie tylko z potwierdzeniem użytkownika
    (`oryginal_spoza_programu`), a przy błędzie miesiąc kosztu podaje użytkownik.

    Korekta z przyczyną `pozostale` wchodzi do KPiR w miesiącu, w którym ją otrzymano
    (art. 22 ust. 7c ustawy o PIT), a nie w miesiącu zakupu. Okres otrzymania
    wyznacza ten sam dzień w Polsce, który rejestr VAT bierze do prawa do
    odliczenia (dzień nadania numeru KSeF, art. 106na ust. 3 ustawy o VAT), więc KPiR i rejestr VAT
    nie rozjadą się. Data przyjęcia w KSeF bywa w innym miesiącu i nie wyznacza okresu.
    """
    wiersz = conn.execute(
        "SELECT rodzaj_faktury, zrodlo, data_nadania_numeru, numer_faktury "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None or wiersz[1] != "ksef" or wiersz[0] not in kpir_model.RODZAJE_KOREKTY_ZAKUPU:
        if przyczyna is not None:
            raise NieprawidloweDaneError(
                "Przyczyna korekty dotyczy tylko korekty zakupu z KSeF (KOR, KOR_ZAL, KOR_ROZ). "
                "Ta faktura nie jest korektą, więc przyczyny nie podajemy.",
                kod="kpir.przyczyna_bez_korekty",
            )
        if oryginal_spoza_programu:
            raise KpirError(
                "Potwierdzenie oryginału spoza programu dotyczy tylko korekty zakupu z KSeF, a ta faktura nią nie jest.",
                kod="kpir.potwierdzenie_nie_korekta",
            )
        return False, None
    if przyczyna is None:
        raise KpirError(
            f"Faktura korygująca {wiersz[3]} wymaga przyczyny korekty. `blad_rachunkowy`: błąd rachunkowy "
            "albo oczywista omyłka, koszt wraca do miesiąca faktury pierwotnej. `pozostale`: koszt wchodzi "
            "w miesiącu otrzymania (art. 22 ust. 7c ustawy o PIT). Program nie wybiera żadnej sam.",
            kod="kpir.korekta_bez_przyczyny",
        )
    if przyczyna not in kpir_model.PRZYCZYNY_KOREKTY_ZAKUPU:
        raise NieprawidloweDaneError(
            f"Nieznana przyczyna korekty {przyczyna!r}, dopuszczone: "
            f"{', '.join(kpir_model.PRZYCZYNY_KOREKTY_ZAKUPU)}.",
            kod="kpir.przyczyna_korekty_zla",
        )
    blad = przyczyna == "blad_rachunkowy"
    numer = str(wiersz[3])
    pierwotny: str | None = None
    zwieksza = not _korekta_zmniejsza_koszt(conn, faktura_zakupu_id)
    # Oryginał środka trwałego ma koszt 0 w KPiR, bo idzie odpisami. Korekta zmienia tylko VAT, dla korekt w obie strony
    # i dla obu przyczyn. Potwierdzenie oryginału spoza programu zostaje przy dzisiejszych odmowach.
    if not oryginal_spoza_programu and _oryginal_srodkiem(
        conn, _numery_korygowanych_bez_odmowy(conn, faktura_zakupu_id)
    ):
        return None
    if zwieksza and not blad:
        if oryginal_spoza_programu:
            raise KpirError(
                f"Korekta {numer} zwiększa koszt, więc nie wymaga oryginału. Potwierdzenie oryginału spoza programu "
                "dotyczy tylko korekty zmniejszającej albo korekty z błędem rachunkowym. Zaksięguj ją bez niego.",
                kod="kpir.korekta_zwiekszajaca_z_potwierdzeniem",
            )
        _wymagaj_oryginalu_kosztowego(conn, faktura_zakupu_id, numer)
    else:
        if zwieksza:
            # Korekta z błędem zwiększa koszt miesiąca pierwotnego, więc oryginał musi być kosztem w KPiR.
            _wymagaj_oryginalu_kosztowego(conn, faktura_zakupu_id, numer)
        numery = _numery_korygowanych(conn, faktura_zakupu_id, numer)
        poza_programem = any(
            nr is None or conn.execute("SELECT 1 FROM faktura_zakupu WHERE nr_ksef = ?", (nr,)).fetchone() is None
            for nr in numery
        )
        if poza_programem:
            if not oryginal_spoza_programu:
                raise KpirError(
                    f"Korekta {numer} zmienia koszt faktury, której program nie ma w bazie (spoza KSeF albo ujętej "
                    "przed programem), więc nie zmieni go sam. Jeśli koszt był ujęty w KPiR przed programem, podaj "
                    "potwierdzenie „oryginał spoza programu, koszt był ujęty”."
                    + (" Korekta poprawia błąd: podaj w miesiącu miesiąc pierwotnego kosztu." if blad else ""),
                    kod="kpir.korekta_oryginal_spoza_programu",
                )
            if blad:
                # Program nie ma skąd wziąć miesiąca kosztu pierwotnego: podaje go człowiek.
                return True, None
        else:
            if oryginal_spoza_programu:
                raise KpirError(
                    f"Potwierdzenie oryginału spoza programu jest zbędne: wszystkie faktury korygowane przez {numer} "
                    "są w programie.",
                    kod="kpir.potwierdzenie_zbedne",
                )
            pierwotny = _okres_oryginalu_korekty(conn, numer, [nr for nr in numery if nr is not None])
            if pierwotny is None:
                return None
    otrzymano = _miesiac_otrzymania_korekty(wiersz[2], wiersz[3])
    dzien_otrzymania = dzien_w_polsce(wiersz[2])
    koniec, _ = _koniec_kpir(cfg, conn)
    # Korekta otrzymana po zakończeniu idzie do ostatniego miesiąca działalności, tak jak ust. 7f nakazuje
    # (zmniejszenie lub zwiększenie kosztów w ostatnim okresie przed likwidacją), a nie do miesiąca otrzymania.
    # Dzień zakończenia działalności, gdy korektę otrzymano po nim, inaczej `None`.
    zakonczenie = koniec if koniec is not None and dzien_otrzymania > koniec else None
    if zakonczenie is not None:
        otrzymano = okres_miesieczny(zakonczenie)
    if blad:
        assert pierwotny is not None
        if kpir_model.czy_miesiac_zamkniety(conn, pierwotny):
            # Zamknięty miesiąc kosztu pierwotnego program nie zmienia: korekta wchodzi w miesiąc otrzymania
            # (po zakończeniu: w ostatni miesiąc działalności) z kosztem zero, a zmiana kosztu wraca w wyniku
            # jako zdanie do poprawy w PIT.
            gdzie, czego = (
                ("ostatnim miesiącu działalności", "ostatniego miesiąca działalności")
                if zakonczenie is not None
                else ("miesiącu otrzymania", "miesiąca otrzymania")
            )
            if kpir_model.czy_miesiac_zamkniety(conn, otrzymano):
                # Oba zamknięte: żadna data nie jest do zaksięgowania, więc odmowa nie kieruje do zamkniętego miesiąca.
                drugi = (
                    f"ostatni miesiąc działalności {otrzymano} dla korekty"
                    if zakonczenie is not None
                    else f"miesiąc {otrzymano} otrzymania korekty"
                )
                raise KpirError(
                    f"Miesiąc {pierwotny} kosztu faktury pierwotnej i {drugi} "
                    f"{wiersz[3]} są oba zamknięte. Program nie zapisze tej korekty w KPiR: nie zmienia zamkniętego "
                    f"miesiąca kosztu pierwotnego i nie wpisuje kosztu do zamkniętego {czego}.",
                    kod="kpir.korekta_bledu_oba_zamkniete",
                )
            if miesiac != otrzymano:
                raise KpirError(
                    f"Miesiąc {pierwotny} kosztu faktury pierwotnej korekty {wiersz[3]} jest zamknięty, więc program "
                    f"go nie zmienia. Korekta z błędu rachunkowego wchodzi w {gdzie} {otrzymano}: "
                    f"zaksięguj ją w miesiącu {otrzymano}.",
                    kod="kpir.korekta_bledu_pierwotny_zamkniety",
                )
            return True, pierwotny
        if miesiac != pierwotny:
            raise KpirError(
                f"Korekta {wiersz[3]} z błędu rachunkowego wchodzi w miesiącu kosztu faktury pierwotnej, "
                f"czyli w {pierwotny}, a podano {miesiac}. Zaksięguj ją w miesiącu {pierwotny}.",
                kod="kpir.korekta_bledu_poza_miesiacem_pierwotnym",
            )
        return True, None
    if zakonczenie is not None and miesiac != otrzymano:
        raise KpirError(
            f"Faktura korygująca {wiersz[3]} została otrzymana {dzien_otrzymania.isoformat()}, po zakończeniu "
            f"działalności ({zakonczenie.isoformat()}). Jej koszt wchodzi do KPiR w ostatnim miesiącu działalności "
            f"(art. 22 ust. 7f ustawy o PIT): {otrzymano}, a podano {miesiac}. Zaksięguj korektę w miesiącu {otrzymano}.",
            kod="kpir.korekta_poza_miesiacem_otrzymania",
        )
    if miesiac != otrzymano:
        raise KpirError(
            f"Faktura korygująca {wiersz[3]} została otrzymana w {otrzymano}. Jej koszt "
            f"wchodzi do KPiR w miesiącu otrzymania (art. 22 ust. 7c ustawy o PIT), a podano "
            f"{miesiac}. Zaksięguj korektę w miesiącu {otrzymano}.",
            kod="kpir.korekta_poza_miesiacem_otrzymania",
        )
    return False, None


def _prawo_domyslne(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int
) -> PrawoDoOdliczenia:
    """Prawo do odliczenia zakupu, gdy użytkownik go nie podał. Zakup KSeF dostaje je z dnia
    wpływu (`uslugi.zwolnienie_vat.prawo_domyslne_zakupu`): czynny podatnik odlicza (`pelne`),
    zwolniony nie odlicza (`brak`), więc cały VAT idzie do kosztu KPiR. Zakup spoza KSeF zostaje
    przy `pelne`, bo jego VAT do kosztu idzie tylko z `vat_obcy_do_kosztow`. Nieustalony status
    to odmowa: program nie zgaduje (reguła 5)."""
    wiersz = conn.execute(
        "SELECT zrodlo, data_nadania_numeru FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is None or wiersz[0] != "ksef":
        return "pelne"
    if not wiersz[1]:
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} nie ma daty nadania numeru KSeF, więc nie wiadomo, "
            "czy w dniu wpływu firma była czynna. Podaj prawo do odliczenia jawnie.",
            kod="kpir.prawo_do_odliczenia_nieustalone",
        )
    dzien = dzien_w_polsce(wiersz[1])
    prawo = uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, dzien)
    if prawo == "nieustalony":
        raise NieprawidloweDaneError(
            f"Nie wiadomo, czym firma była w dniu wpływu faktury id={faktura_zakupu_id} "
            f"({dzien.isoformat()}): profil podatkowy tego dnia nie obejmuje. Uzupełnij profil VAT "
            "albo podaj prawo do odliczenia jawnie.",
            kod="kpir.prawo_do_odliczenia_nieustalone",
        )
    return "brak" if prawo == "brak" else "pelne"


def _wymagaj_wyboru_pojazdu_z_reguly(conn: sqlite3.Connection, faktura_zakupu_id: int) -> None:
    """Reguła sprzedawcy z podstawą pojazd_86a mówi, że zakup jest samochodem. Reguła nie księguje sama, więc bez
    jawnie podanej podstawy program nie zna limitu kosztu i nie zaksięguje zakupu z domyślnym prawem, bo wyszłoby
    z niego pełne koszty samochodu. Odmowa przed zapisem, z kodem zakupu pojazdu bez rodzaju."""
    wiersz = conn.execute("SELECT sprzedawca_nip FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    if wiersz is None:
        return
    regula = podpowiedz_reguly_zakupu(conn, wiersz[0])
    if regula is None or regula.podstawa_czesciowego != "pojazd_86a":
        return
    raise NieprawidloweDaneError(
        "Reguła tego sprzedawcy niesie odliczenie z podstawą pojazd_86a (art. 86a ustawy o VAT), czyli zakup jest "
        "samochodem, a limit kosztu z art. 23 ust. 1 pkt 46, 46a i 47 PIT zależy od jego użytku, którego program nie "
        "zna. Reguła nie księguje sama: podaj prawo do odliczenia, proporcję, źródło pojazd_86a i rodzaj samochodu "
        "(w oknie i na stronie pole „Samochód osobowy”, w CLI `--samochod`: ubezpieczenie, uzywanie_mieszane, "
        "poza_majatkiem albo bez_limitu). Program nie zakłada ani pełnego kosztu, ani limitu.",
        kod="kpir.pojazd_86a_bez_rodzaju_samochodu",
    )


def _prawo_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    odliczenie: PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None,
    *,
    samochod_podany: bool,
) -> tuple[PrawoDoOdliczenia, Decimal | None, rv_model.PodstawaCzesciowego | None]:
    """Prawo, proporcja i źródło proporcji zakupu przy księgowaniu. Gdy rejestr VAT już niesie wpis tego zakupu
    (pojazd z art. 86a wpisany przed księgowaniem), wpis jest źródłem prawa: brak wyboru bierze
    prawo, proporcję i źródło z wpisu, a inny jawny wybór to odmowa, bo koszt KPiR i rejestr muszą się zgadzać."""
    wpis = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, podstawa_czesciowego "
        "FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wpis is None:
        if odliczenie is None:
            domyslne = _prawo_domyslne(cfg, conn, faktura_zakupu_id)
            # Podane prawo to decyzja człowieka, także inna niż reguła (sprzedawca samochodu sprzedaje też inne rzeczy).
            # Nieczynny nie ma wyboru odliczenia, więc u niego wystarcza rodzaj samochodu: z niego liczy się limit.
            if podstawa_czesciowego is None and not (domyslne == "brak" and samochod_podany):
                _wymagaj_wyboru_pojazdu_z_reguly(conn, faktura_zakupu_id)
            return domyslne, proporcja, podstawa_czesciowego
        return odliczenie, proporcja, podstawa_czesciowego
    prawo_wpisu: PrawoDoOdliczenia = wpis[0]
    proporcja_wpisu = Decimal(wpis[1]) if wpis[1] is not None else None
    podstawa_wpisu: rv_model.PodstawaCzesciowego | None = wpis[2]
    if odliczenie is not None:
        if (odliczenie, proporcja, podstawa_czesciowego) != (prawo_wpisu, proporcja_wpisu, podstawa_wpisu):
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} jest już w rejestrze VAT z prawem {prawo_wpisu}, "
                f"proporcją {proporcja_wpisu} i źródłem {podstawa_wpisu}, a podano {odliczenie}, "
                f"proporcję {proporcja} i źródło {podstawa_czesciowego}. Prawo ustala się przed księgowaniem, "
                "a księgowanie go nie zmienia: zostaw wybór pusty albo podaj to samo prawo, proporcję i źródło. "
                f"Wiersz bez źródła (sprzed migracji 0407) dostaje je poleceniem `korekty-vat zrodlo uzupelnij "
                f"--faktura-zakup {faktura_zakupu_id} --podstawa ŹRÓDŁO` (źródło: "
                f"{', '.join(rv_model.PODSTAWY_CZESCIOWEGO)}).",
                kod="kpir.prawo_rozni_sie_od_rejestru",
            )
    elif podstawa_czesciowego is not None and podstawa_czesciowego != podstawa_wpisu:
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} ma w rejestrze VAT źródło {podstawa_wpisu}, "
            f"a podano {podstawa_czesciowego}. Źródła nie zmienia się po cichu.",
            kod="kpir.prawo_rozni_sie_od_rejestru",
        )
    return prawo_wpisu, proporcja_wpisu, podstawa_wpisu


def _wymagaj_oryginalu_kosztowego(conn: sqlite3.Connection, faktura_zakupu_id: int, numer: str) -> None:
    """Korekta zwiększająca do faktury, która nie jest kosztem w KPiR (reprezentacja albo pominięta), nie wchodzi do
    kosztu po cichu: art. 23 ust. 1 pkt 23 ustawy o PIT wyklucza z kosztu reprezentację, a pominiętej faktury KPiR nie
    ma. Korekta sama oznaczona jako reprezentacja zeruje koszt, więc przechodzi. Bez czytelnego wskazania oryginału
    (brak DaneFaKorygowanej albo nieczytelny XML) program nie wie, którą fakturę zwiększa, i tej kontroli nie robi."""
    if conn.execute("SELECT reprezentacja FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()[0]:
        return
    try:
        numery = nr_ksef_korygowanych_zakupu(conn, faktura_zakupu_id)
    except ValueError:
        return
    for nr in numery:
        if nr is None:
            continue
        oryginal = conn.execute(
            "SELECT id, numer_faktury, reprezentacja FROM faktura_zakupu WHERE nr_ksef = ?", (nr,)
        ).fetchone()
        if oryginal is None:
            continue
        pominiety = (
            conn.execute(
                "SELECT 1 FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?", (oryginal[0],)
            ).fetchone()
            is not None
        )
        if not pominiety and not oryginal[2]:
            continue
        powod = "pominięta w programie" if pominiety else "reprezentacja"
        raise KpirError(
            f"Korekta {numer} zwiększa koszt faktury {oryginal[1]}, która nie jest kosztem w KPiR ({powod}). "
            "Podwyżka weszłaby do kosztu po cichu, a program jej nie zalicza. Jeśli oryginał jest reprezentacją, "
            f"oznacz korektę jako reprezentację (`kpir reprezentacja --faktura-id {faktura_zakupu_id}`), a koszt "
            "zostanie zerowy. Jeśli oryginał był pominięty, pomiń korektę (`ksef pomin --faktura-id "
            f"{faktura_zakupu_id} --powod '…'`).",
            kod="kpir.korekta_zwieksza_oryginal_nie_kosztem",
        )


def _wymagaj_niepominietej_korekty(conn: sqlite3.Connection, faktura_zakupu_id: int, *, miesiac: str) -> None:
    """Korekta tylko VAT wchodzi do rejestru i ustawia `zaksiegowana`, więc pominiętej nie wolno zaksięgować. Tor
    zwykły odmawia takiej faktury w `kpir_model`; ta ścieżka odmawia tym samym kodem i zostawia ślad w dzienniku.
    `zapisz_probe` zapisuje wpis `.nieudana` dopiero po wycofaniu transakcji odmowy."""
    pominiecie = conn.execute(
        "SELECT powod FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if pominiecie is None:
        return
    dziennik.zapisz_probe(
        conn,
        operacja="ksiegowanie_faktury_zakupu",
        encja="faktura_zakupu",
        dane_przed={"faktura_zakupu_id": faktura_zakupu_id, "miesiac": miesiac, "tryb": "tylko_vat"},
        encja_id=faktura_zakupu_id,
    )
    raise KpirError(
        f"Faktura zakupu id={faktura_zakupu_id} jest pominięta (powód: {pominiecie[0]}). Jedno pojęcie, jedna droga: "
        "żeby ją zaksięgować, najpierw cofnij decyzję poleceniem "
        f"`ksef cofnij-pominiecie --faktura-id {faktura_zakupu_id}`.",
        kod="kpir.faktura_zakupu_pominieta",
    )


def _prawo_korekty_tylko_vat(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    odliczenie: PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None,
) -> tuple[PrawoDoOdliczenia, Decimal | None, rv_model.PodstawaCzesciowego | None]:
    """Prawo i proporcja korekty, która zmienia VAT naliczony oryginału: korekty tylko VAT oraz korekty z kosztem.
    Bierze je z aktywnego wiersza rejestru VAT oryginału, bo to jego VAT naliczony korekta obniża (art. 86 ust. 19a
    zd. 2 ustawy o VAT). Domyślne prawo tu nie wchodzi:
    oryginał bez wiersza nie miał VAT odliczonego, więc nie ma czego obniżyć, a ujemny VAT z domyślnym `pelne`
    zawyżyłby odliczenie. Taka korekta to odmowa z drogą. Podany wybór przechodzi tylko wtedy, gdy zgadza się z
    oryginałem."""
    numer = str(conn.execute("SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()[0])
    prawa: set[tuple[PrawoDoOdliczenia, Decimal | None, rv_model.PodstawaCzesciowego | None]] = set()
    for nr in _numery_korygowanych(conn, faktura_zakupu_id, numer):
        if nr is None:
            continue
        oryginal_id, numer_oryginalu = conn.execute(
            "SELECT id, numer_faktury FROM faktura_zakupu WHERE nr_ksef = ?", (nr,)
        ).fetchone()
        wpis = conn.execute(
            "SELECT prawo_do_odliczenia, proporcja_odliczenia, podstawa_czesciowego FROM rejestr_vat_zakup "
            "WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
            (oryginal_id,),
        ).fetchone()
        if wpis is None:
            raise KpirError(
                f"Korekta {numer} zmienia VAT naliczony oryginału {numer_oryginalu}, który nie ma wiersza w rejestrze VAT, "
                "czyli jego VAT naliczony nie był odliczony i korekta nie ma czego obniżyć. Program nie wpisuje "
                "ujemnego VAT z domyślnym prawem do odliczenia (art. 86 ust. 19a zd. 2 ustawy o VAT). Jeśli VAT "
                "oryginału ma być odliczony, zaksięguj oryginał z prawem do odliczenia przed korektą (pominięty: "
                f"najpierw `ksef cofnij-pominiecie --faktura-id {oryginal_id}`). Jeśli ma zostać poza rejestrem, "
                f"pomiń korektę: `ksef pomin --faktura-id {faktura_zakupu_id} --powod '…'`.",
                kod="kpir.korekta_vat_bez_odliczenia_oryginalu",
            )
        prawa.add(
            (
                wpis[0],
                Decimal(wpis[1]) if wpis[1] is not None else None,
                wpis[2],
            )
        )
    if len(prawa) != 1:
        raise KpirError(
            f"Faktury korygowane przez korektę {numer} mają w rejestrze VAT różne prawo do odliczenia albo "
            "proporcję. Program nie wybiera jednego i nie wpisuje korekty.",
            kod="kpir.korekta_vat_rozne_prawa_oryginalow",
        )
    prawo_oryginalu, proporcja_oryginalu, podstawa_oryginalu = prawa.pop()
    podane = (odliczenie, proporcja, podstawa_czesciowego)
    oryginal = (prawo_oryginalu, proporcja_oryginalu, podstawa_oryginalu)
    if any(p is not None and p != o for p, o in zip(podane, oryginal)):
        raise NieprawidloweDaneError(
            f"Podane prawo do odliczenia ({odliczenie}, proporcja {proporcja}, źródło {podstawa_czesciowego}) nie "
            f"zgadza się z rejestrem VAT oryginału ({prawo_oryginalu}, proporcja {proporcja_oryginalu}, źródło "
            f"{podstawa_oryginalu}). Korekta zmienia VAT naliczony oryginału, więc prawo idzie z niego: zostaw "
            "wybór pusty albo podaj to samo.",
            kod="kpir.prawo_korekty_rozni_sie_od_oryginalu",
        )
    return prawo_oryginalu, proporcja_oryginalu, podstawa_oryginalu


def _vat_nieodliczony_z_faktury(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    srodek_trwaly: bool,
    odliczenie: PrawoDoOdliczenia,
    proporcja: Decimal | None,
) -> Decimal:
    """VAT z faktury KSeF, którego program nie odlicza (art. 23 ust. 1 pkt 43
    lit. a tiret drugie ustawy o PIT). Ta kwota idzie do kosztu KPiR razem z
    netto, a przy środku trwałym powyżej progu wchodzi do wartości początkowej
    (art. 22g ust. 3). Prawo do odliczenia waliduje się zawsze, przed zapisem
    wpisu. Zakup spoza KSeF ma własną regułę (`vat_obcy_do_kosztow`), więc
    daje zero."""
    wiersz = conn.execute(
        "SELECT zrodlo, netto, vat FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is None:
        return Decimal("0")
    # Faktura KSeF w walucie: VAT w złotych po kursie VAT (art. 31a ustawy o VAT), ten sam
    # co w rejestrze VAT. Brak kursu odmawia tu, przed zapisem wpisu KPiR.
    vat_pln = rv_model.kwoty_zakupu_pln(conn, faktura_zakupu_id)[1] if wiersz[0] == "ksef" else Decimal(wiersz[2])
    try:
        nieodliczony = rv_model.vat_nieodliczony(vat_pln, odliczenie, proporcja)
    except ValueError as e:
        raise NieprawidloweDaneError(str(e), kod="kpir.blad_rejestru_vat") from e
    if wiersz[0] != "ksef":
        return Decimal("0")
    if srodek_trwaly and (Decimal(wiersz[1]) < 0 or Decimal(wiersz[2]) < 0):
        raise NieprawidloweDaneError(
            "Faktura korygująca (ujemna kwota) nie może być oznaczona jako środek "
            "trwały: program nie liczy wartości początkowej korekty zakupu środka. "
            "Korektę rozstrzyga się ręcznie.",
            kod="kpir.korekta_srodka_trwalego",
        )
    return nieodliczony


def leasing_samochodu_z_pol(
    wartosc_samochodu: Decimal | None,
    kategoria: str | None,
    czesc_objeta_limitem: Decimal | None,
) -> kpir_srodki_trwale.LeasingSamochodu | None:
    """Dane leasingu samochodu z formularzy (CLI, okno, strona). Program nie zgaduje wartości
    samochodu ani części opłaty objętej limitem, więc podaje się wszystkie trzy albo żadnej."""
    kategoria_tekst = (kategoria or "").strip()
    if wartosc_samochodu is None and not kategoria_tekst and czesc_objeta_limitem is None:
        return None
    if wartosc_samochodu is None or not kategoria_tekst or czesc_objeta_limitem is None:
        raise NieprawidloweDaneError(
            "Limit kosztu leasingu samochodu (art. 23 ust. 1 pkt 47a) wymaga trzech danych: "
            "wartości samochodu, kategorii a, b albo c i części opłaty objętej limitem.",
            kod="kpir.leasing_dane_niepelne",
        )
    return kpir_srodki_trwale.LeasingSamochodu(
        wartosc_samochodu=wartosc_samochodu,
        kategoria=kategoria_tekst,
        czesc_objeta_limitem=czesc_objeta_limitem,
    )


def samochod_zakupu_z_pol(
    rodzaj: str | None,
    wartosc_ubezpieczenia: Decimal | None,
) -> kpir_srodki_trwale.SamochodZakupu | None:
    """Rodzaj zakupu samochodu z formularzy (CLI, okno, strona). Program nie zgaduje, czy zakup dotyczy samochodu
    osobowego i w jakim użytku, ani wartości samochodu przyjętej dla ubezpieczenia, więc podaje je człowiek."""
    rodzaj_tekst = (rodzaj or "").strip()
    if not rodzaj_tekst:
        if wartosc_ubezpieczenia is not None:
            raise NieprawidloweDaneError(
                "Wartość samochodu dla ubezpieczenia podaje się przy rodzaju „ubezpieczenie”. Bez rodzaju "
                "program nie ma czego ograniczać.",
                kod="kpir.samochod_wartosc_bez_rodzaju",
            )
        return None
    if rodzaj_tekst == kpir_srodki_trwale.RODZAJ_BEZ_LIMITU:
        if wartosc_ubezpieczenia is not None:
            raise NieprawidloweDaneError(
                "Wartość samochodu dla ubezpieczenia dotyczy tylko rodzaju „ubezpieczenie”.",
                kod="kpir.samochod_wartosc_zbedna",
            )
        return kpir_srodki_trwale.SamochodZakupu(rodzaj=rodzaj_tekst)
    if rodzaj_tekst not in kpir_srodki_trwale.RODZAJE_SAMOCHODU_ZAKUPU:
        raise NieprawidloweDaneError(
            f"Rodzaju zakupu samochodu {rodzaj_tekst!r} nie ma. Dozwolone: "
            f"{', '.join(kpir_srodki_trwale.RODZAJE_SAMOCHODU_ZAKUPU)}.",
            kod="kpir.samochod_rodzaj_zly",
        )
    if rodzaj_tekst == "ubezpieczenie":
        if wartosc_ubezpieczenia is None or wartosc_ubezpieczenia <= 0:
            raise NieprawidloweDaneError(
                "Składka na ubezpieczenie samochodu osobowego (art. 23 ust. 1 pkt 47 PIT) wymaga wartości samochodu "
                "przyjętej dla celów ubezpieczenia, dodatniej, w złotych. Program jej nie zgaduje.",
                kod="kpir.samochod_wartosc_brak",
            )
    elif wartosc_ubezpieczenia is not None:
        raise NieprawidloweDaneError(
            "Wartość samochodu dla ubezpieczenia dotyczy tylko rodzaju „ubezpieczenie”.",
            kod="kpir.samochod_wartosc_zbedna",
        )
    return kpir_srodki_trwale.SamochodZakupu(rodzaj=rodzaj_tekst, wartosc_ubezpieczenia=wartosc_ubezpieczenia)


def _ograniczenie_samochodu(
    samochod: kpir_srodki_trwale.SamochodZakupu | None, miesiac: str
) -> Callable[[Decimal], Decimal] | None:
    """Ograniczenie kosztu z art. 23 ust. 1 pkt 46, 46a albo 47 PIT na dzień księgowania, jak przy leasingu."""
    if samochod is None or samochod.rodzaj == kpir_srodki_trwale.RODZAJ_BEZ_LIMITU:
        return None
    na_dzien = date.fromisoformat(f"{miesiac}-01")
    return lambda kwota: kpir_srodki_trwale.koszt_samochodu_zakupu(kwota, samochod, na_dzien)


def _samochod_pierwotnej(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> tuple[str, str | None, Decimal | None] | None:
    """Miesiąc kosztu, rodzaj limitu i wartość do ubezpieczenia faktury pierwotnej, którą koryguje korekta
    `faktura_zakupu_id`. `None`, gdy XML korekty nie wskazuje faktury albo faktura nie jest w KPiR: wtedy nie ma z czego
    wziąć limitu. Rodzaj `None` to wpis sprzed migracji 0473, którego limitu program nie zna."""
    try:
        numery = nr_ksef_korygowanych_zakupu(conn, faktura_zakupu_id)
    except ValueError:
        return None
    if not numery or any(numer is None for numer in numery):
        return None
    wpisy: set[tuple[str, str | None, str | None]] = set()
    for numer in numery:
        wiersz = conn.execute(
            "SELECT w.miesiac, w.samochod_rodzaj, w.samochod_wartosc_ubezpieczenia "
            "FROM kpir_wpis w JOIN faktura_zakupu f ON w.zrodlo_typ = 'faktura_zakupu' AND w.zrodlo_id = f.id "
            "WHERE f.nr_ksef = ?",
            (numer,),
        ).fetchone()
        if wiersz is None:
            return None
        wpisy.add((str(wiersz[0]), wiersz[1], wiersz[2]))
    if len(wpisy) != 1:
        raise NieprawidloweDaneError(
            "Korekta zakupu koryguje faktury z różnym limitem samochodu albo z różnych miesięcy KPiR. "
            "Jeden wpis korekty nie niesie dwóch limitów, więc program jej nie zaksięguje.",
            kod="kpir.korekta_samochod_rozne_pierwotne",
        )
    miesiac, rodzaj, wartosc = wpisy.pop()
    return miesiac, rodzaj, None if wartosc is None else Decimal(wartosc)


def _odmowa_pojazd_86a(_kwota: Decimal) -> Decimal:
    """Ograniczenie kosztu bez rodzaju samochodu: odmowa. Woła je model dopiero, gdy koszt wchodzi do KPiR, więc
    środek trwały powyżej progu (koszt zero, odpisy) tej odmowy nie dostaje."""
    raise NieprawidloweDaneError(
        "Odliczenie z podstawą pojazd_86a (art. 86a ustawy o VAT) dotyczy samochodu, a limit kosztu z art. 23 "
        "ust. 1 pkt 46, 46a i 47 PIT zależy od jego użytku, którego program nie zna. Podaj rodzaj samochodu: w oknie "
        "i na stronie pole „Samochód osobowy” (ubezpieczenie, używanie mieszane, poza majątkiem), w CLI `--samochod` "
        "(ubezpieczenie, uzywanie_mieszane, poza_majatkiem). Gdy zakup nie jest samochodem osobowym, którego limit "
        "dotyczy, wybierz „bez limitu” (`bez_limitu`). Program nie zakłada ani pełnego kosztu, ani limitu.",
        kod="kpir.pojazd_86a_bez_rodzaju_samochodu",
    )


def limit_kosztu_zakupu_nowego(
    *,
    leasing: kpir_srodki_trwale.LeasingSamochodu | None,
    samochod: kpir_srodki_trwale.SamochodZakupu | None,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None,
    miesiac: str,
) -> tuple[Callable[[Decimal], Decimal] | None, str, Decimal | None]:
    """Limit kosztu zakupu, który nie jest korektą: ograniczenie z art. 23 ust. 1 pkt 46, 46a, 47 i 47a ustawy o PIT,
    rodzaj i wartość do ubezpieczenia do wpisu KPiR. Wołają go księgowanie zakupu z faktury, importu usług i towaru
    art. 17. Odliczenie z podstawą pojazd_86a bez rodzaju samochodu zwraca odmowę jako ograniczenie: zapada, gdy koszt
    wchodzi do KPiR, a nie przy środku trwałym powyżej progu. Zakup bez limitu dostaje rodzaj `bez_limitu`."""
    if leasing is not None:
        return _ograniczenie_leasingu(leasing, miesiac), "leasing", None
    if samochod is not None:
        return _ograniczenie_samochodu(samochod, miesiac), samochod.rodzaj, samochod.wartosc_ubezpieczenia
    if podstawa_czesciowego == "pojazd_86a":
        return _odmowa_pojazd_86a, kpir_srodki_trwale.RODZAJ_BEZ_LIMITU, None
    return None, kpir_srodki_trwale.RODZAJ_BEZ_LIMITU, None


def _limit_kosztu_zakupu(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    miesiac: str,
    leasing: kpir_srodki_trwale.LeasingSamochodu | None,
    samochod: kpir_srodki_trwale.SamochodZakupu | None,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None,
    przyczyna_korekty: str | None,
) -> tuple[Callable[[Decimal], Decimal] | None, str, Decimal | None]:
    """Ograniczenie kosztu z art. 23 ust. 1 pkt 46, 46a, 47 i 47a ustawy o PIT oraz rodzaj limitu i wartość do
    ubezpieczenia, które trafiają do wpisu KPiR. Korekta nie ma własnego wyboru: bierze limit z faktury pierwotnej
    i stosuje ten sam ułamek, liczony na miesiąc tej faktury. Kwota ujemna dostaje ułamek tak samo."""
    if przyczyna_korekty is None:
        return limit_kosztu_zakupu_nowego(
            leasing=leasing, samochod=samochod, podstawa_czesciowego=podstawa_czesciowego, miesiac=miesiac
        )
    if leasing is not None:
        raise NieprawidloweDaneError(
            "Korekta zakupu, której dotyczy limit leasingu (pkt 47a), nie jest obsługiwana: program nie wylicza "
            "jej ograniczenia.",
            kod="kpir.ograniczenie_korekta_nieobslugiwana",
        )
    pierwotna = _samochod_pierwotnej(conn, faktura_zakupu_id)
    rodzaj_pierwotnej = None if pierwotna is None else pierwotna[1]
    if pierwotna is not None and rodzaj_pierwotnej is not None:
        # Pierwotna ma zapisany rodzaj: jedyny limit to jej, więc wybór przy korekcie zostałby drugim.
        if samochod is not None:
            raise NieprawidloweDaneError(
                "Rodzaj samochodu przy korekcie bierze się z faktury pierwotnej, więc nie podaje się go przy "
                "korekcie.",
                kod="kpir.samochod_korekta_z_pierwotnej",
            )
        miesiac_pierwotny, _, wartosc = pierwotna
        rodzaj = rodzaj_pierwotnej
        if rodzaj == "leasing":
            raise NieprawidloweDaneError(
                "Korekta zakupu, którego dotyczy limit leasingu (pkt 47a), nie jest obsługiwana: program nie wylicza "
                "jej ograniczenia.",
                kod="kpir.ograniczenie_korekta_nieobslugiwana",
            )
        if rodzaj == kpir_srodki_trwale.RODZAJ_BEZ_LIMITU:
            return None, rodzaj, None
        samochod_pierwotnej = kpir_srodki_trwale.SamochodZakupu(rodzaj=rodzaj, wartosc_ubezpieczenia=wartosc)
        return _ograniczenie_samochodu(samochod_pierwotnej, miesiac_pierwotny), rodzaj, wartosc
    # Pierwotnej nie ma w KPiR albo jej rodzaju nie zapisano (wpis sprzed migracji 0473). Wtedy wybór przy korekcie
    # jest jedynym źródłem limitu, więc program go stosuje na miesiąc pierwotny, gdy ten jest znany.
    if samochod is not None:
        miesiac_ulamka = pierwotna[0] if pierwotna is not None else miesiac
        if samochod.rodzaj == kpir_srodki_trwale.RODZAJ_BEZ_LIMITU:
            return None, samochod.rodzaj, None
        return (
            _ograniczenie_samochodu(samochod, miesiac_ulamka),
            samochod.rodzaj,
            samochod.wartosc_ubezpieczenia,
        )
    if pierwotna is not None:
        raise NieprawidloweDaneError(
            f"Faktura pierwotna korygowana tą korektą ma wpis KPiR z {pierwotna[0]} bez zapisanego rodzaju "
            "samochodu (wpis sprzed migracji 0473). Program nie wie, czy limit ją dotyczył. Podaj rodzaj poleceniem "
            "`--samochod`: ubezpieczenie, uzywanie_mieszane, poza_majatkiem albo bez_limitu (zakup, którego limit nie "
            "dotyczy). Program nie księguje korekty ani w pełnej kwocie, ani z domyślnym limitem.",
            kod="kpir.samochod_pierwotnej_nie_zapisany",
        )
    if podstawa_czesciowego == "pojazd_86a":
        # Pierwotnej nie da się ustalić i podstawa to pojazd_86a: odmowa jak przy zakupie, zapada tylko przy kosztcie w KPiR.
        return _odmowa_pojazd_86a, kpir_srodki_trwale.RODZAJ_BEZ_LIMITU, None
    return None, kpir_srodki_trwale.RODZAJ_BEZ_LIMITU, None


def _zeznanie_za_poprawe_zlozone(conn: sqlite3.Connection, poprawa: tuple[str, Decimal] | None) -> bool:
    """Czy zeznanie roczne za rok miesiąca kosztu pierwotnego (PIT-36 albo PIT-36L) jest już złożone. Wtedy poprawa
    wymaga korekty zeznania, a nie tylko poprawy w rozliczeniu."""
    if poprawa is None:
        return False
    rok = poprawa[0][:4]
    return any(
        zlozenia_model.zlozono_warunkiem(conn, warunek, rok)
        for warunek in (zlozenia_model.WARUNEK_PIT36, zlozenia_model.WARUNEK_PIT36L)
    )


def _ograniczenie_leasingu(
    leasing: kpir_srodki_trwale.LeasingSamochodu | None, miesiac: str
) -> Callable[[Decimal], Decimal] | None:
    """Ograniczenie kosztu dla `kpir.model`: liczy limit z art. 23 ust. 1 pkt 47a na dzień
    księgowania (pierwszy dzień miesiąca), bo od niego zależą wartości limitów w rejestrze."""
    if leasing is None:
        return None
    na_dzien = date.fromisoformat(f"{miesiac}-01")
    return lambda kwota: kpir_srodki_trwale.koszt_leasingu_samochodu(
        kwota, leasing, na_dzien, kpir_srodki_trwale.KATEGORIE_SAMOCHODU
    )


OPIS_KOREKTY_TYLKO_VAT = (
    "Oryginał nie był kosztem w KPiR (pominięty albo reprezentacja), więc korekta zmienia tylko VAT "
    "w rejestrze. Wpisu KPiR nie ma."
)
#: Korekta środka trwałego zmienia VAT, a koszt oryginału to odpisy z ewidencji, nie kwota z KPiR (art. 22 ust. 7c
#: ustawy o PIT). Wartość początkową i odpisy użytkownik poprawia ręcznie, bo program nie ma do tego polecenia.
OPIS_KOREKTY_SRODKA_TRWALEGO = "Oryginał to środek trwały, wartość początkową i odpisy popraw ręcznie."


def _korekta_zmniejsza_koszt(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Korekta z kwotą ujemną zmniejsza koszt. Znak `netto` w walucie faktury jest znakiem kwoty w złotych."""
    (netto,) = conn.execute("SELECT netto FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    return Decimal(str(netto)) < 0


def _numery_korygowanych(conn: sqlite3.Connection, faktura_zakupu_id: int, numer: str) -> list[str | None]:
    """`NrKSeFFaKorygowanej` z XML korekty; `None` na miejscu faktury spoza KSeF (`NrKSeFN`)."""
    try:
        numery = nr_ksef_korygowanych_zakupu(conn, faktura_zakupu_id)
    except ValueError as blad:
        raise KpirError(
            f"Korekta {numer} nie daje się odczytać, więc program nie zna faktury, którą koryguje: {blad}",
            kod="kpir.korekta_bez_oryginalu",
        ) from blad
    if not numery:
        raise KpirError(
            f"Korekta {numer} nie wskazuje faktury, którą koryguje (DaneFaKorygowanej). "
            "Bez niej program nie wie, czy zmniejsza koszt, który był w KPiR, więc nie księguje jej sam.",
            kod="kpir.korekta_bez_oryginalu",
        )
    return numery


def _numery_korygowanych_bez_odmowy(conn: sqlite3.Connection, faktura_zakupu_id: int) -> list[str | None]:
    """Numery faktur korygowanych do sprawdzenia, czy oryginał był środkiem. Brak XML albo `DaneFaKorygowanej`
    daje pustą listę zamiast odmowy: `_numery_korygowanych` odmawia takich korekt, a tu wystarczy, że to nie
    jest korekta środka."""
    try:
        return nr_ksef_korygowanych_zakupu(conn, faktura_zakupu_id)
    except ValueError:
        return []


def _oryginal_srodkiem(conn: sqlite3.Connection, numery: list[str | None]) -> bool:
    """Czy każda faktura korygowana jest środkiem trwałym, którego koszt w KPiR wynosi 0 (powyżej progu, odpisami).
    Wymaga: niepustej listy bez braków, każdy oryginał w programie i nie pominięty ani reprezentacja, każdy z wpisem
    KPiR o sumie kol. 12–15 równej 0 i z `czy_zakup_srodkiem`. Korekta do oryginału bez wpisu KPiR idzie dalej
    starą drogą, bo oryginał nie był kosztem."""
    if not numery or any(nr is None for nr in numery):
        return False
    for nr in numery:
        oryginal = conn.execute(
            "SELECT id, reprezentacja FROM faktura_zakupu WHERE nr_ksef = ?", (nr,)
        ).fetchone()
        if oryginal is None:
            return False
        oryginal_id = int(oryginal[0])
        if bool(oryginal[1]):
            return False
        if conn.execute(
            "SELECT 1 FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?", (oryginal_id,)
        ).fetchone() is not None:
            return False
        wpisy = conn.execute(
            "SELECT kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki "
            "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
            (oryginal_id,),
        ).fetchall()
        if not wpisy:
            return False
        suma = sum((Decimal(str(w)) for wiersz in wpisy for w in wiersz if w is not None), Decimal("0"))
        if suma != 0 or not czy_zakup_srodkiem(conn, oryginal_id):
            return False
    return True


def _ma_czynny_wiersz_rejestru(conn: sqlite3.Connection, nr_ksef: str) -> bool:
    """Czy faktura zakupu o tym numerze KSeF jest w programie i ma czynny wiersz rejestru VAT (bez `anulowany_powod`)."""
    return conn.execute(
        "SELECT 1 FROM faktura_zakupu AS f JOIN rejestr_vat_zakup AS r ON r.faktura_zakupu_id = f.id "
        "WHERE f.nr_ksef = ? AND r.anulowany_powod IS NULL",
        (nr_ksef,),
    ).fetchone() is not None


def _oryginal_ma_czynny_wiersz_rejestru(conn: sqlite3.Connection, numery: list[str | None]) -> bool:
    """Czy któraś faktura korygowana ma czynny wiersz rejestru VAT zakupu. Bez takiego wiersza korekta środka nie
    ma VAT do zmniejszenia, więc nie wchodzi do rejestru."""
    return any(nr is not None and _ma_czynny_wiersz_rejestru(conn, nr) for nr in numery)


def _kazdy_oryginal_ma_czynny_wiersz_rejestru(conn: sqlite3.Connection, numery: list[str | None]) -> bool:
    """Czy każda faktura korygowana jest w programie i ma czynny wiersz rejestru VAT. Wtedy korekta z kosztem bierze
    prawo do odliczenia z oryginału (art. 86 ust. 19a zd. 2 ustawy o VAT), a wybór człowieka go nie zmienia."""
    return bool(numery) and all(nr is not None and _ma_czynny_wiersz_rejestru(conn, nr) for nr in numery)


def _okres_oryginalu_korekty(conn: sqlite3.Connection, numer: str, numery: list[str]) -> str | None:
    """Miesiąc KPiR, w którym ujęto koszt faktur korygowanych przez korektę zakupu. `numery` to faktury,
    które program ma w bazie. `None`, gdy żadna nie była kosztem (pominięta albo reprezentacja): wtedy
    korekta zmienia tylko VAT. Koszt zerowy (środek trwały powyżej progu, którego koszt idzie odpisami)
    i faktura bez wpisu KPiR to odmowa z komunikatem."""
    okresy: set[str] = set()
    bez_kosztu = 0
    for nr in numery:
        oryginal = conn.execute(
            "SELECT id, numer_faktury, reprezentacja FROM faktura_zakupu WHERE nr_ksef = ?", (nr,)
        ).fetchone()
        if oryginal is None:
            # Faktura korygowana nie jest w programie: nie wiadomo, w którym miesiącu był koszt, więc odmowa przed zapisem.
            raise KpirError(
                f"Korekta {numer} koryguje fakturę {nr}, której nie ma w programie, więc nie wiadomo, w którym miesiącu "
                "był koszt. Program nie zgaduje miesiąca; najpierw pobierz tę fakturę z KSeF.",
                kod="kpir.korekta_bez_oryginalu",
            )
        oryginal_id = int(oryginal[0])
        pominiety = conn.execute(
            "SELECT 1 FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?", (oryginal_id,)
        ).fetchone() is not None
        # Pominięta albo reprezentacja nie była kosztem w KPiR, więc jej korekta zmienia tylko VAT.
        if pominiety or bool(oryginal[2]):
            bez_kosztu += 1
            continue
        wpisy = conn.execute(
            "SELECT miesiac, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, "
            "kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
            (oryginal_id,),
        ).fetchall()
        if not wpisy:
            raise KpirError(
                f"Faktura korygowana {oryginal[1]} nie jest ujęta w KPiR, więc jej koszt nie istnieje do zmniejszenia.",
                kod="kpir.korekta_oryginalu_bez_kosztu",
            )
        koszt = sum(
            (sum((Decimal(str(k)) for k in w[1:]), Decimal("0")) for w in wpisy), Decimal("0")
        )
        if koszt == 0:
            raise KpirError(
                f"Faktura korygowana {oryginal[1]} ma w KPiR koszt zerowy: środek trwały powyżej progu idzie "
                "odpisami, a korekta jego wartości nie jest kosztem z KPiR. Korektę wpisz ręcznie, przez środki trwałe.",
                kod="kpir.korekta_oryginalu_bez_kosztu",
            )
        okresy.update(str(w[0]) for w in wpisy)
    if bez_kosztu == len(numery):
        return None
    if bez_kosztu:
        raise KpirError(
            f"Część faktur korygowanych przez {numer} nie była kosztem w KPiR, a część była. "
            "Program nie dzieli korekty między takie przypadki.",
            kod="kpir.korekta_kilka_okresow",
        )
    if len(okresy) != 1:
        raise KpirError(
            f"Faktury korygowane przez {numer} są ujęte w kilku miesiącach ({', '.join(sorted(okresy))}). "
            "Program nie dzieli korekty między miesiące.",
            kod="kpir.korekta_kilka_okresow",
        )
    return okresy.pop()


def _zasil_rejestr_vat(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    odliczenie: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None,
) -> int | None:
    # Zasilenie rejestru VAT — rejestr_vat CZYTA faktura_zakupu, nie zależy od kpir_wpis.
    try:
        return rv_model.zasilanie_zakup(
            conn,
            faktura_zakupu_id,
            prawo_do_odliczenia=odliczenie,
            proporcja=proporcja,
            srodek_trwaly=srodek_trwaly,
            podstawa_czesciowego=podstawa_czesciowego,
        )
    except ValueError as e:
        raise NieprawidloweDaneError(str(e), kod="kpir.blad_rejestru_vat") from e


def zaksieguj_zakup(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
    miesiac: str,
    kolumna_kosztu: str,
    # Zawężone do `Literal` z `rejestr_vat.model`, bo wartość leci wprost
    # do `zasilanie_zakup(prawo_do_odliczenia=...)`. `str` tylko udawał, że
    # ta funkcja przyjmuje dowolny tekst — nie przyjmuje.
    # `None`: prawo z przepisu według dnia wpływu faktury (`_prawo_domyslne`). Jawny wybór zostaje,
    # także `pelne` od zwolnionego (zakup, od którego prawo powstaje po utracie zwolnienia).
    odliczenie: PrawoDoOdliczenia | None = None,
    proporcja: Decimal | None = None,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None = None,
    srodek_trwaly: bool = False,
    leasing_samochodu: kpir_srodki_trwale.LeasingSamochodu | None = None,
    samochod: kpir_srodki_trwale.SamochodZakupu | None = None,
    # Przyczyna korekty zakupu z KSeF (art. 22 ust. 7c): wymagana przy KOR, KOR_ZAL, KOR_ROZ z KSeF,
    # zabroniona przy innej fakturze. `None` przy korekcie to odmowa, nie wartość domyślna.
    przyczyna_korekty: str | None = None,
    # Oryginał korekty spoza programu (NrKSeFN albo ujęty przed programem): użytkownik potwierdza, że koszt był
    # ujęty w KPiR.
    oryginal_spoza_programu: bool = False,
) -> ZapisZakupu:
    """Sam zapis zakupu do KPiR i rejestru VAT, bez plików. Eksport i komunikaty dokłada
    `zaksieguj_zakup_i_eksportuj`, więc ten zapis daje te same wiersze co tamta droga."""
    # Koszt w księdze i podatek naliczony w rejestrze VAT muszą powstać
    # razem albo wcale. Osobno: koszt w KPIR bez wpisu w rejestrze daje
    # deklarację niezgodną z księgą, a program nie ma czym takiej
    # rozbieżności wykryć.
    wymagaj_ksiege_podatkowej(cfg)
    if leasing_samochodu is not None and samochod is not None:
        raise NieprawidloweDaneError(
            "Zakup jest leasingiem albo najmem samochodu (pkt 47a) albo składką albo kosztem używania samochodu "
            "(pkt 46, 46a, 47). Jeden zakup ma jeden limit, więc podaj jeden rodzaj.",
            kod="kpir.samochod_z_leasingiem",
        )
    wiersz_faktury = conn.execute(
        "SELECT data_wystawienia, zrodlo, anulowany_powod FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz_faktury is not None:
        # Wycofana dostawa z art. 17 nie wchodzi do KPiR ani nie zmienia prawa do odliczenia: odmowa przed zapisem,
        # bo wpis KPiR i wiersz rejestru już nie mogą się zgadzać z tym, co wycofano.
        if wiersz_faktury[2] is not None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} jest wycofana ({wiersz_faktury[2]}). Wycofanej dostawy z art. 17 "
                "nie księguje się w KPiR i nie zmienia się jej prawa do odliczenia.",
                kod="kpir.faktura_wycofana",
            )
        # Faktura spoza KSeF ma VAT importu, którego ten tor nie zna: jego zapis idzie przez
        # import usług, który wpisuje też stronę zakupową rejestru.
        if wiersz_faktury[1] == "poza_ksef":
            raise NieprawidloweDaneError(
                "Faktura spoza KSeF księguje się poleceniem `kpir zaksieguj zakup-zagraniczny`, "
                "które zapisuje VAT importu w rejestrze. Ten tor nie zna tego VAT.",
                kod="kpir.zakup_spoza_ksef_inna_droga",
            )
        wymagaj_xsd_zakupu(conn, faktura_zakupu_id)
        if not _korekta_po_zakonczeniu(cfg, conn, faktura_zakupu_id):
            wymagaj_przed_zakonczeniem(cfg, conn, date.fromisoformat(wiersz_faktury[0]))
    # Wpis z miesiącem po zakończeniu odmawia, nawet gdy faktura jest sprzed zakończenia.
    if not _korekta_po_zakonczeniu(cfg, conn, faktura_zakupu_id):
        wymagaj_przed_zakonczeniem(cfg, conn, date.fromisoformat(f"{miesiac}-01"))
    with operacja(conn, kontekst):
        with transakcja(conn):
            # Data wykonania starego zakupu z KSeF idzie z XML przed pierwszym zapisem, w tej samej transakcji: odmowa
            # poniżej cofa też datę, więc nie zostaje utrwalona bez wpisu. Po wpisie zakup byłby zapisany i kurs VAT
            # z rejestru czytałby już datę wystawienia. Zakup z prawem `brak` nie potrzebuje pliku XML. Prawo niepodane
            # wynika dopiero z reguły niżej, więc przy prawie innym niż `brak` bez pliku odmawia zasilenie rejestru.
            rv_model.utrwal_data_wykonania_zakupu(
                conn, faktura_zakupu_id, wymagaj_xml=odliczenie not in (None, "brak")
            )
            decyzja = _wymagaj_miesiaca_korekty(
                cfg, conn, faktura_zakupu_id, miesiac, przyczyna_korekty,
                oryginal_spoza_programu=oryginal_spoza_programu,
            )
            if decyzja is None:
                # Oryginał nie był kosztem w KPiR: korekta zmienia tylko VAT w rejestrze, bez wpisu KPiR, więc limit
                # kosztu samochodu się tu nie liczy. Prawo idzie z oryginału, a nie z domyślnego (art. 86 ust. 19a zd. 2).
                _wymagaj_niepominietej_korekty(conn, faktura_zakupu_id, miesiac=miesiac)
                numery_oryginalow = _numery_korygowanych_bez_odmowy(conn, faktura_zakupu_id)
                srodkiem = _oryginal_srodkiem(conn, numery_oryginalow)
                rv_id: int | None = None
                # Oryginał środka bez czynnego wiersza rejestru nie ma VAT do zmiany, więc rejestru nie ruszamy.
                if not srodkiem or _oryginal_ma_czynny_wiersz_rejestru(conn, numery_oryginalow):
                    odliczenie, proporcja, podstawa_czesciowego = _prawo_korekty_tylko_vat(
                        conn,
                        faktura_zakupu_id,
                        odliczenie=odliczenie,
                        proporcja=proporcja,
                        podstawa_czesciowego=podstawa_czesciowego,
                    )
                    # Korekta środka wpisuje VAT jak środek (K_40/K_41), nawet gdy użytkownik nie podał flagi.
                    rv_id = _zasil_rejestr_vat(
                        conn, faktura_zakupu_id, odliczenie, proporcja,
                        True if srodkiem else srodek_trwaly, podstawa_czesciowego,
                    )
                else:
                    # Bez czynnego wiersza rejestru korekta nie przechodzi przez `zasilanie_zakup`, więc jej kurs z oryginału
                    # zapisuje się tutaj. Netto w złotych i różnice kursowe liczą się wtedy po kursie oryginału.
                    kurs_oryginalu = rv_model.kurs_korekty_z_oryginalu(conn, faktura_zakupu_id)
                    if kurs_oryginalu is not None:
                        rv_model.zapisz_kurs_korekty(conn, faktura_zakupu_id, kurs_oryginalu)
                conn.execute(
                    "UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE id = ?",
                    (faktura_zakupu_id,),
                )
                # Bez wpisu KPiR jedynym śladem jest dziennik: kto i kiedy zmienił VAT naliczony okresu.
                powod = OPIS_KOREKTY_SRODKA_TRWALEGO if srodkiem else "oryginal nie byl kosztem w KPiR, wpisu KPiR nie ma"
                dziennik.zapisz(
                    conn,
                    operacja="ksiegowanie_faktury_zakupu_tylko_vat",
                    encja="faktura_zakupu",
                    encja_id=faktura_zakupu_id,
                    dane_po={
                        "miesiac": miesiac,
                        "rejestr_vat_id": rv_id,
                        "powod": powod,
                    },
                )
                return ZapisZakupu(
                    faktura_zakupu_id=faktura_zakupu_id,
                    wpis_id=None,
                    rejestr_vat_id=rv_id,
                    tylko_vat=True,
                    pominieta_testowa=False,
                    vat_nieodliczony=Decimal("0"),
                    ksiegowanie=None,
                    opis_bez_wpisu=OPIS_KOREKTY_SRODKA_TRWALEGO if srodkiem else OPIS_KOREKTY_TYLKO_VAT,
                )
            # Korekta z kosztem bierze prawo oryginału, gdy każdy oryginał ma czynny wiersz rejestru. Korekta obniża
            # VAT naliczony oryginału, więc inny wybór przy korekcie to odmowa w `_prawo_korekty_tylko_vat`.
            numery_oryginalow = (
                _numery_korygowanych_bez_odmowy(conn, faktura_zakupu_id) if przyczyna_korekty is not None else []
            )
            if _kazdy_oryginal_ma_czynny_wiersz_rejestru(conn, numery_oryginalow):
                odliczenie, proporcja, podstawa_czesciowego = _prawo_korekty_tylko_vat(
                    conn,
                    faktura_zakupu_id,
                    odliczenie=odliczenie,
                    proporcja=proporcja,
                    podstawa_czesciowego=podstawa_czesciowego,
                )
            else:
                odliczenie, proporcja, podstawa_czesciowego = _prawo_zakupu(
                    cfg, conn, faktura_zakupu_id, odliczenie, proporcja, podstawa_czesciowego,
                    samochod_podany=samochod is not None,
                )
            korekta_bledu, miesiac_zamkniety = decyzja
            vat_nieodliczony = _vat_nieodliczony_z_faktury(
                conn,
                faktura_zakupu_id,
                srodek_trwaly=srodek_trwaly,
                odliczenie=odliczenie,
                proporcja=proporcja,
            )
            ograniczenie, rodzaj_limitu, wartosc_limitu = _limit_kosztu_zakupu(
                conn,
                faktura_zakupu_id,
                miesiac=miesiac,
                leasing=leasing_samochodu,
                samochod=samochod,
                podstawa_czesciowego=podstawa_czesciowego,
                przyczyna_korekty=przyczyna_korekty,
            )
            ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
                conn,
                faktura_zakupu_id,
                miesiac=miesiac,
                kolumna_kosztu=kolumna_kosztu,
                srodek_trwaly=srodek_trwaly,
                vat_nieodliczony=vat_nieodliczony,
                ograniczenie_kosztu=ograniczenie,
                korekta_bledu=korekta_bledu,
                miesiac_pierwotny_zamkniety=miesiac_zamkniety,
                samochod_rodzaj=rodzaj_limitu,
                samochod_wartosc_ubezpieczenia=wartosc_limitu,
            )
            if ksiegowanie is None:
                return ZapisZakupu(
                    faktura_zakupu_id=faktura_zakupu_id,
                    wpis_id=None,
                    rejestr_vat_id=None,
                    tylko_vat=False,
                    pominieta_testowa=True,
                    vat_nieodliczony=Decimal("0"),
                    ksiegowanie=None,
                    opis_bez_wpisu=None,
                )
            rv_id = _zasil_rejestr_vat(
                conn, faktura_zakupu_id, odliczenie, proporcja, srodek_trwaly, podstawa_czesciowego
            )
    return ZapisZakupu(
        faktura_zakupu_id=faktura_zakupu_id,
        wpis_id=ksiegowanie.wpis_id,
        rejestr_vat_id=rv_id,
        tylko_vat=False,
        pominieta_testowa=False,
        vat_nieodliczony=vat_nieodliczony,
        ksiegowanie=ksiegowanie,
        opis_bez_wpisu=None,
    )


def zaksieguj_zakup_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
    miesiac: str,
    kolumna_kosztu: str,
    # Patrz `zaksieguj_zakup`: te same odmowy i te same znaczenia pól.
    odliczenie: PrawoDoOdliczenia | None = None,
    proporcja: Decimal | None = None,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None = None,
    srodek_trwaly: bool = False,
    leasing_samochodu: kpir_srodki_trwale.LeasingSamochodu | None = None,
    samochod: kpir_srodki_trwale.SamochodZakupu | None = None,
    przyczyna_korekty: str | None = None,
    oryginal_spoza_programu: bool = False,
) -> WynikZaksiegowaniaZakupu:
    zapis = zaksieguj_zakup(
        cfg,
        conn,
        faktura_zakupu_id,
        kontekst=kontekst,
        miesiac=miesiac,
        kolumna_kosztu=kolumna_kosztu,
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego=podstawa_czesciowego,
        srodek_trwaly=srodek_trwaly,
        leasing_samochodu=leasing_samochodu,
        samochod=samochod,
        przyczyna_korekty=przyczyna_korekty,
        oryginal_spoza_programu=oryginal_spoza_programu,
    )
    with operacja(conn, kontekst):
        if zapis.pominieta_testowa:
            return WynikZaksiegowaniaZakupu(
                wpis_id=None,
                faktura_zakupu_id=faktura_zakupu_id,
                rejestr_vat_id=None,
                eksport=[],
                koszt_w_kpir=None,
                wartosc_poczatkowa=None,
                wartosc_powyzej_progu=False,
                opis_kosztu=None,
            )
        if zapis.tylko_vat:
            # Wpisu KPiR nie ma, ale rejestr VAT się zmienił: eksport idzie za rokiem okresu nowego wiersza.
            # Bez wiersza (`rejestr_vat_id` puste) rejestr się nie zmienił, więc nie ma czego odświeżać.
            wiersz_vat = conn.execute(
                "SELECT okres FROM rejestr_vat_zakup WHERE id = ?", (zapis.rejestr_vat_id,)
            ).fetchone()
            return WynikZaksiegowaniaZakupu(
                wpis_id=None,
                faktura_zakupu_id=faktura_zakupu_id,
                rejestr_vat_id=zapis.rejestr_vat_id,
                eksport=[] if wiersz_vat is None else eksportuj_po_zmianie(cfg, conn, int(str(wiersz_vat[0])[:4])),
                koszt_w_kpir=None,
                wartosc_poczatkowa=None,
                wartosc_powyzej_progu=False,
                opis_kosztu=zapis.opis_bez_wpisu,
                # Korekta tylko VAT zmienia okres odliczenia jak zwykły zakup, więc zdanie o JPK idzie tą samą drogą.
                # Bez wiersza rejestru nie ma okresu, którego zdanie dotyczy.
                informacja=None if zapis.rejestr_vat_id is None else rv_model.ostrzezenie_okresu_zakupu(
                    conn, faktura_zakupu_id, wysylka_z_programu=placi_pit_osoby_fizycznej(cfg)
                ),
            )
        ksiegowanie = zapis.ksiegowanie
        # Zapis bez wpisu KPiR i bez korekty tylko VAT już wyszedł wyżej, więc tutaj wynik księgowania jest.
        assert ksiegowanie is not None
        rv_id = zapis.rejestr_vat_id
        vat_nieodliczony = zapis.vat_nieodliczony
        eksport = eksportuj_po_zmianie(cfg, conn, int(miesiac[:4]))
        # Korekta wchodzi do rejestru VAT w roku otrzymania, a do KPiR w roku miesiąca. Przy błędzie z poprzedniego
        # roku to dwa różne lata, więc eksport obu się odświeża: plik roku otrzymania nie zostaje stary.
        if przyczyna_korekty is not None:
            wiersz_korekty = conn.execute(
                "SELECT data_nadania_numeru, numer_faktury FROM faktura_zakupu WHERE id = ?",
                (faktura_zakupu_id,),
            ).fetchone()
            if wiersz_korekty[0]:
                rok_otrzymania = int(_miesiac_otrzymania_korekty(wiersz_korekty[0], wiersz_korekty[1])[:4])
                if rok_otrzymania != int(miesiac[:4]):
                    eksport = [*eksport, *eksportuj_po_zmianie(cfg, conn, rok_otrzymania)]
        # VAT nieodliczony przy środku powyżej progu idzie do wartości początkowej,
        # nie do kosztu: użytkownik dostaje o tym zdanie po księgowaniu.
        informacja = (
            kpir_reguly.informacja_vat_w_wartosci_poczatkowej(vat_nieodliczony)
            if srodek_trwaly and ksiegowanie.wartosc_powyzej_progu and vat_nieodliczony > 0
            else None
        )
        # Data wykonania z XML wskazuje inny miesiąc odliczenia albo zamknięty JPK: użytkownik dostaje to zdanie,
        # bo program nie przenosi kosztu ani VAT sam (koszt idzie w dniu wystawienia, VAT w okresie wpływu lub wykonania).
        # Bramka JPK wysyła z programu tylko za dane osoby fizycznej, czyli tam, gdzie PIT płaci osoba fizyczna.
        ostrzezenie_vat = rv_model.ostrzezenie_okresu_zakupu(
            conn, faktura_zakupu_id, wysylka_z_programu=placi_pit_osoby_fizycznej(cfg)
        )
        if ostrzezenie_vat is not None:
            informacja = ostrzezenie_vat if informacja is None else f"{informacja} {ostrzezenie_vat}"
        # Propozycja reguły to czysty odczyt PO transakcji: licznik jednakowych
        # decyzji czyta stan PO zapisie tego księgowania, a sama propozycja
        # niczego nie zapisuje — zapisanie reguły to osobna decyzja
        # użytkownika. NIP sprzedawcy bierze stąd, z faktury; zakup spoza
        # KSeF nie ma NIP i propozycji nie ma. Błędny próg w configu nie cofa
        # tego księgowania, więc jego treść wraca w `informacja`.
        nip_sprzedawcy = conn.execute(
            "SELECT sprzedawca_nip FROM faktura_zakupu WHERE id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        propozycja, blad_progu = _propozycja_po_decyzji(
            cfg, conn, nip_sprzedawcy[0] if nip_sprzedawcy is not None else None
        )
        if blad_progu is not None:
            informacja = blad_progu if informacja is None else f"{informacja} {blad_progu}"
        return WynikZaksiegowaniaZakupu(
            wpis_id=ksiegowanie.wpis_id,
            faktura_zakupu_id=faktura_zakupu_id,
            rejestr_vat_id=rv_id,
            eksport=eksport,
            propozycja_reguly=propozycja,
            informacja=informacja,
            koszt_w_kpir=ksiegowanie.koszt_w_kpir,
            wartosc_poczatkowa=ksiegowanie.wartosc_poczatkowa,
            wartosc_powyzej_progu=ksiegowanie.wartosc_powyzej_progu,
            opis_kosztu=opis_kosztu_zakupu(
                ksiegowanie,
                zeznanie_zlozone=_zeznanie_za_poprawe_zlozone(conn, ksiegowanie.poprawa_pierwotnego),
            ),
        )


# --- Reguły księgowania zakupu według NIP sprzedawcy (migracja 0061) ---
#
# Rozpoznanie i licznik jednakowych decyzji liczy `kpir.reguly` (czysty
# odczyt), a ten moduł okleja decyzje użytkownika kopertą
# `operacja`/`transakcja`/`dziennik` — ten sam podział co przy
# księgowaniu wyżej. Reguła tylko podpowiada przy księgowaniu; wpis
# KPiR i rejestr VAT powstają wyłącznie z decyzji użytkownika w
# `zaksieguj_zakup_i_eksportuj`.


def _propozycja_po_decyzji(
    cfg: Konfiguracja, conn: sqlite3.Connection, sprzedawca_nip: str | None
) -> tuple[PropozycjaReguly | None, str | None]:
    """Propozycja reguły dla sprzedawcy właśnie zaksięgowanej faktury —
    czysty odczyt PO transakcji — i treść błędu progu z configu. Propozycji
    nie ma (`None`), gdy config nie ma progu (bez `[kpir] prog_reguly_zakupu`
    propozycji nie ma nigdy), NIP nie da się odczytać (zakup spoza KSeF nie ma
    polskiego NIP sprzedawcy) albo licznik nie osiągnął progu. Błędny próg nie
    rzuca: wywołany po zapisie, księgowanie już się wydarzyło, więc odmowa
    wraca jako drugi element wyniku i trafia do informacji o księgowaniu."""
    try:
        prog = cfg.prog_reguly_zakupu
    except KonfiguracjaError as e:
        return None, kpir_reguly.zdanie_wylaczenia_propozycji(str(e))
    if prog is None or sprzedawca_nip is None or not sprzedawca_nip.strip():
        return None, None
    try:
        return kpir_reguly.propozycja_dla(conn, sprzedawca_nip, prog), None
    except KpirError:
        return None, None


def reguly_zakupow(conn: sqlite3.Connection) -> tuple[RegulaZakupu, ...]:
    """Reguły księgowania zakupu zapisane przez właściciela. Czysty
    ODCZYT (nie przyjmuje `Kontekst`, nie wchodzi w `operacja`) — może
    rysować ekran i listę reguł."""
    return kpir_reguly.reguly(conn)


def podpowiedz_reguly_zakupu(
    conn: sqlite3.Connection, sprzedawca_nip: str | None
) -> RegulaZakupu | None:
    """Reguła podpowiadana przy księgowaniu dla NIP sprzedawcy. Czysty
    ODCZYT. NIP nieczytelny (faktura spoza KSeF) to brak podpowiedzi,
    nie błąd."""
    if sprzedawca_nip is None or not sprzedawca_nip.strip():
        return None
    try:
        return kpir_reguly.regula_dla(conn, sprzedawca_nip)
    except KpirError:
        return None


def propozycje_regul_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> tuple[PropozycjaReguly, ...]:
    """Aktualne propozycje reguł — sprzedawcy, których jednakowe decyzje
    osiągnęły próg z configu. Bez `[kpir] prog_reguly_zakupu` lista jest
    zawsze pusta. Czysty ODCZYT, który nie rzuca przy błędnym progu: wołany
    po zaksięgowaniu (odświeżenie okna), więc lista zostaje pusta, a treść
    odmowy pokazują tytuł okna i zdanie na stronie. CLI `reguly-zakupu lista`
    czyta próg sam i zgłasza błąd."""
    try:
        prog = cfg.prog_reguly_zakupu
    except KonfiguracjaError:
        return ()
    return kpir_reguly.propozycje(conn, prog)


def dodaj_regule_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    sprzedawca_nip: str,
    kolumna_kosztu: str,
    prawo_do_odliczenia: str,
    proporcja: Decimal | None = None,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None = None,
    srodek_trwaly: bool = False,
) -> int:
    """Dopisuje regułę księgowania zakupu (`regula_zakupu`) i zostawia
    wpis w dzienniku. Walidacja NIP, kolumny, odliczenia, proporcji i źródła
    proporcji w `kpir.reguly.wstaw_regule`, przed zapisem."""
    wymagaj_ksiege_podatkowej(cfg)
    with operacja(conn, kontekst):
        with transakcja(conn):
            regula_id = kpir_reguly.wstaw_regule(
                conn,
                sprzedawca_nip=sprzedawca_nip,
                kolumna_kosztu=kolumna_kosztu,
                prawo_do_odliczenia=prawo_do_odliczenia,
                proporcja=proporcja,
                podstawa_czesciowego=podstawa_czesciowego,
                srodek_trwaly=srodek_trwaly,
            )
            dziennik.zapisz(
                conn,
                operacja="regula_zakupu_dodana",
                encja="regula_zakupu",
                encja_id=regula_id,
                dane_po={
                    "sprzedawca_nip": sprzedawca_nip,
                    "kolumna_kosztu": kolumna_kosztu,
                    "prawo_do_odliczenia": prawo_do_odliczenia,
                    "proporcja": str(proporcja) if proporcja is not None else None,
                    "podstawa_czesciowego": podstawa_czesciowego,
                    "srodek_trwaly": srodek_trwaly,
                },
            )
            return regula_id


def usun_regule_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, regula_id: int, *, kontekst: Kontekst
) -> None:
    """Usuwa regułę księgowania i zostawia wpis w dzienniku z jej pełnym
    stanem sprzed usunięcia (`dane_przed` jest jedynym egzemplarzem tej
    treści po skasowaniu wiersza)."""
    wymagaj_ksiege_podatkowej(cfg)
    with operacja(conn, kontekst):
        with transakcja(conn):
            usunieta = next(
                (r for r in kpir_reguly.reguly(conn) if r.regula_id == regula_id), None
            )
            kpir_reguly.usun_regule(conn, regula_id)
            dziennik.zapisz(
                conn,
                operacja="regula_zakupu_usunieta",
                encja="regula_zakupu",
                encja_id=regula_id,
                dane_przed={
                    "sprzedawca_nip": usunieta.sprzedawca_nip if usunieta else None,
                    "kolumna_kosztu": usunieta.kolumna_kosztu if usunieta else None,
                    "prawo_do_odliczenia": (
                        usunieta.prawo_do_odliczenia if usunieta else None
                    ),
                    "proporcja": (
                        str(usunieta.proporcja) if usunieta and usunieta.proporcja else None
                    ),
                    "srodek_trwaly": usunieta.srodek_trwaly if usunieta else None,
                },
            )


def odrzuc_propozycje_reguly(
    cfg: Konfiguracja, conn: sqlite3.Connection, sprzedawca_nip: str, *, kontekst: Kontekst
) -> None:
    """Odrzuca propozycję reguły dla sprzedawcy — dopóki decyzja zostaje
    w bazie, ta sama propozycja nie wraca na listę. Dziennik zapisuje
    treść odrzuconej propozycji, żeby po fakcie dało się stwierdzić, CO
    odrzucono."""
    wymagaj_ksiege_podatkowej(cfg)
    with operacja(conn, kontekst):
        with transakcja(conn):
            propozycja = kpir_reguly.odrzuc(conn, sprzedawca_nip, prog=cfg.prog_reguly_zakupu)
            dziennik.zapisz(
                conn,
                operacja="regula_zakupu_propozycja_odrzucona",
                encja="odrzucona_propozycja_reguly",
                encja_id=None,
                dane_po={
                    "sprzedawca_nip": propozycja.sprzedawca_nip,
                    "kolumna_kosztu": propozycja.kolumna_kosztu,
                    "prawo_do_odliczenia": propozycja.prawo_do_odliczenia,
                    "proporcja": (
                        str(propozycja.proporcja) if propozycja.proporcja is not None else None
                    ),
                    "podstawa_czesciowego": propozycja.podstawa_czesciowego,
                    "srodek_trwaly": propozycja.srodek_trwaly,
                    "liczba_decyzji": propozycja.liczba_decyzji,
                },
            )


@dataclass(frozen=True)
class WynikZaksiegowaniaPrzychodu:
    wpis_id: int
    eksport: list[Path]
    #: Zdanie o zapisie po terminie (§ 11 ust. 2 rozporządzenia o KPiR). Zapis zostaje,
    #: ostrzeżenie idzie do wołającego. `None`, gdy termin jeszcze nie minął.
    ostrzezenie: str | None = None


def zaksieguj_przychod_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    nip_kontrahenta: str,
    nazwa_kontrahenta: str,
    opis: str,
    kwota_netto: Decimal,
    nip_pracodawcow: list[str],
    nr_ksef: str | None = None,
    potwierdzono_9a: bool = False,
    zrodlo_id: int | None = None,
    nr_dowodu: str | None = None,
) -> WynikZaksiegowaniaPrzychodu:
    """Kompozycja polecenia `kpir zaksieguj przychod` — NIE ta sama
    ścieżka co `uslugi.faktury.wystaw_i_zaksieguj` (tam eksport następuje
    RAZ, po zasileniu rejestru VAT sprzedaży, nie zaraz po księgowaniu
    przychodu — patrz docstring tamtego modułu).

    `zrodlo_id` (opcjonalny — `None` dla księgowania bez faktury,
    np. sprzedaż niedokumentowaną fakturą): przekazany do
    `kpir.model.zaksieguj_przychod`, wiąże powstały wpis z konkretną
    `faktura_sprzedazy.id`. Bez tego wpis powstaje OSIEROCONY — JOIN w
    `uslugi.faktury.niezaksiegowane` (po którym bramka
    `rozliczenie.waliduj_gotowosc_wysylki` rozpoznaje fakturę bez
    księgowania) patrzy na `kpir_wpis.zrodlo_typ`/`zrodlo_id`, nie na
    samo istnienie jakiegoś wpisu w danym miesiącu — więc bramka
    odmawiałaby dalej tym samym komunikatem, mimo że właściciel zrobił
    dokładnie to, o co go poproszono. `__main__.py` (`kpir zaksieguj
    przychod --faktura-id N`) podaje ten argument, kiedy odsyła tu z
    bramki."""
    wymagaj_ksiege_podatkowej(cfg)
    # Przychód wpisuje się w roku, w którym zdarzenie nastąpiło: data spoza `rok` to zły wpis, nie kwestia miesiąca.
    if data_zdarzenia.year != rok:
        raise NieprawidloweDaneError(
            f"Przychód z dnia {data_zdarzenia.isoformat()} należy do roku {data_zdarzenia.year}, a podano rok "
            f"{rok}. Wpisz go w KPiR za rok {data_zdarzenia.year}.",
            kod="kpir.data_inny_rok",
        )
    # Przychód należy do miesiąca zdarzenia (art. 14 ust. 1c ustawy o PIT). CLI, okno i strona
    # wołają tę funkcję, więc odmowa tutaj obejmuje każdego klienta. Miesiąc podany ręcznie
    # nie może rozjechać się z datą, a odmowa idzie przed każdą zmianą w bazie.
    if f"{data_zdarzenia:%Y-%m}" != miesiac:
        raise KpirError(
            f"Zdarzenie z {data_zdarzenia.isoformat()} wchodzi do miesiąca {data_zdarzenia:%Y-%m}, "
            f"a podano rok {rok} i miesiąc {miesiac!r}. Przychód należy do miesiąca zdarzenia "
            "(art. 14 ust. 1c ustawy o PIT), a wpisu nie da się przenieść: popraw datę albo miesiąc.",
            kod="kpir.data_poza_miesiacem",
        )
    # Wpis bez faktury niesie dowód w kolumnie 4 KPiR. Odmowa stoi tutaj, a nie w adapterze,
    # żeby każdy wołający (CLI, okno, strona) dostał ją z tą samą treścią.
    if zrodlo_id is None and not (nr_dowodu or "").strip():
        raise NieprawidloweDaneError(
            "Podaj numer dowodu sprzedaży albo fakturę z programu (--faktura-id).", kod="kpir.brak_dowodu"
        )
    wymagaj_przed_zakonczeniem(cfg, conn, data_zdarzenia)
    # Numer KSeF trafia do K_3B JPK_PKPiR, a walidacja XSD odrzuca wtedy cały plik roczny. Program
    # odmawia przed zapisem, bo wpisu z błędnym numerem nie da się poprawić poleceniem.
    if nr_ksef is not None and not WZOR_NUMERU_KSEF.fullmatch(nr_ksef):
        raise NieprawidloweDaneError(
            f"„{nr_ksef}” nie jest numerem KSeF. Numer ma postać NIP-RRRRMMDD-XXXXXX-XXXXXX-XX; "
            "bez poprawnego numeru zostaw --nr-ksef pusty.",
            kod="kpir.nr_ksef",
        )
    # Kwota ma dwa miejsca po przecinku (K_7 w JPK_PKPiR to kwota grosze), a opis i numer dowodu to
    # pola K_6 i K_4 o długości MAKS_OPIS_KPIR. Wpisu z takimi wartościami nie da się poprawić poleceniem,
    # więc odmowa idzie przed zapisem.
    if kwota_netto != kwota_netto.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            f"Kwota {kwota_netto} ma więcej niż dwa miejsca po przecinku. Wpisz kwotę w złotych i groszach, "
            "np. 1234,50.",
            kod="kpir.kwota_dokladnosc",
        )
    for nazwa_pola, tekst in (("opis", opis), ("numer dowodu", nr_dowodu or "")):
        if len(tekst) > kpir_model.MAKS_OPIS_KPIR:
            raise NieprawidloweDaneError(
                f"Pole „{nazwa_pola}” ma {len(tekst)} znaków, a KPiR przyjmuje {kpir_model.MAKS_OPIS_KPIR}. "
                "Skróć je przed zapisem.",
                kod="kpir.dlugosc_pola",
            )
    # NIP kontrahenta jest opcjonalny (raport kasy: brak kontrahenta). Podany musi przejść sumę kontrolną,
    # bo program nie zapisuje cudzego numeru z literówką.
    nip = nip_core.oczysc(nip_kontrahenta)
    if nip and not nip_core.suma_kontrolna_ok(nip):
        raise NieprawidloweDaneError(
            "NIP kontrahenta ma błędną sumę kontrolną (dziesięć cyfr, bez kresek).",
            kod="kpir.nip_kontrahenta",
        )
    with operacja(conn, kontekst), transakcja(conn):
        if zrodlo_id is not None:
            nr_dowodu = _sprawdz_fakture_przychodu(conn, zrodlo_id, nr_dowodu)
        wpis_id = kpir_model.zaksieguj_przychod(
            conn,
            rok=rok,
            miesiac=miesiac,
            data_zdarzenia=data_zdarzenia,
            # Ręczny wpis przychodu przyjmuje NIP kontrahenta krajowego (CLI `--nip`, opcjonalny).
            kraj_kontrahenta="PL",
            nip_kontrahenta=nip,
            nazwa_kontrahenta=nazwa_kontrahenta,
            opis=opis,
            kwota_netto=kwota_netto,
            nip_pracodawcow=nip_pracodawcow,
            nr_ksef=nr_ksef,
            potwierdzono_9a=potwierdzono_9a,
            zrodlo_id=zrodlo_id,
            nr_dowodu=nr_dowodu,
        )
        eksport = eksportuj_po_zmianie(cfg, conn, rok)
    return WynikZaksiegowaniaPrzychodu(
        wpis_id=wpis_id, eksport=eksport, ostrzezenie=_ostrzezenie_terminu_zapisu(miesiac)
    )


def _sprawdz_fakture_przychodu(conn: sqlite3.Connection, faktura_id: int, nr_dowodu: str | None) -> str:
    """Faktura, z którą wiąże się ręczny wpis: istnieje, nie ma jeszcze wpisu przychodu (drugi podwoiłby
    podatek, a wpisu nie da się usunąć) i jest wysłana albo czeka na numer KSeF w trybie offline. Faktura
    odrzucona przez KSeF nie istnieje w KSeF, a robocza jeszcze nie została wysłana, więc jej przychód nie wchodzi.
    Zwraca numer dowodu do kol. 4: podany, a bez niego numer faktury."""
    faktura = conn.execute("SELECT numer, status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if faktura is None:
        raise KpirError(f"Nie ma faktury sprzedaży o id {faktura_id}.", kod="kpir.brak_faktury_sprzedazy")
    if faktura[1] == "odrzucona":
        raise KpirError(
            f"Faktura {faktura[0]} została odrzucona przez KSeF, więc nie istnieje w KSeF i nie wchodzi do KPiR. "
            "Wystaw fakturę zastępującą (`faktury wystaw --zastepuje-fakture-id`) i zaksięguj jej przychód.",
            kod="kpir.faktura_sprzedazy_odrzucona",
        )
    if faktura[1] == "robocza":
        raise KpirError(
            f"Faktura {faktura[0]} jest robocza, jeszcze nie wysłana, więc nie ma numeru KSeF ani przychodu do zaksięgowania. "
            "Wyślij ją do KSeF albo wystaw w trybie offline, a przychód zaksięguje się z tej faktury.",
            kod="kpir.faktura_sprzedazy_robocza",
        )
    wpis = conn.execute(
        "SELECT rok, lp FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? ORDER BY id LIMIT 1",
        (faktura_id,),
    ).fetchone()
    if wpis is not None:
        raise KpirError(
            f"Faktura {faktura[0]} ma już wpis przychodu w KPiR ({wpis[0]}, lp. {wpis[1]}). "
            "Drugi wpis podwoiłby przychód.",
            kod="kpir.faktura_sprzedazy_juz_zaksiegowana",
        )
    return nr_dowodu or str(faktura[0] or "")


def _ostrzezenie_terminu_zapisu(miesiac: str) -> str | None:
    """Zapis przychodu po 20. dniu miesiąca następującego po miesiącu uzyskania to
    tylko ostrzeżenie: wpis zostaje, bo program nie blokuje zapisów, które już są w księdze."""
    return terminarz_model.ostrzezenie_zapisu_przychodu(miesiac, zegar.teraz().date())


@dataclass(frozen=True)
class WynikKorektyVatPoUtracie:
    wpis_id: int
    miesiac: str
    kwota_vat: Decimal
    redukcja: Decimal
    przychod: Decimal
    eksport: list[Path]


def _miesiac_nastepny(okres: str) -> str:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return f"{rok + 1:04d}-01" if miesiac == 12 else f"{rok:04d}-{miesiac + 1:02d}"


def zaksieguj_korekte_vat_po_utracie_i_eksportuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> WynikKorektyVatPoUtracie:
    """Korekta kosztu o VAT po utracie zwolnienia (art. 113 ust. 5 ustawy o VAT,
    objaśnienie 15 do rozporządzenia o KPiR). Wpis idzie do miesiąca NASTĘPUJĄCEGO
    po miesiącu utraty, bo objaśnienie każe ją dokonać po zakończeniu tego miesiąca.
    Kwotę liczy `uslugi.zwolnienie_vat.korekta_kosztow_vat` z tych samych zbiorów co P_48."""
    wymagaj_ksiege_podatkowej(cfg)
    korekta = uslugi_zwolnienie_vat.korekta_kosztow_vat(cfg, conn, rok=rok)
    if korekta is None or korekta.kwota <= Decimal("0"):
        raise NieprawidloweDaneError(
            f"Nie ma czego korygować w {rok}: zwolnienie nie straciło mocy albo żaden zakup "
            "sprzed utraty nie został ustalony do odliczenia.",
            kod="kpir.brak_vat_do_korekty",
        )
    miesiac = _miesiac_nastepny(korekta.miesiac_utraty)
    # Bramka zakończenia działalności stoi przed każdym wpisem, także przed korektą VAT: wpis w miesiącu
    # po zakończeniu nie ma podstawy (pierwszy dzień miesiąca wpisu porównuje się z końcem KPiR).
    wymagaj_przed_zakonczeniem(cfg, conn, date.fromisoformat(f"{miesiac}-01"))
    if conn.execute(
        "SELECT 1 FROM kpir_wpis WHERE miesiac = ? AND zrodlo_typ = 'dowod_wewnetrzny' "
        "AND kol8_opis LIKE 'Korekta kosztu o VAT po utracie zwolnienia%'",
        (miesiac,),
    ).fetchone() is not None:
        raise NieprawidloweDaneError(
            f"Korekta kosztu o VAT za {korekta.miesiac_utraty} jest już w KPiR za {miesiac}. "
            "Drugi wpis podwoiłby korektę.",
            kod="kpir.korekta_vat_juz_zaksiegowana",
        )
    rok_wpisu = int(miesiac[:4])
    opis = (
        "Korekta kosztu o VAT po utracie zwolnienia (art. 113 ust. 5 ustawy o VAT), "
        f"VAT zakupów ustalonych w {korekta.miesiac_utraty}: {formatuj_kwote(korekta.kwota)} zł"
    )
    with operacja(conn, kontekst):
        wynik = kpir_model.zaksieguj_korekte_kosztu_vat(
            conn,
            rok=rok_wpisu,
            miesiac=miesiac,
            data_zdarzenia=date(rok_wpisu, int(miesiac[5:7]), 1),
            kwota_vat=korekta.kwota,
            opis=opis,
        )
        eksport = eksportuj_po_zmianie(cfg, conn, rok_wpisu)
    return WynikKorektyVatPoUtracie(
        wpis_id=wynik.wpis_id,
        miesiac=miesiac,
        kwota_vat=korekta.kwota,
        redukcja=wynik.redukcja,
        przychod=wynik.przychod,
        eksport=eksport,
    )


def _zapisz_obejscie_blokad(
    conn: sqlite3.Connection,
    okres: str,
    *,
    uzasadnienie: str | None,
    obchodzone: tuple[uslugi_rozliczenie.Problem, ...],
) -> None:
    """Ślad w dzienniku: co właściciel pominął, zamykając miesiąc, i
    dlaczego.

    Osobna funkcja, a nie kawałek walidatora, bo walidator
    (`uslugi.rozliczenie.waliduj_gotowosc_miesiaca`) jest CICHY — czyta
    stan i nic nie zapisuje, dzięki czemu ekran może go zawołać, żeby
    wyszarzyć przycisk, bez mutowania bazy od patrzenia. Pisanie należy
    do operacji, nie do sprawdzenia.

    Wołane w tej samej transakcji co pieczęć: albo zamknięcie i notatka
    „wbrew czemu" są w księdze razem, albo nie ma żadnego z nich.

    W `dane_po` idzie `kod` obok `opis`, bo zdanie dla człowieka wolno
    kiedyś przeredagować, a wpis w dzienniku ma świadczyć przez pięć lat
    i musi zostać rozpoznawalny maszynowo."""
    dziennik.zapisz(
        conn,
        operacja="zamkniecie_miesiaca.mimo_ostrzezen",
        encja="zamkniecie_miesiaca",
        dane_po={
            "okres": okres,
            "uzasadnienie": uzasadnienie,
            "pominiete_blokady": [
                {"kod": p.kod, "opis": p.opis} for p in obchodzone
            ],
        },
    )


def koniec_dzialalnosci_w_roku(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> date | None:
    """Dzień zakończenia działalności, gdy wypada w roku `rok`: z configu albo wpisu przekształcenia, najwcześniejszy
    taki dzień. `None`, gdy działalność nie kończy się w tym roku. Jedno źródło dla zamknięcia roku, kompletności
    dokumentów i remanentu końcowego, więc ekran i usługa nie liczą końca każdy po swojemu."""
    return min((d for d in dni_spisow_zakonczenia(cfg, conn) if d.year == rok), default=None)


def koniec_roku_podatkowego(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> date:
    """Ostatni dzień, po którym rok `rok` wolno zamknąć: dzień zakończenia działalności w tym roku, a w pozostałych
    latach 31.12. Rok zamyka się dopiero PO tym dniu (granica jest w `powod_trwania_roku`)."""
    koniec = koniec_dzialalnosci_w_roku(cfg, conn, rok)
    return date(rok, 12, 31) if koniec is None else koniec


def zamknij_miesiac_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    mimo_ostrzezen: bool = False,
    uzasadnienie: str | None = None,
) -> list[Path]:
    """Zamknięcie miesiąca — jedyna droga, którą wolno je robić z CLI i
    z okna.

    Bramka (`uslugi.rozliczenie.waliduj_gotowosc_miesiaca`) siedzi TUTAJ,
    a nie w `kpir.zamkniecie.zamknij_miesiac`, bo jej warunki czytają
    `dokument` i `proba_wysylki_ksef`, a pakietowi `kpir` nie wolno
    zależeć od `ksef` ani od `dokumenty` (kierunek zależności modułów).
    Sprawdzenie i zamknięcie są jednak w JEDNEJ transakcji:
    między nimi równoległy pisarz mógłby otworzyć próbę wysyłki i pieczęć
    opisywałaby miesiąc, o którym program już nie wie wszystkiego.

    Własna bramka tego modułu (`odmow_gdy_niepewny`), obok tamtej i
    częściowo z nią zbieżna, dawałaby dwa różne komunikaty na ten sam
    stan i furtkę osiągalną tylko wtedy, gdy druga brama zdążyła
    pierwsza. Dlatego jest jedna brama, a furtka i ślad w dzienniku są w niej."""
    wymagaj_ksiege_podatkowej(cfg)
    kpir_model.wymagaj_format_miesiaca(okres)
    with operacja(conn, kontekst), transakcja(conn):
        obchodzone = uslugi_rozliczenie.waliduj_gotowosc_miesiaca(
            cfg, conn, okres, mimo_ostrzezen=mimo_ostrzezen, uzasadnienie=uzasadnienie
        )
        if obchodzone:
            # Ślad idzie do dziennika PRZED zamknięciem i w tej samej
            # transakcji: albo zamknięcie i notatka „wbrew czemu" są w
            # księdze razem, albo nie ma żadnego z nich.
            _zapisz_obejscie_blokad(
                conn, okres, uzasadnienie=uzasadnienie, obchodzone=obchodzone
            )
        kpir_zamkniecie.zamknij_miesiac(conn, okres)
        return eksportuj_po_zmianie(cfg, conn, int(okres[:4]))


@dataclass(frozen=True)
class WynikOtwarciaMiesiaca:
    """Wynik otwarcia miesiąca: zapisane eksporty i zdania ostrzeżeń dla użytkownika (okno, strona i CLI pokazują je tak samo)."""

    pliki: list[Path]
    ostrzezenia: tuple[str, ...]


def otworz_miesiac_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    powod: str,
    kontekst: Kontekst,
) -> WynikOtwarciaMiesiaca:
    """Otwarcie zamkniętego miesiąca KPiR, jedyna droga do tego z CLI, okna i strony.

    Otwarcie dopuszcza spóźnioną fakturę albo zapłatę z tego miesiąca. Zamknięcie roku zostaje nienaruszone:
    `kpir.zamkniecie.otworz_miesiac` odmawia, gdy rok jest zamknięty. Bramka KPiR jest tu wprost, jak przy
    zamknięciu, a eksporty idą po zmianie tak samo. Gdy JPK_V7M za ten miesiąc jest złożony, otwarcie
    rejestru VAT tego miesiąca wymaga korekty JPK, o czym mowi zdanie w `ostrzezenia`."""
    wymagaj_ksiege_podatkowej(cfg)
    kpir_model.wymagaj_format_miesiaca(okres)
    with operacja(conn, kontekst), transakcja(conn):
        kpir_zamkniecie.otworz_miesiac(conn, okres, powod)
        ostrzezenia: list[str] = []
        if uslugi_rozliczenie.jpk_v7m_zlozony(conn, okres):
            ostrzezenia.append(
                f"JPK_V7M za {okres} jest już złożony: otwarcie miesiąca otworzy też rejestr VAT tego miesiąca, "
                "więc po dopisaniu wpisów trzeba złożyć korektę JPK_V7M za ten okres."
            )
        return WynikOtwarciaMiesiaca(
            pliki=eksportuj_po_zmianie(cfg, conn, int(okres[:4])),
            ostrzezenia=tuple(ostrzezenia),
        )


@dataclass(frozen=True)
class WynikOdpisu:
    kpir_wpis_id: int
    eksport: list[Path]


def zaksieguj_odpis_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    miesiac: str,
    *,
    kontekst: Kontekst,
) -> WynikOdpisu:
    """Księgowanie odpisu amortyzacyjnego z eksportem audytowym.

    Odpis amortyzacyjny jest wpisem w księdze, więc idzie przez `uslugi`,
    podlega inwariantowi eksportu i blokadzie zamkniętego miesiąca.
    `kpir.srodki_trwale.zaksieguj_odpis` sam zapisuje wpis do
    `kpir_wpis` BEZ eksportu audytowego; wołany wprost byłby jedyną
    mutacją księgi omijającą `uslugi.eksport.eksportuj_po_zmianie`.
    Ta funkcja jest JEDYNYM
    sposobem księgowania odpisu z GUI (i, docelowo, z CLI) — analogicznie
    do `zaksieguj_zakup_i_eksportuj` i `zaksieguj_przychod_i_eksportuj`
    wyżej. Blokada zamkniętego miesiąca (`KpirError`, kod `kpir.miesiac_zamkniety`)
    i wymóg remanentu (`kpir.remanent_wymagany`) są już
    wymuszone WEWNĄTRZ `srodki_trwale.zaksieguj_odpis` — ta funkcja
    dokłada wyłącznie brakujący eksport."""
    wymagaj_ksiege_podatkowej(cfg)
    wymagaj_przed_zakonczeniem(cfg, conn, _pierwszy_dzien(miesiac))
    _wymagaj_nie_przyszlego_odpisu(miesiac)
    with operacja(conn, kontekst):
        wpis_id = kpir_srodki_trwale.zaksieguj_odpis(conn, srodek_trwaly_id, miesiac)
        eksport = eksportuj_po_zmianie(cfg, conn, int(miesiac[:4]))
        return WynikOdpisu(kpir_wpis_id=wpis_id, eksport=eksport)


def _pierwszy_dzien(miesiac: str) -> date:
    return date.fromisoformat(f"{miesiac}-01")


def _wymagaj_nie_przyszlego_odpisu(miesiac: str) -> None:
    """Odpis księguje się za miesiąc miniony albo bieżący. Odpis za przyszły miesiąc wchodzi do KPiR przed
    czasem, a zbycie składnika przed tym miesiącem odmawia go potem na zawsze (art. 22h ust. 1 pkt 1)."""
    zdanie = kpir_srodki_trwale.komunikat_odpisu_przyszlego_miesiaca(miesiac, zegar.teraz().strftime("%Y-%m"))
    if zdanie is not None:
        raise KpirError(zdanie, kod="kpir.odpis_przyszly_miesiac")


def stornuj_odpis_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    miesiac: str,
    *,
    kontekst: Kontekst,
) -> WynikOdpisu:
    """Storno odpisu KPiR za `miesiac` z eksportem audytowym. Bramki daty zakończenia tu nie ma: storno tylko
    zdejmuje wpis, którego w księdze już być nie powinno (odpis za miesiąc po zakończeniu), a blokadę
    zamkniętego miesiąca i zapis storna robi `kpir.srodki_trwale.stornuj_odpis`. Bez storna odpis wprowadzony
    za przyszły miesiąc blokuje zbycie składnika na zawsze."""
    wymagaj_ksiege_podatkowej(cfg)
    with operacja(conn, kontekst):
        wpis_id = kpir_srodki_trwale.stornuj_odpis(conn, srodek_trwaly_id, miesiac)
        eksport = eksportuj_po_zmianie(cfg, conn, int(miesiac[:4]))
        return WynikOdpisu(kpir_wpis_id=wpis_id, eksport=eksport)


@dataclass(frozen=True)
class WynikZbyciaSkladnika:
    zbycie: kpir_srodki_trwale.WynikZbycia
    eksport: list[Path]


def zmien_stawke_roku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    rok: int,
    stawka: Decimal,
    podstawa: str | None = None,
    dzis: date | None = None,
) -> None:
    """Zmiana stawki amortyzacyjnej składnika na rok podatkowy (art. 22i ust. 9 PIT,
    art. 16i ust. 9 CIT): nowa stawka obowiązuje odpisy całego `rok`.

    Tor wybiera forma prawna (`prowadzi_ksiegi_handlowe`), a nie wołający:

    * KPiR: termin to zeznanie PIT-36L albo PIT-36 za `rok` (30 kwietnia roku następnego,
      przesunięty na dzień roboczy); odpisy już zaksięgowane w KPiR za ten rok blokują
      zmianę, bo program nie ma korekty odpisów.
    * księgi rachunkowe: termin to CIT-8 liczony od końca jedynego okresu obrotowego za
      `rok`; odpisy bilansowe nie zależą od stawki podatkowej, więc nie blokują.

    `podstawa` to przypadek podwyższenia z art. 22i ust. 2 (klucz z
    `podatki.amortyzacja_stawki.PODSTAWY_PODWYZSZENIA`); przy obniżeniu `None`.
    `dzis` to dzień, na który liczy się termin; bez niego dzisiejszy.
    """
    # Lokalne importy: `ksiegi_dokumenty` ciągnie faktury, a `skrzynka` — kalendarz;
    # oba wchodzą w łańcuch importów, który tu by się zapętlił.
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
    from eliczydlo.uslugi.skrzynka import _termin_cit8

    dzien = dzis if dzis is not None else date.today()
    # Odczyt odpisów i zapis stawki idą jednym blokiem: zapis `usun_zmiane`/`zapisz_zmiane` nie może zostać
    # półzapisany, gdy którykolwiek krok padnie.
    with operacja(conn, kontekst), transakcja(conn):
        conn.row_factory = sqlite3.Row
        srodek = conn.execute(
            "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
        ).fetchone()
        if srodek is None:
            raise NieprawidloweDaneError(
                f"Brak składnika majątku id={srodek_trwaly_id}.", kod="kpir.srodek_nieznany"
            )
        if srodek["data_zbycia"] is not None:
            raise PodatkiError(
                "Składnik jest już zbyty. Stawki nie zmienia się po zbyciu.",
                kod="podatki.zmiana_stawki_zbyty",
            )
        if srodek["rodzaj_skladnika"] == "wnip":
            raise PodatkiError(
                "Stawka WNiP wynika z art. 22m, a nie z Wykazu stawek; zmiana na rok jej nie dotyczy.",
                kod="podatki.zmiana_stawki_wnip",
            )
        if srodek["metoda_amortyzacji"] != "liniowa":
            raise PodatkiError(
                "Zmiana stawki na rok dotyczy amortyzacji liniowej (art. 22i ust. 9). "
                f"Składnik ma metodę „{srodek['metoda_amortyzacji']}”.",
                kod="podatki.zmiana_stawki_metoda",
            )

        amortyzacja_stawki.sprawdz_rok(rok)
        w_ksiegach = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
        if w_ksiegach:
            koniec_okresu = _koniec_okresu_obrotowego(conn, rok)
            termin = _termin_cit8(koniec_okresu)
        else:
            termin = terminarz_model.przesun_na_dzien_roboczy(date(rok + 1, 4, 30))
            warunki_zlozenia = (zlozenia_model.WARUNEK_PIT36L, zlozenia_model.WARUNEK_PIT36)

        if dzien > termin:
            raise PodatkiError(
                f"Stawkę za {rok} rok można zmienić najpóźniej do {termin.isoformat()}, "
                "czyli do upływu terminu zeznania za ten rok. Po tym terminie zmiana "
                "nie jest możliwa.",
                kod="podatki.zmiana_stawki_po_terminie",
            )
        if w_ksiegach:
            zlozone = _cit8_zlozony_za_okres_konczacy_sie_w(conn, rok)
        else:
            zlozone = any(zlozenia_model.zlozono_warunkiem(conn, w, str(rok)) for w in warunki_zlozenia)
        if zlozone:
            raise PodatkiError(
                f"Zeznanie za {rok} rok jest już złożone. Zmiana stawki zmieniłaby złożone "
                "liczby, więc potrzebna jest korekta zeznania, a nie zmiana stawki.",
                kod="podatki.zmiana_stawki_zlozone_zeznanie",
            )

        kst = srodek["kst"]
        stawka_skladnika = Decimal(srodek["stawka_amortyzacji_roczna"])
        stawka_wykazu = kst_slownik.stawka_do_zmiany_na_rok(kst, stawka_skladnika, date(rok, 1, 1))
        wiersz_roku = (
            conn.execute(
                "SELECT 1 FROM srodek_stawka_roku WHERE srodek_trwaly_id = ? AND rok = ?",
                (srodek_trwaly_id, rok),
            ).fetchone()
            is not None
        )
        amortyzacja_stawki.sprawdz_zmiane(
            rok=rok,
            stawka=stawka,
            podstawa=podstawa,
            stawka_wykazu=stawka_wykazu,
            stawka_skladnika=stawka_skladnika,
            grupa_kst=kst_slownik.symbol_wykazu(kst)[:1],
            wiersz_roku=wiersz_roku,
            rodzaj_stawki=srodek["rodzaj_stawki"],
        )

        if not w_ksiegach:
            zaksiegowane = conn.execute(
                "SELECT COUNT(*) FROM odpis_amortyzacyjny "
                "WHERE srodek_trwaly_id = ? AND miesiac LIKE ? AND kpir_wpis_id IS NOT NULL",
                (srodek_trwaly_id, f"{rok}-%"),
            ).fetchone()[0]
            if zaksiegowane:
                raise KpirError(
                    f"Za {rok} rok są już zaksięgowane odpisy tego składnika w KPiR. Program "
                    "nie ma korekty odpisów, więc stawkę za ten rok zmienia się przed pierwszym "
                    "odpisem.",
                    kod="kpir.zmiana_stawki_odpisy_zaksiegowane",
                )

        if stawka == stawka_skladnika:
            amortyzacja_stawki.usun_zmiane(conn, srodek_trwaly_id=srodek_trwaly_id, rok=rok)
        else:
            amortyzacja_stawki.zapisz_zmiane(
                conn,
                srodek_trwaly_id=srodek_trwaly_id,
                rok=rok,
                stawka=stawka,
                podstawa=podstawa,
            )


def _cit8_zlozony_za_okres_konczacy_sie_w(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy złożono CIT-8 za okres obrotowy kończący się w `rok`.

    Złożenie liczy się przypisane do okresu (`okresy_zlozone`), a nie po roku zapisu w rejestrze. Rok zapisu to rok
    początku okresu: okres 1.07.2025–30.06.2026 ma CIT-8 zapisany pod „2025”, więc szukanie po `str(2026)` go nie widzi.
    Import w ciele: `skrzynka` sama importuje ten moduł."""
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    okres = next(o for o in ksiegi_model.okresy(conn) if o.data_do.year == rok)
    return okres.id in uslugi_skrzynka.okresy_zlozone(conn, zlozenia_model.WARUNEK_CIT8)


def _koniec_okresu_obrotowego(conn: sqlite3.Connection, rok: int) -> date:
    """Koniec jedynego okresu obrotowego, który kończy się w `rok`. Bez takiego okresu
    program nie zna terminu CIT-8, więc odmawia zamiast zgadywać datę."""
    wiersze = conn.execute(
        "SELECT data_do FROM okres_obrotowy WHERE substr(data_do, 1, 4) = ?", (str(rok),)
    ).fetchall()
    if len(wiersze) != 1:
        raise PodatkiError(
            f"Za {rok} rok program ma {len(wiersze)} okresów obrotowych kończących się w "
            "tym roku, a termin CIT-8 liczy się od jednego. Zmiana stawki wymaga jednego okresu.",
            kod="podatki.zmiana_stawki_brak_okresu",
        )
    return date.fromisoformat(str(wiersze[0][0]))


def zbadz_skladnik_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    *,
    kontekst: Kontekst,
    data_zbycia: date,
    przyczyna: str,
    dokument: str,
    przychod: Decimal = Decimal("0"),
    przychod_z_kpir_wpisu_id: int | None = None,
    powod_innego: str | None = None,
    ubezpieczony_dobrowolnie: bool | None = None,
) -> WynikZbyciaSkladnika:
    """Zbycie składnika majątku razem z eksportem audytowym — ten sam
    wzorzec co `zaksieguj_odpis_i_eksportuj` wyżej. Zbycie dopisuje wiersz
    do księgi, więc nie wolno mu ominąć eksportu."""
    wymagaj_ksiege_podatkowej(cfg)
    wymagaj_przed_zakonczeniem(cfg, conn, data_zbycia)
    with operacja(conn, kontekst):
        wynik = kpir_srodki_trwale.zbadz_skladnik(
            conn,
            srodek_trwaly_id,
            data_zbycia=data_zbycia,
            przyczyna=przyczyna,
            dokument=dokument,
            przychod=przychod,
            przychod_z_kpir_wpisu_id=przychod_z_kpir_wpisu_id,
            powod_innego=powod_innego,
            ubezpieczony_dobrowolnie=ubezpieczony_dobrowolnie,
        )
        eksport = eksportuj_po_zmianie(cfg, conn, data_zbycia.year)
        return WynikZbyciaSkladnika(zbycie=wynik, eksport=eksport)


@dataclass(frozen=True)
class WynikRemanentuKoncowego:
    remanent_id: int
    eksport: list[Path]
    #: — zgodność remanentu POCZĄTKOWEGO roku `rok + 1` (jeśli już
    #: zapisany — rzadkie, ale dozwolone) z wartością zapisaną tu przed
    #: chwilą. `stan == 'brak_danych'` jest tu normalnym, oczekiwanym
    #: wynikiem: rok następny zwykle jeszcze nie ma swojego remanentu
    #: początkowego w chwili zamykania roku bieżącego.
    ciaglosc: kpir_model.CiaglaoscRemanentow


def _dzis() -> date:
    """Dzisiejsza data dla blokady remanentu końcowego i bramy roku. Osobna funkcja, żeby testy ustawiały zegar tak
    jak `ksiegi._dzis`."""
    return zegar.teraz().date()


def blokada_remanentu_koncowego(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> str:
    """Zdanie, dlaczego remanentu końcowego roku `rok` nie da się teraz zapisać na 31.12, albo "" gdy się da.

    Ten sam tekst czyta ekran Zamknięcia, żeby przycisk gasł z powodem przed kliknięciem; domena odmawia tego samego."""
    dzis = _dzis()
    if date(rok, 12, 31) > dzis:
        return (
            f"Remanent końcowy na 31.12.{rok} zapisze się dopiero po tym dniu, a dziś jest {dzis.isoformat()}."
        )
    return kpir_zamkniecie_roku.odmowa_remanentu_koncowego_na_31_12(
        rok, dni_spisow_zakonczenia(cfg, conn)
    ) or ""


def dni_spisow_zakonczenia(cfg: Konfiguracja, conn: sqlite3.Connection) -> frozenset[date]:
    """Dni, na które spis z natury idzie drogą spisu zakończenia: koniec działalności z configu
    i wpis przekształcenia. Na te dni remanent roczny odmawia przed zapisem."""
    dni: set[date] = set()
    if cfg.data_zakonczenia is not None:
        dni.add(cfg.data_zakonczenia)
    wpis = podatki_cit.wpis_przeksztalcenia(conn)
    if wpis is not None:
        dni.add(wpis)
    return frozenset(dni)


def zapisz_remanent_koncowy_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    data_spisu: date,
    wartosc: Decimal,
    sciezka_dokumentu: str | None = None,
    # — patrz `zapisz_remanent_i_eksportuj` wyżej dla pełnego
    # wyjaśnienia `None`/odmowy na punkcie wejścia.
    pozycje: list[kpir_model.PozycjaRemanentu] | None = None,
    ze_spisu_zakonczenia: bool = False,
) -> WynikRemanentuKoncowego:
    """Remanent końcowy na 31.12 + eksport audytowy.

    Remanent końcowy jest daną księgową — koryguje dochód roczny (art. 24
    ust. 2 ustawy o PIT) — więc jego zapis podlega temu samemu
    inwariantowi co każda inna mutacja księgi: po nim powstaje eksport.

    `ze_spisu_zakonczenia` to droga spisu z natury na dzień zakończenia albo przekształcenia JDG
    (`dzialalnosc spis`, `przeksztalcenie spis`). Bez niej remanent roczny na dzień zakończenia jest
    odmową (patrz `kpir.zamkniecie_roku.zapisz_remanent_koncowy`)."""
    wymagaj_ksiege_podatkowej(cfg)
    from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku

    with operacja(conn, kontekst):
        remanent_id = kpir_zamkniecie_roku.zapisz_remanent_koncowy(
            conn,
            rok=rok,
            data_spisu=data_spisu,
            wartosc=wartosc,
            sciezka_dokumentu=sciezka_dokumentu,
            pierwszy_rok_dzialalnosci=cfg.data_rozpoczecia.year,
            pozycje=pozycje,
            dni_spisu_zakonczenia=dni_spisow_zakonczenia(cfg, conn),
            ze_spisu_zakonczenia=ze_spisu_zakonczenia,
            dzis=_dzis(),
        )
        # Jw. `zapisz_remanent_i_eksportuj` — czysty odczyt, ślad (jeśli
        # jest) zostawiony już wewnątrz `zapisz_remanent_koncowy`.
        ciaglosc = kpir_model.sprawdz_ciaglosc_remanentow(
            conn, rok + 1, pierwszy_rok_dzialalnosci=cfg.data_rozpoczecia.year
        )
        return WynikRemanentuKoncowego(
            remanent_id=remanent_id,
            eksport=eksportuj_po_zmianie(cfg, conn, rok),
            ciaglosc=ciaglosc,
        )


def zapisz_remanent_miesieczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    miesiac: str,
    wartosc: Decimal,
) -> int:
    """Remanent na koniec miesiąca RRRR-MM (art. 44 ust. 2 ustawy o PIT). Jedyna droga zapisu dla CLI,
    okna i strony: reguły i odmowy są w `kpir.remanent_miesieczny.zapisz_remanent_miesieczny`."""
    wymagaj_ksiege_podatkowej(cfg)
    from eliczydlo.kpir import remanent_miesieczny as kpir_remanent_miesieczny

    with operacja(conn, kontekst):
        remanent_id = kpir_remanent_miesieczny.zapisz_remanent_miesieczny(
            conn, miesiac=miesiac, wartosc=wartosc
        )
        # `remanenty.csv` niesie spis miesięczny, więc po każdej zmianie idzie jego odświeżenie (inwariant eksportu).
        eksportuj_po_zmianie(cfg, conn, int(miesiac[:4]))
        return remanent_id


def wycofaj_remanent_miesieczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    miesiac: str,
) -> Decimal:
    """Wycofanie błędnie zapisanego remanentu miesięcznego (art. 44 ust. 2 PIT). Jedyna droga dla CLI,
    okna i strony: reguły, odmowy i ślad w dzienniku są w `kpir.remanent_miesieczny.wycofaj_remanent_miesieczny`."""
    wymagaj_ksiege_podatkowej(cfg)
    from eliczydlo.kpir import remanent_miesieczny as kpir_remanent_miesieczny

    with operacja(conn, kontekst):
        wartosc = kpir_remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac=miesiac)
        eksportuj_po_zmianie(cfg, conn, int(miesiac[:4]))
        return wartosc


def zapisane_remanenty_miesieczne(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> list[tuple[str, Decimal]]:
    """Zapisane remanenty miesięczne roku jako `(miesiąc, wartość)`. Czysty odczyt, ale tylko dla toru KPiR:
    zapis i wycofanie stoją pod tą samą bramą, więc odczyt jej nie omija. Wartość idzie jako `Decimal`,
    bo adapter ekranu i strony nie ma czym jej przeliczyć (`klienci` nie importuje `decimal`)."""
    wymagaj_ksiege_podatkowej(cfg)
    from eliczydlo.kpir import remanent_miesieczny as kpir_remanent_miesieczny

    return [
        (miesiac, Decimal(wartosc))
        for miesiac, wartosc in kpir_remanent_miesieczny.zapisane_miesiace(conn, rok)
    ]


def sprawdz_ciaglosc_remanentow(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> kpir_model.CiaglaoscRemanentow:
    """Brama do `kpir.model.sprawdz_ciaglosc_remanentow` — czysty
    odczyt, bezpieczny do wołania wielokrotnie (np. przy każdym
    odświeżeniu ekranu, bez zostawiania śladu w dzienniku za każdym
    razem). Jedyna różnica względem wołania modułu domenowego wprost:
    ta funkcja zna `cfg.data_rozpoczecia.year`, więc wołający (CLI,
    przyszłe GUI) nie musi go sam wyliczać."""
    return kpir_model.sprawdz_ciaglosc_remanentow(
        conn, rok, pierwszy_rok_dzialalnosci=cfg.data_rozpoczecia.year
    )


@dataclass(frozen=True)
class WynikZamknieciaRokuIEksportu:
    rok: int
    dochod_roczny: Decimal
    suma_kontrolna: str
    remanent_poczatkowy: Decimal
    remanent_koncowy: Decimal
    eksport: list[Path]


def powod_trwania_roku(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, dzis: date | None = None) -> str:
    """Zdanie z powodem, że rok `rok` jeszcze trwa, albo pusty napis, gdy zamknięcie roku wolno.

    Rok zamyka się dopiero PO dniu końca: 31.12, a gdy działalność kończy się w tym roku, po dniu zakończenia
    (wtedy remanent końcowy jest na ten dzień). Zdanie podaje dzień końca i pierwszy dzień, od którego wolno
    zamknąć rok. Ten sam predykat czyta strona i okno (`uslugi.podatki._brama_rozliczenia_rocznego`, `klienci.polecenia.pobierz_gotowosc_roku`),
    a `zamknij_rok_i_eksportuj` odmawia nim przed pieczęcią, więc żaden klient nie zgaduje."""
    dzien = dzis if dzis is not None else _dzis()
    # Granica jest jedna: rok wolno zamknąć dopiero PO dniu końca, także w dniu zakończenia działalności.
    koniec = koniec_roku_podatkowego(cfg, conn, rok)
    if dzien > koniec:
        return ""
    return (
        f"Rok {rok} jeszcze trwa (dziś {dzien:%d.%m.%Y}): trwa do {koniec:%d.%m.%Y} włącznie, więc zamknąć go "
        f"można najwcześniej od {koniec + timedelta(days=1):%d.%m.%Y}. Rozliczenie roczne i zamknięcie roku "
        "przygotowuje się po jego zakończeniu — wcześniej byłoby liczbą wyglądającą na wynik, a nim "
        "niebędącą. Wyjątek to działalność zakończona w tym roku."
    )


def zamknij_rok_i_eksportuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> WynikZamknieciaRokuIEksportu:
    """Zamknięcie roku + eksport audytowy księgi
    ORAZ `dane/eksport/zamkniecia-roczne.csv`.

    Osobny plik od `zamkniecia.csv` (zamknięcia miesięczne, eksportowane
    przez `kpir.eksport.eksportuj_wszystko`) — inna tabela, inne kolumny,
    inny rytm powstawania. Eksporty mają pokrywać
    **wszystkie** tabele, bo to one, a nie baza, są prawdą odtworzeniową.

    Bramka `uslugi.rozliczenie.waliduj_gotowosc_roku` siedzi TUTAJ z tego
    samego powodu, co miesięczna: czyta `proba_wysylki_ksef` i `dokument`,
    a pakietowi `kpir` nie wolno od nich zależeć.
    `kpir.zamkniecie_roku.waliduj_kompletnosc_roku` sprawdza co innego —
    że niczego NIE BRAKUJE (remanenty, zamknięte miesiące). Ta pyta, czy
    to, co jest, jest pewne. Bez niej próba wysyłki otwarta
    PO zamknięciu miesiąca przechodziłaby przez zamknięcie roku bez słowa,
    bo miesięcznej bramki nikt już wtedy nie woła."""
    wymagaj_ksiege_podatkowej(cfg)
    from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku

    with operacja(conn, kontekst):
        powod = powod_trwania_roku(cfg, conn, rok)
        if powod:
            raise KpirError(powod, kod="kpir.rok_trwa")
        with transakcja(conn):
            uslugi_rozliczenie.waliduj_gotowosc_roku(cfg, conn, rok)
            wynik = kpir_zamkniecie_roku.zamknij_rok(conn, rok)
        eksport = eksportuj_po_zmianie(cfg, conn, rok)
        eksport.append(
            kpir_zamkniecie_roku.eksportuj_zamkniecie_roku(
                conn, cfg.sciezka("eksport") / "zamkniecia-roczne.csv"
            )
        )
        return WynikZamknieciaRokuIEksportu(
            rok=wynik.rok,
            dochod_roczny=wynik.dochod_roczny,
            suma_kontrolna=wynik.suma_kontrolna,
            remanent_poczatkowy=wynik.remanent_poczatkowy,
            remanent_koncowy=wynik.remanent_koncowy,
            eksport=eksport,
        )


@dataclass(frozen=True)
class WynikPrzyjeciaSrodkaTrwalego:
    srodek_trwaly_id: int
    eksport: list[Path]


def wartosc_zakupu_jako_srodka(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal:
    """Minimalna wartość początkowa środka z tej faktury: netto plus VAT
    nieodliczony (art. 22g ust. 3 PIT), liczony z rejestru VAT tak samo jak
    skrzynka. Wartość środka może być wyższa (koszty dodatkowe, art. 22g ust. 1),
    niższa nie. Obliczenie i odmowa są w `kpir.srodki_trwale`."""
    return kpir_srodki_trwale.wartosc_zakupu_jako_srodka(conn, faktura_zakupu_id)


def _kurs_euro_jednorazowego(rok: int) -> Decimal:
    """Kurs euro z art. 22k ust. 12: średni kurs NBP z pierwszego dnia roboczego października roku
    poprzedzającego rok przyjęcia. Brak kursu (sieć, dzień jeszcze nieogłoszony) odmawia."""
    dzien = podatki_cit.pierwszy_dzien_roboczy(date(rok - 1, 10, 1))
    wynik = kursy_nbp.kurs_dnia("EUR", dzien)
    if wynik.blad is not None or wynik.kurs is None:
        raise KpirError(
            f"Nie można pobrać kursu euro z NBP potrzebnego do limitu jednorazowego odpisu: "
            f"{wynik.blad or 'NBP nie podał kursu'}. Odpis odmawiany, ponowienie po odzyskaniu kursu.",
            kod="kpir.limit_euro_brak_kursu",
        )
    return wynik.kurs


def _odmow_odpisow_przed_programem_dla_spolki(
    cfg: Konfiguracja, odpisy: Decimal | None, do: str | None
) -> None:
    """Spółka z o.o. ma amortyzację w księdze CIT, a nie w KPiR, więc odpisów sprzed programu nie przyjmuje. Odmowa
    przed zapisem, tym samym predykatem co przy kategorii samochodu (`prowadzi_ksiegi_handlowe`)."""
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    if (odpisy is not None or do is not None) and uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        raise NieprawidloweDaneError(
            "Odpisów sprzed programu nie podaje się dla spółki z o.o.: jej amortyzację liczy księga podatkowa "
            "(CIT), a KPiR tego składnika nie planuje.",
            kod="kpir.odpisy_przed_nie_dla_spolki",
        )


def przyjmij_srodek_trwaly_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    kst: str,
    data_przyjecia: date,
    wartosc_poczatkowa: Decimal,
    stawka_amortyzacji_roczna: Decimal | None = None,
    rodzaj_skladnika: str | None = None,
    data_nabycia: date | None = None,
    sposob_nabycia: str | None = None,
    dokument_przyjecia: str | None = None,
    faktura_zakupu_id: int | None = None,
    metoda: str = "liniowa",
    kategoria_samochodu: str | None = None,
    uzywany: bool = False,
    uprawnienie_jednorazowe: bool = False,
    rodzaj_wnip: str | None = None,
    rodzaj_stawki: str | None = None,
    potwierdzam_niemieszkalny: bool = False,
    potwierdzam_placowke: bool = False,
    odpisy_przed_programem: Decimal | None = None,
    odpisy_przed_programem_do: str | None = None,
    odpisy_przed_programem_zaliczone: Decimal | None = None,
) -> WynikPrzyjeciaSrodkaTrwalego:
    """Przyjęcie środka trwałego do ewidencji + eksport audytowy.

    Samo przyjęcie NIE jest wpisem w księdze (do KPiR trafiają dopiero
    odpisy — `zaksieguj_odpis_i_eksportuj`), ale JEST mutacją, która
    zmienia zawartość eksportu: `kpir.eksport.eksportuj_srodki_trwale`
    zapisuje `srodki-trwale.csv` do katalogu commitowanego w gicie. Bez
    tego wywołania plik zostawał nieaktualny aż do najbliższego
    księgowania — ewidencja w bazie rozjeżdżała się ze śladem na dysku.

    BEZ bramy `wymagaj_ksiege_podatkowej`: ewidencja środków
    trwałych jest JEDNA dla obu form prawnych i spółka wprowadza do niej
    majątek dokładnie tą drogą, żeby mieć co amortyzować bilansowo — to
    samo mówi wyjątek `__main__._SRODEK_TRWALY_POZA_BRAMA` i domyślne
    `OBIE_KSIEGI` pozycji `Środki trwałe` w nawigacji okna. Granica
    biegnie WEWNĄTRZ tej grupy: bramę mają `zaksieguj_odpis_i_eksportuj`
    i `zbadz_skladnik_i_eksportuj`, bo one KSIĘGUJĄ w KPiR.
    """
    _odmow_odpisow_przed_programem_dla_spolki(cfg, odpisy_przed_programem, odpisy_przed_programem_do)
    if (
        cfg.forma_prawna != "sp_zoo"
        and kategoria_samochodu is None
        and kst_slownik.jest_samochod_osobowy(kst, None)
    ):
        # Bez kategorii przy wartości powyżej limitu przyjęcie odmawia, żeby nowy wpis nie wszedł do ewidencji
        # bez podstawy odpisu. Spółka z o.o. podaje zamiast kategorii napęd i emisję (`ksiegi amortyzacja samochod`).
        kpir_srodki_trwale.wymagaj_kategorii_samochodu(
            nazwa, wartosc_poczatkowa, data_przyjecia, data_przyjecia, srodek_trwaly_id=None
        )
    if faktura_zakupu_id is not None:
        # Środek z faktury KSeF w kwarantannie nie powstaje: od przyjęcia idą odpisy do KPiR.
        wymagaj_xsd_zakupu(conn, faktura_zakupu_id)
        powiazany = conn.execute(
            "SELECT id FROM srodek_trwaly WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if powiazany is not None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} ma już przyjęty środek id={powiazany[0]}. "
                "Jeden zakup to jeden środek.",
                kod="kpir.faktura_juz_przypisana_srodkowi",
            )
        minimum = wartosc_zakupu_jako_srodka(conn, faktura_zakupu_id)
        if wartosc_poczatkowa < minimum:
            raise NieprawidloweDaneError(
                f"Wartość początkowa {wartosc_poczatkowa:.2f} zł jest niższa niż netto plus "
                f"VAT nieodliczony z faktury ({minimum:.2f} zł). Wartość środka nie może być "
                "niższa od wydatku z faktury; wyższa jest dopuszczalna, gdy doszły koszty "
                "dodatkowe (art. 22g ust. 1 ustawy o PIT).",
                kod="kpir.wartosc_srodka_za_niska",
            )
    # Kurs z sieci przed transakcją: nie trzymamy blokady bazy na czas odpowiedzi NBP. Bez potwierdzenia
    # uprawnienia NBP nie jest pytany wcale: odmowę wydaje `_sprawdz_metode`, a nie brak sieci.
    kurs_euro = (
        _kurs_euro_jednorazowego(data_przyjecia.year)
        if metoda == "jednorazowa" and uprawnienie_jednorazowe
        else None
    )
    with operacja(conn, kontekst):
        srodek_id = kpir_srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            nazwa,
            kst,
            data_przyjecia,
            wartosc_poczatkowa,
            stawka_amortyzacji_roczna,
            rodzaj_skladnika=rodzaj_skladnika,
            data_nabycia=data_nabycia,
            sposob_nabycia=sposob_nabycia,
            dokument_przyjecia=dokument_przyjecia,
            faktura_zakupu_id=faktura_zakupu_id,
            metoda=metoda,
            kategoria_samochodu=kategoria_samochodu,
            uzywany=uzywany,
            uprawnienie_jednorazowe=uprawnienie_jednorazowe,
            rodzaj_wnip=rodzaj_wnip,
            rodzaj_stawki=rodzaj_stawki,
            kurs_euro=kurs_euro,
            potwierdzam_niemieszkalny=potwierdzam_niemieszkalny,
            potwierdzam_placowke=potwierdzam_placowke,
            odpisy_przed_programem=odpisy_przed_programem,
            odpisy_przed_programem_do=odpisy_przed_programem_do,
            odpisy_przed_programem_zaliczone=odpisy_przed_programem_zaliczone,
        )
        eksport = eksportuj_po_zmianie(cfg, conn, data_przyjecia.year)
        return WynikPrzyjeciaSrodkaTrwalego(srodek_trwaly_id=srodek_id, eksport=eksport)


def rada_o_odpisach_w_pelnej_kwocie(conn: sqlite3.Connection, srodek_trwaly_id: int, miesiace: tuple[str, ...]) -> str:
    """Jedna rada dla okna, strony i CLI: odpisy za `miesiace` poszły w pełnej kwocie, zanim znana była kategoria
    samochodu. Co zrobić, zależy od miesiąca: otwarty — storno odpisu i ponowny odpis; zamknięty — najpierw otwarcie
    miesiąca; rok zamknięty albo składnik zbyty — storna nie ma, poprawkę robi się poza programem."""
    lista = ", ".join(miesiace)
    zbyty = conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)).fetchone()[0] is not None
    wstep = f"Odpisy za {lista} zaksięgowano w pełnej kwocie, zanim znana była kategoria samochodu."
    if zbyty:
        return f"{wstep} Składnik jest zbyty, więc storno nie przejdzie: poprawkę trzeba zrobić poza programem."
    otwarte: list[str] = []
    zamkniete: list[str] = []
    rok_zamkniety: list[str] = []
    for miesiac in miesiace:
        if kpir_zamkniecie_roku.czy_rok_zamkniety(conn, int(miesiac[:4])):
            rok_zamkniety.append(miesiac)
        elif kpir_model.czy_miesiac_zamkniety(conn, miesiac):
            zamkniete.append(miesiac)
        else:
            otwarte.append(miesiac)
    czesci = [wstep]
    if otwarte:
        czesci.append(
            f"Za {', '.join(otwarte)} miesiąc jest otwarty: stornuj odpis (`srodki-trwale odpis-storno`; w oknie "
            "przycisk „Storno odpisu…”, na stronie formularz „Storno odpisu KPiR”) i zaksięguj go ponownie, "
            "żeby koszt liczył się z limitem."
        )
    if zamkniete:
        czesci.append(
            f"Za {', '.join(zamkniete)} miesiąc jest zamknięty: najpierw go otwórz (`kpir otworz-miesiac --okres RRRR-MM "
            "--powod …`; w oknie przycisk „Otwórz miesiąc…”, na stronie „Otwórz miesiąc”), potem stornuj odpis "
            "(`srodki-trwale odpis-storno`; w oknie „Storno odpisu…”) i zaksięguj go ponownie."
        )
    if rok_zamkniety:
        czesci.append(
            f"Za {', '.join(rok_zamkniety)} rok jest zamknięty: storno nie przejdzie, poprawkę trzeba zrobić poza programem."
        )
    return " ".join(czesci)


def uzupelnij_dane_jpk_st_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    rok_eksportu: int,
    rodzaj_skladnika: str | None = None,
    data_nabycia: date | None = None,
    sposob_nabycia: str | None = None,
    dokument_przyjecia: str | None = None,
    wydatki_nabycia: Decimal | None = None,
    kategoria_samochodu: str | None = None,
    potwierdzam_placowke: bool = False,
    odpisy_przed_programem: Decimal | None = None,
    odpisy_przed_programem_do: str | None = None,
    odpisy_przed_programem_zaliczone: Decimal | None = None,
) -> tuple[list[Path], str]:
    """Uzupełnia dane kartoteki dla środka już przyjętego: dane wymagane przez JPK_ST(1)
    (migracja 0022), wydatki na nabycie (migracja 0309), od których zależy wykaz, i potwierdzenie placówki
    dla KST 110 (migracja 0351), a dla samochodu osobowego bez kategorii jej dopisanie (art. 23 ust. 1 pkt 4).
    Spółka z o.o. kategorii nie podaje, więc tor ksiąg handlowych ją odmawia; odświeża eksport audytowy.

    `rok_eksportu` jest osobnym parametrem, a nie rokiem przyjęcia
    środka: uzupełnienie robi się zwykle przy generowaniu JPK_ST za rok
    bieżący, a to katalog tego roku ma zawierać aktualny
    `srodki-trwale.csv`.

    BEZ bramy `wymagaj_ksiege_podatkowej` z tego samego powodu co
    `przyjmij_srodek_trwaly_i_eksportuj` wyżej — uzupełnienie kartoteki
    nie jest księgowaniem.

    Zwraca eksport oraz miesiące odpisów zaksięgowanych w pełnej kwocie, bo odpowiedź o samochodzie dopiero
    teraz ustaliła limit. Ekrany pokazują te miesiące z radą: storno odpisu i ponowny odpis."""
    _odmow_odpisow_przed_programem_dla_spolki(cfg, odpisy_przed_programem, odpisy_przed_programem_do)
    if kategoria_samochodu is not None and kategoria_samochodu != kpir_srodki_trwale.SAMOCHOD_NIEOSOBOWY:
        # Spółka z o.o. limit odpisu liczy z napędu i emisji CO2, a kategorii nie podaje. Tor wybiera ten sam
        # predykat co okno i strona, bez porównywania formy prawnej. Odpowiedź „nie_osobowy” spółka podaje, bo
        # bez niej odpis KST 745 nie wie, czy limit obowiązuje.
        from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

        if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
            raise NieprawidloweDaneError(
                "Spółka z o.o. nie podaje kategorii samochodu: limit odpisu liczy się z napędu i emisji CO2 "
                "(`ksiegi amortyzacja samochod --srodek N --naped ...`).",
                kod="kpir.kategoria_nie_dla_spolki",
            )
    with operacja(conn, kontekst):
        odpisy_w_pelnej_kwocie = kpir_srodki_trwale.uzupelnij_dane_jpk_st(
            conn,
            srodek_trwaly_id,
            rodzaj_skladnika=rodzaj_skladnika,
            data_nabycia=data_nabycia,
            sposob_nabycia=sposob_nabycia,
            dokument_przyjecia=dokument_przyjecia,
            wydatki_nabycia=wydatki_nabycia,
            kategoria_samochodu=kategoria_samochodu,
            potwierdzam_placowke=potwierdzam_placowke,
            odpisy_przed_programem=odpisy_przed_programem,
            odpisy_przed_programem_do=odpisy_przed_programem_do,
            odpisy_przed_programem_zaliczone=odpisy_przed_programem_zaliczone,
        )
        eksport = eksportuj_po_zmianie(cfg, conn, rok_eksportu)
    rada = rada_o_odpisach_w_pelnej_kwocie(conn, srodek_trwaly_id, odpisy_w_pelnej_kwocie) if odpisy_w_pelnej_kwocie else ""
    return eksport, rada


def ustaw_wynagrodzenie_natura(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    wpis_id: int,
    kwota: str,
    kontekst: Kontekst,
) -> bool:
    """Zapisuje wynagrodzenie w naturze wpisu KPiR, którego koszt jest też w innej kolumnie
    (objaśnienie 22 pkt 2 lit. b). `kwota` to tekst z formularza (przecinek albo kropka), bo
    klienci nie importują `decimal`. Zasady i odmowy robi `kpir.model.ustaw_wynagrodzenie_natura`.
    Zwraca `True`, gdy kwota 0 zdjęła wpis, a `False`, gdy zapisano kwotę, żeby klient napisał właściwe."""
    wymagaj_ksiege_podatkowej(cfg)
    kwota_dec = parsuj_kwote(kwota)
    with operacja(conn, kontekst):
        kpir_model.ustaw_wynagrodzenie_natura(conn, wpis_id, kwota_dec)
    return kwota_dec == 0


def eksportuj_ksiege(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> Path | None:
    """CSV księgi KPiR za `rok` (`kpir-{rok}.csv`): okno, strona i CLI dostają ten sam plik.

    `None`, gdy za `rok` nie ma wpisu w księdze: sam nagłówek nie jest księgą, więc pliku nie ma."""
    if conn.execute("SELECT 1 FROM kpir_wpis WHERE rok = ? LIMIT 1", (rok,)).fetchone() is None:
        return None
    return kpir_eksport.eksportuj_kpir(conn, rok, cfg.sciezka("eksport") / f"kpir-{rok}.csv")


def eksportuj_srodki_trwale(cfg: Konfiguracja, conn: sqlite3.Connection) -> Path | None:
    """Re-eksport na żądanie ``dane/eksport/srodki-trwale.csv`` — bez
    mutacji, bez ``operacja``/``kontekst``, dokładnie jak
    ``uslugi.bank.eksportuj_wyciagi``: zdeterminowane odtworzenie pliku z
    już zaksięgowanego stanu tabeli ``srodek_trwaly``, nie nowe zdarzenie
    księgowe — więc nie zostawia wpisu w dzienniku (ten sam wzorzec, ta
    sama funkcja domenowa dostaje już wpis przy każdej mutacji przez
    ``eksportuj_po_zmianie``; to wywołanie tylko odświeża plik na życzenie,
    np. do przekazania kontroli skarbowej bez robienia nowej operacji
    księgowej).

    Zwraca ``None``, gdy ``srodek_trwaly`` jest pusta. Pusty plik CSV z
    samym nagłówkiem wyglądałby dla kontroli jak potwierdzenie „firma nie
    ma środków trwałych" — a to twierdzenie, nie brak danych, i program
    nie ma prawa go wystawić milcząco."""
    if conn.execute("SELECT 1 FROM srodek_trwaly LIMIT 1").fetchone() is None:
        return None
    eksport_dir = cfg.sciezka("eksport")
    return kpir_eksport.eksportuj_srodki_trwale(conn, eksport_dir / "srodki-trwale.csv")


def eksportuj_remanenty(cfg: Konfiguracja, conn: sqlite3.Connection) -> Path | None:
    """Jw. dla ``dane/eksport/remanenty.csv`` (tabela ``remanent``) — sam
    wzorzec, sam powód: re-eksport na żądanie, bez wpisu w dzienniku,
    ``None`` zamiast pustego pliku, gdy nie ma czego eksportować."""
    if conn.execute("SELECT 1 FROM remanent LIMIT 1").fetchone() is None:
        return None
    eksport_dir = cfg.sciezka("eksport")
    return kpir_eksport.eksportuj_remanenty(conn, eksport_dir / "remanenty.csv")


def eksportuj_zamkniecia(cfg: Konfiguracja, conn: sqlite3.Connection) -> Path | None:
    """Jw. dla ``dane/eksport/zamkniecia.csv`` (tabela
    ``zamkniecie_miesiaca``) — sam wzorzec, sam powód."""
    if conn.execute("SELECT 1 FROM zamkniecie_miesiaca LIMIT 1").fetchone() is None:
        return None
    eksport_dir = cfg.sciezka("eksport")
    return kpir_eksport.eksportuj_zamkniecia(conn, eksport_dir / "zamkniecia.csv")


def drukuj_ksiege(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, sciezka: Path | None = None
) -> Path | None:
    """Wydruk PDF księgi KPiR za `rok` (`kpir wydruk`) — te same wiersze i
    te same sumy kolumn, co w ``dane/eksport/kpir-{rok}.csv``
    (``kpir.wydruk`` bierze komórki z tej samej funkcji, co CSV).

    Bez ``sciezka`` plik idzie do ``20_BIEZACE/{rok}/kpir/kpir-{rok}.pdf``
    (dokumenty roku, poza gitem: reguła 1 README, ``*.pdf`` w
    ``.gitignore``), nie do ``dane/eksport/``, które trzyma zrzuty
    deterministyczne wchodzące do historii.

    Pod księgą idzie „Podsumowanie miesięczne” (suma miesiąca i narastająco
    od początku roku, objaśnienia do wzoru KPiR pkt 19), a w nagłówku stan
    zamknięcia miesięcy z ``zamkniecie_miesiaca``. Zapis atomowy (plik
    tymczasowy + ``replace``); ``OSError`` wychodzi do wołającego.

    Re-wydruk na żądanie, bez wpisu w dzienniku (jak ``eksportuj_*``).
    Zwraca ``None``, gdy księga roku nie ma wpisów: PDF z samym nagłówkiem
    i zerami wyglądałby jak twierdzenie „w tym roku nic nie zaksięgowano”,
    a program nie ma prawa go wystawić milcząco."""
    wymagaj_ksiege_podatkowej(cfg)
    dane = kpir_wydruk.przygotuj_dane(
        conn, rok, podmiot=f"{cfg.firma_nazwa}, NIP {cfg.firma_nip}"
    )
    if not dane.wiersze:
        return None
    cel = sciezka or cfg.sciezka("biezace") / str(rok) / "kpir" / f"kpir-{rok}.pdf"
    return kpir_wydruk.zbuduj_pdf(dane, cel)


def blokady_zamkniecia_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[str, ...]:
    """Zdania do bursztynowej ramki „{okres}: N problemów blokuje
    zamknięcie” na ekranie Zamknięcia.

    Widok, nie druga bramka: `uslugi.rozliczenie.waliduj_gotowosc_miesiaca`
    już jest tą bramką (rzuca `RozliczenieError`, wołana wewnątrz
    `zamknij_miesiac_i_eksportuj`) i już zna te same blokady przez
    `stan_miesiaca.problemy`. Ta funkcja niczego nie liczy od nowa —
    tylko wybiera z gotowego `stan_miesiaca` te problemy, które
    `blokuje_zamkniecie`, i zwraca ich `opis` jako zdania. Druga funkcja
    licząca te same blokady niezależnie rozjechałaby się z bramką;
    stąd samo delegowanie do `uslugi.rozliczenie.stan_miesiaca`, nie
    osobne zapytania do `uslugi.dokumenty`/`bank.rozrachunki`/`uslugi.faktury`/
    `uslugi.ksef`/`uslugi.jpk`, które są składnikami tych blokad
    (te składniki są już wewnątrz `stan_miesiaca` — patrz
    `_problemy_dokumenty`, `_problemy_kontrola`, `_problemy_wysylki`).

    Uwaga o kolejności: `bank.rozrachunki.zbuduj_raport` (nieuzgodnione
    wyciągi) NIE wchodzi tu, bo wyciąg bankowy nigdy nie blokuje
    zamknięcia (`Problem` — priorytet wysoki, ale `blokuje_zamkniecie=
    False`, `uslugi/rozliczenie.py` — wyciąg nie jest dowodem
    księgowym). Niezgodności bankowe mogą stać w tej samej ramce
    jako informacja OBOK prawdziwych blokad, nie jako
    kolejna blokada — ta funkcja zwraca wyłącznie to, co naprawdę blokuje.

    Czysty odczyt: bez `kontekst`, bez wpisu w dzienniku — ta sama
    granica co `uslugi.bank.eksportuj_wyciagi`/`uslugi.rejestr_vat.
    eksportuj_sprzedaz`."""
    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres)
    return tuple(p.opis for p in stan.problemy if p.blokuje_zamkniecie)


@dataclass(frozen=True)
class WierszZamkniecia:
    """Jeden wiersz tabeli „Zamknięcia” — miesiąc albo rok.

    `wersja_regul` jest `None` dla wiersza roku NIE dlatego, że nikt nie
    zapytał, tylko dlatego, że `zamkniecie_roku` (migracja 0008) nie ma
    takiej kolumny — liczenie jej NA ŻYWO z dzisiejszą datą pokazywałoby
    regułę dzisiejszą, nie tę z chwili pieczęci roku, czyli fałszywą
    pewność zamiast braku danych."""

    okres: str
    poziom: str
    zamkniety: bool
    zamknieto_ts: str | None
    przychody: Decimal | None
    koszty: Decimal | None
    suma_kontrolna: str | None
    wersja_regul: str | None
    liczba_wpisow: int | None


@dataclass(frozen=True)
class DaneZamkniec:
    """Model widoku ekranu „Rozliczenia > Zamknięcia”. `miesiace`
    obejmuje WSZYSTKIE miesiące roku od
    `cfg.data_rozpoczecia` (albo styczeń, dla lat późniejszych), nie
    tylko te z wpisami KPiR — inaczej zamknięty miesiąc bez wpisów
    znikałby z tabeli (tak działa `kpir.stan.stan_ksiegi`, który zna
    tylko miesiące z wpisami). Filtrowanie do miesięcy „już minionych”
    jest decyzją ekranu, nie tej funkcji — usługa nie wie, co dziś jest za dzień."""

    rok: int
    miesiace: tuple[WierszZamkniecia, ...]
    rok_zamkniecie: WierszZamkniecia
    blokady_biezacego_miesiaca: tuple[str, ...]


def _liczba_wpisow_zamkniec_miesiaca(conn: sqlite3.Connection) -> dict[str, int | None]:
    """`zamkniecie_miesiaca` nie ma kolumny na liczbę wpisów — jedyny
    zapis jest w `dziennik_zdarzen.dane_po['liczba_wpisow']`, przy
    operacji `zamkniecie_miesiaca` (`kpir.zamkniecie.zamknij_miesiac`).
    Jeden przebieg dziennika, nie zapytanie na miesiąc — dwanaście
    miesięcy nie potrzebuje dwunastu skanów tej samej tabeli."""
    wynik: dict[str, int | None] = {}
    for wpis in dziennik.wpisy(conn, encja="zamkniecie_miesiaca"):
        if not wpis["dane_po"]:
            continue
        dane = json.loads(wpis["dane_po"])
        okres = dane.get("okres")
        if okres:
            wynik[okres] = dane.get("liczba_wpisow")
    return wynik


def _wiersz_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    stan_miesiecy: dict[str, kpir_stan.StanMiesiaca],
    liczba_wpisow_wg_okresu: dict[str, int | None],
) -> WierszZamkniecia:
    zamkniety = zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres)
    wiersz_db = conn.execute(
        "SELECT zamknieto_ts, suma_kontrolna_kpir, wersja_regul "
        "FROM zamkniecie_miesiaca WHERE okres = ?",
        (okres,),
    ).fetchone()
    if wiersz_db is None:
        zamknieto_ts, suma_kontrolna, wersja_regul = None, None, None
    else:
        zamknieto_ts, suma_kontrolna, wersja_regul = tuple(wiersz_db)

    stan_m = stan_miesiecy.get(okres)
    przychody = stan_m.przychod if stan_m is not None else Decimal("0")
    koszty = stan_m.koszty if stan_m is not None else Decimal("0")

    return WierszZamkniecia(
        okres=okres,
        poziom="miesiac",
        zamkniety=zamkniety,
        zamknieto_ts=zamknieto_ts,
        przychody=przychody,
        koszty=koszty,
        suma_kontrolna=suma_kontrolna,
        wersja_regul=wersja_regul,
        liczba_wpisow=liczba_wpisow_wg_okresu.get(okres),
    )


def dane_zamkniec(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> DaneZamkniec:
    """Komplet wierszy zamknięć `rok` — wszystkie miesiące od
    `cfg.data_rozpoczecia` (albo styczeń) plus wiersz roku.

    Nic nie mutuje. Dotąd najbliższe były trzy osobne rzeczy, żadna
    niewystarczająca: `kpir.stan.stan_ksiegi`
    (miesiące tylko z wpisami, bez daty zamknięcia i pieczęci),
    `uslugi.zamkniecie_okresu.czy_miesiac_zamkniety` (jedno `bool` na wywołanie),
    `kpir.zamkniecie_roku.czy_rok_zamkniety` (jedno `bool`). Ta funkcja
    składa je razem z bezpośrednim odczytem kolumn `zamkniecie_miesiaca`/
    `zamkniecie_roku`, których żadna istniejąca funkcja nie odsłaniała
    (`zamknieto_ts`, `suma_kontrolna_kpir`, `wersja_regul` — SQL w tym
    module, nie w `kpir.zamkniecie`, tym samym wzorcem tymczasowego
    odczytu w `uslugi/`, co `uslugi.dokumenty.ustaw_date` przy polu
    poza właściwym modułem)."""
    stan_rok = kpir_stan.stan_ksiegi(conn, rok)
    stan_miesiecy = {m.miesiac: m for m in stan_rok.miesiace}
    liczba_wpisow_wg_okresu = _liczba_wpisow_zamkniec_miesiaca(conn)

    if rok < cfg.data_rozpoczecia.year:
        miesiace: tuple[WierszZamkniecia, ...] = ()
    else:
        start_miesiac = cfg.data_rozpoczecia.month if rok == cfg.data_rozpoczecia.year else 1
        miesiace = tuple(
            _wiersz_miesiaca(
                cfg, conn, f"{rok}-{m:02d}", stan_miesiecy, liczba_wpisow_wg_okresu
            )
            for m in range(start_miesiac, 13)
        )

    wiersz_rok_db = conn.execute(
        "SELECT zamknieto_ts, suma_kontrolna FROM zamkniecie_roku WHERE rok = ?",
        (rok,),
    ).fetchone()
    if wiersz_rok_db is None:
        zamknieto_ts_rok, suma_kontrolna_rok = None, None
    else:
        zamknieto_ts_rok, suma_kontrolna_rok = tuple(wiersz_rok_db)

    rok_zamkniecie = WierszZamkniecia(
        okres=str(rok),
        poziom="rok",
        zamkniety=kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok),
        zamknieto_ts=zamknieto_ts_rok,
        przychody=kpir_zamkniecie_roku.suma_przychodu_rok(conn, rok),
        koszty=kpir_zamkniecie_roku.suma_kosztow_rok(conn, rok),
        suma_kontrolna=suma_kontrolna_rok,
        wersja_regul=None,
        liczba_wpisow=None,
    )

    biezacy_okres = date.today().strftime("%Y-%m")
    blokady_biezacego = (
        blokady_zamkniecia_miesiaca(cfg, conn, biezacy_okres)
        if biezacy_okres[:4] == str(rok)
        else ()
    )

    return DaneZamkniec(
        rok=rok,
        miesiace=miesiace,
        rok_zamkniecie=rok_zamkniecie,
        blokady_biezacego_miesiaca=blokady_biezacego,
    )
