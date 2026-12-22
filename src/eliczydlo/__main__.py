"""Entrypoint: `python -m eliczydlo`."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import date
from typing import TYPE_CHECKING, Callable

from eliczydlo.bledy import (
    BackupError,
    BankError,
    BazaError,
    BladFormularzaFakturyError,
    BladProgramuError,
    DokumentyError,
    DuplikatDokumentuError,
    FakturaOdrzuconaError,
    FakturyError,
    InicjacjaError,
    NieprawidloweDaneError,
    KonfiguracjaError,
    KontoError,
    KpirError,
    KsefError,
    KsiegiError,
    PodatkiError,
    PrzeniesienieError,
    RejestrError,
    RozliczenieError,
    SekretyError,
    UstawieniaError,
    VatJpkError,
)
from eliczydlo import __version__
from eliczydlo.kpir.reguly import RegulaZakupu, zdanie_propozycji
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.podatki.profil import WYLACZENIA_ART113_UST13, jpk_kwartalny
from eliczydlo.zlozenia.model import (

    KANALY as ZLOZENIA_KANALY,
    STATUSY as ZLOZENIA_STATUSY,
    ZRODLA as ZLOZENIA_ZRODLA,
)

if TYPE_CHECKING:
    from decimal import Decimal
    from pathlib import Path

    import httpx

    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.rejestr_vat.nabycie import WynikNabycia
    from eliczydlo.core.kontekst import Kontekst
    from eliczydlo.faktury.model import DaneZaliczki
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.uslugi.ile_odlozyc import Skladnik as SkladnikIleOdlozyc
    from eliczydlo.uslugi.zaleglosci import Zaleglosci


def _kontekst(cfg: Konfiguracja, powod: str) -> Kontekst:
    """Koperta jednego polecenia z wiersza poleceń.

    Budowana RAZ na polecenie użytkownika, także gdy polecenie woła
    kilka usług — wspólny `command_id` jest jedynym, co pozwala potem
    odtworzyć operację w całości, a nie po kawałku. `powod` opisuje
    polecenie słowami, bo w dzienniku zdarzeń to on zostaje jako ślad
    intencji, czytany po latach przez człowieka."""
    from eliczydlo.core import kontekst as core_kontekst

    return core_kontekst.Kontekst.nowy(
        entity_id=cfg.firma_nip, source="cli", reason=powod
    )


# ---------------------------------------------------------------------
# Brama rodzaju księgi
# ---------------------------------------------------------------------
#
# Do tej zmiany wiersz poleceń nie zadawał pytania, które okno zadaje:
# JAKĄ KSIĘGĘ prowadzi ten podmiot. `eliczydlo --config <spółka>
# kpir remanent --spis-pusty` kończyło się kodem 0 i pozycją 1 KPiR w
# bazie spółki z o.o. — czyli program pisał do księgi, której ten podmiot
# nie prowadzi, i meldował sukces.
#
# Rozstrzygnięcie stoi TUTAJ, w dyspozytorze, i nigdzie indziej. Nie w
# `kpir/**` ani w `ksiegi/**`: te moduły nie wiedzą o formach prawnych i
# granicy pilnuje test czytający ich TEKST
# (`tests/test_uslugi_ksiegi_dokumenty.test_moduly_domenowe_nie_pytaja_o_
# forme_prawna`). Same odmowy mieszkają w warstwie usług, parami:
# `uslugi.kpir.wymagaj_kpir` i `uslugi.ksiegi_dokumenty
# .wymagaj_ksiegi_handlowe`. Dyspozytor wie tylko jedno: które polecenie
# należy do którego toru.
#
# Mapą jest filtr nawigacji okna (`gui.okno_glowne._GRUPY`, pole `ksiegi`
# pozycji — tabela), ale mapą, nie wyrocznią: wiersz
# poleceń ma polecenia, których okno nie ma (eksporty), i odwrotnie.
# Rozjazdy są wypisane przy listach niżej, każdy z powodem.


def _brama_rodzaju_ksiegi(
    args: argparse.Namespace,
    wymagaj: Callable[[Konfiguracja], None],
    prefiks: str = "BŁĄD",
) -> int | None:
    """Kod wyjścia odmowy, gdy polecenie nie należy do tego podmiotu —
    albo `None`, gdy wolno je wykonać.

    Czyta SAM `config.toml`, bez `_otworz_baze`. To jest cała różnica
    między odmową przed otwarciem bazy a odmową po fakcie: `db.polacz` tworzy plik bazy przy
    samym otwarciu i uruchamia migracje, więc odmowa dopiero w funkcji
    polecenia zostawiłaby po sobie zmigrowaną bazę spółki z tabelami
    KPiR. Tu nie powstaje ani plik, ani wiersz.

    Odmowa konfiguracji (`KonfiguracjaError`, też z kodami
    `konfiguracja.forma_prawna_bez_kpir` i `konfiguracja.forma_prawna_bez_ksiag`,
    które kiedyś były osobnymi klasami) zamieniana jest
    na zdanie i kod 1 — bez traceback, bo to jest odpowiedź dla
    właściciela, a nie awaria programu. Ten sam kształt ma odmowa
    podmiotu bez pola `forma_prawna` w `config.toml`: `cfg.rodzaj_ksiegi`
    nie zgaduje księgi, a program nie ma prawa jej zgadnąć za niego.

    `prefiks` to słowo przed dwukropkiem w zdaniu odmowy. Tor podsumowania
    podaje `ODMOWA`, jak każda inna odmowa podsumowania; pozostałe tory
    zostają przy `BŁĄD`."""
    from eliczydlo.core import config as core_config

    try:
        wymagaj(core_config.wczytaj(sciezka_config=args.config))
    except KonfiguracjaError as e:
        print(f"{prefiks}: {e}")
        return 1
    return None


def _odmowa_po_otwarciu_bazy(conn: sqlite3.Connection, blad: Exception) -> int:
    """Zakończenie polecenia, które o tor księgowy zapytało JUŻ PO
    `_otworz_baze` — zamknięcie połączenia, zdanie, kod 1.

    Cztery polecenia (`faktury niezaksiegowane`, `faktury
    dokoncz-ksiegowanie`, `rozliczenie status`, `srodki-trwale odpis`)
    rozgałęziają się po `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe`
    wewnątrz funkcji polecenia, a nie w bramie CLI — bo nie ODMAWIAJĄ
    spółce, tylko liczą jej co innego. Ta funkcja PODNOSI
    `KonfiguracjaError`, gdy `forma_prawna` jest nieznana (literówka
    `spzoo`): jedno z dwóch pytań, na które odpowiada, brzmi „której
    księgi ten podmiot nie prowadzi” i program nie zgaduje odpowiedzi.

    `main` zamienia odmowę na zdanie, ale nie zamyka połączenia, które
    polecenie już otworzyło, więc bez tej gałęzi literówka zostawiała je
    otwarte. Kształt zdania i kodu wyjścia jest ten sam, co
    w `_brama_rodzaju_ksiegi` — różnicą jest tylko `conn.close`,
    którego brama nie potrzebuje, bo odmawia przed otwarciem bazy."""
    conn.close()
    print(f"BŁĄD: {blad}")
    return 1


def _brama_kpir(args: argparse.Namespace, prefiks: str = "BŁĄD") -> int | None:
    """Podatek dochodowy osoby fizycznej i grupy, które go liczą: `podatki`, `pit37`, `straty`,
    `wyposazenie`, `podsumowanie`.

    Spółka cywilna ma tę samą KPiR, ale tego podatku nie płaci, więc dostaje odmowę."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    return _brama_rodzaju_ksiegi(args, uslugi_kpir.wymagaj_kpir, prefiks)


def _brama_ksiege_kpir(args: argparse.Namespace, prefiks: str = "BŁĄD") -> int | None:
    """Tor KPiR jako księga: wpisy, remanenty, zamknięcia, eksport i wydruk.

    Dla JDG i spółki cywilnej to ta sama księga (`rodzaj_ksiegi == "kpir"`),
    więc obie formy przechodzą. PIT i składka właściciela idą osobną bramą
    `_brama_kpir`."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    return _brama_rodzaju_ksiegi(args, uslugi_kpir.wymagaj_ksiege_podatkowej, prefiks)


def _brama_ksiegi_handlowe(args: argparse.Namespace) -> int | None:
    """Tor ksiąg rachunkowych: plan kont, dziennik, dekrety, bilans
    otwarcia, amortyzacja bilansowa, obroty i salda."""
    from eliczydlo.uslugi import ksiegi_dokumenty

    return _brama_rodzaju_ksiegi(args, ksiegi_dokumenty.wymagaj_ksiegi_handlowe)


def _brama_cit(args: argparse.Namespace) -> int | None:
    """Tor CIT: kartoteka podatkowa spółki, ewidencja różnic, zaliczki
    CIT, dane do CIT-8.

    Osobna brama, mimo że dziś odmawia dokładnie tym samym podmiotom, co
    `_brama_ksiegi_handlowe`: obie odmowy mówią o CZYM INNYM. Tamta —
    że nie ma dziennika, w którym powstałby dekret; ta — że podmiot
    płaci PIT, a nie CIT, i że jego podatek dochodowy liczą `podatki
    zaliczka` i `podatki pit36l`. Wspólna brama musiałaby wybrać jedno
    zdanie dla obu sytuacji, a odesłanie do właściwego polecenia jest
    połową wartości tej odmowy."""
    from eliczydlo.uslugi import cit as uslugi_cit

    return _brama_rodzaju_ksiegi(args, uslugi_cit.wymagaj_cit)


#: Podpolecenia grupy `srodki-trwale` — i jej aliasu `kpir
# srodek-trwaly` — stojące poza bramą. Sama EWIDENCJA
#: środków trwałych jest jedna — jeden składnik, jedna kartoteka — i
#: spółka wprowadza do niej majątek dokładnie tym poleceniem, żeby mieć
#: co amortyzować bilansowo (`tests/test_cli_ksiegi_amortyzacja.py` robi
#: to wprost). Okno mówi to samo: pozycja `Środki trwałe` ma domyślne
#: `OBIE_KSIEGI`.
#:
# Granica biegnie WEWNĄTRZ tej grupy, nie wokół niej — a od 
# o jedno podpolecenie dalej niż w. `odpis` WYSZEDŁ spod bramy
#: wiersza poleceń, bo jest teraz ROZGAŁĘZIONY
#: (`_polecenie_srodek_odpis`): spółka księguje nim ratę amortyzacji
#: BILANSOWEJ dekretem (`uslugi.ksiegi.zaksieguj_odpis_amortyzacyjny`),
#: a nie wpis w kolumnie 15 KPiR. Brama `wymagaj_kpir` w
#: `uslugi.kpir.zaksieguj_odpis_i_eksportuj` została NIETKNIĘTA —
# spółka po prostu do tamtej gałęzi już nie trafia. To zamyka:
#: przycisk „Zaksięguj odpis" w oknie spółki przestaje pisać `kpir_wpis`.
#:
#: `zbycie` ZOSTAJE pod bramą, bo tor bilansowy nie ma odpowiednika
#: zbycia składnika: nie ma czego zawołać, więc jedyną prawdziwą
#: odpowiedzią jest odmowa — i musi paść PRZED otwarciem bazy
#: a nie dopiero w usłudze. Wyjmie stąd tę nazwę
#: dopisanie zbycia bilansowego, nie poprawka w tym pliku.
_SRODEK_TRWALY_POZA_BRAMA: frozenset[str] = frozenset(
    {"lista", "przyjmij", "uzupelnij", "odpis", "zmien-stawke", "eksportuj"}
)

#: To samo dla `kpir eksportuj <co>`: eksport ewidencji środków trwałych
#: przechodzi, eksport remanentów i zamknięć miesięcy KPiR nie — obie te
#: tabele są pojęciem KPiR.
_KPIR_EKSPORTUJ_POZA_BRAMA: frozenset[str] = frozenset({"srodki-trwale"})

#: Podpolecenia `podatki` poza bramą KPiR, każde z osobnym powodem:
#:
#: * `reguly`, `gotowosc` — almanach przepisów na dany dzień. Nie
#:   otwierają ani `config.toml`, ani bazy, nie zapisują niczego i nie
#:   mówią nic o TYM podmiocie. Brama kazałaby im wczytać konfigurację
#:   tylko po to, żeby odmówić odczytu ustawy.
#: * `wplata` — ewidencja wpłat obejmuje `RODZAJ_VAT`
#:   (`podatki.wplaty.RODZAJE`), a VAT płacą obie formy. Zbramkowanie
#:   całej grupy odebrałoby spółce jedyne miejsce, gdzie zapisuje wpłatę
#:   VAT; rozcięcie bramy po `--rodzaj` byłoby bramą na argumencie, a nie
# na poleceniu. Od argument ten przyjmuje także `zaliczka_cit`
#:   (migracja 0037) i to dodatkowo umacnia wyjątek: ewidencja wpłat jest
#:   JEDNA dla obu form prawnych, tak samo jak jedna jest tabela `wplata`.
#:
#: * `ile-odlozyc` — odczyt rezerwy i zestawienia „należne a wpłacone":
#:   VAT płacą obie formy prawne, a dla spółki zestawienie liczy
#:   zaliczki CIT, więc bramka KPiR odrzuciłaby ekran, który dla tej
#:   formy prawnej jest właśnie przeznaczony. Funkcja jest czystym
#:   odczytem i nie zapisuje niczego.
#:
#: * `qr-przelew` — kod QR zobowiązań kroku 6 dla OBU form: ekran Płatności
#:   (`uslugi.rozliczenie.platnosci_miesiaca`) rozgałęzia się w środku usługi,
#:   a składki DRA płatnika są w obu torach. Brama KPiR odmawiałaby spółce kodu
#:   CIT i składek DRA, które jej ekran już pokazuje. Brama idzie po poleceniu, nie
#:   po `--rodzaj`: odmowa rodzaju spoza zestawu i tak wychodzi z usługi.
#:
#: * `zawieszenie` — okresy zawieszenia dla OBU form prawnych: `uslugi.zawieszenie`
#:   wybiera rejestr po formie podmiotu (KRS dla spółki, CEIDG dla JDG), więc
#:   bramka KPiR odmawiałaby spółce wpisu, który ma trafić do KRS.
#:
#: * `podstawa-etatu`: kartoteka podstaw z etatu jest o osobie, nie o formie
#:   prawnej: zleceniobiorca w zbiegu z etatem ma tę samą podstawę w obu formach,
#:   a pozycja listy płac czyta ją z kartoteki. Brama odmawiałaby spółce wpisania
#:   podstawy, a zbieg bez niej nie przechodzi.
_PODATKI_POZA_BRAMA: frozenset[str] = frozenset(
    {"reguly", "gotowosc", "wplata", "urzady", "ile-odlozyc", "qr-przelew", "zawieszenie", "podstawa-etatu"}
)


def _zmiana_srodowiska_cli(cfg, args: argparse.Namespace, *, dla_jpk: bool = False) -> str | None:
    """Jedyne miejsce, w którym CLI rozstrzyga, czy jawny `--srodowisko`
    jest w ogóle ZMIANĄ — treść ostrzeżenia albo `None`, gdy nic się nie
    zmienia. Brama (`_wymus_potwierdzenie_srodowiska`) i ślad
    (`_zapisz_slad_srodowiska_cli`) pytają o to samo TU, żeby nie mogły
    się rozjechać: ślad bez bramy albo brama bez śladu.

    `None`, gdy BRAK jawnego `--srodowisko` (najczęstsza ścieżka — `ksef
    pull` bez flag chodzi z Harmonogramu Windows, BEZ człowieka, który
    zdążyłby podać `--potwierdzam-srodowisko`) albo gdy jawny
    `--srodowisko` jest zgodny z `config.toml [ksef]
    .srodowisko_domyslne` (nic się nie zmienia względem tego, co i tak by
    się stało)."""
    if args.srodowisko is None:
        return None

    if dla_jpk:
        # Bramka JPK to e-Dokumenty MF, nie KSeF: tekst ostrzeżenia mówi o bramce.
        from eliczydlo.uslugi.jpk import ostrzezenie_zmiany_srodowiska_jpk

        return ostrzezenie_zmiany_srodowiska_jpk(cfg.jpk_srodowisko_domyslne, args.srodowisko)

    from eliczydlo.uslugi.ustawienia import ostrzezenie_zmiany_srodowiska

    return ostrzezenie_zmiany_srodowiska(cfg.ksef_srodowisko_domyslne, args.srodowisko)


def _wymus_potwierdzenie_srodowiska(
    cfg, args: argparse.Namespace, *, dla_jpk: bool = False
) -> int | None:
    """Brama  dla WSZYSTKICH poleceń, które sięgają jawnym
    `--srodowisko` do KSeF albo do e-bramki JPK: `ksef pull`, `ksef
    dosylka`, `faktury wystaw`, `jpk wyslij` (reguła 4: CLI woła TĘ SAMĄ
    funkcję co dialog okna Ustawienia — `uslugi.ustawienia
    .ostrzezenie_zmiany_srodowiska`, nie licząc drugi raz tego samego
    zdania).

    `None`, gdy nic nie stoi na przeszkodzie (patrz
    `_zmiana_srodowiska_cli`). W przeciwnym razie drukuje ostrzeżenie i,
    bez `--potwierdzam-srodowisko`, zwraca `1` (odmowa) — wołający ma
    wtedy zwrócić ten kod, NIE dotykając urzędu.

    Ta funkcja wyłącznie DECYDUJE. Śladu w dzienniku nie zapisuje:
    powstaje on dopiero po udanym poleceniu, przez
    `_zapisz_slad_srodowiska_cli` (— wpis zrobiony tu, przed
    wysyłką, zostawałby w dzienniku także wtedy, gdy polecenie padło)."""
    ostrzezenie = _zmiana_srodowiska_cli(cfg, args, dla_jpk=dla_jpk)
    if ostrzezenie is None:
        return None

    punkt_odniesienia = cfg.jpk_srodowisko_domyslne if dla_jpk else cfg.ksef_srodowisko_domyslne
    print(f"OSTRZEŻENIE: {ostrzezenie}")
    if not args.potwierdzam_srodowisko:
        print(
            "ODMOWA: podaj --potwierdzam-srodowisko, żeby jawnie potwierdzić "
            f"przejście {punkt_odniesienia} -> {args.srodowisko}."
        )
        return 1
    return None


def _zapisz_slad_srodowiska_cli(
    cfg,
    args: argparse.Namespace,
    *,
    opis: str,
    conn: sqlite3.Connection,
    dla_jpk: bool = False,
) -> None:
    """Ślad `ksef_srodowisko_jednorazowe` po UDANYM poleceniu, które
    jechało na jawnym `--srodowisko` odbiegającym od `config.toml`. Nazwa operacji jest osobna od `ksef_zmiana_srodowiska`
    (trwałe przełączenie z okna Ustawienia), bo `config.toml` po tym
    biegu zostaje NIETKNIĘTY — patrz `uslugi.ustawienia
    .zapisz_srodowisko_jednorazowe`.

    Zapisuje na `conn` polecenia. Wcześniej `ksef pull` nie miał
    własnego połączenia i ta funkcja otwierała bazę gołym `db.polacz`,
    z pominięciem straży `klienci.sesja.otworz_baze`."""
    if _zmiana_srodowiska_cli(cfg, args, dla_jpk=dla_jpk) is None:
        return

    from eliczydlo.uslugi.ustawienia import zapisz_srodowisko_jednorazowe

    if dla_jpk:
        # Ślad JPK ma własną operację: bramka e-Dokumenty MF to nie KSeF.
        zapisz_srodowisko_jednorazowe(
            conn,
            cfg.jpk_srodowisko_domyslne,
            args.srodowisko,
            kontekst=_kontekst(cfg, opis),
            nazwa_operacji="jpk_srodowisko_jednorazowe",
        )
        return
    zapisz_srodowisko_jednorazowe(
        conn, cfg.ksef_srodowisko_domyslne, args.srodowisko, kontekst=_kontekst(cfg, opis)
    )


def _polecenie_ksef_pull(args: argparse.Namespace) -> int:
    # Import odroczony: core.config/ksef ciągną httpx/cryptography/signxml,
    # niepotrzebne dla --version i innych poleceń bez KSeF.
    from eliczydlo.core import config as core_config
    from eliczydlo.klienci import sesja
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg = core_config.wczytaj(sciezka_config=args.config)
    srodowisko = args.srodowisko or cfg.ksef_srodowisko_domyslne
    od_daty = date.fromisoformat(args.od_daty) if args.od_daty else None

    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        return kod_odmowy

    print(f"ksef pull: środowisko={srodowisko}", flush=True)
    conn = sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="wedlug_configu")
    try:
        wynik = uslugi_ksef.pull_i_zapisz(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "ksef pull"),
            srodowisko=srodowisko,
            od_daty=od_daty,
        )
        _zapisz_slad_srodowiska_cli(
            cfg, args, opis="ksef pull — jednorazowe środowisko", conn=conn
        )
    finally:
        conn.close()

    print(
        f"okno: {wynik.okno_od.isoformat()} -> {wynik.okno_do.isoformat()}"
    )
    print(f"nowe faktury: {len(wynik.nowe)}")
    print(f"kwarantanna (błąd XSD): {len(wynik.kwarantanna)}")
    print(f"pominięte (już znane): {wynik.juz_znane_pominiete}")
    for ostrzezenie in wynik.ostrzezenia_bezpieczenstwa:
        print(f"OSTRZEŻENIE (sekrety): {ostrzezenie}")

    if args.raport:
        for nr in wynik.nowe:
            print(f"  NOWA        {nr}")
        for nr in wynik.kwarantanna:
            print(f"  KWARANTANNA {nr}")

    return 0


def _otworz_baze(args: argparse.Namespace):
    """Wspólne otwarcie bazy + migracje dla wszystkich poleceń `kpir`
    i `podatki`. Zwraca (cfg, conn).

    `args.config` (globalny `--config`) ma pierwszeństwo przed
    `ELICZYDLO_CONFIG` i przed szukaniem w górę od pakietu — patrz
    `core.config.wczytaj` (bez jawnego wskazania
    izolowany katalog testowy i tak trafiał w prawdziwe repo).

    Tożsamość bazy sprawdzana jest TU, przy otwarciu. Wskazanie
    cudzego pliku ma się skończyć odmową, zanim właściciel zobaczy
    nieswoje księgi — odmowa dopiero przy zapisie byłaby o kilka
    ekranów za późno.

    `db.zapewnij_baze_nie_zniknela` woła się PRZED `db.polacz` —
    `sqlite3.connect` tworzy plik przy samym otwarciu, więc
    sprawdzenie musi paść, zanim cokolwiek dotknie tej ścieżki.

    `db.zapewnij_baze_nie_wyprzedzila_programu` woła się PO `db.migruj`
    — migracje muszą najpierw dogonić bazę starszą niż
    program (przypadek normalny), zanim sprawdzimy, czy w bazie zostało
    coś, czego ta instalacja programu nie zna (baza NOWSZA niż program).

    Obecnie cała ta kolejność (plus `[tryb] przeniesiono_na` i
    wymagany klucz `[baza] migracja_przy_starcie`) mieszka w
    `klienci.sesja.otworz_baze`, wspólnej z oknem, stroną i procesem
    kolejki; połączenie przy odmowie zamyka ona sama."""
    from eliczydlo.core import config as core_config
    from eliczydlo.klienci import sesja

    cfg = core_config.wczytaj(sciezka_config=args.config)
    conn = sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="wedlug_configu")
    return cfg, conn


def _wypisz_eksport(pliki) -> None:
    """Cienki formater CLI wspólny dla wszystkich poleceń wołających
    `uslugi.eksport.eksportuj_po_zmianie` — same funkcje
    `uslugi` nie drukują na `stdout`."""
    for p in pliki:
        print(f"  eksport: {p}")


def _wypisz_wizualizacje(w) -> None:
    """Co się stało z PDF-em faktury po tym, jak numer KSeF dojechał
    później niż sam dokument (`uslugi.faktury.OdswiezenieWizualizacji`).

    Odmowa MUSI być widoczna: jej skutkiem jest PDF, który dalej twierdzi,
    że faktura nie ma numeru KSeF. Cicha odmowa jest gorsza od braku
    odświeżania, bo wygląda jak sukces."""
    if w.zapisano:
        print(f"  PDF odświeżony numerem KSeF: {w.sciezka}")
    elif w.powod_odmowy:
        print(f"  PDF NIE ODŚWIEŻONY: {w.powod_odmowy}")


def _wypisz_ciaglosc_remanentow(ciaglosc) -> None:
    """Ciągłość remanentu początkowego roku z remanentem końcowym roku
    poprzedniego (`kpir.model.CiaglaoscRemanentow`).: usługa
    liczy tę wartość przy każdym zapisie remanentu i przy statusie
    księgi, ale do żaden wołający jej nie wypisywał — właściciel
    nie miał jak się dowiedzieć o niezgodności inaczej niż czytając
    dziennik zdarzeń wprost. `'pierwszy_rok'` milczy celowo — nie ma
    poprzednika, nie ma o czym mówić."""
    if ciaglosc.stan == "niezgodne":
        print(
            f"  UWAGA: remanent początkowy {ciaglosc.rok} "
            f"({ciaglosc.remanent_poczatkowy} zł) NIE zgadza się z remanentem "
            f"końcowym {ciaglosc.rok_poprzedni} "
            f"({ciaglosc.remanent_koncowy_poprzedni} zł) — różnica "
            f"{ciaglosc.roznica} zł."
        )
    elif ciaglosc.stan == "zgodne":
        print(
            f"  ciągłość remanentów {ciaglosc.rok_poprzedni}->{ciaglosc.rok}: zgodna."
        )
    elif ciaglosc.stan == "brak_danych":
        print(
            f"  ciągłość remanentów {ciaglosc.rok_poprzedni}->{ciaglosc.rok}: "
            "nie do sprawdzenia jeszcze (brakuje remanentu po jednej ze stron)."
        )


def _polecenie_kpir_remanent(args: argparse.Namespace) -> int:
    from decimal import Decimal, InvalidOperation

    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        wartosc = Decimal(args.wartosc)
    except InvalidOperation:
        print(f"BŁĄD: --wartosc {args.wartosc!r} nie jest poprawną liczbą.")
        return 1

    #: trzy stany, nie dwa — `pozycje` (`kpir.model.PozycjaRemanentu`,
    # patrz jego docstring) rozróżnia „nie zapisano" (`None`) od „spis
    # pusty, potwierdzone" (`[]`) od „spis z pozycjami" (niepusta lista).
    # Tu, na punkcie wejścia, to polecenie WYMAGA jednego z drugich dwóch
    # stanów — CLI nie wolno mówić mniej niż domena rozumie, ale też nie
    # wolno milczeć: brak obu flag jest odmową, nie cichym `None`.
    if not args.pozycja and not args.spis_pusty:
        print(
            "BŁĄD: podaj --pozycja (co najmniej raz) albo --spis-pusty. "
            "Spis z natury wymienia towary, nie samą sumę (§ 21 ust. 2 "
            "rozporządzenia DU/2025/1299) — remanent bez żadnego z nich nie jest "
            "sporządzonym spisem."
        )
        return 1
    if args.pozycja and args.spis_pusty:
        print(
            "BŁĄD: --pozycja i --spis-pusty razem są sprzecznością — spis "
            "albo wymienia towary, albo stwierdza, że nic nie było do "
            "wymienienia. Podaj jedno z dwóch."
        )
        return 1

    if args.spis_pusty:
        pozycje: list = []
    else:
        try:
            pozycje = _parsuj_pozycje_remanentu(args.pozycja)
        except ValueError as e:
            print(f"BŁĄD: {e}")
            return 1

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kpir.zapisz_remanent_i_eksportuj(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "kpir remanent początkowy"),
            rok=args.rok,
            data_spisu=date.fromisoformat(args.data),
            wartosc=wartosc,
            sciezka_dokumentu=args.sciezka_dokumentu,
            pozycje=pozycje,
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Remanent początkowy zapisany: kpir_wpis id={wynik.wpis_id}, Lp. 1, "
        f"rok {args.rok}, wartość {wartosc} zł."
    )
    _wypisz_ciaglosc_remanentow(wynik.ciaglosc)
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_kpir_zaksieguj_zakup(args: argparse.Namespace) -> int:
    from decimal import Decimal, InvalidOperation

    from eliczydlo.core.kwoty import parsuj_proporcje_ulamek
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        proporcja = parsuj_proporcje_ulamek(args.proporcja) if args.proporcja else None
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        # Podpowiedź reguły to czysty odczyt PRZED księgowaniem; wpis i
        # rejestr VAT powstają z parametrów polecenia, nie z reguły.
        regula = _podpowiedz_dla_faktury(conn, args.faktura_id)
        if regula is not None:
            print(_zdanie_reguly_zakupu(regula))
        wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg,
            conn,
            args.faktura_id,
            kontekst=_kontekst(cfg, "kpir zaksięguj zakup"),
            miesiac=args.miesiac,
            kolumna_kosztu=args.kolumna,
            odliczenie=args.odliczenie,
            proporcja=proporcja,
            srodek_trwaly=args.srodek_trwaly,
            leasing_samochodu=uslugi_kpir.leasing_samochodu_z_pol(
                Decimal(args.leasing_wartosc_samochodu) if args.leasing_wartosc_samochodu else None,
                args.leasing_kategoria,
                Decimal(args.leasing_czesc_objeta_limitem)
                if args.leasing_czesc_objeta_limitem
                else None,
            ),
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD (rejestr VAT): {e}")
        conn.close()
        return 1
    except (
        ValueError,
        InvalidOperation,
        # Faktura pominięta (migracja 0039): odmowa z kodem
        # `kpir.faktura_zakupu_pominieta` niesie DROGĘ WYJŚCIA
        # (`ksef cofnij-pominiecie`) — dokładnie to, co ma przeczytać.
        KpirError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    if wynik.wpis_id is None:
        print(
            "Faktura odfiltrowana — sprzedawca testowy (api-test), "
            "NIE zaksięgowana w KPIR."
        )
        conn.close()
        return 0

    print(f"Zaksięgowano fakturę zakupu id={args.faktura_id} jako kpir_wpis id={wynik.wpis_id}.")
    if wynik.opis_kosztu:
        print(f"  {wynik.opis_kosztu}")
    if args.leasing_wartosc_samochodu:
        print(f"  Limit z art. 23 ust. 1 pkt 47a: koszt w KPiR po limicie {wynik.koszt_w_kpir} zł.")
    if wynik.informacja is not None:
        print(wynik.informacja)
    if wynik.propozycja_reguly is not None:
        print(zdanie_propozycji(wynik.propozycja_reguly))
    if wynik.rejestr_vat_id is not None:
        print(f"  zasilono rejestr VAT (zakup): rejestr_vat_zakup id={wynik.rejestr_vat_id}")

    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _zdanie_reguly_zakupu(regula: RegulaZakupu) -> str:
    from eliczydlo.kpir.reguly import opis_decyzji

    return (
        f"Reguła zakupu dla NIP {regula.sprzedawca_nip} podpowiada: "
        + opis_decyzji(
            regula.kolumna_kosztu,
            regula.prawo_do_odliczenia,
            regula.proporcja,
            regula.srodek_trwaly,
        )
        + "."
    )




def _podpowiedz_dla_faktury(
    conn: sqlite3.Connection, faktura_id: int
) -> RegulaZakupu | None:
    """Reguła dla NIP sprzedawcy faktury albo `None`. Czysty odczyt;
    brak NIP (faktura spoza KSeF) to brak podpowiedzi."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    wiersz = conn.execute(
        "SELECT sprzedawca_nip FROM faktura_zakupu WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        return None
    return uslugi_kpir.podpowiedz_reguly_zakupu(conn, wiersz[0])


def _polecenie_kpir_reguly_zakupu_lista(args: argparse.Namespace) -> int:
    from eliczydlo.kpir.reguly import opis_decyzji
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    for regula in uslugi_kpir.reguly_zakupow(conn):
        print(
            f"#{regula.regula_id} NIP {regula.sprzedawca_nip}: "
            + opis_decyzji(
                regula.kolumna_kosztu,
                regula.prawo_do_odliczenia,
                regula.proporcja,
                regula.srodek_trwaly,
            )
        )
    prog = cfg.prog_reguly_zakupu
    if prog is None:
        print(
            "Propozycje reguł są wyłączone: config.toml nie ma "
            "[kpir] prog_reguly_zakupu, czyli liczby jednakowych "
            "decyzji, po której program może ZAPROPONOWAĆ regułę do "
            "zatwierdzenia. Regułę zapisuje się ręcznie poleceniem "
            "`kpir reguly-zakupu zapisz`."
        )
    else:
        propozycje = uslugi_kpir.propozycje_regul_zakupu(cfg, conn)
        if not propozycje:
            print(f"Brak nowych propozycji (próg: {prog} jednakowych decyzji).")
        for propozycja in propozycje:
            print(zdanie_propozycji(propozycja))
    conn.close()
    return 0


def _polecenie_kpir_reguly_zakupu_podpowiedz(args: argparse.Namespace) -> int:
    cfg, conn = _otworz_baze(args)
    regula = _podpowiedz_dla_faktury(conn, args.faktura_id)
    print(
        _zdanie_reguly_zakupu(regula)
        if regula is not None
        else "Brak reguły dla tego sprzedawcy — księgowanie bez podpowiedzi."
    )
    conn.close()
    return 0


def _polecenie_kpir_reguly_zakupu_zapisz(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import KpirError
    from eliczydlo.core.kwoty import parsuj_proporcje_ulamek
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        regula_id = uslugi_kpir.dodaj_regule_zakupu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"kpir reguly-zakupu zapisz {args.nip}"),
            sprzedawca_nip=args.nip,
            kolumna_kosztu=args.kolumna,
            prawo_do_odliczenia=args.odliczenie,
            proporcja=parsuj_proporcje_ulamek(args.proporcja) if args.proporcja else None,
            srodek_trwaly=args.srodek_trwaly,
        )
        print(f"Zapisano regułę księgowania zakupu id={regula_id} dla NIP {args.nip}.")
        conn.close()
        return 0
    except (KpirError, ValueError) as e:
        # Nieczytelna --proporcja (`NieprawidloweDaneError`, podklasa ValueError) i odmowy
        # walidacji reguły (`kpir.regula_*`).
        print(f"BŁĄD: {e}")
        conn.close()
        return 1


def _polecenie_kpir_reguly_zakupu_usun(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import KpirError
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_kpir.usun_regule_zakupu(
            cfg,
            conn,
            args.id,
            kontekst=_kontekst(cfg, f"kpir reguly-zakupu usun {args.id}"),
        )
        print(f"Usunięto regułę księgowania zakupu id={args.id}.")
        conn.close()
        return 0
    except KpirError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1


def _polecenie_kpir_reguly_zakupu_odrzuc(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import KpirError
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_kpir.odrzuc_propozycje_reguly(
            cfg,
            conn,
            args.nip,
            kontekst=_kontekst(cfg, f"kpir reguly-zakupu odrzuc {args.nip}"),
        )
        print(
            f"Odrzucono propozycję reguły dla NIP {args.nip} — nie wróci, "
            "dopóki decyzje księgowania wyglądają tak samo."
        )
        conn.close()
        return 0
    except KpirError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1


def _polecenie_kpir_zaksieguj_zakup_zagraniczny(args: argparse.Namespace) -> int:
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.uslugi import kpir as uslugi_kpir
    from eliczydlo.uslugi import zakupy_zagraniczne as uslugi_zakupy_zagraniczne

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "kpir zaksięguj zakup-zagraniczny"),
            numer_faktury=args.numer,
            nazwa_dostawcy=args.dostawca,
            kraj_dostawcy=args.kraj,
            nr_vat_dostawcy=args.nr_vat,
            data_wystawienia=args.data_wystawienia,
            data_wykonania=args.data_wykonania,
            data_zaplaty=args.data_zaplaty,
            waluta=args.waluta,
            kwota_netto=args.netto,
            kwota_vat=args.vat,
            kurs_nbp=args.kurs,
            tabela_nbp=args.tabela,
            kurs_vat=args.kurs_vat,
            tabela_vat=args.tabela_vat,
            usluga_zwolniona=None if args.usluga_zwolniona is None else args.usluga_zwolniona == "tak",
            vat_do_kosztow=args.vat_do_kosztow,
            opis=args.opis,
            kolumna_kosztu=args.kolumna,
            srodek_trwaly=args.srodek_trwaly,
            odliczenie=args.odliczenie,
        )
    except (
        ValueError,
        KonfiguracjaError,
        KpirError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Zaksięgowano zakup zagraniczny: faktura_zakupu id={wynik.faktura_zakupu_id}, "
        f"kpir_wpis id={wynik.kpir_wpis_id}, koszt {wynik.koszt_pln} zł "
        f"(netto {wynik.netto_pln} zł)."
    )
    print(f"  {wynik.opis_kosztu}")
    print(f"  {wynik.opis_vat}")
    if wynik.rejestr_import_id is not None:
        print(
            f"  (rejestr_vat_import_uslug id={wynik.rejestr_import_id}, "
            f"rejestr_vat_zakup id={wynik.rejestr_zakup_id})"
        )
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_kpir_zaksieguj_przychod(args: argparse.Namespace) -> int:
    from decimal import Decimal, InvalidOperation

    from eliczydlo.core import stop_9a
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        kwota = Decimal(args.kwota)
    except InvalidOperation:
        print(f"BŁĄD: --kwota {args.kwota!r} nie jest poprawną liczbą.")
        return 1

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "kpir zaksięguj przychód"),
            rok=args.rok,
            miesiac=args.miesiac,
            data_zdarzenia=date.fromisoformat(args.data),
            nip_kontrahenta=args.nip,
            nazwa_kontrahenta=args.nazwa,
            opis=args.opis,
            kwota_netto=kwota,
            nip_pracodawcow=cfg.nip_pracodawcow,
            nr_ksef=args.nr_ksef,
            potwierdzono_9a=args.potwierdz_9a,
            zrodlo_id=args.zrodlo_id,
            nr_dowodu=args.nr_dowodu,
        )
    except PodatkiError as e:
        if e.kod != "podatki.ryzyko_utraty_liniowego":
            raise
        print(f"ZABLOKOWANE (art. 9a ust. 3 ustawy o PIT): {e}")
        print(
            "Jeśli zakres usług NIE pokrywa się z obowiązkami pracowniczymi, "
            "powtórz polecenie z --potwierdz-9a."
        )
        conn.close()
        return 1
    except (
        ValueError,
        KpirError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Zaksięgowano przychód jako kpir_wpis id={wynik.wpis_id}.")
    if wynik.ostrzezenie is not None:
        print(f"OSTRZEŻENIE: {wynik.ostrzezenie}")
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_kpir_zamknij(args: argparse.Namespace) -> int:
    from eliczydlo.kpir import zamkniecie
    from eliczydlo.uslugi import kpir as uslugi_kpir
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg, conn = _otworz_baze(args)
    try:
        eksport = uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, "kpir zamknij miesiąc"),
            mimo_ostrzezen=args.mimo_ostrzezen,
            uzasadnienie=args.uzasadnienie,
        )
    except KpirError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    except RozliczenieError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Miesiąc {args.okres} zamknięty — edycja zablokowana (wyjątek: kol. 3, nr KSeF).")
    _wypisz_eksport(eksport)
    conn.close()
    return 0


def _polecenie_kpir_natura(args: argparse.Namespace) -> int:
    """`kpir natura --wpis ID --kwota KWOTA`: wynagrodzenie w naturze, którego koszt jest też w innej
    kolumnie wpisu (objaśnienie 22 pkt 2 lit. b). Ta sama funkcja co okno i strona."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        usunieto = uslugi_kpir.ustaw_wynagrodzenie_natura(
            cfg,
            conn,
            wpis_id=args.wpis,
            kwota=args.kwota,
            kontekst=_kontekst(cfg, "kpir natura"),
        )
    except (KpirError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    if usunieto:
        print(f"Wpis KPiR id={args.wpis}: wynagrodzenie w naturze usunięte (kwota 0 zdejmuje wpis).")
    else:
        print(f"Wpis KPiR id={args.wpis}: wynagrodzenie w naturze {args.kwota} zł zapisane.")
    conn.close()
    return 0


def _polecenie_kpir_status(args: argparse.Namespace) -> int:
    from eliczydlo.kpir import stan as kpir_stan
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    rok = args.rok or cfg.data_rozpoczecia.year

    stan = kpir_stan.stan_ksiegi(conn, rok)
    print(kpir_stan.formatuj_stan_ksiegi(stan))

    #: `uslugi.kpir.sprawdz_ciaglosc_remanentow` była bramą bez
    # wołającego — czysty odczyt, z założenia bezpieczny do wołania przy
    # każdym odświeżeniu ekranu (patrz jej docstring). `kpir status` jest
    # dokładnie takim ambientowym poleceniem, więc to jego naturalne
    # miejsce, nie tylko przy samym zapisie remanentu.
    ciaglosc = uslugi_kpir.sprawdz_ciaglosc_remanentow(cfg, conn, rok)
    _wypisz_ciaglosc_remanentow(ciaglosc)

    conn.close()
    return 0


def _parsuj_pozycje_dekretu(wpisy: list[str]):
    """Zamienia `--pozycja KONTO:STRONA:KWOTA[:OPIS]` na pozycje dekretu.

    Kwota UJEMNA jest dopuszczalna i znaczy storno czerwone — CLI jej nie
    odrzuca, bo to jedyna metoda korekty w tym programie.
    Parsowanie kwoty idzie przez `core.kwoty.parsuj_kwote`, więc
    „1 234,56” i „1234.56” znaczą to samo, tak jak wszędzie indziej."""
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.ksiegi.dziennik import PozycjaDekretu
    from eliczydlo.ksiegi.model import Strona

    pozycje = []
    for numer_wpisu, wpis in enumerate(wpisy, start=1):
        czesci = wpis.split(":")
        if len(czesci) < 3 or len(czesci) > 4:
            raise ValueError(
                f"Pozycja {numer_wpisu} („{wpis}”) nie ma formatu "
                "KONTO:STRONA:KWOTA[:OPIS], np. „200:Wn:1230,00:FV 1/2027”."
            )
        konto_numer, strona, kwota_tekst = czesci[0], czesci[1], czesci[2]
        opis = czesci[3] if len(czesci) == 4 else None
        if strona not in ("Wn", "Ma"):
            raise ValueError(
                f"Pozycja {numer_wpisu} („{wpis}”) ma stronę „{strona}” — "
                "dopuszczalne są wyłącznie „Wn” i „Ma”."
            )
        strona_zapisu: Strona = "Wn" if strona == "Wn" else "Ma"
        pozycje.append(
            PozycjaDekretu(
                konto_numer=konto_numer.strip(),
                strona=strona_zapisu,
                kwota=parsuj_kwote(kwota_tekst),
                opis=opis,
            )
        )
    return pozycje


def _polecenie_ksiegi_okres_otworz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi okres otworz {args.nazwa}"),
        nazwa=args.nazwa,
        data_od=date.fromisoformat(args.od),
        data_do=date.fromisoformat(args.do),
    )
    dni = (date.fromisoformat(args.do) - date.fromisoformat(args.od)).days + 1
    print(f"Okres obrotowy „{args.nazwa}” (id {okres_id}) otwarty: {args.od} — {args.do} ({dni} dni).")
    if dni > 366:
        print(
            "  Okres dłuższy niż rok — to jest dopuszczalne (pierwszy okres "
            "wolno połączyć z rokiem następnym)."
        )
    conn.close()
    return 0


def _polecenie_ksiegi_likwidacja_otworz(args: argparse.Namespace) -> int:
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        wynik = klienci_polecenia.otworz_likwidacje(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"ksiegi likwidacja otworz {args.data}"),
            data_tekst=args.data,
            podstawa=args.podstawa,
        )
    except (NieprawidloweDaneError, KsiegiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    if wynik.okres_przed_zamkniety:
        stan_przed = "był już zamknięty"
    else:
        stan_przed = (
            f"jest nadal otwarty: zamknij go poleceniem `ksiegi zamknij --okres {wynik.okres_przed_id}`"
        )
    print(
        f"Likwidacja otwarta {wynik.data_otwarcia.isoformat()} (zdarzenie nr {wynik.likwidacja_id}).\n"
        f"  Okres „{wynik.okres_przed_nazwa}” kończy się {wynik.ostatni_dzien_okresu_przed.isoformat()} i {stan_przed}.\n"
        f"  Okres „{wynik.okres_likwidacji_nazwa}” do {wynik.koniec_okresu_likwidacji.isoformat()}."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_likwidacja_ogloszenie(args: argparse.Namespace) -> int:
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        wynik = klienci_polecenia.wpisz_ogloszenie_likwidacji(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"ksiegi likwidacja ogloszenie {args.data}"),
            data_tekst=args.data,
        )
    except (NieprawidloweDaneError, KsiegiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Ogłoszenie o otwarciu likwidacji z dnia {wynik.data_ogloszenia.isoformat()} wpisane.\n"
        f"  Najwcześniejszy podział majątku: {wynik.podzial_najwczesniej.isoformat()} (KSH art. 286 § 1)."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_okres_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    _cfg, conn = _otworz_baze(args)
    okresy = uslugi_ksiegi.okresy(conn)
    if not okresy:
        print("Nie ma ani jednego okresu obrotowego.")
    for okres in okresy:
        print(
            f"{okres.id:>4}  {okres.nazwa:<24} "
            f"{okres.data_od.isoformat()} — {okres.data_do.isoformat()}  {okres.status}"
        )
    conn.close()
    return 0


def _polecenie_ksiegi_konto_zasiej(args: argparse.Namespace) -> int:
    from pathlib import Path as _Path

    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    ile = uslugi_ksiegi.zasiej_plan_kont(
        conn,
        kontekst=_kontekst(cfg, "ksiegi konto zasiej"),
        obowiazuje_od=date.fromisoformat(args.od),
        sciezka_seed=None if args.plik is None else _Path(args.plik),
    )
    print(f"Zasiano {ile} kont, obowiązują od {args.od}.")
    print(
        "  Znaczniki JPK_KR są puste — przypisuje się je leniwie "
        "(`ksiegi konto znacznik`), a nie przy zakładaniu konta."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_konto_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    _cfg, conn = _otworz_baze(args)
    na_dzien = None if args.na_dzien is None else date.fromisoformat(args.na_dzien)
    konta = uslugi_ksiegi.konta(conn, na_dzien=na_dzien)
    if not konta:
        print("Plan kont jest pusty — zasiej go poleceniem `ksiegi konto zasiej`.")
    for konto in konta:
        zamkniete = (
            "" if konto.obowiazuje_do is None else f"  zamknięte {konto.obowiazuje_do.isoformat()}"
        )
        znacznik = "" if konto.znacznik_jpk_kr is None else f"  JPK_KR={konto.znacznik_jpk_kr}"
        print(
            f"{konto.numer:<18} {konto.nazwa:<52} {konto.rodzaj:<14} "
            f"saldo {konto.typ_salda}{znacznik}{zamkniete}"
        )
    conn.close()
    return 0


def _polecenie_ksiegi_konto_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi konto dodaj {args.numer}"),
        numer=args.numer,
        nazwa=args.nazwa,
        rodzaj=args.rodzaj,
        typ_salda=args.typ_salda,
        obowiazuje_od=date.fromisoformat(args.od),
        znacznik_jpk_kr=args.znacznik_jpk_kr,
    )
    print(f"Konto {args.numer} „{args.nazwa}” dodane, obowiązuje od {args.od}.")
    conn.close()
    return 0


def _polecenie_ksiegi_konto_zamknij(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.zamknij_konto(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi konto zamknij {args.numer}"),
        numer=args.numer,
        obowiazuje_do=date.fromisoformat(args.do),
    )
    print(
        f"Konto {args.numer} zamknięte z dniem {args.do}. Zapisy sprzed tej "
        "daty zostają — konto z zapisami nie znika z planu."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_konto_znacznik(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.ustaw_znacznik_jpk_kr(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi konto znacznik {args.numer}"),
        numer=args.numer,
        znacznik=args.znacznik,
    )
    print(f"Konto {args.numer}: znacznik JPK_KR = {args.znacznik}.")
    conn.close()
    return 0


def _polecenie_ksiegi_dekret_ksieguj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    pozycje = _parsuj_pozycje_dekretu(args.pozycja)
    dekret_id = uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi dekret ksieguj {args.opis}"),
        data_operacji=date.fromisoformat(args.data_operacji),
        data_zaksiegowania=date.fromisoformat(args.data_ksiegowania),
        opis=args.opis,
        pozycje=pozycje,
        dokument_id=args.dokument_id,
        typ_dowodu=args.typ_dowodu,
        uzasadnienie_dowodu=args.uzasadnienie_dowodu,
        wykaz_dowodow=args.wykaz_dowodow,
    )
    print(f"Dekret {dekret_id} zaksięgowany ({len(pozycje)} pozycji).")
    conn.close()
    return 0


def _polecenie_ksiegi_dekret_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    _cfg, conn = _otworz_baze(args)
    dekrety = uslugi_ksiegi.dekrety_okresu(conn, args.okres)
    if not dekrety:
        print(f"W okresie {args.okres} nie ma ani jednego dekretu.")
    for wiersz in dekrety:
        print(
            f"{wiersz['id']:>5}  nr {wiersz['numer']:<5} "
            f"{wiersz['data_operacji']}  {wiersz['status']:<13} {wiersz['opis']}"
        )
    conn.close()
    return 0


def _polecenie_ksiegi_dekret_storno(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    storno_id = uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi dekret storno {args.dekret}"),
        dekret_id=args.dekret,
        data_zaksiegowania=date.fromisoformat(args.data_ksiegowania),
        opis=args.opis,
    )
    print(
        f"Storno czerwone: dekret {storno_id} zdejmuje kwoty dekretu "
        f"{args.dekret} (kwoty ujemne po tych samych stronach, obroty kont "
        "nie rosną)."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_dekret_sprzedaz(args: argparse.Namespace) -> int:
    """`ksiegi dekret sprzedaz` — sklejka faktury sprzedaży z dziennikiem
    ksiąg handlowych.

    Bez `try/except`: cała grupa `ksiegi` propaguje wyjątki domenowe bez
    zmiany typu (patrz `test_odpis_bez_stawki_bilansowej_zatrzymuje_
    polecenie` w `test_cli_ksiegi_amortyzacja.py`) — ujednolicenie na
    kształt `kpir` (`return 1` i zdanie) jest wypisanym punktem
    odłożonym dotykającym wszystkich poleceń grupy, nie tylko nowych."""
    from eliczydlo.uslugi import ksiegi_dokumenty

    cfg, conn = _otworz_baze(args)
    wynik = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg,
        conn,
        kontekst=_kontekst(cfg, f"ksiegi dekret sprzedaz {args.faktura_id}"),
        faktura_id=args.faktura_id,
        termin=date.fromisoformat(args.termin),
        konta={"przychod": args.konto_przychodu},
    )
    print(
        f"Faktura sprzedaży id={args.faktura_id} zadekretowana: dekret "
        f"{wynik.dekret_id}."
    )
    if wynik.rozrachunek_id is not None:
        print(
            f"  rozrachunek {wynik.rozrachunek_id} na koncie "
            f"{wynik.konto_rozrachunkowe}"
        )
    conn.close()
    return 0


def _polecenie_ksiegi_dekret_zakup(args: argparse.Namespace) -> int:
    """`ksiegi dekret zakup` — dekret I zasilenie rejestru VAT zakupu
    jednym wywołaniem, jedną transakcją (:
    `--odliczenie` i `--srodek-trwaly` są OBOWIĄZKOWE, bez wartości
    domyślnej w żadnej warstwie).

    Bez `try/except` — patrz uzasadnienie w `_polecenie_ksiegi_dekret_
    sprzedaz` wyżej: cała grupa `ksiegi` propaguje wyjątki domenowe bez
    zmiany typu, także niepoprawną `--proporcja` (`NieprawidloweDaneError`)
    i odmowę `rejestr_vat.model.zasilanie_zakup` (`ValueError`) przy
    `--odliczenie czesciowe` bez sensownej `--proporcja`.

    JEDEN wyjątek od tej zasady: odmowa `faktury.faktura_testowa` (rozstrzygnięcie
     wariant A). Nie jest awarią programu ani błędem w danych
    wejściowych polecenia — jest ODPOWIEDZIĄ dla właściciela: ta
    faktura pochodzi ze środowiska testowego KSeF i do ksiąg nie
    wejdzie. Ślad stosu w tym miejscu udawałby usterkę i zasłaniałby
    treść odmowy, która niesie DROGĘ WYJŚCIA (`ksef pomin`, praca na
    środowisku produkcyjnym)."""
    from eliczydlo.core.kwoty import parsuj_proporcje_ulamek
    from eliczydlo.uslugi import ksiegi_dokumenty

    cfg, conn = _otworz_baze(args)
    proporcja = parsuj_proporcje_ulamek(args.proporcja) if args.proporcja is not None else None
    try:
        wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"ksiegi dekret zakup {args.faktura_id}"),
            faktura_id=args.faktura_id,
            konto_kosztu=args.konto_kosztu,
            termin=date.fromisoformat(args.termin),
            odliczenie=args.odliczenie,
            proporcja=proporcja,
            srodek_trwaly=args.srodek_trwaly == "tak",
        )
    except (BladFormularzaFakturyError, FakturyError) as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1
    print(
        f"Faktura zakupu id={args.faktura_id} zadekretowana: dekret "
        f"{wynik.dekret_id}."
    )
    if wynik.kurs is not None:
        zrodlo = "z faktury" if wynik.kurs.zrodlo == "faktura" else "z NBP dla dnia operacji"
        print(
            f"  kurs {wynik.kurs.waluta} {str(wynik.kurs.kurs).replace('.', ',')} "
            f"(tabela {wynik.kurs.tabela}, dzień kursu {wynik.kurs.data_kursu.isoformat()}, {zrodlo})."
        )
    # Bez gałęzi `else`: `rejestr_vat_id` jest tu ZAWSZE ustawione.
    # Jedyny przypadek, w którym rejestr VAT nie powstawał (faktura od
    # sprzedawcy testowego), kończy się teraz odmową wyżej — komunikat
    # "rejestr VAT NIE zasilony" był gałęzią martwą i mówił nieprawdę:
    # sugerował zadekretowany dokument bez podatku naliczonego, czyli
    # dokładnie tę rozbieżność, której zabrania odmowa
    # `faktury.faktura_testowa`.
    print(f"  zasilono rejestr VAT (zakup): rejestr_vat_zakup id={wynik.rejestr_vat_id}")
    conn.close()
    return 0


def _polecenie_ksiegi_rozrachunki_domknij(args: argparse.Namespace) -> int:
    """`ksiegi rozrachunki domknij` — dopasowania bankowe na dekrety
    wpłat i rozliczenia rozrachunków."""
    from eliczydlo.uslugi import ksiegi_dokumenty

    cfg, conn = _otworz_baze(args)
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg,
        conn,
        kontekst=_kontekst(cfg, "ksiegi rozrachunki domknij"),
        od=date.fromisoformat(args.od) if args.od else None,
        do=date.fromisoformat(args.do) if args.do else None,
    )
    if not wynik.domkniete and not wynik.pominiete:
        print("Brak pozycji wyciągu do domknięcia.")
    for d in wynik.domkniete:
        print(
            f"  pozycja {d.pozycja_id}: rozrachunek {d.rozrachunek_id} "
            f"domknięty dekretem {d.dekret_id} (kwota {d.kwota} zł, "
            f"rozliczenie {d.rozliczenie_id})."
        )
    for p in wynik.pominiete:
        print(f"  pozycja {p.pozycja_id} POMINIĘTA: {p.powod}")
    conn.close()
    return 0


def _polecenie_ksiegi_bilans_otwarcia(args: argparse.Namespace) -> int:
    """Bilans otwarcia jako PIERWSZY dekret spółki.

    Osobne polecenie, a nie `dekret ksieguj --rodzaj`: bilansu otwarcia
    obowiązują warunki, których zwykły dekret nie zna (jeden na okres,
    wyłącznie w okresie pierwszym, data równa początkowi okresu), a flaga
    przy poleceniu ogólnym kazałaby je wszystkie sprawdzać po stronie
    CLI albo nie sprawdzać wcale."""
    from eliczydlo.ksiegi.bilans_otwarcia import PozycjaBilansuOtwarcia
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    pozycje = [
        PozycjaBilansuOtwarcia(
            konto_numer=p.konto_numer, strona=p.strona, kwota=p.kwota
        )
        for p in _parsuj_pozycje_dekretu(args.pozycja)
    ]
    dekret_id = uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi bilans-otwarcia okres {args.okres}"),
        okres_id=args.okres,
        pozycje=pozycje,
        opis=args.opis,
    )
    print(
        f"Bilans otwarcia zaksięgowany dekretem {dekret_id} "
        f"({len(pozycje)} pozycji). W zestawieniu obrotów i sald stoi w "
        "kolumnie bilansu otwarcia, a nie w obrotach okresu."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_amortyzacja_stawka(args: argparse.Namespace) -> int:
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi amortyzacja stawka {args.srodek}"),
        srodek_trwaly_id=args.srodek,
        stawka=parsuj_kwote(args.stawka),
    )
    print(
        f"Składnik {args.srodek}: stawka amortyzacji BILANSOWEJ ustalona na "
        f"{args.stawka}. Stawka podatkowa zostaje nietknięta — równość obu "
        "jest polityką rachunkowości spółki, a nie regułą programu."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_amortyzacja_samochod(args: argparse.Namespace) -> int:
    """`ksiegi amortyzacja samochod`: rodzaj napędu i emisja CO2 samochodu osobowego społki
    (limit odpisu z art. 16 ust. 1 pkt 4 ustawy o CIT)."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    from eliczydlo.bledy import BladProgramuError
    cfg, conn = _otworz_baze(args)
    try:
        uslugi_ksiegi.ustaw_dane_samochodu(
            conn,
            kontekst=_kontekst(cfg, f"ksiegi amortyzacja samochod {args.srodek}"),
            srodek_trwaly_id=args.srodek,
            emisja_co2=args.emisja_co2,
            naped=args.naped,
        )
    except BladProgramuError as blad:
        print(blad)
        return 1
    finally:
        conn.close()
    print(f"Składnik {args.srodek}: napęd {args.naped}, emisja CO2 {args.emisja_co2 or 'brak'} g/km.")
    return 0


def _polecenie_cit_zle_dlugi_kandydaci(args: argparse.Namespace) -> int:
    """`cit zle-dlugi kandydaci`: rozrachunki, przy których ulga z art. 18f czeka na wpis."""
    from eliczydlo.uslugi import cit as uslugi_cit

    cfg, conn = _otworz_baze(args)
    try:
        dzien = date.fromisoformat(args.na_dzien) if args.na_dzien else date.today()
        kandydaci = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=dzien)
    finally:
        conn.close()
    if not kandydaci:
        print(f"Brak rozrachunków do ujęcia ulgi z art. 18f na dzień {dzien.isoformat()}.")
        return 0
    for k in kandydaci:
        print(
            f"rozrachunek {k.rozrachunek_id}: {k.rodzaj}, NIP {k.kontrahent_nip}, "
            f"pozostało {k.pozostalo} zł, termin {k.termin.isoformat()}, "
            f"90. dzień {k.dzien_90.isoformat()}, etap {k.etap}"
        )
    return 0


def _polecenie_cit_zle_dlugi_ujmij(args: argparse.Namespace) -> int:
    """`cit zle-dlugi ujmij`: wpis korekty z art. 18f dla jednego rozrachunku."""
    from eliczydlo.uslugi import cit as uslugi_cit

    from eliczydlo.bledy import BladProgramuError
    cfg, conn = _otworz_baze(args)
    try:
        roznica_id = uslugi_cit.ujmij_zly_dlug(
            conn,
            kontekst=_kontekst(cfg, f"cit zle-dlugi ujmij {args.rozrachunek}"),
            rozrachunek_id=args.rozrachunek,
            na_dzien=date.fromisoformat(args.na_dzien) if args.na_dzien else date.today(),
            potwierdzam_warunki=args.potwierdzam,
            koszt_tekst=args.koszt,
        )
    except BladProgramuError as blad:
        print(blad)
        return 1
    finally:
        conn.close()
    print(f"Ujęto korektę z art. 18f CIT jako różnicę nr {roznica_id}.")
    return 0


def _polecenie_cit_samochod_nkup(args: argparse.Namespace) -> int:
    """`cit samochod nkup`: nkup z limitu kosztu samochodu osobowego, leasing (pkt 49a) albo
    używanie (pkt 51). Program liczy nadwyżkę, człowiek podaje dane umowy i samochodu."""
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.uslugi import cit as uslugi_cit

    from eliczydlo.bledy import BladProgramuError
    cfg, conn = _otworz_baze(args)
    try:
        roznica_id = uslugi_cit.ujmij_nkup_samochodu(
            conn,
            kontekst=_kontekst(cfg, f"cit samochod nkup {args.rodzaj}"),
            okres_id=args.okres,
            data_ujecia=date.fromisoformat(args.data),
            rodzaj=args.rodzaj,
            kwota=parsuj_kwote(args.kwota),
            opis=args.opis,
            naped=args.naped,
            emisja_co2=args.emisja_co2,
            wartosc_samochodu=None if args.wartosc is None else parsuj_kwote(args.wartosc),
            czesc_objeta_limitem=None if args.czesc is None else parsuj_kwote(args.czesc),
        )
    except BladProgramuError as blad:
        print(blad)
        return 1
    finally:
        conn.close()
    print(f"Ujęto nkup z limitu samochodu ({args.rodzaj}) jako różnica nr {roznica_id}.")
    return 0


def _polecenie_ksiegi_amortyzacja_plan(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    _cfg, conn = _otworz_baze(args)
    plan = uslugi_ksiegi.plan_amortyzacji(conn, args.srodek)
    if not plan:
        print(
            f"Składnik {args.srodek} nie ma ani jednej raty amortyzacji. "
            "Sprawdź stawki i datę przyjęcia."
        )
    else:
        print(f"{'miesiąc':<9} {'bilansowa':>12} {'podatkowa':>12} {'różnica':>12}  księga")
        for rata in plan:
            ksiega = f"dekret {rata.dekret_id}" if rata.zaksiegowany else "—"
            print(
                f"{rata.miesiac:<9} {str(rata.kwota_bilansowa):>12} "
                f"{str(rata.kwota_podatkowa):>12} {str(rata.roznica):>12}  {ksiega}"
            )
    conn.close()
    return 0


def _polecenie_ksiegi_amortyzacja_ksieguj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=_kontekst(
            cfg, f"ksiegi amortyzacja ksieguj {args.srodek} {args.miesiac}"
        ),
        srodek_trwaly_id=args.srodek,
        miesiac=args.miesiac,
    )
    print(
        f"Odpis {wynik.kwota} zł za {wynik.miesiac} zaksięgowany dekretem "
        f"{wynik.dekret_id}: Wn 400, Ma {wynik.konto_umorzenia}."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_polityka_ustal(args: argparse.Namespace) -> int:
    """Polityka rachunkowości jako wersjonowany wiersz.

    Wszystkie pozycje pakietu uproszczeń są WYMAGANE i żadna nie ma
    wartości domyślnej — to nie jest surowość interfejsu, tylko treść
    decyzji uproszczenie wpisane przez program byłoby rezygnacją z
    informacji, której nikt nie podjął. Uchwała organu zatwierdzającego
    jest wymagana z tego samego powodu."""
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    polityka_id = uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi polityka ustal {args.od}"),
        obowiazuje_od=date.fromisoformat(args.od),
        uchwala_data=date.fromisoformat(args.uchwala_data),
        uchwala_oznaczenie=args.uchwala,
        zalacznik_sprawozdania=args.zalacznik,
        wariant_rzis=args.wariant,
        odroczony_podatek=args.odroczony_podatek,
        amortyzacja_bilansowa=args.amortyzacja_bilansowa,
        prog_istotnosci_rmk=parsuj_kwote(args.prog_istotnosci),
        leasing=args.leasing,
        rachunek_przeplywow=args.przeplywy,
        konto_emerytalne=args.konto_emerytalne,
        metoda_wyceny=args.metoda_wyceny,
    )
    print(
        f"Polityka rachunkowości {polityka_id} obowiązuje od {args.od} "
        f"(uchwała: {args.uchwala} z {args.uchwala_data}). Poprzednia, jeśli "
        "była, została DOMKNIĘTA dniem poprzedzającym — okresy już zamknięte "
        "zostają policzone regułami, które wtedy obowiązywały."
    )
    conn.close()
    return 0


def _polecenie_ksiegi_polityka_dokumentacja(args: argparse.Namespace) -> int:
    """Wydruk dokumentacji polityki rachunkowości (UoR art. 10) do katalogu
    ksiąg roku. Ta sama usługa co okno i strona, więc plik jest identyczny."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    na_dzien = date.fromisoformat(args.na_dzien)
    sciezka = uslugi_ksiegi.eksportuj_dokumentacje_polityki(
        cfg,
        conn,
        kontekst=_kontekst(cfg, f"ksiegi polityka dokumentacja {na_dzien.isoformat()}"),
        na_dzien=na_dzien,
    )
    print(f"Dokumentacja polityki zapisana: {sciezka}")
    conn.close()
    return 0


def _polecenie_ksiegi_polityka_pokaz(args: argparse.Namespace) -> int:
    """Polityka obowiązująca danego dnia razem z listą uproszczeń.

    Wypisuje UPROSZCZENIA, a nie same wartości kolumn: właściciel ma
    zobaczyć, z jakiej informacji jednostka zrezygnowała, bo to jest
    jedyna treść tej tabeli, której nie widać nigdzie indziej."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    _cfg, conn = _otworz_baze(args)
    na_dzien = date.today() if args.na_dzien is None else date.fromisoformat(args.na_dzien)
    polityka = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=na_dzien)
    conn.close()
    if polityka is None:
        print(
            f"Na dzień {na_dzien.isoformat()} nie ma ustalonej polityki "
            "rachunkowości. Program nie wybiera wariantu sprawozdania ani "
            "zakresu uproszczeń za jednostkę — zapisz politykę poleceniem "
            "`ksiegi polityka ustal`."
        )
        return 1
    do = "nadal" if polityka.obowiazuje_do is None else polityka.obowiazuje_do.isoformat()
    print(
        f"Polityka rachunkowości {polityka.id}: "
        f"{polityka.obowiazuje_od.isoformat()} — {do}"
    )
    print(
        f"  Uchwała: {polityka.uchwala_oznaczenie} z "
        f"{polityka.uchwala_data.isoformat()}"
    )
    print(
        f"  Sprawozdanie: załącznik nr {polityka.zalacznik_sprawozdania}, "
        f"RZiS w wariancie {polityka.wariant_rzis}"
    )
    print("  Uproszczenia:")
    for zdanie in polityka.uproszczenia:
        print(f"    - {zdanie}")
    return 0


def _polecenie_ksiegi_zamknij(args: argparse.Namespace) -> int:
    """Zamknięcie okresu obrotowego: wynik na 860, pieczęć, blokada.

    Wypisuje pieczęć w całości, także gdy wszystko poszło dobrze.
    Suma kontrolna schowana w bazie jest pieczęcią, o której właściciel
    dowiaduje się dopiero przy kontroli — a wtedy jest za późno, żeby
    sprawdzić, czy się zgadza."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    wynik = uslugi_ksiegi.zamknij_okres(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi zamknij okres {args.okres}"),
        okres_id=args.okres,
    )
    conn.close()
    czym = "zysk" if wynik.wynik_finansowy > 0 else "strata"
    dekret = (
        "bez dekretu (okres bez ani jednego obrotu wynikowego)"
        if wynik.dekret_wyniku_id is None
        else f"dekretem {wynik.dekret_wyniku_id}"
    )
    print(f"Okres „{wynik.okres.nazwa}” zamknięty.")
    print(
        f"  Wynik finansowy: {formatuj_kwote(wynik.wynik_finansowy)} ({czym}), "
        f"przeksięgowany {dekret} na konto 860."
    )
    print(f"  Pieczęć: {wynik.suma_kontrolna}")
    print(f"  Wersja reguł: {wynik.wersja_regul}; polityka rachunkowości: {wynik.polityka_id}")
    print(
        "  W tym okresie nie powstanie już żaden dekret — także storno. "
        "Poprawka, o której wiadomo po zamknięciu, jest operacją okresu "
        "bieżącego."
    )
    return 0


def _polecenie_ksiegi_wynik_rozlicz(args: argparse.Namespace) -> int:
    """Przeniesienie salda 860 na 820 albo 801 pod datą uchwały.

    Konto docelowe jest wymagane i nie ma wartości domyślnej: podział
    wyniku jest decyzją organu zatwierdzającego, a domyślne konto byłoby
    uchwałą napisaną przez program."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    dekret_id = uslugi_ksiegi.rozlicz_wynik_finansowy(
        conn,
        kontekst=_kontekst(cfg, f"ksiegi wynik rozlicz {args.data}"),
        data_operacji=date.fromisoformat(args.data),
        konto_docelowe=args.konto,
        opis=args.opis,
    )
    conn.close()
    print(
        f"Wynik przeniesiony z konta 860 na {args.konto} dekretem {dekret_id} "
        f"pod datą {args.data}."
    )
    return 0


def _polecenie_ksiegi_progi(args: argparse.Namespace) -> int:
    """Kategoria jednostki z progów art. 3 ust. 1 pkt 1a i 1b oraz pozycje do zrobienia
    przed zatwierdzeniem. Odczyt: nic nie zapisuje."""
    from decimal import Decimal

    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    ocena = uslugi_ksiegi.progi_jednostki(
        cfg,
        conn,
        okres_id=args.okres,
        kurs_eur=None if args.kurs_eur is None else Decimal(args.kurs_eur),
    )
    conn.close()
    print(f"Kategoria jednostki: {ocena.kategoria}")
    biezacy = ocena.biezacy
    print(
        f"  rok bieżący: aktywa {formatuj_kwote(biezacy.aktywa)}, przychody "
        f"{formatuj_kwote(biezacy.przychody)}, zatrudnienie {biezacy.zatrudnienie} "
        f"(źródło: {ocena.zrodlo_zatrudnienia})"
    )
    if ocena.poprzedni is not None:
        poprzedni = ocena.poprzedni
        print(
            f"  rok poprzedni: aktywa {formatuj_kwote(poprzedni.aktywa)}, przychody "
            f"{formatuj_kwote(poprzedni.przychody)}, zatrudnienie {poprzedni.zatrudnienie} "
            f"(źródło: {ocena.zrodlo_zatrudnienia_poprzedniego})"
        )
    obowiazek = {True: "tak", False: "nie", None: "nie ustalono (brak kursu)"}[ocena.obowiazek_badania]
    print(f"Obowiązek badania (art. 64 ust. 1 pkt 4): {obowiazek}")
    for pozycja in ocena.pozycje:
        print(f"  do zrobienia: {pozycja}")
    return 0


def _polecenie_ksiegi_sprawozdanie_xml(args: argparse.Namespace) -> int:
    """e-Sprawozdanie roku w XML. Plik przechodzi XSD przed zapisem; po zapisie program
    podaje polecenie, którym odnotuje złożenie. Złożenie w portalu robi człowiek."""
    from eliczydlo.core.kwoty import liczba_dziesietna
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    wynik = uslugi_ksiegi.sprawozdanie_xml(
        cfg,
        conn,
        rok=args.rok,
        kurs_eur=None if args.kurs_eur is None else liczba_dziesietna(args.kurs_eur, "kurs EUR"),
        kontekst=_kontekst(cfg, "ksiegi sprawozdanie xml"),
    )
    zalacznik = "nr 5" if wynik.rodzaj == "mala" else "nr 4"
    print(f"Zapisano {wynik.sciezka} ({wynik.wzor}, załącznik {zalacznik}). Plik przechodzi schemat MF.")
    print("Złóż plik w portalu sprawozdawczym, potem odnotuj złożenie:")
    print("  " + uslugi_ksiegi.wskazowka_zlozenia(wynik, cfg.spolka_krs))
    return 0


def _polecenie_ksiegi_sprawozdanie_tekst(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.zapisz_teksty_sprawozdania(
        conn,
        kontekst=_kontekst(cfg, "ksiegi sprawozdanie tekst"),
        rok=args.rok,
        uproszczenia=args.uproszczenia,
        kontynuacja=args.kontynuacja,
        zagrozenie=args.zagrozenie,
        zagrozenie_opis=args.zagrozenie_opis or "",
        informacja_dodatkowa=args.informacja_dodatkowa,
    )
    print(f"Zapisano teksty e-Sprawozdania za {args.rok}.")
    return 0


def _polecenie_ksiegi_zatrudnienie(args: argparse.Namespace) -> int:
    from decimal import Decimal

    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=_kontekst(cfg, "ksiegi zatrudnienie"),
        okres_id=args.okres,
        zatrudnienie=Decimal(args.etaty),
        oswiadczyl=args.oswiadczyl,
        dzien=date.fromisoformat(args.dzien),
    )
    conn.close()
    print(
        f"Zapisano zatrudnienie {args.etaty} etatów dla okresu {args.okres} "
        f"(oświadczenie: {args.oswiadczyl}, {args.dzien})."
    )
    return 0


def _polecenie_ksiegi_podpis(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    def _data(tekst: str | None) -> date | None:
        return None if tekst is None else date.fromisoformat(tekst)

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.zapisz_podpis_i_badanie(
        conn,
        kontekst=_kontekst(cfg, "ksiegi podpis"),
        okres_id=args.okres,
        podpisal=args.podpisal,
        data_podpisu=date.fromisoformat(args.dzien),
        dzialalnosc_data=_data(args.dzialalnosc_dzien),
        badanie_firma=args.badanie_firma,
        badanie_umowa_data=_data(args.badanie_umowa_dzien),
        zarzad_jednoosobowy=True if args.zarzad_jednoosobowy else None,
        czlonkowie=tuple(_czlonek_zarzadu(wpis) for wpis in args.czlonek),
    )
    conn.close()
    print(f"Zapisano podpis sprawozdania dla okresu {args.okres} ({args.podpisal}, {args.dzien}).")
    for wpis in args.czlonek:
        print(f"  członek zarządu: {wpis}")
    return 0


def _czlonek_zarzadu(wpis: str):
    """Wpis `--czlonek` w postaci NAZWISKO:oswiadczenie albo NAZWISKO:odmowa."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    return uslugi_ksiegi.czlonek_zarzadu_z_wpisu(wpis)


def _polecenie_ksiegi_sprawozdanie(args: argparse.Namespace) -> int:
    """Bilans i rachunek zysków i strat z WYPISANĄ kontrolą.

    Kontrola „aktywa = pasywa" drukuje się zawsze, także gdy przechodzi —
    ta sama zasada, co przy zestawieniu obrotów i sald: milczenie znaczy
    też, że nikt nie sprawdził. Niezgodność kończy się kodem wyjścia 1."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    sprawozdanie = uslugi_ksiegi.sprawozdanie(
        cfg,
        conn,
        okres_id=args.okres,
        na_dzien=None if args.na_dzien is None else date.fromisoformat(args.na_dzien),
    )
    plik = (
        uslugi_ksiegi.eksportuj_sprawozdanie(
            cfg,
            conn,
            sprawozdanie,
            kontekst=_kontekst(cfg, "ksiegi sprawozdanie --wydruk"),
        )
        if args.wydruk
        else None
    )
    conn.close()

    print(
        f"Sprawozdanie (załącznik nr {sprawozdanie.zalacznik}, RZiS "
        f"{sprawozdanie.wariant_rzis}) — okres „{sprawozdanie.okres.nazwa}”, "
        f"na dzień {sprawozdanie.na_dzien.isoformat()}"
    )
    if sprawozdanie.okres_poprzedni is None:
        print("Rok poprzedni: brak (pierwszy okres ksiąg albo dzień w środku okresu)")
    else:
        print(f"Rok poprzedni: okres „{sprawozdanie.okres_poprzedni.nazwa}”")
    for etykieta, wiersze in (
        ("AKTYWA", sprawozdanie.aktywa),
        ("PASYWA", sprawozdanie.pasywa),
        ("RACHUNEK ZYSKÓW I STRAT", sprawozdanie.rzis),
    ):
        print(f"  {etykieta}")
        for w in wiersze:
            poprzedni = "brak" if w.kwota_poprzedni is None else formatuj_kwote(w.kwota_poprzedni)
            print(
                f"    {w.pozycja:<9} {w.tytul[:48]:<48} "
                f"{formatuj_kwote(w.kwota):>15} {poprzedni:>15}"
            )
    print(
        f"  Wynik netto: {formatuj_kwote(sprawozdanie.wynik_netto)} "
        f"(z sald kont wynikowych: {formatuj_kwote(sprawozdanie.wynik_z_sald)})"
    )
    # Werdykt liczy `zgadza_sie`, czyli OBIE kontrole (bilans domyka się
    # i wynik netto zgadza się z saldami kont wynikowych) — tę samą
    # właściwość, na której stoi kod wyjścia niżej. Do tej poprawki
    # nagłówek mówił "zgadza się" z jednej kontroli, a trzy wiersze
    # dalej stało zdanie, że sprawozdanie się NIE domyka.
    roznica_bilansu = sprawozdanie.suma_aktywow - sprawozdanie.suma_pasywow
    if sprawozdanie.zgadza_sie:
        werdykt = "zgadza się"
    elif roznica_bilansu:
        werdykt = f"RÓŻNICA {formatuj_kwote(roznica_bilansu)}"
    elif sprawozdanie.wynik_netto != sprawozdanie.wynik_z_sald:
        werdykt = (
            "NIE ZGADZA SIĘ — bilans się domyka, ale wynik netto "
            f"{formatuj_kwote(sprawozdanie.wynik_netto)} różni się od "
            "wyniku z sald kont wynikowych "
            f"{formatuj_kwote(sprawozdanie.wynik_z_sald)}"
        )
    else:
        werdykt = "NIE ZGADZA SIĘ w roku poprzednim: bilans albo wynik się nie domyka"
    print(
        f"  Kontrola — aktywa {formatuj_kwote(sprawozdanie.suma_aktywow)} / "
        f"pasywa {formatuj_kwote(sprawozdanie.suma_pasywow)} — {werdykt}"
    )
    kontrole_poprzedniego = sprawozdanie.kontrole_poprzedniego
    if kontrole_poprzedniego is not None:
        print(
            f"  Kontrola roku poprzedniego — aktywa "
            f"{formatuj_kwote(kontrole_poprzedniego.suma_aktywow)} / pasywa "
            f"{formatuj_kwote(kontrole_poprzedniego.suma_pasywow)} — "
            + ("zgadza się" if not kontrole_poprzedniego.rozbieznosci() else "NIE ZGADZA SIĘ")
        )
    if plik is not None:
        print(f"  Zapisano {plik}")
    if not sprawozdanie.zgadza_sie:
        print(
            "  Sprawozdanie się NIE domyka. To nie jest stan do poprawienia "
            "wpisem: albo kwota trafiła do ksiąg z pominięciem zatwierdzenia "
            "dekretu, albo plik mapowania konto → pozycja jest niepełny."
        )
        return 1
    return 0


def _wiersz_zestawienia(kolumny: list[str]) -> str:
    """Jeden wiersz tabeli zestawienia. Szerokości kolumn są tu, a nie w
    trzech miejscach osobno, bo nagłówek, wiersz konta i wiersz sum mają
    stać w pionie — a stoją w pionie tylko wtedy, gdy liczy je jedna
    funkcja."""
    konto, nazwa, *kwoty = kolumny
    return f"{konto:<20} {nazwa:<40} " + " ".join(f"{k:>15}" for k in kwoty)


def _polecenie_ksiegi_osoba_ustal(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    uslugi_ksiegi.ustal_osobe_ksiag(
        conn,
        kontekst=_kontekst(cfg, "ksiegi osoba ustal"),
        nazwa=args.nazwa,
        od=date.fromisoformat(args.od),
    )
    conn.close()
    print(f"Osoba odpowiedzialna za zapisy od {args.od}: {args.nazwa.strip()}.")
    return 0


def _polecenie_ksiegi_osoba_pokaz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    _cfg, conn = _otworz_baze(args)
    osoby = uslugi_ksiegi.osoby_ksiag(conn)
    conn.close()
    if not osoby:
        print("Nie wskazano osoby odpowiedzialnej za księgi: nowe dekrety są odmawiane.")
    for osoba in osoby:
        print(f"od {osoba.od.isoformat()}: {osoba.nazwa}")
    return 0


def _polecenie_ksiegi_wydruk_dziennika(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    sporzadzenie = (
        date.today() if args.data_sporzadzenia is None else date.fromisoformat(args.data_sporzadzenia)
    )
    plik = uslugi_ksiegi.eksportuj_wydruk_dziennika(
        cfg,
        conn,
        kontekst=_kontekst(cfg, f"ksiegi wydruk-dziennika {args.okres}"),
        okres_id=args.okres,
        data_sporzadzenia=sporzadzenie,
    )
    conn.close()
    print(f"Wydruk dziennika okresu {args.okres}: {plik}")
    return 0


def _polecenie_ksiegi_obroty(args: argparse.Namespace) -> int:
    """Zestawienie obrotów i sald z WYPISANYMI kontrolami.

    Kontrole drukują się zawsze, także gdy przechodzą. „Zgadza się"
    obok liczb kosztuje trzy wiersze, a jego brak uczy właściciela, że
    milczenie znaczy dobrze — podczas gdy milczenie znaczy też, że nikt
    nie sprawdził.

    Niezgodność kończy się kodem wyjścia 1, bo to nie jest ostrzeżenie:
    każdy zatwierdzony dekret ma sumę Wn równą sumie Ma, więc różnica
    nie może pochodzić z poprawnie zaksięgowanego dokumentu."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    na_dzien = None if args.na_dzien is None else date.fromisoformat(args.na_dzien)
    zestawienie = uslugi_ksiegi.obroty_i_salda(
        conn,
        okres_id=args.okres,
        na_dzien=na_dzien,
        syntetycznie=args.syntetycznie,
    )
    plik = (
        polecenia.zapisz_zestawienie_obrotow_csv(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"ksiegi obroty {args.okres}"),
            okres_id=args.okres,
            na_dzien=na_dzien,
            syntetycznie=args.syntetycznie,
        )
        if args.csv
        else None
    )
    conn.close()

    zwiniete = " (analityka doliczona do kont syntetycznych)" if zestawienie.syntetycznie else ""
    print(
        f"Zestawienie obrotów i sald — okres „{zestawienie.okres.nazwa}”, "
        f"{zestawienie.od.isoformat()} — {zestawienie.na_dzien.isoformat()}{zwiniete}"
    )
    print(
        _wiersz_zestawienia(
            ["konto", "nazwa", "BO Wn", "BO Ma", "obroty Wn", "obroty Ma", "saldo Wn", "saldo Ma"]
        )
    )
    if not zestawienie.wiersze:
        print("  W tym okresie nie ma ani jednego zapisu.")
    for w in zestawienie.wiersze:
        print(
            _wiersz_zestawienia(
                [
                    w.konto_numer,
                    w.konto_nazwa[:40],
                    formatuj_kwote(w.bo_wn),
                    formatuj_kwote(w.bo_ma),
                    formatuj_kwote(w.obroty_wn),
                    formatuj_kwote(w.obroty_ma),
                    formatuj_kwote(w.saldo_wn),
                    formatuj_kwote(w.saldo_ma),
                ]
            )
        )
    print(
        _wiersz_zestawienia(
            [
                "RAZEM",
                "",
                formatuj_kwote(zestawienie.suma_bo_wn),
                formatuj_kwote(zestawienie.suma_bo_ma),
                formatuj_kwote(zestawienie.suma_obrotow_wn),
                formatuj_kwote(zestawienie.suma_obrotow_ma),
                formatuj_kwote(zestawienie.suma_sald_wn),
                formatuj_kwote(zestawienie.suma_sald_ma),
            ]
        )
    )

    kontrole = (
        ("bilanse otwarcia", zestawienie.suma_bo_wn, zestawienie.suma_bo_ma),
        ("obroty okresu", zestawienie.suma_obrotow_wn, zestawienie.suma_obrotow_ma),
        ("salda", zestawienie.suma_sald_wn, zestawienie.suma_sald_ma),
    )
    for etykieta, lewa, prawa in kontrole:
        werdykt = (
            "zgadza się" if lewa == prawa else f"RÓŻNICA {formatuj_kwote(lewa - prawa)}"
        )
        print(f"  Kontrola — {etykieta}: Wn {formatuj_kwote(lewa)} / Ma {formatuj_kwote(prawa)} — {werdykt}")
    if plik is not None:
        print(f"  Zapisano {plik}")

    if not zestawienie.zgadza_sie:
        print(
            "  Zestawienie się NIE domyka. Każdy zatwierdzony dekret ma sumę "
            "Wn równą sumie Ma, więc ta różnica nie pochodzi z poprawnie "
            "zaksięgowanego dokumentu: albo kwota trafiła do bazy z pominięciem "
            "zatwierdzenia dekretu, albo odczyt liczy źle."
        )
        return 1
    return 0


def _polecenie_ksiegi_ksiega(args: argparse.Namespace) -> int:
    """Księga główna jednego konta: zapisy chronologicznie i saldo
    narastające.

    Bilans otwarcia jest wypisany jako osobny wiersz PRZED zapisami, bo
    saldo narastające zaczyna się od liczby, która nie pochodzi z żadnej
    pozycji tego okresu — bez tego wiersza czytający musiałby zgadywać,
    skąd wzięła się różnica między sumą kwot a saldem końcowym."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = _otworz_baze(args)
    na_dzien = None if args.na_dzien is None else date.fromisoformat(args.na_dzien)
    ksiega = uslugi_ksiegi.ksiega_glowna(
        conn,
        okres_id=args.okres,
        konto_numer=args.konto,
        na_dzien=na_dzien,
        z_analityka=args.z_analityka,
    )
    plik = (
        polecenia.zapisz_ksiege_glowna_csv(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"ksiegi ksiega {args.okres} {args.konto}"),
            okres_id=args.okres,
            konto_numer=args.konto,
            na_dzien=na_dzien,
            z_analityka=args.z_analityka,
        )
        if args.csv
        else None
    )
    conn.close()

    z_pionem = " wraz z analityką" if args.z_analityka else ""
    print(
        f"Księga główna konta {ksiega.konto.numer} „{ksiega.konto.nazwa}”"
        f"{z_pionem}: {ksiega.od.isoformat()} — {ksiega.do.isoformat()}"
    )
    print(f"  bilans otwarcia: {formatuj_kwote(ksiega.saldo_poczatkowe)} (znak: + Wn, − Ma)")
    if not ksiega.wiersze:
        print("  Ani jednego zapisu w tym okresie.")
    for w in ksiega.wiersze:
        znacznik = "  STORNO" if w.storno else ""
        opis = w.opis_dekretu if w.opis_zapisu is None else f"{w.opis_dekretu} / {w.opis_zapisu}"
        print(
            f"  {w.data_operacji.isoformat()}  nr {w.numer_dekretu:<5} "
            f"{w.konto_numer:<20} {w.strona:<3} {formatuj_kwote(w.kwota):>15} "
            f"saldo {formatuj_kwote(w.saldo_narastajaco):>15}  {opis}{znacznik}"
        )
    print(
        f"  obroty okresu: Wn {formatuj_kwote(ksiega.obroty_wn)}, "
        f"Ma {formatuj_kwote(ksiega.obroty_ma)}"
    )
    print(f"  saldo końcowe: {formatuj_kwote(ksiega.saldo_koncowe)}")
    if plik is not None:
        print(f"  Zapisano {plik}")
    return 0


def _polecenie_cit_profil_ustal(args: argparse.Namespace) -> int:
    """`cit profil ustal` — kartoteka podatkowa spółki.

    `--podstawa` jest WYMAGANA i to nie jest surowość interfejsu:
    stawka 9% zależy od statusu małego podatnika, którego program nie
    umie sprawdzić (limit w euro, przeliczany kursem NBP, od przychodu
    roku poprzedniego). Kartoteka bez podanego źródła statusu byłaby
    stawką wpisaną bez powodu."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        profil_id = polecenia.ustal_profil_cit(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"cit profil ustal {args.od}"),
            obowiazuje_od_tekst=args.od,
            status_podatnika=args.status,
            czestotliwosc_zaliczek=args.zaliczki,
            podstawa=args.podstawa,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Kartoteka podatkowa CIT {profil_id} obowiązuje od {args.od}: "
        f"status {args.status}, zaliczki {args.zaliczki}. Poprzednia, jeśli "
        "była, została DOMKNIĘTA dniem poprzedzającym — rok już policzony "
        "zostaje przy stawce, która wtedy obowiązywała."
    )
    return 0


def _polecenie_cit_profil_pokaz(args: argparse.Namespace) -> int:
    """Kartoteka obowiązująca danego dnia razem ze stawką, którą z niej
    wynika. Brak kartoteki kończy się kodem 1 — bo bez niej nie da się
    policzyć ani zaliczki, ani podatku rocznego."""
    from eliczydlo.podatki import rejestr_regul
    from eliczydlo.uslugi import cit as uslugi_cit

    _cfg, conn = _otworz_baze(args)
    na_dzien = date.today() if args.na_dzien is None else date.fromisoformat(args.na_dzien)
    karta = uslugi_cit.profil_lub_brak(conn, na_dzien=na_dzien)
    conn.close()
    if karta is None:
        print(
            f"Na dzień {na_dzien.isoformat()} nie ma kartoteki podatkowej "
            "spółki. Program nie wybiera stawki CIT za spółkę — zapisz "
            "kartotekę poleceniem `cit profil ustal`."
        )
        return 1
    do = "nadal" if karta.obowiazuje_do is None else karta.obowiazuje_do.isoformat()
    regula = rejestr_regul.obowiazujaca(karta.klucz_stawki, na_dzien)
    print(f"Kartoteka CIT {karta.id}: {karta.obowiazuje_od.isoformat()} — {do}")
    print(f"  Status podatnika: {karta.status_podatnika}")
    print(f"  Podstawa statusu: {karta.podstawa}")
    print(f"  Zaliczki: {karta.czestotliwosc_zaliczek}")
    odpowiedz_38ae = "brak odpowiedzi" if karta.dzialalnosc_38ae is None else karta.dzialalnosc_38ae
    print(f"  Działalność z art. 38ae ust. 4 pkt 1: {odpowiedz_38ae}")
    print(f"  Stawka: {regula.wartosc} ({regula.klucz})")
    print(f"  Źródło stawki: {regula.zrodlo}")
    return 0


def _polecenie_korekty_vat(args: argparse.Namespace) -> int:
    """`korekty-vat` — wpisy człowieka do korekt odliczenia. Każde polecenie woła usługę
    `uslugi.korekty_vat`, tę samą co okno i strona (reguła 4 AGENTS.md)."""
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat

    cfg, conn = _otworz_baze(args)
    try:
        polecenie = args.korekty_vat_polecenie
        if polecenie == "pojazd":
            polecenia.wpisz_pojazd_vat(
                cfg,
                conn,
                faktura_zakupu_id=args.faktura_zakup,
                udzial_procent=args.udzial,
                ewidencja_przebiegu=args.ewidencja_przebiegu,
                przewoz_10_osob=args.przewoz_10_osob,
                srodek_trwaly=args.srodek_trwaly,
                kontekst=_kontekst(cfg, "korekty-vat pojazd"),
            )
            print(f"Pojazd z faktury zakupu #{args.faktura_zakup}: odliczenie {args.udzial} % VAT.")
        elif polecenie == "zmiana-przeznaczenia":
            zmiana_id = polecenia.zmiana_przeznaczenia_vat(
                cfg,
                conn,
                faktura_zakupu_id=args.faktura_zakup,
                data_zmiany_tekst=args.od,
                prawo_do_odliczenia=args.prawo,
                proporcja_tekst=args.proporcja or "",
                rok_oddania_tekst=args.rok_oddania or "",
                miesiac_oddania_tekst=args.miesiac_oddania or "",
                nieruchomosc_tekst=args.nieruchomosc or "",
                kontekst=_kontekst(cfg, "korekty-vat zmiana-przeznaczenia"),
            )
            print(f"Zmiana przeznaczenia zapisana (id {zmiana_id}) od {args.od}.")
            for zdanie in polecenia.zdania_harmonogramu_vat(
                cfg,
                conn,
                args.faktura_zakup,
                kontekst=_kontekst(cfg, "korekty-vat zmiana-przeznaczenia"),
            ):
                print(f"  {zdanie}")
        elif polecenie == "ulga-zle-dlugi":
            okres = polecenia.zastosuj_ulge_zle_dlugi_vat(
                cfg,
                conn,
                faktura_sprzedazy_id=args.faktura_sprzedaz,
                kontekst=_kontekst(cfg, "korekty-vat ulga-zle-dlugi"),
            )
            print(
                f"Ulga na złe długi zastosowana. Korekta podatku należnego (K_19/K_20 ze znakiem "
                f"minus) wejdzie do JPK za {okres}."
            )
        elif polecenie == "proporcja":
            for zdanie in polecenia.zdania_proporcji_vat(
                cfg, conn, args.rok, kontekst=_kontekst(cfg, "korekty-vat proporcja")
            ):
                print(zdanie)
        elif polecenie == "vat26":
            terminy = polecenia.terminy_vat26_pojazdow(
                cfg, conn, kontekst=_kontekst(cfg, "korekty-vat: terminy VAT-26")
            )
            if not terminy:
                print(uslugi_korekty_vat.ZDANIE_BRAKU_TERMINOW_VAT26)
            for t in terminy:
                print(uslugi_korekty_vat.zdanie_terminu_vat26(t))
        else:
            print("Podaj polecenie: pojazd, zmiana-przeznaczenia, ulga-zle-dlugi, proporcja, vat26.")
            return 2
    except (KonfiguracjaError, NieprawidloweDaneError, ArithmeticError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    return 0


def _polecenie_vat_spolki_ustal(args: argparse.Namespace) -> int:
    """`vat-spolki ustal` — kartoteka statusu VAT spółki z o.o.

    `--podstawa` jest wymagana, bo status VAT decyduje o tym, czy sprzedaż jest
    zwolniona z art. 113, a program nie sprawdza, skąd spółka ma ten status.
    Odmowa formy (JDG) przychodzi z bramy w usłudze, przed zapisem."""
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
    from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki

    try:
        obowiazuje_od = date.fromisoformat(args.od)
    except ValueError:
        print(f"ODMOWA: data „{args.od}” nie ma postaci RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        id_kartoteki = uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"vat-spolki ustal {args.od}"),
            obowiazuje_od=obowiazuje_od,
            status_vat=args.status_vat,
            podstawa=args.podstawa,
        )
    except (KonfiguracjaError, NieprawidloweDaneError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Kartoteka statusu VAT spółki {id_kartoteki} obowiązuje od {args.od}: "
        f"status {args.status_vat}. Poprzednia, jeśli była, została DOMKNIĘTA dniem "
        "poprzedzającym."
    )
    return 0


def _polecenie_vat_spolki_lista(args: argparse.Namespace) -> int:
    """`vat-spolki lista` — okresy kartoteki statusu VAT spółki i status na dziś.

    Ta sama usługa `uslugi.vat_spolki.dane` co okno i strona „VAT i JPK”: wiersz i zdanie
    o źródle statusu są identyczne na wszystkich trzech miejscach."""
    from datetime import date as _date

    from eliczydlo.bledy import KonfiguracjaError
    from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki

    cfg, conn = _otworz_baze(args)
    try:
        dane = uslugi_vat_spolki.dane(cfg, conn, dzisiaj=_date.today())
    except KonfiguracjaError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    if not dane.wiersze:
        print("Kartoteka statusu VAT spółki jest pusta. Zapisz ją poleceniem `vat-spolki ustal`.")
    for od, do, status in dane.wiersze:
        print(f"{od} — {do}: {status}")
    print(dane.zrodlo)
    return 0


def _polecenie_cit_roznica_dodaj(args: argparse.Namespace) -> int:
    """`cit roznica dodaj` — jedna korekta dochodu podatkowego.

    Kierunku NIE MA wśród argumentów: bierze się z rodzaju korekty, bo
    koszt niestanowiący kosztu uzyskania przychodu zwiększa dochód
    zawsze, a nie czasem. Argument „kierunek" pozwoliłby wpisać go
    sprzecznie z rodzajem."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.klienci import polecenia
    from eliczydlo.podatki.cit import RODZAJE_ROZNIC

    cfg, conn = _otworz_baze(args)
    try:
        roznica_id = polecenia.dodaj_roznice_cit(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"cit roznica dodaj {args.rodzaj}"),
            okres_obrotowy_id=args.okres,
            data_tekst=args.data,
            rodzaj=args.rodzaj,
            kwota_tekst=args.kwota,
            opis=args.opis,
            podstawa_prawna=args.podstawa_prawna,
            dra=args.dra,
            dzisiaj=date.today(),
            dekret_id=args.dekret,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    opis_rodzaju = RODZAJE_ROZNIC[args.rodzaj]
    print(
        f"Korekta {roznica_id}: {opis_rodzaju.nazwa} — {args.kwota} zł, "
        f"{opis_rodzaju.kierunek} dochód podatkowy."
    )
    return 0


def _polecenie_cit_roznica_usun(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        polecenia.usun_roznice_cit(
            cfg, conn, kontekst=_kontekst(cfg, f"cit roznica usun {args.id}"), roznica_id=args.id
        )
    except BladProgramuError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Korekta {args.id} usunięta z ewidencji różnic.")
    return 0


def _polecenie_cit_roznica_lista(args: argparse.Namespace) -> int:
    """Ewidencja różnic okresu. Pusta lista jest wypisywana WPROST, bo
    znaczy „dochód podatkowy równa się wynikowi rachunkowemu" — a to
    jest twierdzenie, nie brak danych."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import cit as uslugi_cit

    _cfg, conn = _otworz_baze(args)
    pozycje = uslugi_cit.roznice(conn, okres_id=args.okres)
    conn.close()
    if not pozycje:
        print(
            "Ewidencja różnic tego okresu jest pusta — program przyjmuje, że "
            "dochód podatkowy równa się wynikowi rachunkowemu (poza różnicą "
            "amortyzacyjną, którą liczy z kartotek środków trwałych)."
        )
        return 0
    print(f"{'Nr':>4}  {'Ujęto':<10}  {'Kwota':>12}  {'Kierunek':<9}  Rodzaj / opis")
    for r in pozycje:
        print(
            f"{r.id:>4}  {r.data_ujecia.isoformat():<10}  "
            f"{formatuj_kwote(r.kwota):>12}  {r.kierunek:<9}  "
            f"[{r.rodzaj}] {r.opis}"
        )
        print(f"{'':>4}  podstawa prawna: {r.podstawa_prawna}")
    return 0


def _polecenie_cit_zaliczka(args: argparse.Namespace) -> int:
    """Zaliczka CIT narastająco do wskazanego miesiąca.

    Wypisuje CAŁY rachunek — wynik rachunkowy, korekty pozycja po
    pozycji, dochód — a nie samą kwotę do zapłaty. Kwota bez rachunku
    jest liczbą, której nie da się sprawdzić, a właśnie sprawdzenie
    tego przejścia jest treścią pracy przy CIT."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import cit as uslugi_cit

    cfg, conn = _otworz_baze(args)
    wynik = uslugi_cit.zaliczka(cfg, conn, okres_id=args.okres, miesiac=args.miesiac)
    conn.close()

    print(
        f"Zaliczka CIT za okres do {wynik.miesiac} (narastająco, status "
        f"{wynik.status_podatnika}, stawka {wynik.stawka})"
    )
    print(
        f"  Wynik rachunkowy: "
        f"{formatuj_kwote(wynik.dochod.wynik_rachunkowy)}"
    )
    for korekta in wynik.dochod.korekty:
        znak = "+" if korekta.kierunek == "zwieksza" else "-"
        print(
            f"    {znak} {formatuj_kwote(korekta.kwota):>12}  "
            f"[{korekta.rodzaj}] {korekta.opis[:60]}"
        )
    print(f"  Razem korekty: {formatuj_kwote(wynik.dochod.suma_korekt)}")
    print(f"  Dochód podatkowy: {formatuj_kwote(wynik.dochod.dochod)}")
    print(f"  Podstawa opodatkowania: {formatuj_kwote(wynik.podstawa)}")
    print(f"  Podatek narastająco: {formatuj_kwote(wynik.podatek_narastajaco)}")
    print(
        f"  Zaliczki zapłacone: {formatuj_kwote(wynik.zaplacono)} "
        "(pusty rejestr znaczy „nie zapłacono”)"
    )
    print(f"  DO ZAPŁATY: {formatuj_kwote(wynik.do_zaplaty)}")
    print(
        "  Miesiące z planem bez odpisu w księgach (nie wchodzą do dochodu, dopóki nie są zaksięgowane): "
        + (", ".join(wynik.miesiace_do_zaksiegowania) or "brak")
    )
    print(f"  Wersja reguł CIT: {wynik.wersja_regul}")
    return 0


def _polecenie_maly_podatnik_kurs_zapisz(args: argparse.Namespace) -> int:
    """`maly-podatnik kurs zapisz` — pobiera kurs NBP z dnia wskazanego przepisem dla roku
    i zapisuje go jako potwierdzony. Bez kursu nie ma limitu małego podatnika, więc nie ma
    też rozliczenia kwartalnego VAT (JPK_V7K)."""
    from eliczydlo.uslugi import maly_podatnik as uslugi_maly

    cfg, conn = _otworz_baze(args)
    kurs = uslugi_maly.potwierdz_kurs(
        conn,
        kontekst=_kontekst(cfg, f"maly-podatnik kurs zapisz {args.rok}"),
        rok=args.rok,
    )
    conn.close()
    print(
        f"Kurs euro na rok {kurs.rok}: {str(kurs.kurs).replace('.', ',')} (tabela {kurs.tabela} "
        f"z dnia {kurs.data_publikacji.isoformat()}, dzień kursu {kurs.dzien_kursu.isoformat()}). "
        "Limit małego podatnika jest policzony z tego kursu."
    )
    return 0


def _polecenie_maly_podatnik_kurs_pokaz(args: argparse.Namespace) -> int:
    """`maly-podatnik kurs pokaz` — ostatni potwierdzony kurs roku. Brak kończy się kodem 1."""
    from eliczydlo.uslugi import maly_podatnik as uslugi_maly

    _cfg, conn = _otworz_baze(args)
    kurs = uslugi_maly.kurs_potwierdzony(conn, rok=args.rok)
    conn.close()
    if kurs is None:
        print(
            f"Rok {args.rok} nie ma potwierdzonego kursu euro, więc limit małego podatnika "
            f"nie jest ustalony. Zapisz go poleceniem `maly-podatnik kurs zapisz --rok {args.rok}`."
        )
        return 1
    print(
        f"Kurs euro na rok {kurs.rok}: {str(kurs.kurs).replace('.', ',')} (tabela {kurs.tabela} "
        f"z dnia {kurs.data_publikacji.isoformat()}, dzień kursu {kurs.dzien_kursu.isoformat()})."
    )
    return 0


def _polecenie_cit_stawka_potwierdz(args: argparse.Namespace) -> int:
    """`cit stawka potwierdz` — człowiek potwierdza, że nie zachodzą wyłączenia
    z art. 19 ust. 1a i 1c ani zyski kapitałowe. Program zapisuje też kurs NBP
    z pierwszego dnia roboczego roku podatkowego, bo od niego zależy limit
    przychodów. Bez tego zapisu stawka 9% nie przysługuje: program odmawia,
    nie przyjmuje domyślnej."""
    from eliczydlo.uslugi import cit as uslugi_cit

    cfg, conn = _otworz_baze(args)
    potwierdzenie = uslugi_cit.potwierdz_stawke(
        conn,
        kontekst=_kontekst(cfg, f"cit stawka potwierdz {args.okres}"),
        okres_id=args.okres,
        ust_1a=args.wylaczenie_1a == "tak",
        ust_1c=args.wylaczenie_1c == "tak",
        zyski_kapitalowe=args.zyski_kapitalowe == "tak",
    )
    conn.close()
    print(
        f"Potwierdzono warunki stawki {rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, date.today())}% okresu {args.okres}: wyłączenie z ust. 1a "
        f"{'tak' if potwierdzenie.ust_1a else 'nie'}, z ust. 1c "
        f"{'tak' if potwierdzenie.ust_1c else 'nie'}, zyski kapitałowe "
        f"{'tak' if potwierdzenie.zyski_kapitalowe else 'nie'}. Kurs EUR z dnia "
        f"{potwierdzenie.dzien_kursu.isoformat()}: "
        f"{str(potwierdzenie.kurs).replace('.', ',')} (tabela {potwierdzenie.tabela}, "
        f"publikacja {potwierdzenie.data_publikacji.isoformat()})."
    )
    return 0


def _polecenie_cit_stawka_pokaz(args: argparse.Namespace) -> int:
    """`cit stawka pokaz` — ostatnie potwierdzenie warunków stawki okresu.
    Brak potwierdzenia kończy się kodem 1: bez niego stawki 9% nie ma."""
    from eliczydlo.uslugi import cit as uslugi_cit

    _cfg, conn = _otworz_baze(args)
    potwierdzenie = uslugi_cit.potwierdzenie_stawki(conn, okres_id=args.okres)
    conn.close()
    if potwierdzenie is None:
        stawka_9 = rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, date.today())
        print(
            f"Okres {args.okres} nie ma potwierdzenia warunków stawki {stawka_9}%, więc "
            f"stawka {stawka_9}% nie przysługuje. Zapisz je poleceniem `cit stawka potwierdz`."
        )
        return 1
    print(
        f"Okres {args.okres}: wyłączenie z ust. 1a "
        f"{'tak' if potwierdzenie.ust_1a else 'nie'}, z ust. 1c "
        f"{'tak' if potwierdzenie.ust_1c else 'nie'}, zyski kapitałowe "
        f"{'tak' if potwierdzenie.zyski_kapitalowe else 'nie'}. Kurs EUR z dnia "
        f"{potwierdzenie.dzien_kursu.isoformat()}: "
        f"{str(potwierdzenie.kurs).replace('.', ',')} (tabela {potwierdzenie.tabela})."
    )
    return 0


def _polecenie_cit_art38ae_odpowiedz(args: argparse.Namespace) -> int:
    """`cit art38ae odpowiedz --profil N --odpowiedz tak|nie`: odpowiedź o działalności z art. 38ae
    ust. 4 pkt 1 w kartotece CIT. Ta sama funkcja co okno i strona (reguła 4 AGENTS.md)."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    polecenia.ustaw_dzialalnosc_art38ae_cit(
        cfg,
        conn,
        kontekst=_kontekst(cfg, f"cit art38ae odpowiedz nr {args.profil}"),
        profil_id=args.profil,
        odpowiedz=args.odpowiedz,
    )
    conn.close()
    print(f"Kartoteka CIT {args.profil}: działalność z art. 38ae ust. 4 pkt 1 to {args.odpowiedz}.")
    return 0


def _polecenie_cit_art38ae_kurs(args: argparse.Namespace) -> int:
    """`cit art38ae kurs --okres N`: kurs EUR NBP z ostatniego dnia roboczego roku okresu, zapisany
    w dzienniku. Próg art. 38ae następnego roku liczy się z tego kursu; bez niego program odmawia."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    kurs = polecenia.zapisz_kurs_roku_art38ae_cit(
        cfg,
        conn,
        kontekst=_kontekst(cfg, f"cit art38ae kurs {args.okres}"),
        okres_id=args.okres,
    )
    conn.close()
    print(
        f"Zapisano kurs EUR z dnia {kurs.dzien_kursu} do progu art. 38ae okresu {args.okres}: "
        f"{kurs.kurs} (tabela {kurs.tabela}, publikacja {kurs.data_publikacji})."
    )
    return 0


def _polecenie_cit8(args: argparse.Namespace) -> int:
    """`cit cit8 …`: zeznanie CIT-8 za rok. Każde polecenie woła tę samą funkcję
    `klienci.polecenia`, co okno i strona."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.klienci import polecenia
    from eliczydlo.podatki.cit8_odpowiedzi import POLA_WYMAGANE_DO_EKSPORTU

    cfg, conn = _otworz_baze(args)
    try:
        if args.cit8_polecenie == "eksport":
            wynik = polecenia.zapisz_xml_cit8(cfg, conn, args.rok, kontekst=_kontekst(cfg, "cit8 eksport"))
            print(polecenia.wydruk_kontrolny_cit8(wynik))
            return 0
        if args.cit8_polecenie == "odpowiedz":
            polecenia.odpowiedz_cit8(
                cfg,
                conn,
                kontekst=_kontekst(cfg, "cit8 odpowiedz"),
                rok=args.rok,
                pole=args.pole,
                wartosc=args.wartosc,
            )
            print(f"CIT-8 {args.rok}: {args.pole} = {args.wartosc} (zapisano)")
            return 0
        if args.cit8_polecenie == "odpowiedzi":
            dane = polecenia.odpowiedzi_cit8(cfg, conn, kontekst=_kontekst(cfg, "cit8 odpowiedzi"), rok=args.rok)
            for pole in POLA_WYMAGANE_DO_EKSPORTU:
                wartosc = dane.get(pole, "brak odpowiedzi")
                print(f"{pole:<18} {wartosc}")
            return 0
        if args.cit8_polecenie == "strata":
            if args.cit8_strata_polecenie == "dodaj":
                polecenia.zapisz_strate_cit8(
                    cfg,
                    conn,
                    kontekst=_kontekst(cfg, "cit8 strata dodaj"),
                    rok_powstania=args.rok_powstania,
                    kwota_tekst=args.kwota,
                )
                print(f"Strata za {args.rok_powstania} zapisana.")
                return 0
            if args.cit8_strata_polecenie == "odlicz":
                polecenia.odlicz_strate_cit8(
                    cfg,
                    conn,
                    kontekst=_kontekst(cfg, "cit8 strata odlicz"),
                    rok_powstania=args.rok_powstania,
                    rok=args.rok,
                    kwota_tekst=args.kwota,
                    jednorazowe=args.jednorazowe,
                )
                print(
                    f"Odliczenie straty z {args.rok_powstania} za {args.rok} zapisane "
                    f"({'jednorazowe' if args.jednorazowe else 'do ' + rejestr_regul.procent_tekst(rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, date(args.rok, 1, 1)) + '% straty'})."
                )
                return 0
            if args.cit8_strata_polecenie == "usun-odliczenie":
                polecenia.usun_odliczenie_straty_cit8(
                    cfg,
                    conn,
                    kontekst=_kontekst(cfg, "cit8 strata usun-odliczenie"),
                    rok_powstania=args.rok_powstania,
                    rok=args.rok,
                )
                print(f"Odliczenie straty z {args.rok_powstania} za {args.rok} usunięte.")
                return 0
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    raise SystemExit("cit cit8: brak podpolecenia")


def _polecenie_cit_roczne(args: argparse.Namespace) -> int:
    """Zestawienie danych do CIT-8 z opcjonalnym wydrukiem.

    To NIE JEST deklaracja i nie udaje deklaracji — jest zestawieniem,
    z którego CIT-8 wypełnia człowiek. Kontrola kotwicy (`sprawdz`)
    biegnie ZAWSZE i niezgodność kończy się kodem 1: zestawienie, w
    którym dochód nie zgadza się z sumą korekt, jest gorsze niż jego
    brak."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import cit as uslugi_cit

    cfg, conn = _otworz_baze(args)
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=args.okres)
    plik = (
        polecenia.zapisz_wydruk_ewidencji_rocznej_cit(
            cfg, conn, kontekst=_kontekst(cfg, f"cit roczne {args.okres}"), okres_id=args.okres
        )
        if args.wydruk
        else None
    )
    miesiace = uslugi_cit.miesiace_zaliczek(conn, okres_id=args.okres)
    conn.close()

    print(
        f"Dane do CIT-8 — okres „{ewidencja.okres.nazwa}” "
        f"({ewidencja.okres.data_od.isoformat()} – "
        f"{ewidencja.okres.data_do.isoformat()})"
    )
    for pozycja, tytul, kwota in uslugi_cit.wiersze_ewidencji(ewidencja):
        print(f"  {pozycja:<14} {tytul[:70]:<70} {kwota:>14}")
    print(
        "  Miesiące zaliczek ("
        f"{ewidencja.czestotliwosc_zaliczek}): " + ", ".join(miesiace)
    )
    if plik is not None:
        print(f"  Zapisano {plik}")
    print(
        "  To zestawienie NIE jest deklaracją CIT-8 — jest danymi, z których "
        "deklarację wypełnia człowiek. Program nie prowadzi odliczenia "
        "straty z lat ubiegłych."
    )
    try:
        ewidencja.dochod.sprawdz()
    except AssertionError as e:
        print(f"  KOTWICA NIE PRZESZŁA: {e}")
        return 1
    print(f"  Kontrola — dochód = wynik rachunkowy + suma korekt: {formatuj_kwote(ewidencja.dochod.suma_korekt)} zgadza się")
    return 0


def _polecenie_podatki_rachunek_vat(args: argparse.Namespace) -> int:
    """`podatki rachunek-vat …`: wnioski o przekazanie środków (art. 108b ustawy o VAT) i zapłaty z rachunku VAT
    przed terminem (art. 108d). Wołają te same funkcje `uslugi`, co okno i strona (`klienci.polecenia`)."""
    from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat

    cfg, conn = _otworz_baze(args)
    try:
        if args.rachunek_polecenie == "wniosek-lista":
            wnioski = uslugi_rachunek_vat.wnioski(conn)
            if not wnioski:
                print("Brak wniosków o przekazanie środków z rachunku VAT.")
                return 0
            for w in wnioski:
                if w.data_postanowienia is None:
                    stan = f"bez postanowienia, termin {w.termin.isoformat()}"
                elif w.wynik == "zgoda":
                    stan = (
                        f"zgoda z {w.data_postanowienia.isoformat()}, przekazano {w.kwota_przekazana} zł"
                    )
                else:
                    stan = f"odmowa z {w.data_postanowienia.isoformat()}"
                print(
                    f"Wniosek nr {w.id}: {w.kwota} zł z {w.rachunek_vat} na {w.rachunek_docelowy}, "
                    f"złożony {w.data_zlozenia.isoformat()}, {stan}"
                )
            return 0
        if args.rachunek_polecenie == "wniosek-dodaj":
            nowy = uslugi_rachunek_vat.dodaj_wniosek(
                cfg,
                conn,
                kontekst=_kontekst(cfg, "podatki rachunek-vat wniosek-dodaj"),
                rachunek_vat=args.rachunek_vat,
                rachunek_docelowy=args.na_rachunek,
                kwota=args.kwota,
                data_zlozenia=args.data_zlozenia,
            )
            print(f"Zapisano wniosek nr {nowy}.")
            return 0
        if args.rachunek_polecenie == "wniosek-postanowienie":
            uslugi_rachunek_vat.zapisz_postanowienie(
                cfg,
                conn,
                kontekst=_kontekst(cfg, "podatki rachunek-vat wniosek-postanowienie"),
                wniosek_id=args.id,
                data_postanowienia=args.data,
                wynik=args.wynik,
                kwota_przekazana=args.kwota,
            )
            print(f"Zapisano postanowienie do wniosku nr {args.id}: {args.wynik}.")
            return 0
        if args.rachunek_polecenie == "obnizenie-lista":
            obnizenia = uslugi_rachunek_vat.obnizenia(conn)
            if not obnizenia:
                print("Brak zapłat z rachunku VAT przed terminem.")
                return 0
            for o in obnizenia:
                print(
                    f"Okres {o.okres}: Z {o.zobowiazanie} zł, zapłata {o.data_zaplaty.isoformat()} "
                    f"przed terminem {o.termin.isoformat()} (n = {o.dni} dni), r = {o.stopa_procent} %, "
                    f"źródło stopy: {o.zrodlo_stopy}, obniżenie S = {o.obnizenie} zł"
                )
            return 0
        if args.rachunek_polecenie == "obnizenie-dodaj":
            nowy = uslugi_rachunek_vat.dodaj_obnizenie(
                cfg,
                conn,
                kontekst=_kontekst(cfg, "podatki rachunek-vat obnizenie-dodaj"),
                okres=args.okres,
                zobowiazanie=args.zobowiazanie,
                data_zaplaty=args.data_zaplaty,
                stopa_procent=args.stopa_procent,
                zrodlo_stopy=args.zrodlo_stopy,
            )
            print(f"Zapisano zapłatę z rachunku VAT nr {nowy} (okres {args.okres}).")
            return 0
        if args.rachunek_polecenie == "obnizenie-usun":
            uslugi_rachunek_vat.usun_obnizenie(
                cfg,
                conn,
                kontekst=_kontekst(cfg, "podatki rachunek-vat obnizenie-usun"),
                obnizenie_id=args.id,
            )
            print(f"Usunięto wpis obniżenia nr {args.id}. Plik JPK_V7M za ten okres trzeba wygenerować ponownie.")
            return 0
        print("Podaj polecenie: wniosek-dodaj, wniosek-postanowienie, wniosek-lista, obnizenie-dodaj, obnizenie-usun albo obnizenie-lista.")
        return 1
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()


def _polecenie_podatki_decyzja(args: argparse.Namespace) -> int:
    """`podatki decyzja …`: decyzje organu o ratach. Wołają te same funkcje `uslugi`, co okno
    i strona (przez `klienci.polecenia`), a napisy parsuje usługa, więc odmowa wygląda tak samo."""
    from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje_organu

    cfg, conn = _otworz_baze(args)
    try:
        if args.decyzja_polecenie == "lista":
            decyzje = uslugi_decyzje_organu.lista(conn)
            if not decyzje:
                print("Brak decyzji organu w rejestrze.")
                return 0
            for d in decyzje:
                print(
                    f"Decyzja nr {d.id}: {uslugi_decyzje_organu.NAZWY_ZOBOWIAZAN[d.zobowiazanie]} "
                    f"za {d.okres}, {d.podstawa}, z {d.data_decyzji.isoformat()}, kwota {d.kwota} zł"
                    + (f", doręczono {d.doreczono.isoformat()}" if d.doreczono else "")
                    + (f", opłata prolongacyjna {d.oplata_prolongacyjna} zł" if d.oplata_prolongacyjna else "")
                )
                for r in d.raty:
                    print(
                        f"  rata {r.nr}: termin {r.termin.isoformat()}"
                        + (
                            f" (z dokumentu {r.termin_podany.isoformat()})"
                            if r.termin != r.termin_podany
                            else ""
                        )
                        + f", kwota {r.kwota} zł, zapłacono {r.zaplacono} zł"
                    )
            return 0
        if args.decyzja_polecenie == "dodaj":
            raty = uslugi_decyzje_organu.rozbij_rate(args.rata)
            nowa = uslugi_decyzje_organu.dodaj(
                cfg,
                conn,
                kontekst=_kontekst(cfg, "podatki decyzja dodaj"),
                zobowiazanie=args.zobowiazanie,
                okres=args.okres,
                rodzaj=args.rodzaj,
                data_decyzji=args.data_decyzji,
                doreczono=args.doreczono,
                kwota=args.kwota,
                raty=raty,
                oplata_prolongacyjna=args.oplata_prolongacyjna,
                uwagi=args.uwagi,
            )
            print(f"Zapisano decyzję nr {nowa}: {len(raty)} rat.")
            return 0
        if args.decyzja_polecenie == "usun":
            uslugi_decyzje_organu.usun(
                cfg, conn, kontekst=_kontekst(cfg, "podatki decyzja usuń"), decyzja_id=args.id
            )
            print(f"Usunięto decyzję nr {args.id}.")
            return 0
        if args.decyzja_polecenie == "zaplac":
            uslugi_decyzje_organu.zaplac(
                cfg,
                conn,
                kontekst=_kontekst(cfg, "podatki decyzja zapłać"),
                decyzja_id=args.id,
                rata_nr=args.rata,
                data_wplaty=args.data,
                kwota=args.kwota,
            )
            print(f"Zapisano wpłatę {args.kwota} zł na ratę {args.rata} decyzji nr {args.id}.")
            return 0
        print("Podaj polecenie: dodaj, lista, usun albo zaplac (python -m eliczydlo podatki decyzja --help).")
        return 1
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()


def _polecenie_podatki_wplata_dodaj(args: argparse.Namespace) -> int:
    """Idzie przez `uslugi.podatki`, nie wprost do `podatki.wplaty` —
    ta sama brama, z której korzysta okno (reguła 1 testu architektury).
    Parsowanie napisów zostaje po tamtej stronie, więc wiersz poleceń i
    okno odrzucają błędną datę tym samym komunikatem."""
    from pathlib import Path

    from eliczydlo.podatki import wplaty
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
    from eliczydlo.uslugi import podatki as uslugi_podatki

    if args.rodzaj == wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA:
        # Zwykły zapis wiersza nie tworzy dekretu spółki ani kol. 15 JDG, więc składki
        # płatnika idą tą samą drogą co ekran DRA. Ta droga nie przyjmuje potwierdzenia
        return _zaplac_skladki_platnika(args, "podatki wpłata dodaj")

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.zapisz_wplate_i_tytul(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "podatki wpłata dodaj"),
            rodzaj=args.rodzaj,
            data_tekst=args.data,
            okres=args.okres,
            kwota_tekst=args.kwota,
            uwagi=args.uwagi,
            plik=None if args.plik is None else Path(args.plik),
            okres_obrotowy_id=args.okres_obrotowy,
        )
    except DuplikatDokumentuError as e:
        print(f"ODMOWA: {e}")
        return 1
    except (FileNotFoundError, DokumentyError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Zapisano wpłatę nr {wynik.id}: {wplaty.NAZWY_RODZAJOW[args.rodzaj]}, "
        f"{args.kwota} zł za {args.okres}, przelew {args.data}."
    )
    if wynik.zdanie:
        print(wynik.zdanie)
    if args.plik is not None:
        print("Potwierdzenie przelewu zapisane w dane/zalaczniki/ i w rejestrze dokumentów.")
    return 0


def _polecenie_podatki_wplata_uzupelnij_okres(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_podatki.ustal_okres_wplaty_cit(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "podatki wpłata uzupełnij-okres"),
            id_wplaty=args.id,
            okres_obrotowy_id=args.okres_obrotowy,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Wpłata nr {args.id}: zaliczka CIT wskazana do okresu nr {args.okres_obrotowy}.")
    return 0


def _polecenie_podatki_wplata_usun(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_podatki.usun_wplate(
            cfg, conn, args.id, kontekst=_kontekst(cfg, "podatki wpłata usuń")
        )
    except NieprawidloweDaneError as e:
        # Odmowa bramki (zeznanie, potwierdzenie, nieznana wpłata) to zdanie z kodem wyjścia 1,
        # nie wyjątek: tak samo jak `kpir zaksięguj`.
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Usunięto wpłatę nr {args.id}.")
    conn.close()
    return 0


def _polecenie_podatki_wplata_przeklasyfikuj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.przeklasyfikuj_zaliczke_na_ryczalt(
            cfg,
            conn,
            args.id,
            kontekst=_kontekst(cfg, "podatki wpłata przeklasyfikuj"),
            potwierdzono=args.potwierdzam,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(wynik.zdanie)
    conn.close()
    return 0


def _polecenie_podatki_wplata_lista(args: argparse.Namespace) -> int:
    from decimal import Decimal

    from eliczydlo.podatki import wplaty

    _cfg, conn = _otworz_baze(args)
    pozycje = wplaty.lista(conn, rodzaj=args.rodzaj, rok=args.rok)

    if not pozycje:
        # Pusty rejestr to informacja, nie awaria — ale musi być powiedziany
        # wprost, bo znaczy „program liczy odliczenie od zera".
        print("Ewidencja wpłat jest pusta — program przyjmuje, że nic nie zapłacono.")
        conn.close()
        return 0

    print(f"{'Nr':>4}  {'Data przelewu':<13}  {'Za okres':<8}  {'Kwota':>12}  Rodzaj")
    for w in pozycje:
        print(
            f"{w.id:>4}  {w.data_wplaty.isoformat():<13}  {w.okres:<8}  "
            f"{w.kwota:>12}  {w.rodzaj_nazwa}"
            + (f"  ({w.uwagi})" if w.uwagi else "")
            + (
                f"  [okres obrotowy nr {w.okres_obrotowy_id}]"
                if w.okres_obrotowy_id is not None
                else ""
            )
        )

    for rodzaj in wplaty.RODZAJE:
        suma = sum(
            (w.kwota for w in pozycje if w.rodzaj == rodzaj), Decimal("0")
        )
        if suma:
            print(f"Razem {wplaty.NAZWY_RODZAJOW[rodzaj]}: {suma} zł")

    conn.close()
    return 0


def _metoda_kasowa_z_argumentu(wartosc: str | None) -> bool | None:
    """`tak`/`nie` z wiersza poleceń. Brak argumentu zostaje brakiem odpowiedzi (`None`), a o tym,
    czy profil go wymaga, decyduje usługa."""
    return None if wartosc is None else wartosc == "tak"


def _polecenie_ordynacja(args: argparse.Namespace) -> int:
    """`ordynacja pelnomocnictwo|interpretacja|pismo|mdr dodaj|...|lista`: rejestry korespondencji z organem
    (Ordynacja podatkowa). Wpis robi człowiek, a daty końca i doręczenia liczy `podatki.ordynacja_terminy`.
    Ta sama usługa co okno i strona (`klienci.polecenia`)."""
    from eliczydlo.podatki import ordynacja as podatki_ordynacja
    from eliczydlo.uslugi import ordynacja as uslugi_ordynacja

    cfg, conn = _otworz_baze(args)
    try:
        if args.ordynacja_polecenie == "pelnomocnictwo":
            if args.pelnomocnictwo_polecenie == "dodaj":
                id_nowy = uslugi_ordynacja.zapisz_pelnomocnictwo(
                    conn,
                    _kontekst(cfg, "ordynacja pelnomocnictwo dodaj"),
                    rodzaj=args.rodzaj,
                    pelnomocnik=args.pelnomocnik,
                    zakres=args.zakres,
                    data_od=args.od,
                    data_do=args.do,
                    numer_crpo=args.crpo,
                )
                print(f"Zapisano pełnomocnictwo nr {id_nowy}.")
            elif args.pelnomocnictwo_polecenie == "odwolaj":
                uslugi_ordynacja.odwolaj_pelnomocnictwo(
                    conn,
                    _kontekst(cfg, f"ordynacja pelnomocnictwo odwolaj {args.id}"),
                    wpis_id=args.id,
                    data_odwolania=args.data,
                )
                print(f"Odwołano pełnomocnictwo nr {args.id} z dnia {args.data}.")
            elif args.pelnomocnictwo_polecenie == "uniewaznij":
                uslugi_ordynacja.uniewaznij_wpis(
                    conn,
                    _kontekst(cfg, f"ordynacja pelnomocnictwo uniewaznij {args.id}"),
                    rejestr="pelnomocnictwo",
                    wpis_id=args.id,
                    data_uniewaznienia=args.data,
                    powod=args.powod,
                )
                print(f"Unieważniono pełnomocnictwo nr {args.id} z dnia {args.data}: {args.powod}.")
            elif args.pelnomocnictwo_polecenie == "lista":
                for p in podatki_ordynacja.lista_pelnomocnictw(conn):
                    koniec = (
                        f"odwołane {p.data_odwolania.isoformat()}" if p.data_odwolania
                        else f"do {p.data_do.isoformat()}" if p.data_do else "bez końca"
                    )
                    print(
                        f"{p.id}: {p.rodzaj}, pełnomocnik {p.pelnomocnik}, zakres {p.zakres}, "
                        f"od {p.data_od.isoformat()}, {koniec}, numer CRPO: {p.numer_crpo or 'brak'}, "
                        f"unieważnienie: {podatki_ordynacja.opis_uniewaznienia(p.uniewazniono, p.powod_uniewazniania)}"
                    )
        elif args.ordynacja_polecenie == "interpretacja":
            if args.interpretacja_polecenie == "dodaj":
                id_nowy = uslugi_ordynacja.zapisz_interpretacje(
                    conn,
                    _kontekst(cfg, "ordynacja interpretacja dodaj"),
                    znak=args.znak,
                    zakres=args.zakres,
                    data_zlozenia=args.zlozenie,
                    dni_wylaczone=args.dni_wylaczone,
                )
                print(f"Zapisano wniosek o interpretację nr {id_nowy}.")
            elif args.interpretacja_polecenie == "doreczenie":
                uslugi_ordynacja.zapisz_doreczenie_interpretacji(
                    conn,
                    _kontekst(cfg, f"ordynacja interpretacja doreczenie {args.id}"),
                    wpis_id=args.id,
                    data_doreczenia=args.data,
                )
                print(f"Zapisano doręczenie interpretacji nr {args.id} z dnia {args.data}.")
            elif args.interpretacja_polecenie == "zmiana":
                uslugi_ordynacja.zapisz_zmiane_interpretacji(
                    conn,
                    _kontekst(cfg, f"ordynacja interpretacja zmiana {args.id}"),
                    wpis_id=args.id,
                    data_zmiany=args.data,
                    rozliczenie=args.rozliczenie,
                )
                print(f"Zapisano zmianę interpretacji nr {args.id} z dnia {args.data}.")
            elif args.interpretacja_polecenie == "wydanie":
                uslugi_ordynacja.zapisz_wydanie_interpretacji(
                    conn,
                    _kontekst(cfg, f"ordynacja interpretacja wydanie {args.id}"),
                    wpis_id=args.id,
                    data_wydania=args.data,
                )
                print(f"Zapisano wydanie interpretacji nr {args.id} z dnia {args.data}.")
            elif args.interpretacja_polecenie == "dni":
                uslugi_ordynacja.zmien_dni_wylaczone(
                    conn,
                    _kontekst(cfg, f"ordynacja interpretacja dni {args.id}"),
                    wpis_id=args.id,
                    dni_wylaczone=args.dni,
                )
                print(f"Zapisano {args.dni} dni wyłączonych z art. 139 § 4 dla wniosku nr {args.id}.")
            elif args.interpretacja_polecenie == "zamknij":
                uslugi_ordynacja.zamknij_wniosek(
                    conn,
                    _kontekst(cfg, f"ordynacja interpretacja zamknij {args.id}"),
                    wpis_id=args.id,
                    zamkniecie=args.zamkniecie,
                    data_zamkniecia=args.data,
                )
                print(f"Zamknięto wniosek nr {args.id}: {args.zamkniecie} z dnia {args.data}.")
            elif args.interpretacja_polecenie == "uniewaznij":
                uslugi_ordynacja.uniewaznij_wpis(
                    conn,
                    _kontekst(cfg, f"ordynacja interpretacja uniewaznij {args.id}"),
                    rejestr="interpretacja",
                    wpis_id=args.id,
                    data_uniewaznienia=args.data,
                    powod=args.powod,
                )
                print(f"Unieważniono wniosek nr {args.id} z dnia {args.data}: {args.powod}.")
            elif args.interpretacja_polecenie == "lista":
                for i in podatki_ordynacja.lista_interpretacji(conn):
                    doreczona = i.data_doreczenia.isoformat() if i.data_doreczenia else "brak"
                    wydana = i.data_wydania.isoformat() if i.data_wydania else "brak"
                    ochrona = f", ochrona do {i.ochrona_do.isoformat()}" if i.ochrona_do else ""
                    if i.milczaca_od is not None:
                        milczenie = f"interpretacja milcząca od {i.milczaca_od.isoformat()} (art. 14o)"
                    elif podatki_ordynacja.milczenie_nieustalone(i):
                        milczenie = "milczenie nie ustalono"
                    else:
                        milczenie = "bez milczenia"
                    print(
                        f"{i.id}: znak {i.znak}, złożony {i.data_zlozenia.isoformat()}, "
                        f"termin wydania {i.termin_wydania.isoformat()} "
                        f"(wyłączenia art. 139 § 4: {i.dni_wylaczone} dni), stan: {podatki_ordynacja.opis_stanu_interpretacji(i)}, "
                        f"wydana: {wydana}, doręczona: {doreczona}, {milczenie}, "
                        f"opłata 40 zł do {i.oplata_do.isoformat()}{ochrona}, "
                        f"unieważnienie: {podatki_ordynacja.opis_uniewaznienia(i.uniewazniono, i.powod_uniewazniania)}"
                    )
        elif args.ordynacja_polecenie == "pismo":
            if args.pismo_polecenie == "dodaj":
                id_nowy = uslugi_ordynacja.zapisz_pismo_organu(
                    conn,
                    _kontekst(cfg, "ordynacja pismo dodaj"),
                    kierunek="od_organu",
                    organ=args.organ,
                    znak=args.znak,
                    sposob=args.sposob,
                    data_zdarzenia=args.zdarzenie,
                    data_odebrania=args.odebranie,
                    termin_rodzaj="dni" if args.termin_dni is not None else
                    ("miesiace" if args.termin_miesiace is not None else None),
                    termin_liczba=args.termin_dni if args.termin_dni is not None else args.termin_miesiace,
                )
                print(f"Zapisano pismo od organu nr {id_nowy}.")
            elif args.pismo_polecenie == "odpowiedz":
                id_nowy = uslugi_ordynacja.zapisz_pismo_organu(
                    conn,
                    _kontekst(cfg, f"ordynacja pismo odpowiedz {args.na}"),
                    kierunek="do_organu",
                    organ=args.organ,
                    znak=args.znak,
                    sposob=args.sposob,
                    data_zdarzenia=args.nadanie,
                    dowod_otrzymania=args.dowod,
                    odpowiedz_na=args.na,
                )
                print(f"Zapisano odpowiedź do organu nr {id_nowy}.")
            elif args.pismo_polecenie == "odbior":
                uslugi_ordynacja.zapisz_odbior_pisma(
                    conn,
                    _kontekst(cfg, f"ordynacja pismo odbior {args.id}"),
                    wpis_id=args.id,
                    data_odebrania=args.data,
                )
                print(f"Zapisano odebranie pisma nr {args.id} z dnia {args.data}.")
            elif args.pismo_polecenie == "dowod":
                uslugi_ordynacja.dopisz_dowod_otrzymania(
                    conn,
                    _kontekst(cfg, f"ordynacja pismo dowod {args.id}"),
                    wpis_id=args.id,
                    data_dowodu=args.data,
                )
                print(f"Zapisano dowód otrzymania odpowiedzi nr {args.id} z dnia {args.data}.")
            elif args.pismo_polecenie == "uniewaznij":
                uslugi_ordynacja.uniewaznij_wpis(
                    conn,
                    _kontekst(cfg, f"ordynacja pismo uniewaznij {args.id}"),
                    rejestr="pismo",
                    wpis_id=args.id,
                    data_uniewaznienia=args.data,
                    powod=args.powod,
                )
                print(f"Unieważniono wpis nr {args.id} z dnia {args.data}: {args.powod}.")
            elif args.pismo_polecenie == "zalatw":
                uslugi_ordynacja.zalatw_pismo(
                    conn,
                    _kontekst(cfg, f"ordynacja pismo zalatw {args.id}"),
                    wpis_id=args.id,
                    data_zalatwienia=args.data,
                    powod=args.powod,
                )
                print(f"Oznaczono pismo nr {args.id} jako załatwione z dnia {args.data}: {args.powod}.")
            elif args.pismo_polecenie == "lista":
                for w in podatki_ordynacja.lista_pism(conn):
                    if w.kierunek == "od_organu":
                        # Dla pisma od organu usługa zawsze wylicza doręczenie (`_doreczenie_pisma_od_organu`).
                        assert w.doreczenie is not None
                        termin = (
                            f"termin {w.termin_koniec.isoformat()}" if w.termin_koniec else "bez terminu"
                        )
                        print(
                            f"{w.id}: od organu {w.organ}, znak {w.znak}, {w.sposob}, zdarzenie "
                            f"{w.data_zdarzenia.isoformat()}, doręczone {w.doreczenie.isoformat()}, {termin}, "
                            f"unieważnienie: {podatki_ordynacja.opis_uniewaznienia(w.uniewazniono, w.powod_uniewazniania)}"
                        )
                    else:
                        zachowany = {True: "zachowany", False: "nie zachowany", None: "bez terminu"}[w.zachowany]
                        print(
                            f"{w.id}: do organu {w.organ}, znak {w.znak}, {w.sposob}, nadane "
                            f"{w.data_zdarzenia.isoformat()}, na wezwanie {w.odpowiedz_na}, {zachowany}, "
                            f"unieważnienie: {podatki_ordynacja.opis_uniewaznienia(w.uniewazniono, w.powod_uniewazniania)}"
                        )
        elif args.ordynacja_polecenie == "mdr":
            if args.mdr_polecenie == "schemat":
                id_nowy = uslugi_ordynacja.zapisz_mdr_schemat(
                    conn,
                    _kontekst(cfg, "ordynacja mdr schemat"),
                    rola=args.rola,
                    data_zdarzenia=args.zdarzenie,
                    podstawa=args.podstawa,
                )
                print(f"Zapisano schemat podatkowy nr {id_nowy}.")
            elif args.mdr_polecenie == "stosowanie":
                id_nowy = uslugi_ordynacja.zapisz_mdr_stosowanie(
                    conn,
                    _kontekst(cfg, "ordynacja mdr stosowanie"),
                    koniec_okresu=args.koniec_okresu,
                    nsp=args.nsp,
                    korzysc=args.korzysc,
                )
                print(f"Zapisano stosowanie schematu nr {id_nowy}.")
            elif args.mdr_polecenie == "przekaz":
                uslugi_ordynacja.zapisz_przekazanie_mdr(
                    conn,
                    _kontekst(cfg, f"ordynacja mdr przekaz {args.id}"),
                    wpis_id=args.id,
                    data_przekazania=args.data,
                )
                print(f"Zapisano przekazanie informacji MDR nr {args.id} z dnia {args.data}.")
            elif args.mdr_polecenie == "uniewaznij":
                uslugi_ordynacja.uniewaznij_wpis(
                    conn,
                    _kontekst(cfg, f"ordynacja mdr uniewaznij {args.id}"),
                    rejestr="mdr",
                    wpis_id=args.id,
                    data_uniewaznienia=args.data,
                    powod=args.powod,
                )
                print(f"Unieważniono informację MDR nr {args.id} z dnia {args.data}: {args.powod}.")
            elif args.mdr_polecenie == "lista":
                for m in podatki_ordynacja.lista_mdr(conn):
                    uniewaznienie = podatki_ordynacja.opis_uniewaznienia(m.uniewazniono, m.powod_uniewazniania)
                    if m.rodzaj == "schemat":
                        # CHECK w migracji 0242: schemat zawsze ma datę zdarzenia.
                        assert m.data_zdarzenia is not None
                        print(
                            f"{m.id}: schemat, rola {m.rola}, zdarzenie {m.data_zdarzenia.isoformat()}, "
                            f"termin {m.termin.isoformat()}, przekazano: "
                            f"{m.przekazano.isoformat() if m.przekazano else 'nie'}, unieważnienie: {uniewaznienie}"
                        )
                    else:
                        print(
                            f"{m.id}: stosowanie za {m.rok}, NSP {m.nsp}, korzyść {m.korzysc or 'brak'}, "
                            f"termin {m.termin.isoformat()}, przekazano: "
                            f"{m.przekazano.isoformat() if m.przekazano else 'nie'}, unieważnienie: {uniewaznienie}"
                        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    conn.close()
    return 0


def _polecenie_podatki_postepowanie(args: argparse.Namespace) -> int:
    """`podatki postepowanie dodaj|zakoncz|doreczenie|lista`: rejestr kontroli i postępowań podatkowych
    (art. 81b Ordynacji). Wpisuje człowiek, bo program nie zna kontroli urzędu. Gdy wpis
    zawiesza prawo do korekty, generator JPK i zeznania odmawia z komunikatem przed plikiem.
    Ta sama usługa co okno i strona (`klienci.polecenia`)."""
    from eliczydlo.uslugi import postepowania as uslugi_postepowania

    cfg, conn = _otworz_baze(args)
    try:
        if args.postepowanie_polecenie == "dodaj":
            id_nowy = uslugi_postepowania.dodaj(
                conn,
                _kontekst(cfg, "podatki postepowanie dodaj"),
                rodzaj=args.rodzaj,
                organ=args.organ,
                podatek=args.podatek,
                okres_od=args.okres_od,
                okres_do=args.okres_do,
                data_wszczecia=args.data_wszczecia,
            )
            print(f"Zapisano kontrolę albo postępowanie nr {id_nowy}.")
        elif args.postepowanie_polecenie == "zakoncz":
            uslugi_postepowania.zakoncz(
                conn,
                _kontekst(cfg, f"podatki postepowanie zakoncz {args.id}"),
                wpis_id=args.id,
                data_zakonczenia=args.data_zakonczenia,
                decyzja=args.decyzja == "tak",
            )
            print(f"Zakończono wpis nr {args.id} z dnia {args.data_zakonczenia}.")
        elif args.postepowanie_polecenie == "doreczenie":
            uslugi_postepowania.zapisz_doreczenie(
                conn,
                _kontekst(cfg, f"podatki postepowanie doreczenie {args.id}"),
                wpis_id=args.id,
                data_doreczenia=args.data,
            )
            print(f"Zapisano doręczenie zawiadomienia dla wpisu nr {args.id} z dnia {args.data}.")
        else:
            for w in uslugi_postepowania.lista(conn):
                koniec = w.data_zakonczenia.isoformat() if w.data_zakonczenia else "trwa"
                print(
                    f"{w.id}: {w.rodzaj}, {w.podatek}, {w.organ}, okresy {w.okres_od} do {w.okres_do}, "
                    f"wszczęcie {w.data_wszczecia.isoformat()}, zakończenie {koniec}, "
                    f"decyzja: {'tak' if w.decyzja else 'nie'}"
                )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    conn.close()
    return 0


def _polecenie_podatki_zawieszenie(args: argparse.Namespace) -> int:
    """`podatki zawieszenie dodaj|lista|usun|ustaw-kasowe|kontrahent-powiazany`: okresy zawieszenia z CEIDG
    (`uslugi.zawieszenie`). Odmowy (krótszy niż minimum z rejestru, nakładanie, pracownik w
    umowie) wychodzą jako `BŁĄD:` przed jakimkolwiek zapisem."""
    from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie

    cfg, conn = _otworz_baze(args)
    try:
        if args.zawieszenie_polecenie == "dodaj":
            id_nowy = uslugi_zawieszenie.dodaj(
                cfg,
                conn,
                _kontekst(cfg, f"podatki zawieszenie dodaj od {args.od}"),
                od_tekst=args.od,
                do_tekst=args.do,
                podstawa=args.podstawa,
            )
            print(
                f"Zapisano zawieszenie nr {id_nowy} od {args.od} do "
                f"{args.do or 'odwołania'}."
            )
        elif args.zawieszenie_polecenie == "usun":
            uslugi_zawieszenie.usun(
                cfg, conn, _kontekst(cfg, f"podatki zawieszenie usun {args.id}"), args.id
            )
            print(f"Usunięto zawieszenie nr {args.id}.")
        elif args.zawieszenie_polecenie == "ustaw-kasowe":
            uslugi_zawieszenie.ustaw_przychody_kasowe(
                cfg,
                conn,
                _kontekst(cfg, f"podatki zawieszenie ustaw-kasowe {args.id}"),
                args.id,
                kasowe=args.przychody_kasowe == "tak",
            )
            print(
                f"Zapisano odpowiedź dla zawieszenia nr {args.id}: przychody kasowe "
                f"{args.przychody_kasowe}."
            )
        elif args.zawieszenie_polecenie == "kontrahent-powiazany":
            uslugi_zawieszenie.ustaw_podmiot_powiazany(
                cfg,
                conn,
                _kontekst(cfg, f"podatki zawieszenie kontrahent-powiazany {args.identyfikator}"),
                identyfikator=args.identyfikator,
                podmiot_powiazany=args.podmiot_powiazany == "tak",
            )
            print(
                f"Zapisano odpowiedź o powiązaniu kontrahenta {args.identyfikator.strip().upper()}: "
                f"{args.podmiot_powiazany}."
            )
        else:
            for z in uslugi_zawieszenie.lista(conn):
                do_tekst = z.do.isoformat() if z.do else "odwołania"
                kasowe_tekst = {True: "tak", False: "nie", None: "brak odpowiedzi"}[
                    z.przychody_kasowe
                ]
                print(
                    f"{z.id}: od {z.od.isoformat()} do {do_tekst}, podstawa: {z.podstawa}, "
                    f"metoda kasowa (art. 14c): {kasowe_tekst}"
                )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    conn.close()
    return 0


def _polecenie_podatki_profil_zapisz(args: argparse.Namespace) -> int:
    """`podatki profil zapisz` — zakłada PIERWSZY (albo kolejny, gdy w tej
    chwili nie ma żadnego otwartego) profil podatkowy.

    Do tej zmiany `uslugi.podatki.zapisz_profil_podatkowy`/
    `zaplanuj_zmiane_profilu` miały jedynych wołających w testach —
    `podatki.profil.status_vat_biezacy`/`kod_urzedu_dla_okresu` już
    umiały czytać profil z pierwszeństwem nad `config.toml`, ale
    właściciel nie miał jak ten profil w ogóle założyć. Idzie przez
    `uslugi.podatki`, nie wprost do `podatki.profil` — ta sama brama, z
    której skorzysta ekran 21, gdy kiedyś powstanie."""
    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.zapisz_profil_podatkowy(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki profil zapisz od {args.od}"),
            obowiazuje_od_tekst=args.od,
            forma_opodatkowania=args.forma_opodatkowania,
            status_vat=args.status_vat,
            czestotliwosc_jpk=args.czestotliwosc_jpk,
            kod_urzedu_skarbowego=args.kod_urzedu_skarbowego,
            nazwa_urzedu=args.nazwa_urzedu,
            adres_urzedu=args.adres_urzedu,
            nip_urzedu=args.nip_urzedu,
            wylaczenia_art113=uslugi_podatki.wylaczenia_art113_z_tekstu(args.wylaczenia_art113),
            metoda_kasowa=_metoda_kasowa_z_argumentu(args.metoda_kasowa),
            wplaty_ryczaltu=args.wplaty_ryczaltu,
            zaliczki_sposob=args.zaliczki,
            posrednik_art2pkt25b=_metoda_kasowa_z_argumentu(args.posrednik),
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Zapisano profil podatkowy nr {wynik.profil_id}: {args.forma_opodatkowania}, "
        f"VAT {args.status_vat}, JPK {args.czestotliwosc_jpk}, obowiązuje od {args.od}."
    )
    for ostrzezenie in wynik.ostrzezenia:
        print(f"OSTRZEŻENIE: {ostrzezenie}")
    conn.close()
    return 0


def _polecenie_podatki_profil_zaplanuj_zmiane(args: argparse.Namespace) -> int:
    """`podatki profil zaplanuj-zmiane` — sedno kartoteki, nie dodatek do
    `zapisz`: domyka BIEŻĄCY otwarty profil dniem POPRZEDZAJĄCYM
    `--od` i zakłada nowy od tej daty.
    Właściciel zmieniający formę opodatkowania/urząd/VAT od nowego roku
    ma dostać TĘ komendę — `zapisz` na dziś już otwarty profil baza i tak
    odmówi (dwa otwarte okresy zawsze się nakładają), więc bez tej
    komendy jedyną drogą zmiany byłaby edycja bazy z pominięciem
    programu."""
    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.zaplanuj_zmiane_profilu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki profil zaplanuj-zmiane od {args.od}"),
            obowiazuje_od_tekst=args.od,
            forma_opodatkowania=args.forma_opodatkowania,
            status_vat=args.status_vat,
            czestotliwosc_jpk=args.czestotliwosc_jpk,
            kod_urzedu_skarbowego=args.kod_urzedu_skarbowego,
            nazwa_urzedu=args.nazwa_urzedu,
            adres_urzedu=args.adres_urzedu,
            nip_urzedu=args.nip_urzedu,
            wylaczenia_art113=uslugi_podatki.wylaczenia_art113_z_tekstu(args.wylaczenia_art113),
            metoda_kasowa=_metoda_kasowa_z_argumentu(args.metoda_kasowa),
            wplaty_ryczaltu=args.wplaty_ryczaltu,
            zaliczki_sposob=args.zaliczki,
            posrednik_art2pkt25b=_metoda_kasowa_z_argumentu(args.posrednik),
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Zaplanowano zmianę profilu (nowy nr {wynik.profil_id}): {args.forma_opodatkowania}, "
        f"VAT {args.status_vat}, JPK {args.czestotliwosc_jpk}, obowiązuje od {args.od}. "
        "Poprzedni otwarty profil zamknięty dniem poprzedzającym — rozliczenia "
        "zakończonych miesięcy się nie zmieniają."
    )
    for ostrzezenie in wynik.ostrzezenia:
        print(f"OSTRZEŻENIE: {ostrzezenie}")
    conn.close()
    return 0


def _polecenie_podatki_profil_ustaw_metode_kasowa(args: argparse.Namespace) -> int:
    """`podatki profil ustaw-metode-kasowa --id N --metoda-kasowa tak|nie` — odpowiedź
    o metodzie kasowej w profilu. Ta sama funkcja co okno i strona."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_podatki.ustaw_metode_kasowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki profil ustaw-metode-kasowa nr {args.id}"),
            profil_id=args.id,
            metoda_kasowa=args.metoda_kasowa == "tak",
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Zapisano metodę kasową w profilu nr {args.id}: {args.metoda_kasowa}.")
    conn.close()
    return 0


def _polecenie_podatki_vat_kasowy_zaplata(args: argparse.Namespace) -> int:
    """`podatki vat-kasowy zaplata --faktura N --data D --kwota K` — zapłata spoza wyciągu za
    fakturę sprzedaży na metodzie kasowej. Ta sama funkcja co okno i strona (`klienci.polecenia`)."""
    from datetime import date as _data

    from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy

    cfg, conn = _otworz_baze(args)
    try:
        try:
            dzien = _data.fromisoformat(args.data)
        except ValueError:
            raise NieprawidloweDaneError(
                f"Nie czytam daty {args.data!r}: podaj dzień w formie RRRR-MM-DD.",
                kod="podatki.vat_kasowy_dane",
            ) from None
        uslugi_vat_kasowy.zaplac_fakture(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki vat-kasowy zaplata faktura nr {args.faktura}"),
            faktura_id=args.faktura,
            data_zaplaty=dzien,
            kwota=args.kwota,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Zapisano zapłatę {args.kwota} zł za fakturę nr {args.faktura} z dnia {dzien.isoformat()}.")
    conn.close()
    return 0


def _polecenie_podatki_vat_kasowy_zaplata_zakup(args: argparse.Namespace) -> int:
    """`podatki vat-kasowy zaplata-zakup --faktura N --data D --kwota K`: zapłata spoza wyciągu za zakup,
    który nabywca rozlicza na metodzie kasowej. Ta sama funkcja co okno i strona (`klienci.polecenia`)."""
    from datetime import date as _data

    from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy

    cfg, conn = _otworz_baze(args)
    try:
        try:
            dzien = _data.fromisoformat(args.data)
        except ValueError:
            raise NieprawidloweDaneError(
                f"Nie czytam daty {args.data!r}: podaj dzień w formie RRRR-MM-DD.",
                kod="podatki.vat_kasowy_dane",
            ) from None
        uslugi_vat_kasowy.zaplac_zakup(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki vat-kasowy zaplata-zakup faktura zakupu id {args.faktura}"),
            faktura_zakupu_id=args.faktura,
            data_zaplaty=dzien,
            kwota=args.kwota,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Zapisano zapłatę {args.kwota} zł za zakup id {args.faktura} z dnia {dzien.isoformat()}.")
    conn.close()
    return 0


def _polecenie_podatki_profil_pokaz(args: argparse.Namespace) -> int:
    """`podatki profil pokaz` — czysty odczyt, ta sama funkcja
    (`uslugi.podatki.dane_profili_podatkowych`) co kartoteka ekranu 21,
    gdy ten kiedyś powstanie."""
    from datetime import date as _date

    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    na_dzien = _date.fromisoformat(args.na_dzien) if args.na_dzien else _date.today()
    dane = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=na_dzien)

    if not dane.profile:
        print(f"Brak profilu podatkowego obejmującego {na_dzien.isoformat()} — tabela jest pusta.")
        print(dane.ostrzezenie_silnika)
        conn.close()
        return 0

    print(f"Profile podatkowe (widok na {na_dzien.isoformat()}):")
    for p in dane.profile:
        wyroznik = "  <-- BIEŻĄCY" if p.id == dane.biezacy_id else ""
        do = p.obowiazuje_do.isoformat() if p.obowiazuje_do else "nadal"
        print(f"  nr {p.id}: {p.obowiazuje_od.isoformat()} – {do}{wyroznik}")
        print(
            f"      {p.etykieta_formy}, VAT {p.status_vat}, JPK {p.czestotliwosc_jpk}, "
            f"metoda kasowa: {podatki_profil.etykieta_metody_kasowej(p.metoda_kasowa)}"
        )
        print(f"      urząd {p.kod_urzedu_skarbowego} — {p.nazwa_urzedu}, {p.adres_urzedu}")

    print()
    print(dane.ostrzezenie_silnika)
    conn.close()
    return 0


def _polecenie_podatki_zwiazek_lista(args: argparse.Namespace) -> int:
    """`podatki zwiazek-zakupu lista [--rok]` — zakupy z VAT naliczonym przed utratą
    zwolnienia i ich decyzja: ta sama funkcja co ekran VAT i JPK oraz strona."""
    from datetime import date as _date

    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

    cfg, conn = _otworz_baze(args)
    rok = args.rok if args.rok is not None else _date.today().year
    zakupy = uslugi_zwolnienie_vat.naliczony_przed_utrata(cfg, conn, rok)
    if not zakupy:
        print(f"Brak zakupów sprzed utraty zwolnienia w {rok} r.")
    for z in zakupy:
        decyzja = (
            f"decyzja z {z.data_decyzji.isoformat()}" if z.data_decyzji is not None else "bez decyzji"
        )
        print(
            f"id={z.faktura_zakupu_id}  {z.dowod}  okres {z.okres}  "
            f"VAT {formatuj_kwote(z.vat)} zł  {decyzja}"
        )
    conn.close()
    return 0


def _polecenie_podatki_zwiazek_ustaw(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(
            cfg,
            conn,
            args.faktura_zakupu,
            kontekst=_kontekst(cfg, f"podatki zwiazek-zakupu ustaw {args.faktura_zakupu}"),
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Zakup id={args.faktura_zakupu} związany ze sprzedażą opodatkowaną: "
        "jego VAT wejdzie do P_48 miesiąca utraty."
    )
    conn.close()
    return 0


def _polecenie_podatki_zwiazek_cofnij(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_zwolnienie_vat.cofnij_zwiazek_zakupu(
            cfg,
            conn,
            args.faktura_zakupu,
            kontekst=_kontekst(cfg, f"podatki zwiazek-zakupu cofnij {args.faktura_zakupu}"),
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Cofnięto decyzję o zakupie id={args.faktura_zakupu}.")
    conn.close()
    return 0


def _polecenie_podatki_profil_status(args: argparse.Namespace) -> int:
    """`podatki profil status [--na-dzien]` — status VAT na dzień: ta sama funkcja
    co okno VAT i JPK i strona (`uslugi.zwolnienie_vat.status_vat_na_dzien`).
    Zwolniony do dnia utraty zwolnienia (art. 113 ust. 5), potem czynny albo utrata."""
    from datetime import date as _date

    from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

    cfg, conn = _otworz_baze(args)
    na_dzien = _date.fromisoformat(args.na_dzien) if args.na_dzien else _date.today()
    try:
        status = uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, na_dzien)
    except PodatkiError as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1
    conn.close()
    print(f"Status VAT na {na_dzien.isoformat()}: {status}")
    return 0


def _polecenie_podatki_profil_historia(args: argparse.Namespace) -> int:
    """`podatki profil historia --id ID` — dziennik zdarzeń jednego
    profilu (`uslugi.podatki.pobierz_historie_profili`)."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    historia = uslugi_podatki.pobierz_historie_profili(cfg, conn, args.id)

    if not historia:
        print(f"Brak wpisów historii dla profilu nr {args.id}.")
        conn.close()
        return 0

    print(f"Historia profilu nr {args.id}:")
    for wpis in historia:
        print(f"  {wpis.ts}  {wpis.operacja}")
        if wpis.dane_po:
            print(f"      {wpis.dane_po}")

    conn.close()
    return 0


def _polecenie_podatki_zaliczka_uproszczona(args: argparse.Namespace) -> int:
    """`podatki zaliczka-uproszczona zapisz|pokaz` — dochody z zeznań za podstawę zaliczek
    uproszczonych (art. 44 ust. 6b ustawy o PIT).

    Zeznanie składa podatnik poza programem, więc dochód wpisuje człowiek. Ten sam zapis co
    okno i strona (`uslugi.zaliczki_sposob`)."""
    from eliczydlo.podatki import zaliczki_sposob as podatki_zaliczki
    from eliczydlo.uslugi import zaliczki_sposob as uslugi_zaliczki

    cfg, conn = _otworz_baze(args)
    try:
        wpis: podatki_zaliczki.PodstawaUproszczona | None
        if args.zaliczka_uproszczona_polecenie == "zapisz":
            wpis = uslugi_zaliczki.zapisz_podstawe_uproszczona(
                conn,
                kontekst=_kontekst(cfg, f"podatki zaliczka-uproszczona zapisz --rok {args.rok}"),
                rok=args.rok,
                dochod_r1=args.dochod_r1,
                dochod_r2=args.dochod_r2,
            )
        else:
            wpis = uslugi_zaliczki.podstawa_uproszczona(conn, rok=args.rok)
        prog = podatki_zaliczki.prog_uproszczony(conn, args.rok)
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Próg zaliczek uproszczonych za {args.rok} (art. 44 ust. 6b pkt 2): {prog:.2f} zł")
    if wpis is None:
        print(f"Brak wpisanej podstawy za {args.rok}.")
    else:
        print(
            f"Zeznanie złożone w {args.rok - 1} (za {args.rok - 2}): "
            f"{wpis.dochod_r1 if wpis.dochod_r1 is not None else 'brak wpisu'} zł; "
            f"złożone w {args.rok - 2} (za {args.rok - 3}): "
            f"{wpis.dochod_r2 if wpis.dochod_r2 is not None else 'brak wpisu'} zł."
        )
    conn.close()
    return 0


def _polecenie_podatki_zaliczka(args: argparse.Namespace) -> int:
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        sciezka_pliku = polecenia.zapisz_wydruk_zaliczki(
            cfg, conn, args.miesiac, kontekst=_kontekst(cfg, f"podatki zaliczka {args.miesiac}")
        )
    except (ValueError, RuntimeError) as e:
        # Odmowy domeny: brak reguł albo stawek, forma bez wydruku, tryb
        # składek miesiąca nierozstrzygnięty (`podatki.skladki_spoleczne
        # .tryb_skladek_w_miesiacu`). Ten sam tekst co w oknie i na stronie.
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Zapisano: {sciezka_pliku}")
    conn.close()
    return 0


def _parsuj_pozycje(wpisy: list[str]):
    """Parsuje `--pozycja NAZWA:ILOSC:JM:CENA_NETTO:STAWKA_VAT[:ZALACZNIK_15]`
    (jedno wystąpienie na pozycję, `action="append"` w argparse) na krotkę
    `PozycjaFaktury`. Rzeczywista faktura to zwykle rozbicie na kilka
    pozycji (np. usługa, licencja, szkolenie) —
    jedna pozycja na fakturę byłaby wyjątkiem, nie regułą, więc CLI
    przyjmuje `--pozycja` wielokrotnie, nie tylko raz.

    Szósty, opcjonalny człon (`ZALACZNIK_15` — 1/tak/true albo 0/nie/false,
    domyślnie 0/nie) oznacza przynależność pozycji do załącznika nr 15
    ustawy o VAT — decyzja podatnika, program tylko
    ją zapamiętuje i wylicza z niej obowiązkowy MPP (P_18A).

    Tu zostaje tylko rozbicie zapisu `--pozycja` na człony; konwersję na
    `PozycjaFaktury` (liczby, przycinanie, odmowy) robi
    `klienci.formularze_faktury` — to samo miejsce co w oknie i na stronie.
    """
    from eliczydlo.klienci import formularze_faktury

    wiersze = []
    for wpis in wpisy:
        czesci = wpis.split(":", 5)
        if len(czesci) not in (5, 6):
            raise ValueError(
                f"--pozycja {wpis!r} ma zły format — oczekiwano "
                "'NAZWA:ILOSC:JM:CENA_NETTO:STAWKA_VAT[:ZALACZNIK_15]' "
                "(nazwa nie może zawierać ':')."
            )
        nazwa, ilosc, jm, cena_netto, stawka, *reszta = czesci
        wiersze.append(
            formularze_faktury.WierszPozycji(
                nazwa=nazwa,
                ilosc=ilosc,
                jm=jm,
                cena_netto=cena_netto,
                stawka_vat=stawka,
                zalacznik_15=reszta[0] if reszta else None,
            )
        )
    try:
        return formularze_faktury.pozycje_z_wierszy(wiersze)
    except BladFormularzaFakturyError as e:
        if e.pozycja is None:
            raise
        raise ValueError(f"--pozycja {wpisy[e.pozycja - 1]!r}: {e.komunikat}") from e


def _parsuj_pozycje_remanentu(wpisy: list[str]) -> list[kpir_model.PozycjaRemanentu]:
    """Parsuje `--pozycja NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA` (jedno
    wystąpienie na pozycję, `action="append"` w argparse — ten sam wzorzec
    co `_parsuj_pozycje` dla faktur wyżej) na listę `kpir.model.
    PozycjaRemanentu`. Bez stawki VAT/załącznika 15: spis z natury
    wycenia towary wg cen zakupu/nabycia (§ 22 ust. 1 rozporządzenia DU/2025/1299),
    nie sprzedaje ich.

    Wartość pozycji NIE jest polem konstruktora — `kpir.model.
    PozycjaRemanentu.wartosc` jest `@property` licząca `ilość × cena
    jednostkowa` sama (druga tura: `gui/screens/zamkniecia.py` nie
    mogła jej sama zaokrąglić — `gui/**` nie importuje `decimal`, reguła
    3 — więc odpowiedzialność przeniosła się do dataclassu, wzorem
    `faktury.model.PozycjaFaktury.wartosc_netto`; CLI korzysta z tego
    samego skutku, mimo że sam import `decimal` tutaj byłby dozwolony)."""
    from decimal import Decimal, InvalidOperation

    from eliczydlo.kpir import model as kpir_model

    pozycje = []
    for wpis in wpisy:
        czesci = wpis.split(":")
        if len(czesci) != 4:
            raise ValueError(
                f"--pozycja {wpis!r} ma zły format — oczekiwano "
                "'NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA' (nazwa nie może zawierać ':'). Stawkę VAT i zbiór "
                "podaje się tylko w spisie z dnia zakończenia działalności (`dzialalnosc spis`)."
            )
        nazwa, ilosc_str, jm, cena_str = czesci
        try:
            ilosc = Decimal(ilosc_str)
            cena_jednostkowa = Decimal(cena_str)
        except InvalidOperation:
            raise ValueError(
                f"--pozycja {wpis!r}: ILOSC i CENA_JEDNOSTKOWA muszą być liczbami."
            )
        pozycje.append(
            kpir_model.PozycjaRemanentu(
                nazwa=nazwa,
                ilosc=ilosc,
                jm=jm,
                cena_jednostkowa=cena_jednostkowa,
                zbior="remanent",
            )
        )
    return pozycje


def _wystaw_fakture_w_ksiegach(
    cfg,
    conn: sqlite3.Connection,
    args: argparse.Namespace,
    zbuduj_dane,
    *,
    gtu: frozenset[str],
    zastepowana_id: int | None,
    ostrzezenia_limitu: list[str],
) -> int:
    """Tor ksiąg rachunkowych polecenia `faktury wystaw`.
    Zamiast wpisu KPiR powstaje dekret, rozrachunek i wiersz
    rejestru VAT sprzedaży.

    Osobna funkcja, a nie `if` w środku `_polecenie_faktury_wystaw`, bo
    obie kompozycje kończą się CZYM INNYM i wypisują co innego —
    wspólny epilog musiałby udawać, że `kpir_wpis_id` i `dekret_id` to
    to samo pole."""
    from eliczydlo.core import config as core_config
    from eliczydlo.faktury import wystaw as faktury_wystaw
    from eliczydlo.uslugi import ksiegi_dokumenty

    # Flaga, której ten tor NIE UŻYWA, jest ODMAWIANA, a nie po cichu
    # ignorowana (reguła twarda 5). `--potwierdz-9a` odblokowuje art. 9a
    # ust. 3 ustawy o PIT — przepis o utracie podatku LINIOWEGO przez
    # usługę dla byłego pracodawcy, czyli o podatniku PIT. Podmiot na
    # księgach rachunkowych płaci CIT i tego ryzyka nie ma. Przyjęcie
    # flagi bez skutku uczyłoby właściciela, że coś potwierdził — a nie
    # potwierdził niczego, bo nie było czego.
    if getattr(args, "potwierdz_9a", False):
        conn.close()
        print(
            "BŁĄD: --potwierdz-9a nie dotyczy tego podmiotu. Art. 9a ust. 3 "
            "ustawy o PIT chroni prawo do podatku liniowego OSOBY FIZYCZNEJ, "
            "a ten podmiot prowadzi księgi rachunkowe i płaci CIT — nie ma "
            "czego potwierdzać.\n"
            "CO ZROBIĆ: powtórz polecenie bez --potwierdz-9a."
        )
        return 1

    try:
        termin = ksiegi_dokumenty.wymagaj_terminu_platnosci(
            date.fromisoformat(args.termin) if args.termin else None
        )
    except KonfiguracjaError as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1
    except ValueError:
        # Zły zapis daty też jest odpowiedzią dla właściciela, nie awarią
        # programu — `date.fromisoformat` rzuca `ValueError` z komunikatem
        # o formacie, a nieprzechwycony wywaliłby ślad stosu.
        conn.close()
        print(f"BŁĄD: --termin {args.termin!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1

    # Księgi handlowe (spółka) księgują kwoty jak złote: dekret i rozrachunek
    # wzięłyby kwotę w walucie za złotówki. Odmowa przed numerem i wysyłką,
    # tak samo jak w adapterze (`klienci/polecenia.py`).
    try:
        ksiegi_dokumenty.sprawdz_walute_ksiegowa(zbuduj_dane("PROBA").waluta)
    except (BladFormularzaFakturyError, FakturyError) as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1

    try:
        wynik = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            zbuduj_dane,
            kontekst=_kontekst(cfg, "faktury wystaw"),
            rok=args.rok,
            nabywca_nip=args.nip,
            termin=termin,
            tryb=args.tryb,
            offline_przypadek=args.awaria,
            srodowisko=args.srodowisko,
            zastepuje_fakture_id=zastepowana_id,
            potwierdzono_zmiane_daty=args.potwierdzam_zmiane_daty_sprzedazy,
            gtu=gtu,
            tp=args.tp,
        )
    except FakturaOdrzuconaError as e:
        print(f"KSeF ODRZUCIŁ fakturę {e.numer}.")
        print(f"  powód: {e.powod or 'nie podano'}")
        print("  Faktura NIE istnieje w KSeF i NIE została zadekretowana.")
        print(
            f"  Popraw dane i wystaw zastępczą: powtórz polecenie z "
            f"--zastepuje {e.numer}. Numer {e.numer} jest zużyty i nie wraca "
            "do puli."
        )
        conn.close()
        return 1
    except (FakturyError, BladFormularzaFakturyError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    # Ślad jednorazowego `--srodowisko` — dokładnie jak w torze KPiR
    # (`_zapisz_slad_srodowiska_cli`). Do tej poprawki tor
    # ksiąg go NIE zapisywał: faktura spółki wysłana na `prod` z
    # configu stojącego na `test` nie zostawiała w dzienniku zdarzeń
    # niczego, co by o tym świadczyło — a pytanie „dokąd poszła TA
    # faktura” jest pytaniem kontroli, nie ciekawostką.
    _zapisz_slad_srodowiska_cli(
        cfg, args, opis="faktury wystaw — jednorazowe środowisko", conn=conn
    )

    wystawienie = wynik.wystawienie
    print(f"Wystawiono fakturę {wystawienie.numer} — status: {wystawienie.status}")
    if wystawienie.nr_ksef:
        print(f"  numer KSeF: {wystawienie.nr_ksef}")
    _wypisz_termin_dosylki(conn, wystawienie.faktura_id)
    if wystawienie.sciezka_upo:
        print(f"  UPO: {wystawienie.sciezka_upo}")
    for ostrzezenie in wystawienie.ostrzezenia_bialej_listy:
        print(f"  OSTRZEŻENIE: {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_bezpieczenstwa:
        print(f"  OSTRZEŻENIE (sekrety): {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_vat_ue:
        print(f"  UWAGA VAT UE: {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_terminu:
        print(f"  OSTRZEŻENIE (termin wystawienia): {ostrzezenie}")
    for ostrzezenie in ostrzezenia_limitu:
        print(f"  OSTRZEŻENIE (limit zwolnienia z VAT): {ostrzezenie}")

    print(f"  PDF: {_tekst_pdf(wynik.sciezka_pdf)}")
    if wynik.dekret_id is not None:
        print(f"  zadekretowano w dzienniku księgowań: dekret id={wynik.dekret_id}")
    if wynik.nie_dokonczono is not None:
        print(f"  NIE DOKOŃCZONO po wysyłce do KSeF: {wynik.nie_dokonczono}")
    if wynik.rozrachunek_id is not None:
        print(
            f"  rozrachunek z odbiorcą: id={wynik.rozrachunek_id} "
            f"(konto {wynik.konto_rozrachunkowe}, termin {termin.isoformat()})"
        )
    if wynik.rejestr_vat_id is not None:
        print(f"  zasilono rejestr VAT (sprzedaż): rejestr_vat_sprzedaz id={wynik.rejestr_vat_id}")

    conn.close()
    # Faktura w KSeF bez pełnego zapisu to nie jest sukces: skrypt wołający musi to zobaczyć w kodzie wyjścia.
    return 1 if wynik.nie_dokonczono is not None else 0


def _polecenie_faktury_wystaw(args: argparse.Namespace) -> int:
    from eliczydlo.core import config as core_config
    from eliczydlo.core import stop_9a
    from eliczydlo.faktury import wystaw as faktury_wystaw
    from eliczydlo.klienci import formularze_faktury
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        pozycje = _parsuj_pozycje(args.pozycja)
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1

    cfg, conn = _otworz_baze(args)

    # Brama środowiska PRZED czymkolwiek, co dotyka KSeF:
    # `faktury wystaw --srodowisko prod` jest jednym z DWÓCH poleceń,
    # które wysyłają dokument do urzędu. Tryb `offline` też tu wchodzi,
    # bo `--srodowisko` decyduje, dokąd pójdzie późniejsza `ksef dosylka`
    # (semantyka „zmiany" liczona jedynie w `_zmiana_srodowiska_cli`:
    # brak flagi albo zgodność z `config.toml` = brak bramy).
    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        conn.close()
        return kod_odmowy

    # Domyślne daty („dziś”, sprzedaż = wystawienie) to decyzja wiersza
    # poleceń; zapis dat i resztę nagłówka sprawdza wspólna funkcja PRZED
    # rezerwacją numeru (`klienci.formularze_faktury`). `--termin`
    # jedzie do `DaneFaktury.termin_platnosci`, tak jak z okna — flaga nie
    # jest po cichu gubiona (reguła 4: rozjazd okno/CLI to defekt).
    data_wystawienia = args.data or date.today()
    data_sprzedazy = args.data_sprzedazy or data_wystawienia
    try:
        sprzedawca_nip, sprzedawca_nazwa = formularze_faktury.sprzedawca_z_konfiguracji(cfg)
        zbuduj_dane = formularze_faktury.przygotuj_dane_faktury(
            formularze_faktury.PolaFaktury(
                data_wystawienia=data_wystawienia,
                data_sprzedazy=data_sprzedazy,
                miejsce_wystawienia=args.miejsce,
                sprzedawca_nip=sprzedawca_nip,
                sprzedawca_nazwa=sprzedawca_nazwa,
                sprzedawca_adres_l1=args.sprzedawca_adres_l1,
                sprzedawca_adres_l2=args.sprzedawca_adres_l2,
                nabywca_nip=args.nip,
                nabywca_nazwa=args.nazwa,
                nabywca_adres_l1=args.adres_l1,
                nabywca_adres_l2=args.adres_l2,
                tryb_vat=args.tryb_vat,
                zwolnienie_sme_kraj=args.zwolnienie_sme,
                usluga_budowlana=bool(getattr(args, "usluga_budowlana", False)),
                termin_platnosci=args.termin,
                waluta=args.waluta,
                nabywca_kod_kraju=args.nabywca_kraj,
                nabywca_rodzaj_id=args.nabywca_rodzaj_id,
                kurs_vat=args.kurs_vat,
                tabela_vat=args.tabela_vat,
                data_publikacji_vat=args.data_kursu_vat,
                kurs_pit=args.kurs_pit,
                tabela_pit=args.tabela_pit,
                data_publikacji_pit=args.data_kursu_pit,
                nabywca_rozlicza_podatek=args.nabywca_rozlicza_podatek,
                vat_ue_posrednik=args.vat_ue_posrednik,
                vat_ue_ostatni=args.vat_ue_ostatni,
                faktura_do_paragonu=args.fp,
            ),
            pozycje,
            rok_rozpoczecia_dzialalnosci=cfg.data_rozpoczecia.year,
        )
    except BladFormularzaFakturyError as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1

    from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

    # Ostrzeżenia o limicie zwolnienia z VAT liczy ten sam owijacz, co okno i
    # web: powstają przy budowie danych, a wypisuje je CLI po wystawieniu
    # albo przy błędzie wysyłki, bo teksty mówią o fakturze, która już
    # powstała.
    zbuduj_dane, ostrzezenia_limitu = uslugi_zwolnienie_vat.z_ostrzezeniami_limitu(
        cfg, conn, zbuduj_dane
    )

    from eliczydlo.rejestr_vat import model as rv_model

    # Kody GTU sprawdzone PRZED wysyłką: rejestr VAT zasila się dopiero po
    # przyjęciu faktury przez KSeF, odmowa tam byłaby za późno.
    try:
        gtu = rv_model.kody_gtu(args.gtu or "")
    except ValueError as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1

    zastepowana_id = None
    if getattr(args, "zastepuje", None):
        zastepowana_id = uslugi_faktury.faktura_po_numerze(conn, args.zastepuje)
        if zastepowana_id is None:
            conn.close()
            print(f"BŁĄD: nie ma faktury o numerze {args.zastepuje}.")
            return 1

    # Wybór kompozycji, nie liczenie: tor ksiąg
    # rachunkowych ma własną kompozycję w warstwie usług i to ona wie,
    # co zrobić — tutaj pada wyłącznie pytanie, którą zawołać.
    #
    # Odczyt w `try`: `cfg.rodzaj_ksiegi` wyprowadza się z `[firma]
    # forma_prawna`, a ta ODMAWIA (`KonfiguracjaError`) na konfiguracji
    # SPRZED tego pola i na literówce. Bez tego bloku polecenie kończyło
    # się śladem stosu i niezamkniętym połączeniem, choć odmowa z
    # `core.config` mówi wprost, co dopisać do config.toml.
    try:
        tor_ksiag = cfg.rodzaj_ksiegi != uslugi_kpir.RODZAJ_KSIEGI_PODATKOWEJ
    except KonfiguracjaError as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1
    if tor_ksiag:
        return _wystaw_fakture_w_ksiegach(
            cfg,
            conn,
            args,
            zbuduj_dane,
            gtu=gtu,
            zastepowana_id=zastepowana_id,
            ostrzezenia_limitu=ostrzezenia_limitu,
        )

    try:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            zbuduj_dane,
            kontekst=_kontekst(cfg, "faktury wystaw"),
            rok=args.rok,
            zastepuje_fakture_id=zastepowana_id,
            potwierdzono_zmiane_daty=args.potwierdzam_zmiane_daty_sprzedazy,
            nabywca_nip=args.nip,
            tryb=args.tryb,
            offline_przypadek=args.awaria,
            srodowisko=args.srodowisko,
            potwierdzono_9a=args.potwierdz_9a,
            gtu=gtu,
            tp=args.tp,
        )
    except PodatkiError as e:
        if e.kod != "podatki.ryzyko_utraty_liniowego":
            raise
        print(f"ZABLOKOWANE (art. 9a ust. 3 ustawy o PIT): {e}")
        print(
            "Jeśli zakres usług NIE pokrywa się z obowiązkami pracowniczymi, "
            "powtórz polecenie z --potwierdz-9a."
        )
        conn.close()
        return 1
    except FakturaOdrzuconaError as e:
        # Odmowa jest już zapisana w bazie (status `odrzucona`, zamknięta
        # próba) — tu zostaje tylko powiedzieć człowiekowi, co dalej.
        print(f"KSeF ODRZUCIŁ fakturę {e.numer}.")
        print(f"  powód: {e.powod or 'nie podano'}")
        print("  Faktura NIE istnieje w KSeF i NIE została zaksięgowana.")
        print(
            f"  Popraw dane i wystaw zastępczą: powtórz polecenie z "
            f"--zastepuje {e.numer}. Numer {e.numer} jest zużyty i nie wraca "
            "do puli."
        )
        conn.close()
        return 1
    except FakturyError as e:
        print(f"BŁĄD: {e}")
        for ostrzezenie in ostrzezenia_limitu:
            print(f"  OSTRZEŻENIE (limit zwolnienia z VAT): {ostrzezenie}")
        conn.close()
        return 1

    _zapisz_slad_srodowiska_cli(
        cfg, args, opis="faktury wystaw — jednorazowe środowisko", conn=conn
    )

    wystawienie = wynik.wystawienie
    print(f"Wystawiono fakturę {wystawienie.numer} — status: {wystawienie.status}")
    if wystawienie.nr_ksef:
        print(f"  numer KSeF: {wystawienie.nr_ksef}")
    _wypisz_termin_dosylki(conn, wystawienie.faktura_id)
    if wystawienie.sciezka_upo:
        print(f"  UPO: {wystawienie.sciezka_upo}")
    for ostrzezenie in wystawienie.ostrzezenia_bialej_listy:
        print(f"  OSTRZEŻENIE: {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_bezpieczenstwa:
        print(f"  OSTRZEŻENIE (sekrety): {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_vat_ue:
        print(f"  UWAGA VAT UE: {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_terminu:
        print(f"  OSTRZEŻENIE (termin wystawienia): {ostrzezenie}")
    for ostrzezenie in ostrzezenia_limitu:
        print(f"  OSTRZEŻENIE (limit zwolnienia z VAT): {ostrzezenie}")

    print(f"  PDF: {_tekst_pdf(wynik.sciezka_pdf)}")
    if wynik.kpir_wpis_id is not None:
        print(
            f"  zaksięgowano w KPIR: kpir_wpis id={wynik.kpir_wpis_id} "
            f"(kol. 3 = {wystawienie.nr_ksef or '(puste — uzupełni ksef dosylka)'})"
        )
    if wynik.odmowa_kpir is not None:
        print(f"  ODMOWA KPiR (faktura w KSeF, rejestr VAT zapisany): {wynik.odmowa_kpir}")
    if wynik.nie_dokonczono is not None:
        print(f"  NIE DOKOŃCZONO po wysyłce do KSeF: {wynik.nie_dokonczono}")
    if wynik.ostrzezenie_zapisu is not None:
        print(f"  OSTRZEŻENIE (termin zapisu KPiR): {wynik.ostrzezenie_zapisu}")
    if wynik.rejestr_vat_id is not None:
        print(f"  zasilono rejestr VAT (sprzedaż): rejestr_vat_sprzedaz id={wynik.rejestr_vat_id}")

    _wypisz_eksport(wynik.eksport)

    conn.close()
    # Faktura w KSeF bez pełnego zapisu to nie jest sukces: skrypt wołający musi to zobaczyć w kodzie wyjścia.
    return 1 if wynik.odmowa_kpir is not None or wynik.nie_dokonczono is not None else 0


def _dodaj_argumenty_zaliczkowe(parser: argparse.ArgumentParser) -> None:
    """Wspólne argumenty `faktury zaliczka` i `faktury rozliczenie`: nabywca, sprzedawca, pozycje
    ZAMÓWIENIA i bramka środowiska KSeF, tak jak w `faktury wystaw`."""
    parser.add_argument("--rok", type=int, required=True)
    parser.add_argument("--data", default=None, metavar="YYYY-MM-DD", help="data wystawienia, domyślnie dziś")
    parser.add_argument("--miejsce", required=True, help="miejsce wystawienia (P_1M)")
    parser.add_argument(
        "--termin",
        default=None,
        metavar="YYYY-MM-DD",
        help="termin płatności rozrachunku: wymagany dla ROZ w księgach spółki, zabroniony dla ZAL",
    )
    parser.add_argument("--sprzedawca-adres-l1", required=True)
    parser.add_argument("--sprzedawca-adres-l2", required=True)
    parser.add_argument("--nip", required=True, help="NIP nabywcy")
    parser.add_argument("--nazwa", required=True, help="nazwa nabywcy")
    parser.add_argument("--adres-l1", required=True, help="adres nabywcy, linia 1")
    parser.add_argument("--adres-l2", required=True, help="adres nabywcy, linia 2")
    parser.add_argument(
        "--pozycja",
        action="append",
        required=True,
        metavar="NAZWA:ILOSC:JM:CENA_NETTO:STAWKA_VAT[:ZALACZNIK_15]",
        help="pozycja ZAMÓWIENIA (art. 106f ust. 1 pkt 4), powtórz --pozycja dla każdej kolejnej",
    )
    parser.add_argument("--tryb-vat", required=True, choices=["vat", "zwolniony_113"])
    parser.add_argument("--tryb", choices=["online", "offline"], default="online")
    parser.add_argument("--srodowisko", choices=["test", "prod"], default=None, help="środowisko KSeF")
    parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne — jawne potwierdzenie, dokąd pójdzie następna faktura"
        ),
    )


def _polecenie_faktury_zaliczkowa(args: argparse.Namespace) -> int:
    """`faktury zaliczka` (ZAL) i `faktury rozliczenie` (ROZ). Ten sam adapter co okno i strona
    (`klienci.polecenia.wystaw_zaliczke_lub_rozliczenie`). Odmowę dla spółki i kontrolę zestawu
    robi adapter PRZED rezerwacją numeru, więc tutaj zostaje składanie danych i druk."""
    from eliczydlo.klienci import formularze_faktury
    from eliczydlo.klienci import polecenia as klienci_polecenia
    from eliczydlo.uslugi import faktury as uslugi_faktury

    try:
        pozycje = _parsuj_pozycje(args.pozycja)
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1

    cfg, conn = _otworz_baze(args)
    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        conn.close()
        return kod_odmowy

    zaliczka: "DaneZaliczki | None" = None
    zaliczki_ids: tuple[int, ...] = ()
    try:
        data_wystawienia = date.fromisoformat(args.data) if args.data else date.today()
        data_sprzedazy = data_wystawienia
        if args.faktury_polecenie == "zaliczka":
            # Data sprzedaży zaliczki to data otrzymania zapłaty (P_6), nie wystawienia. Argument jest wymagany.
            data_sprzedazy = date.fromisoformat(args.data_otrzymania)
            zaliczka = uslugi_faktury.zaliczka_z_napisow(args.kwota_zaplaty, args.stawka, data_sprzedazy.isoformat())
        else:
            ids: list[int] = []
            for numer in args.zaliczka:
                id_zaliczki = uslugi_faktury.faktura_po_numerze(conn, numer)
                if id_zaliczki is None:
                    raise FakturyError(f"Nie ma faktury zaliczkowej {numer}.", kod="faktury.zaliczka_nieznana")
                ids.append(id_zaliczki)
            zaliczki_ids = tuple(ids)
        sprzedawca_nip, sprzedawca_nazwa = formularze_faktury.sprzedawca_z_konfiguracji(cfg)
        zbuduj_dane = formularze_faktury.przygotuj_dane_faktury(
            formularze_faktury.PolaFaktury(
                data_wystawienia=data_wystawienia,
                data_sprzedazy=data_sprzedazy,
                miejsce_wystawienia=args.miejsce,
                sprzedawca_nip=sprzedawca_nip,
                sprzedawca_nazwa=sprzedawca_nazwa,
                sprzedawca_adres_l1=args.sprzedawca_adres_l1,
                sprzedawca_adres_l2=args.sprzedawca_adres_l2,
                nabywca_nip=args.nip,
                nabywca_nazwa=args.nazwa,
                nabywca_adres_l1=args.adres_l1,
                nabywca_adres_l2=args.adres_l2,
                tryb_vat=args.tryb_vat,
                usluga_budowlana=False,
                termin_platnosci=None,
            ),
            pozycje,
            rok_rozpoczecia_dzialalnosci=cfg.data_rozpoczecia.year,
        )
    except (BladFormularzaFakturyError, FakturyError, ValueError) as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1

    try:
        wynik = klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
            cfg,
            conn,
            zbuduj_dane,
            kontekst=_kontekst(cfg, f"faktury {args.faktury_polecenie}"),
            rodzaj="ZAL" if args.faktury_polecenie == "zaliczka" else "ROZ",
            rok=args.rok,
            nabywca_nip=args.nip,
            srodowisko=args.srodowisko,
            zaliczka=zaliczka,
            zaliczki_ids=zaliczki_ids,
            termin=date.fromisoformat(args.termin) if args.termin else None,
            tryb=args.tryb,
        )
    except FakturaOdrzuconaError as e:
        print(f"KSeF ODRZUCIŁ fakturę {e.numer}.")
        print(f"  powód: {e.powod or 'nie podano'}")
        print("  Faktura NIE istnieje w KSeF i NIE została zaksięgowana.")
        conn.close()
        return 1
    except FakturyError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    _zapisz_slad_srodowiska_cli(
        cfg, args, opis=f"faktury {args.faktury_polecenie} — jednorazowe środowisko", conn=conn
    )
    wystawienie = wynik.wystawienie
    print(f"Wystawiono fakturę {wystawienie.numer} — status: {wystawienie.status}")
    if wystawienie.nr_ksef:
        print(f"  numer KSeF: {wystawienie.nr_ksef}")
    _wypisz_termin_dosylki(conn, wystawienie.faktura_id)
    if wystawienie.sciezka_upo:
        print(f"  UPO: {wystawienie.sciezka_upo}")
    # Faktura JEST w KSeF: odmowa KPiR albo niedokończony zapis wraca wynikiem, a nie wyjątkiem.
    # Wtedy wypisujemy zdania z numerem KSeF i zakazem ponownego wystawienia, a pola puste pomijamy.
    zastrzezenie = uslugi_faktury.zastrzezenie_po_wysylce(wynik)
    if wynik.sciezka_pdf is not None or zastrzezenie is None:
        print(f"  PDF: {_tekst_pdf(wynik.sciezka_pdf)}")
    if wynik.rejestr_vat_id is not None:
        print(f"  zasilono rejestr VAT (sprzedaż): rejestr_vat_sprzedaz id={wynik.rejestr_vat_id}")
    from eliczydlo.uslugi.ksiegi_dokumenty import WynikWystawieniaIZadekretowania

    if isinstance(wynik, WynikWystawieniaIZadekretowania):
        if wynik.dekret_id is not None:
            print(f"  dekret: {wynik.dekret_id}; dekrety pomocnicze: {list(wynik.dekrety_dodatkowe)}")
    elif wynik.kpir_wpis_id is not None:
        print(f"  zaksięgowano w KPiR: kpir_wpis id={wynik.kpir_wpis_id}")
    elif zastrzezenie is None:
        print("  KPiR: brak wpisu (zaliczka nie jest przychodem, art. 14 ust. 3 pkt 1 PIT)")
    if zastrzezenie is not None:
        for linia in zastrzezenie.splitlines():
            print(f"  {linia}")
    conn.close()
    return 1 if zastrzezenie is not None else 0


def _polecenie_faktury_koryguj(args: argparse.Namespace) -> int:
    """`faktury koryguj` — faktura korygująca FA(3) (RodzajFaktury=KOR,
    seria FK) do faktury przyjętej w KSeF, wysyłka do KSeF i księgowanie
    różnicy. Tor wybiera tutaj `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe` (reguła 10):
    KPiR idzie do `uslugi.faktury.koryguj_i_zaksieguj`, spółka do
    `uslugi.ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr`."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.klienci import polecenia
    from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
    from eliczydlo.uslugi.faktury import WynikWystawieniaIZaksiegowania, zastrzezenie_po_wysylce
    from eliczydlo.uslugi.ksiegi_dokumenty import WynikWystawieniaIZadekretowania

    if (args.pozycja is None) == (args.kwota_zaplaty is None):
        print("BŁĄD: korektę podaje się --pozycja (FV i ROZ) albo --kwota-zaplaty (ZAL), dokładnie jedno.")
        return 1
    try:
        nowe_netto = polecenia.nowe_netto_z_pozycji(args.pozycja) if args.pozycja is not None else None
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: --pozycja: {e}")
        return 1
    try:
        nowa_kwota_zaplaty = parsuj_kwote(args.kwota_zaplaty) if args.kwota_zaplaty is not None else None
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: --kwota-zaplaty: {e}")
        return 1

    cfg, conn = _otworz_baze(args)

    # Ta sama brama środowiska co `faktury wystaw`: korekta też idzie do
    # rejestru krajowego i nie da się jej wycofać.
    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        conn.close()
        return kod_odmowy

    kontekst = _kontekst(cfg, "faktury koryguj")
    data_wystawienia = args.data or date.today()
    wynik: WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania
    try:
        # Tor księgowy wybiera adapter (`klienci.polecenia.koryguj_fakture`), tak jak okno i strona.
        wynik = polecenia.koryguj_fakture(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=args.faktura,
            nowe_netto=nowe_netto,
            nowa_kwota_zaplaty=nowa_kwota_zaplaty,
            przyczyna=args.przyczyna,
            typ_korekty=args.typ_korekty,
            data_wystawienia=data_wystawienia,
            termin_platnosci=args.termin,
            srodowisko=args.srodowisko,
        )
    except KonfiguracjaError as e:
        return _odmowa_po_otwarciu_bazy(conn, e)
    except (
        FakturyError,
        KsefError,
        PodatkiError,
    ) as e:
        print(f"ODMOWA: {e}")
        conn.close()
        return 1
    except KsiegiError as e:
        # Odmowa księgowa: przed numerem (np. ROZ bez `--termin`) albo po wysyłce, gdy
        # dekret się nie zapisał. Ten drugi przypadek domyka `faktury niezaksiegowane`.
        print(f"BŁĄD: {e}")
        print("  Jeśli korekta trafiła już do KSeF, domknij ją przez `faktury niezaksiegowane`.")
        conn.close()
        return 1
    except FakturaOdrzuconaError as e:
        print(f"KSeF ODRZUCIŁ fakturę korygującą {e.numer}.")
        print(f"  powód: {e.powod or 'nie podano'}")
        print("  Korekta NIE istnieje w KSeF i NIE została zaksięgowana.")
        print(f"  Numer {e.numer} jest zużyty i nie wraca do puli.")
        conn.close()
        return 1
    except (
        FakturyError,
        VatJpkError,
    ) as e:
        # Te odmowy padają już PO wysyłce do KSeF (warunki sprawdzone przed
        # nią zmieniły się w międzyczasie) — korekta jest w KSeF, księgowanie
        # trzeba domknąć.
        print(f"BŁĄD PO WYSYŁCE: {e}")
        print("  Domknij księgowanie: `faktury niezaksiegowane`, `faktury dokoncz-ksiegowanie`.")
        conn.close()
        return 1

    _zapisz_slad_srodowiska_cli(
        cfg, args, opis="faktury koryguj — jednorazowe środowisko", conn=conn
    )

    wystawienie = wynik.wystawienie
    dane = wynik.dane
    print(
        f"Wystawiono fakturę korygującą {wystawienie.numer} do {args.faktura} "
        f"— status: {wystawienie.status}"
    )
    if wystawienie.nr_ksef:
        print(f"  numer KSeF: {wystawienie.nr_ksef}")
    if wystawienie.sciezka_upo:
        print(f"  UPO: {wystawienie.sciezka_upo}")
    # `dane` jest `None`, gdy awaria po wysyłce przyszła przed ich zbudowaniem: wtedy nie ma kwot do pokazania.
    if dane is not None:
        print(f"  różnica: netto {dane.netto}, VAT {dane.vat}, brutto {dane.brutto}")
    for ostrzezenie in wystawienie.ostrzezenia_bialej_listy:
        print(f"  OSTRZEŻENIE: {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_bezpieczenstwa:
        print(f"  OSTRZEŻENIE (sekrety): {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_vat_ue:
        print(f"  UWAGA VAT UE: {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_terminu:
        print(f"  OSTRZEŻENIE (termin wystawienia): {ostrzezenie}")
    # Odmowa KPiR albo niedokończony zapis po wysyłce to nie sukces: zdanie z usługi idzie na końcu,
    # a pola, których zapis nie wytworzył, nie są drukowane jako wynik.
    zastrzezenie = zastrzezenie_po_wysylce(wynik)
    if zastrzezenie is None or wynik.sciezka_pdf is not None:
        print(f"  PDF: {_tekst_pdf(wynik.sciezka_pdf)}")
    if isinstance(wynik, WynikWystawieniaIZaksiegowania):
        if wynik.kpir_wpis_id is not None:
            print(f"  zaksięgowano w KPIR: kpir_wpis id={wynik.kpir_wpis_id}")
        if wynik.ostrzezenie_zapisu is not None:
            print(f"  OSTRZEŻENIE: {wynik.ostrzezenie_zapisu}")
        if wynik.rejestr_vat_id is not None:
            print(f"  zasilono rejestr VAT (sprzedaż): rejestr_vat_sprzedaz id={wynik.rejestr_vat_id}")
        _wypisz_eksport(wynik.eksport)
    else:
        # Ksiegi spółki: każdy dekret korekty (storno i nowy) wypisany pozycja po pozycji.
        for dekret_id in (d for d in (wynik.dekret_id, *wynik.dekrety_dodatkowe) if d is not None):
            print(f"  dekret {dekret_id}:")
            for pozycja in ksiegi_dziennik.pozycje_dekretu(conn, dekret_id):
                print(f"    {pozycja.strona} {pozycja.konto_numer} {pozycja.kwota:.2f}")
        if wynik.rejestr_vat_id is not None:
            print(f"  zasilono rejestr VAT (sprzedaż): rejestr_vat_sprzedaz id={wynik.rejestr_vat_id}")
    conn.close()
    if zastrzezenie is not None:
        for linia in zastrzezenie.splitlines():
            print(f"  {linia}")
    return 1 if zastrzezenie is not None else 0


def _polecenie_jpk_v7m(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core import config as core_config
    from eliczydlo.core.plik_wyniku import PlikWynikuError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        wynik = polecenia.generuj_jpk_v7m(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, "jpk v7m generuj"),
            zwrot_termin=args.zwrot,
            uzasadnienie=args.uzasadnienie,
        )
    except KonfiguracjaError as e:
        print(f"BŁĄD KONFIGURACJI: {e}")
        conn.close()
        return 1
    except PlikWynikuError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1

    print(f"JPK_V7M za {wynik.okres} zapisany: {wynik.sciezka_xml}")
    print(f"  P_38 (podatek należny): {wynik.dane.p_38_podatek_nalezny}")
    print(f"  P_48 (podatek naliczony): {wynik.dane.p_48_podatek_naliczony}")
    print(f"  P_51 (do zapłaty): {wynik.dane.p_51_do_zaplaty}")
    print(f"  P_53 (nadwyżka naliczonego): {wynik.dane.p_53_nadwyzka_naliczonego}")
    if wynik.dane.zwrot_termin is not None:
        print(f"  P_54 (zwrot na rachunek): {wynik.dane.p_54_zwrot}")
    print(f"  P_62 (do przeniesienia): {wynik.dane.p_62_do_przeniesienia}")
    for odmowa in wynik.dane.odmowy_pozycji:
        print(f"OSTRZEŻENIE: pozycja nie weszła do JPK: {odmowa}")
    conn.close()
    return 0


def _jpk_kr_pd_generuj(args: argparse.Namespace) -> int:
    """JPK_KR_PD(1) za zamknięty okres. Woła usługę wprost, jak pozostałe
    polecenia JPK. Odmowa generatora to komunikat i kod wyjścia 1."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_jpk_kr_pd.generuj(
            cfg,
            conn,
            args.okres_id,
            kontekst=_kontekst(cfg, "jpk kr-pd generuj"),
            nadpisz=args.nadpisz,
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1
    zapisy = sum(len(d.zapisy) for d in wynik.dane.dzienniki)
    print(f"Zapisano JPK_KR_PD: {wynik.sciezka_xml}")
    print(f"  dekrety: {len(wynik.dane.dzienniki)}, zapisy: {zapisy}")
    for ostrzezenie in wynik.ostrzezenia:
        print(f"OSTRZEŻENIE: {ostrzezenie}")
    conn.close()
    return 0


def _jpk_kr_pd_podglad(args: argparse.Namespace) -> int:
    """Stan zer w RPD i podgląd sum z pliku za okres. Sumy liczone z pliku."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd

    cfg, conn = _otworz_baze(args)
    try:
        stan = uslugi_jpk_kr_pd.stan_zer(cfg, conn, args.okres_id)
        print("Pola RPD równe zero: " + (", ".join(stan.zera) or "brak"))
        if stan.do_potwierdzenia:
            print("Do potwierdzenia w dzienniku: " + ", ".join(stan.do_potwierdzenia))
        podglad = uslugi_jpk_kr_pd.podglad_zapisanego(cfg, conn, args.okres_id)
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1
    print(f"JPK_KR_PD: {podglad.okres_od} – {podglad.okres_do}, urząd {podglad.kod_urzedu}")
    print(f"  dekrety: {podglad.liczba_dekretow}, zapisy: {podglad.liczba_zapisow}")
    print(f"  C_1={podglad.c_1} C_2={podglad.c_2} C_3={podglad.c_3} C_4={podglad.c_4} C_5={podglad.c_5}")
    for pole, wartosc in podglad.rpd.items():
        print(f"  RPD {pole} = {wartosc}")
    for niezgodnosc in podglad.niezgodnosci:
        print(f"NIEZGODNOŚĆ: {niezgodnosc}")
    if not podglad.niezgodnosci:
        print("Sumy kontrolne zgodne z zapisami.")
    conn.close()
    return 0


def _jpk_kr_pd_potwierdz_zakres(args: argparse.Namespace) -> int:
    """Potwierdzenie zakresu spółki, którego program nie wykrywa (wpis w dzienniku)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd

    zakresy = [z.strip() for z in args.zakresy.split(",") if z.strip()]
    cfg, conn = _otworz_baze(args)
    try:
        uslugi_jpk_kr_pd.potwierdz_zakres(
            cfg,
            conn,
            args.okres_id,
            zakresy,
            kontekst=_kontekst(cfg, "jpk kr-pd potwierdz-zakres"),
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1
    print(f"Potwierdzono zakres w dzienniku: {', '.join(zakresy)}")
    conn.close()
    return 0


def _polecenie_podmiot_zmiana_danych(args: argparse.Namespace) -> int:
    """Wpis dnia zmiany danych JDG: od niego program liczy termin 7 dni na wniosek w CEIDG."""
    from datetime import date

    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import zmiana_danych_podmiotu as uslugi_zmiana_danych

    try:
        data = date.fromisoformat(args.data)
    except ValueError:
        print("BŁĄD: dzień zmiany ma postać RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        uslugi_zmiana_danych.zapisz(
            cfg, conn, data, kontekst=_kontekst(cfg, "podmiot zmiana-danych")
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1
    print(f"Wpisano zmianę danych z dnia {data:%d.%m.%Y}.")
    print(
        f"Terminy zgłoszeń ({rejestr_regul.liczba_tekst(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, data)} dni od zmiany) "
        "są w skrzynce pracy i na pulpicie."
    )
    conn.close()
    return 0


def _polecenie_podatki_lokalne_zapisz(args: argparse.Namespace) -> int:
    """Wpis decyzji albo deklaracji podatku lokalnego za rok z ratami (korekta zastępuje wpis)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import podatki_lokalne as uslugi_podatki_lokalne

    cfg, conn = _otworz_baze(args)
    try:
        decyzja = uslugi_podatki_lokalne.zapisz_decyzje(
            cfg,
            conn,
            args.rok,
            args.podatek,
            args.dokument,
            "\n".join(args.rata),
            kontekst=_kontekst(cfg, "podatki-lokalne zapisz"),
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1
    print(
        f"Wpisano: {uslugi_podatki_lokalne.DOKUMENTY[decyzja.dokument]}, "
        f"{uslugi_podatki_lokalne.PODATKI[decyzja.podatek]}, rok {decyzja.rok}."
    )
    for rata in decyzja.raty:
        print(f"  rata {rata.termin:%d.%m.%Y}: {formatuj_kwote(rata.kwota)} zł")
    conn.close()
    return 0


def _polecenie_podatki_lokalne_stan(args: argparse.Namespace) -> int:
    """Wypisuje decyzje i deklaracje podatków lokalnych za rok z ratami."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import podatki_lokalne as uslugi_podatki_lokalne

    _cfg, conn = _otworz_baze(args)
    decyzje = uslugi_podatki_lokalne.decyzje(conn, args.rok)
    if not decyzje:
        print(f"Za {args.rok} r. nie ma wpisanej decyzji ani deklaracji podatków lokalnych.")
    for decyzja in decyzje:
        print(
            f"{uslugi_podatki_lokalne.PODATKI[decyzja.podatek]}: "
            f"{uslugi_podatki_lokalne.DOKUMENTY[decyzja.dokument]}, rok {decyzja.rok}"
        )
        for rata in decyzja.raty:
            print(f"  rata {rata.termin:%d.%m.%Y}: {formatuj_kwote(rata.kwota)} zł")
    conn.close()
    return 0


def _polecenie_czynnosci_cywilnoprawne_zapisz(args: argparse.Namespace) -> int:
    """Wpis czynności cywilnoprawnej JDG albo spółki cywilnej; PCC i termin liczy usługa, nie CLI."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci

    cfg, conn = _otworz_baze(args)
    try:
        czynnosc = uslugi_czynnosci.zapisz(
            cfg,
            conn,
            rodzaj=args.rodzaj,
            data=args.data,
            wartosc=args.wartosc,
            pozyczkodawca=args.pozyczkodawca,
            kontekst=_kontekst(cfg, "czynnosci-cywilnoprawne zapisz"),
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1
    print(f"Wpisano: {args.rodzaj}, {czynnosc.data:%d.%m.%Y}, wartość {formatuj_kwote(czynnosc.wartosc)} zł.")
    if czynnosc.termin is not None:
        print(
            f"PCC: {czynnosc.podatek_zl} zł, zapłata do {czynnosc.termin:%d.%m.%Y} "
            "(przesuwana na dzień roboczy)."
        )
    else:
        print("PCC: brak do zapłaty (zwolnienie albo brak obowiązku), pozycji w skrzynce nie ma.")
    conn.close()
    return 0


def _polecenie_czynnosci_cywilnoprawne_lista(args: argparse.Namespace) -> int:
    """Wypisuje wpisane czynności cywilnoprawne JDG z podatkiem."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci

    cfg, conn = _otworz_baze(args)
    czynnosci = uslugi_czynnosci.czynnosci(conn)
    if not czynnosci:
        print("Nie ma wpisanych czynności cywilnoprawnych.")
    for czynnosc in czynnosci:
        print(
            f"{czynnosc.data:%d.%m.%Y} {uslugi_czynnosci.nazwa_czynnosci(czynnosc)}: "
            f"wartość {formatuj_kwote(czynnosc.wartosc)} zł, PCC {czynnosc.podatek_zl} zł"
        )
    conn.close()
    return 0


def _jpk_kr_pd_potwierdz_zera(args: argparse.Namespace) -> int:
    """Potwierdzenie zer w polach RPD za zamknięty okres (wpis w dzienniku)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd

    pola = [p.strip() for p in args.pola.split(",") if p.strip()]
    cfg, conn = _otworz_baze(args)
    try:
        stan = uslugi_jpk_kr_pd.potwierdz_zera(
            cfg,
            conn,
            args.okres_id,
            pola,
            kontekst=_kontekst(cfg, "jpk kr-pd potwierdz-zera"),
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1
    print(f"Potwierdzono zera w dzienniku: {', '.join(pola)}")
    if stan.do_potwierdzenia:
        print(f"Jeszcze do potwierdzenia: {', '.join(stan.do_potwierdzenia)}")
    conn.close()
    return 0


def _polecenie_jpk_v7k(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_jpk.generuj_v7k(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, "jpk v7k generuj"),
            zwrot_termin=args.zwrot,
            uzasadnienie=args.uzasadnienie,
        )
    except KonfiguracjaError as e:
        print(f"BŁĄD KONFIGURACJI: {e}")
        conn.close()
        return 1
    except VatJpkError as e:
        # Odmowa metody (brak profilu, profil miesięczny): komunikat dla człowieka,
        # nic nie zapisane.
        print(f"BŁĄD (JPK): {e}")
        conn.close()
        return 1
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        conn.close()
        return 1

    print(f"JPK_V7K za {wynik.okres} zapisany: {wynik.sciezka_xml}")
    if wynik.ostrzezenie:
        print(wynik.ostrzezenie)
    print(
        f"  kwartał {wynik.kwartal}; deklaracja w pliku: "
        + ("tak (ostatni miesiąc kwartału)" if wynik.z_deklaracja else "nie (plik z samą ewidencją)")
    )
    if wynik.z_deklaracja:
        kwoty = wynik.dane.kwartal_dane
        print(f"  P_38 (podatek należny za kwartał): {kwoty.p_38_podatek_nalezny}")
        print(f"  P_48 (podatek naliczony za kwartał): {kwoty.p_48_podatek_naliczony}")
        print(f"  P_51 (do zapłaty): {kwoty.p_51_do_zaplaty}")
        print(f"  P_53 (nadwyżka naliczonego): {kwoty.p_53_nadwyzka_naliczonego}")
        if kwoty.zwrot_termin is not None:
            print(f"  P_54 (zwrot na rachunek): {kwoty.p_54_zwrot}")
        print(f"  P_62 (do przeniesienia): {kwoty.p_62_do_przeniesienia}")
    for odmowa in wynik.dane.kwartal_dane.odmowy_pozycji:
        print(f"OSTRZEŻENIE: pozycja nie weszła do JPK: {odmowa}")
    conn.close()
    return 0


def _polecenie_jpk_wyslij(args: argparse.Namespace) -> int:
    from eliczydlo.core import config as core_config
    from eliczydlo.core.plik_wyniku import PlikWynikuError
    from eliczydlo.jpk import bramka as jpk_bramka
    from eliczydlo.uslugi import jpk as uslugi_jpk

    # Odmowy bramki JPK (treść z bramki albo z proxy) to błąd e-bramki.
    kody_bramki = {
        jpk_bramka.KOD_BRAMKA,
        jpk_bramka.KOD_ODRZUCENIE,
        jpk_bramka.KOD_PROXY_ODMOWA,
        jpk_bramka.KOD_PROXY_NIEROZSTRZYGNIETE,
    }

    cfg, conn = _otworz_baze(args)

    # Brama środowiska PRZED czymkolwiek, co dotyka e-bramki JPK.
    # `jpk wyslij --srodowisko prod` jest — obok `faktury
    # wystaw` — jednym z DWÓCH poleceń wysyłających dokument do urzędu.
    # Semantyka „zmiany" liczona wyłącznie w `_zmiana_srodowiska_cli`:
    # brak flagi albo zgodność z `config.toml` = brak bramy.
    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args, dla_jpk=True)
    if kod_odmowy is not None:
        conn.close()
        return kod_odmowy

    srodowisko = args.srodowisko or cfg.jpk_srodowisko_domyslne
    try:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, "jpk wyślij"),
            srodowisko=srodowisko,
            tryb_autoryzacji=args.tryb_autoryzacji,
        )
    except VatJpkError as e:
        if e.kod in kody_bramki:
            print(f"BŁĄD (e-bramka): {e}")
        elif e.kod == "jpk.wysylka_plik_poza_schematem":
            # Plik deklaracji nie przechodzi schemy w chwili wysyłki
            # (zmieniony po generowaniu). To odmowa przed krokiem
            # nieodwracalnym: żaden wiersz próby ani rejestru złożeń nie
            # powstał.
            print(f"BŁĄD (JPK): {e}")
        elif e.kod in ("jpk.brak_wygenerowanego", "jpk.nierozstrzygnieta_wysylka"):
            print(f"BŁĄD: {e}")
        else:
            # Pozostałe odmowy JPK (`jpk.szyfrowanie.*`, `jpk.metadane.*`):
            # każda VatJpkError jest odmową z treścią dla człowieka.
            print(f"BŁĄD (JPK): {e}")
        conn.close()
        return 1
    except KonfiguracjaError as e:
        print(f"BŁĄD KONFIGURACJI: {e}")
        conn.close()
        return 1
    except PlikWynikuError as e:
        # Wysyłka poszła: wpis w dzienniku i wiersz wysyłki z `srodowisko`
        # są w bazie, bajty UPO czekają w `plik_oczekujacy` na `plik ponow`
        # — komunikat błędu, nie traceback.
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Wysłano JPK_V7M za {args.okres} — numer referencyjny: "
        f"{wynik.wynik.numer_referencyjny}, status: {wynik.status}"
    )
    if wynik.sciezka_upo:
        print(f"  UPO: {wynik.sciezka_upo}")
    if wynik.srodowisko == "test":
        print(f"  {uslugi_jpk.UWAGA_SRODOWISKO_TEST}")
    conn.close()
    return 0


def _polecenie_jpk_wyslij_v7k(args: argparse.Namespace) -> int:
    from eliczydlo.jpk import bramka as jpk_bramka
    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = _otworz_baze(args)

    # Brama środowiska PRZED czymkolwiek, co dotyka e-bramki JPK — ta sama
    # reguła i ten sam powód co w `_polecenie_jpk_wyslij` wyżej. Punktem
    # odniesienia jest [jpk], nie [ksef]: bramka e-Dokumenty MF to nie KSeF.
    try:
        kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args, dla_jpk=True)
        if kod_odmowy is not None:
            conn.close()
            return kod_odmowy
        srodowisko = args.srodowisko or uslugi_jpk.srodowisko_wysylki_jpk(cfg)
        wynik = uslugi_jpk.wyslij_v7k_i_zapisz(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, "jpk wyślij v7k"),
            srodowisko=srodowisko,
            tryb_autoryzacji=args.tryb_autoryzacji,
        )
    except VatJpkError as e:
        if e.kod in (
            jpk_bramka.KOD_BRAMKA,
            jpk_bramka.KOD_ODRZUCENIE,
            jpk_bramka.KOD_PROXY_ODMOWA,
            jpk_bramka.KOD_PROXY_NIEROZSTRZYGNIETE,
        ):
            print(f"BŁĄD (e-bramka): {e}")
        elif e.kod == "jpk.wysylka_plik_poza_schematem":
            print(f"BŁĄD (JPK): {e}")
        else:
            print(f"BŁĄD: {e}")
        conn.close()
        return 1
    except KonfiguracjaError as e:
        print(f"BŁĄD KONFIGURACJI: {e}")
        conn.close()
        return 1

    _zapisz_slad_srodowiska_cli(
        cfg, args, opis="jpk wyślij v7k — jednorazowe środowisko", conn=conn, dla_jpk=True
    )

    print(
        f"Wysłano JPK_V7K za {args.okres} — numer referencyjny: "
        f"{wynik.wynik.numer_referencyjny}, status: {wynik.status}"
    )
    if wynik.sciezka_upo:
        print(f"  UPO: {wynik.sciezka_upo}")
    if wynik.srodowisko == "test":
        print(f"  {uslugi_jpk.UWAGA_SRODOWISKO_TEST}")
    conn.close()
    return 0


def _polecenie_jpk_uzgodnij(args: argparse.Namespace) -> int:
    from eliczydlo.jpk import uzgodnienie as jpk_uzgodnienie

    cfg, conn = _otworz_baze(args)
    raport = jpk_uzgodnienie.uzgodnij(conn, args.okres)
    print(raport.tekst_raportu())
    conn.close()
    return 0 if raport.zgodne else 1


def _polecenie_jpk_podglad(args: argparse.Namespace) -> int:
    """`jpk podglad` — czytelny podgląd JPK_V7M albo JPK_V7K z samego pliku, nie z bazy:
    widać, co naprawdę pójdzie do urzędu, razem z rozbieżnościami pól P_
    wobec ewidencji. Plik bierze z okresu (`jpk_v7m_deklaracja` albo `jpk_v7k_deklaracja`,
    wg metody podatnika) albo z `--plik`; do urzędu nic nie idzie, nic się nie zapisuje.

    Ta sama funkcja usługi co okno i strona (reguła twarda 4). Kod wyjścia
    1 znaczy „są rozbieżności" — tak jak przy `jpk uzgodnij`."""
    from pathlib import Path

    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = _otworz_baze(args)
    try:
        if args.plik:
            wynik = uslugi_jpk.podglad_v7m_z_pliku(Path(args.plik))
        elif args.okres:
            # Metoda podatnika wybiera plik tą samą drogą co okno, strona i generator: od dnia rozpoczęcia działalności,
            # a nie od `date.min`, bo za miesiąc z początkiem działalności profil nie obejmuje całego miesiąca. Gdy profil
            # nie rozstrzyga, program odmawia. Zły miesiąc (np. 2026-13) odmawia zwykłym komunikatem, nie wyjątkiem.
            try:
                kwartalny = jpk_kwartalny(conn, args.okres, cfg.data_rozpoczecia)
            except ValueError:
                print(f"BŁĄD: --okres {args.okres!r} nie jest miesiącem w zapisie RRRR-MM.")
                return 1
            if kwartalny is None:
                print(
                    f"BŁĄD: z profilu nie da się ustalić, czy za {args.okres} składasz JPK_V7M czy JPK_V7K. "
                    "Uzupełnij metodę JPK w profilu VAT."
                )
                return 1
            if kwartalny:
                wynik = uslugi_jpk.podglad_v7k_wygenerowanego(cfg, conn, args.okres)
            else:
                wynik = uslugi_jpk.podglad_v7m_wygenerowanego(cfg, conn, args.okres)
        else:
            print("Podaj --okres RRRR-MM albo --plik ŚCIEŻKA.", file=sys.stderr)
            return 1
    except VatJpkError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(wynik.tekst())
    return 0 if wynik.zgodne else 1


def _polecenie_jpk_podglad_upo(args: argparse.Namespace) -> int:
    """`jpk podglad-upo` — czytelny podgląd UPO e-Deklaracji: numer
    referencyjny, data przyjęcia, skrót dokumentu. UPO ostatniej wysyłki
    za `--okres` albo plik z `--plik`. Ta sama funkcja usługi co okno
    i strona (reguła twarda 4); nic nie mutuje."""
    from pathlib import Path

    from eliczydlo.jpk import podglad as jpk_podglad
    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = _otworz_baze(args)
    try:
        wynik: jpk_podglad.PodgladUPO
        if args.plik:
            wynik = uslugi_jpk.podglad_upo_z_pliku(Path(args.plik))
        elif args.okres:
            upo_okresu = uslugi_jpk.podglad_upo_wysylki(conn, args.okres, args.srodowisko)
            if upo_okresu is None:
                print(
                    f"Za okres {args.okres} nie ma jeszcze UPO z bramki {args.srodowisko}: "
                    "wysyłka nie poszła albo urząd nie potwierdził przyjęcia."
                )
                return 1
            wynik = upo_okresu
        else:
            print("Podaj --okres RRRR-MM albo --plik ŚCIEŻKA.", file=sys.stderr)
            return 1
        print(wynik.tekst())
    except VatJpkError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    return 0


def _polecenie_jpk_przenies_upo(args: argparse.Namespace) -> int:
    """`jpk przenies-upo` — serwis: UPO z wysyłki testowej zapisane przed poprawką nazwy
    przenosi na `...-TEST-UPO.xml`. Bezpieczne do ponownego uruchomienia."""
    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_jpk.przenies_stare_upo_testowe(
            cfg, conn, kontekst=_kontekst(cfg, "jpk przenies-upo")
        )
    except VatJpkError as e:
        print(f"BŁĄD (JPK): {e}")
        return 1
    finally:
        conn.close()
    for id_wiersza, stara, nowa in wynik.przeniesione:
        print(f"przeniesiono (wiersz {id_wiersza}): {stara} -> {nowa}")
    print(
        f"Przeniesiono {len(wynik.przeniesione)} plik(i) UPO testowego; "
        f"już przeniesionych wcześniej: {wynik.juz_przeniesione}."
    )
    return 0


def _polecenie_jpk_zamknij_probe(args: argparse.Namespace) -> int:
    """`jpk zamknij-probe` — zamyka nierozstrzygniętą próbę wysyłki jako odrzuconą.
    Wymaga `--potwierdzam-odrzucenie`: operator sprawdził w e-Urzędzie Skarbowym, że
    deklaracja nie jest zarejestrowana. Bez tego nie zamyka, bo otwarta próba blokuje
    kolejną wysyłkę, a zamknięcie bez sprawdzenia mogłoby dać drugą deklarację."""
    if not args.potwierdzam_odrzucenie:
        print(
            "ODMOWA: zamknięcie próby wymaga --potwierdzam-odrzucenie — najpierw sprawdź w "
            "e-Urzędzie Skarbowym, czy deklaracja za ten okres jest zarejestrowana."
        )
        return 1
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        proba_id = polecenia.zamknij_probe_jpk_odrzucona(
            cfg, conn, kontekst=_kontekst(cfg, "jpk zamknij-probe"), okres=args.okres, srodowisko=args.srodowisko
        )
    except VatJpkError as e:
        print(f"BŁĄD (JPK): {e}")
        return 1
    finally:
        conn.close()
    print(f"Próba wysyłki id={proba_id} za {args.okres} ({args.srodowisko}) zamknięta jako odrzucona.")
    return 0


def _wypisz_termin_dosylki(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Termin dosyłki faktury wystawionej w trybie offline24, gdy ją ma (art. 106nda ust. 2
    ustawy o VAT). Faktura online i faktura z przypadkiem awaryjnym terminu tu nie mają."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    termin = uslugi_ksef.termin_dosylki_faktury(conn, faktura_id)
    if termin is not None:
        print(
            f"  dosłać do KSeF najpóźniej {termin.strftime('%d.%m.%Y')} "
            "(art. 106nda ust. 2 ustawy o VAT): polecenie `ksef dosylka`"
        )


def _tekst_pdf(sciezka: Path | None) -> str:
    """Wiersz PDF w wyniku wystawienia. `None` znaczy, że faktura offline bez
    numeru KSeF nie ma certyfikatu KOD II, więc PDF powstanie po dosłaniu."""
    if sciezka is None:
        return "nie powstał (offline bez certyfikatu KOD II, PDF po dosłaniu; przyczynę pokaże odtworzenie PDF-u)"
    return str(sciezka)


def _polecenie_sekrety_zaszyfruj_haslo_p12(args: argparse.Namespace) -> int:
    """`sekrety zaszyfruj-haslo-p12 --srodowisko prod` — zamienia hasło do
    pliku `.p12` na szyfrogram DPAPI.

    Hasło czytane jest ze standardowego wejścia, nie z argumentu wiersza
    poleceń: argumenty widać w liście procesów i lądują w historii powłoki.

    Program wypisuje gotowy wpis do `secrets.toml`, ale sam go NIE
    zapisuje — plik należy do właściciela i bywa edytowany ręcznie."""
    import getpass

    from eliczydlo.core import config as core_config, sekrety

    cfg = core_config.wczytaj(sciezka_config=args.config)
    # Źródło sprawdzone PRZED pytaniem o hasło: przy
    # `systemd-credentials` szyfrogram DPAPI byłby bezużyteczny, a
    # właściciel wpisywałby hasło na darmo. Odmowa niesie gotowe polecenie
    # `systemd-creds`.
    try:
        sekrety.wymagaj_zrodla_dpapi(cfg, args.srodowisko)
    except (KonfiguracjaError, SekretyError) as e:
        print(f"BŁĄD: {e}")
        return 1
    haslo = getpass.getpass(f"Hasło do ksef-{args.srodowisko}.p12: ")
    if not haslo:
        print("Puste hasło — nic nie zaszyfrowano.", file=sys.stderr)
        return 1

    wpis = sekrety.zaszyfruj_haslo_p12(cfg, args.srodowisko, haslo)
    print()
    print(f"Wklej do {sekrety.sciezka_sekretu(cfg, 'secrets.toml')}, w sekcji [ksef]:")
    print()
    print(f"    {wpis}")
    print()
    print(
        f"Potem USUŃ z tego pliku stary wpis `haslo_p12_{args.srodowisko}` "
        "z hasłem jawnym tekstem."
    )
    print(
        "UWAGA: szyfrogram odczyta wyłącznie to konto Windows i wyłącznie na tej "
        "maszynie. Przy przeinstalowaniu systemu albo resecie hasła przez "
        "administratora klucz DPAPI przepada — trzymaj hasło też poza tą maszyną."
    )
    return 0


def _polecenie_sekrety_zaszyfruj_haslo_smtp(args: argparse.Namespace) -> int:
    """`sekrety zaszyfruj-haslo-smtp` — zamienia hasło konta SMTP na
    szyfrogram DPAPI, ten sam kontrakt co `zaszyfruj-haslo-p12`: hasło
    ze standardowego wejścia (nigdy z argumentu, który widać w liście
    procesów i historii powłoki), wpis do wklejenia wypisany, pliku
    sekretów program nie zapisuje sam."""
    import getpass

    from eliczydlo.core import config as core_config, sekrety

    cfg = core_config.wczytaj(sciezka_config=args.config)
    # Źródło sprawdzone PRZED pytaniem o hasło — ten sam powód co w
    # `zaszyfruj-haslo-p12`: przy systemd-credentials szyfrogram DPAPI
    # byłby bezużyteczny.
    try:
        sekrety.wymagaj_zrodla_dpapi_smtp(cfg)
    except (KonfiguracjaError, SekretyError) as e:
        print(f"BŁĄD: {e}")
        return 1
    haslo = getpass.getpass("Hasło konta SMTP ([mail] uzytkownik): ")
    if not haslo:
        print("Puste hasło — nic nie zaszyfrowano.", file=sys.stderr)
        return 1

    wpis = sekrety.zaszyfruj_haslo_smtp(cfg, haslo)
    print()
    print(f"Wklej do {sekrety.sciezka_sekretu(cfg, 'secrets.toml')}, w sekcji [mail]:")
    print()
    print(f"    {wpis}")
    print()
    print(
        "UWAGA: szyfrogram odczyta wyłącznie to konto Windows i wyłącznie na tej "
        "maszynie. Przy przeinstalowaniu systemu klucz DPAPI przepada — trzymaj "
        "hasło też poza tą maszyną."
    )
    return 0


def _polecenie_kontrahenci_sprawdz(args: argparse.Namespace) -> int:
    """`kontrahenci sprawdz {nip}` — sprawdza białą listę VAT i, gdy
    kontrahent jest znaleziony z adresem, zapisuje go do
    `kontrahenci_cache` (moduł `kontrahenci`). To jest jedyne dziś
    źródło zasilania tego cache — `jpk.pkpir` czyta z niego adres
    kontrahenta (K_5B) przy generowaniu JPK_PKPiR,
    więc uruchomienie tej
    komendy jest realnym sposobem uzupełnienia brakującego adresu, nie
    tylko podglądem."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    na_dzien = date.fromisoformat(args.data) if args.data else date.today()
    cfg, conn = _otworz_baze(args)
    wynik = uslugi_kontrahenci.sprawdz_i_zapisz_cache(
        cfg,
        conn,
        args.nip,
        na_dzien,
        kontekst=_kontekst(cfg, "kontrahenci sprawdź"),
    )
    conn.close()

    print(f"NIP {args.nip} na dzień {na_dzien.isoformat()}:")
    print(f"  znaleziony: {wynik.znaleziony}")
    print(f"  status VAT: {wynik.status_vat}")
    print(f"  nazwa: {wynik.nazwa}")
    print(f"  adres: {wynik.adres}")
    for ostrzezenie in wynik.ostrzezenia:
        print(f"  OSTRZEŻENIE: {ostrzezenie}")

    if wynik.znaleziony and wynik.adres:
        print(f"  zapisano do cache kontrahentów (kontrahenci_cache) na dzień {na_dzien.isoformat()}.")
    return 0


def _polecenie_kontrahenci_sprawdz_rachunek(args: argparse.Namespace) -> int:
    """`kontrahenci sprawdz-rachunek --nip --rachunek` — pyta wykaz MF, czy
    rachunek naprawdę należy do dostawcy, i zapisuje dowód sprawdzenia.

    KOD WYJŚCIA jest tu odpowiedzią, nie ozdobą: `0` znaczy „wolno
    zapłacić", `1` — „nie wolno bez ZAW-NR ALBO nie wiadomo". Awaria sieci
    daje to samo `1` co odmowa, bo program nie ma prawa udawać, że
    sprawdzenie się odbyło — skutkiem pomyłki jest koszt wykluczony z KPiR
    (art. 22p ust. 1 ustawy o PIT), czyli realny podatek do dopłaty, a nie
    ostrzeżenie na ekranie. Dzięki temu polecenie da się wpiąć w skrypt
    przelewów: `&&` przepuści dalej wyłącznie sprawdzenie zakończone
    potwierdzeniem."""
    from decimal import Decimal, InvalidOperation

    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    try:
        kwota = Decimal(args.kwota) if args.kwota else None
    except InvalidOperation:
        print(f"Niepoprawna kwota: {args.kwota!r}", file=sys.stderr)
        return 1

    na_dzien = date.fromisoformat(args.data) if args.data else date.today()
    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg,
            conn,
            args.nip,
            args.rachunek,
            kontekst=_kontekst(cfg, "kontrahenci sprawdź rachunek"),
            na_dzien=na_dzien,
            faktura_zakupu_id=args.faktura,
            kwota=kwota,
        )
        koszt = (
            uslugi_kontrahenci.komunikat_kosztu_faktury(conn, args.faktura)
            if args.faktura is not None
            else None
        )
    finally:
        conn.close()

    print(wynik.komunikat)
    if koszt is not None:
        print(koszt.tekst)
    return 0 if wynik.wolno_placic else 1


def _polecenie_kontrahenci_do_zaplaty(args: argparse.Namespace) -> int:
    """`kontrahenci do-zaplaty` — faktury zakupu powyżej 15 000 zł, dla których
    nie ma jeszcze potwierdzenia rachunku w wykazie MF.

    Przy każdej pozycji wypisana jest GOTOWA komenda sprawdzenia. Lista,
    która mówi wyłącznie „masz problem", zostawia właściciela ze składaniem
    argumentów z ręki — a to jest dokładnie ten moment, w którym
    sprawdzenie zostaje odłożone „na później" i nie odbywa się wcale.
    Tytuł przelewu i komunikat MPP składa `uslugi.kontrahenci.do_zaplaty`
    (ta sama lista w oknie i na stronie)."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    data_platnosci = date.fromisoformat(args.data) if args.data else date.today()
    cfg, conn = _otworz_baze(args)
    try:
        pozycje = uslugi_kontrahenci.do_zaplaty(conn, data_platnosci)
    finally:
        conn.close()

    if not pozycje:
        print(
            "Żadna faktura zakupu powyżej 15 000 zł nie czeka na sprawdzenie "
            "rachunku — nie ma dziś czego sprawdzać."
        )
        return 0

    print(f"Faktury do zapłaty wymagające sprawdzenia rachunku: {len(pozycje)}")
    for pozycja in pozycje:
        faktura = pozycja.faktura
        print()
        print(f"  {faktura.numer_faktury} — {faktura.sprzedawca_nazwa} (NIP {faktura.sprzedawca_nip})")
        print(f"    brutto {formatuj_kwote(faktura.brutto)} zł, wystawiona {faktura.data_wystawienia}")
        print(
            "    kontrahenci sprawdz-rachunek "
            f"--nip {faktura.sprzedawca_nip} "
            f"--faktura {faktura.faktura_zakupu_id} "
            f"--kwota {faktura.brutto} --rachunek NUMER_RACHUNKU_Z_FAKTURY"
        )
        if pozycja.tytul_przelewu is not None:
            print(f"    tytuł przelewu: {pozycja.tytul_przelewu}")
        else:
            print("    numer KSeF: brak, faktura spoza KSeF, tytuł przelewu bez numeru KSeF")
        print("    " + pozycja.obowiazek_108g.zdanie)
        if pozycja.komunikat_mpp is not None:
            print("    " + pozycja.komunikat_mpp)
    from eliczydlo.bank.przelew_zbiorczy import TytulZbiorczy

    grupy: dict[str, TytulZbiorczy] = {}
    for pozycja in pozycje:
        if pozycja.przelew_zbiorczy is not None:
            grupy.setdefault(pozycja.faktura.sprzedawca_nip, pozycja.przelew_zbiorczy)
    if grupy:
        print()
        print("Przelew za kilka faktur jednego dostawcy (art. 108g ustawy o VAT):")
        for nip, zbiorczy in grupy.items():
            print(f"  dostawca NIP {nip}: tytuł przelewu: {zbiorczy.tytul}")
            print(f"    {zbiorczy.zdanie}")
    return 0


def _polecenie_kontrahenci_zaw_nr(args: argparse.Namespace) -> int:
    """`kontrahenci zaw-nr --nip --rachunek [--data]`: zapisuje, że złożono
    zawiadomienie ZAW-NR dla rachunku. Bez tego zapisu program wykluczałby
    koszt z zapłaty, którą zawiadomienie przywraca (faktura sprzed 1.01.2027)."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    cfg, conn = _otworz_baze(args)
    try:
        dzien = date.fromisoformat(args.data) if args.data else date.today()
        uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
            conn,
            nip=args.nip,
            rachunek=args.rachunek,
            data_zlozenia=dzien,
            kontekst=_kontekst(cfg, "kontrahenci zaw-nr"),
        )
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano ZAW-NR dla NIP {args.nip}, rachunek {args.rachunek}, z dnia {dzien.isoformat()}.")
    return 0


def _polecenie_kontrahenci_zaplata_bez_rachunku(args: argparse.Namespace) -> int:
    """`kontrahenci zaplata-bez-rachunku --faktura --kwota [--data]`: zapisuje
    zapłatę bez rachunku płatniczego i od razu pokazuje komunikat kosztu
    dla faktury. Taka zapłata nie przechodzi przez wyciąg, więc bez zapisu
    nie istnieje dla programu."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    cfg, conn = _otworz_baze(args)
    try:
        dzien = date.fromisoformat(args.data) if args.data else date.today()
        kwota = uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn,
            faktura_zakupu_id=args.faktura,
            data=dzien,
            kwota_tekst=args.kwota,
            kontekst=_kontekst(cfg, "kontrahenci zaplata bez rachunku"),
        )
        koszt = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, args.faktura)
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Zapisano zapłatę bez rachunku {formatuj_kwote(kwota)} zł z dnia "
        f"{dzien.isoformat()} za fakturę id={args.faktura}."
    )
    print(koszt.tekst)
    return 0


def _polecenie_kurs_uzupelnij(args: argparse.Namespace) -> int:
    """`kurs uzupelnij --faktura ID (--z-nbp | --kurs K --tabela T)`: uzupełnia kurs NBP
    faktury zakupu w walucie, której odbiór z KSeF go nie zapisał. Okno i strona wołają
    tę samą funkcję (`klienci.polecenia.uzupelnij_kurs_zakupu`)."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        wynik = polecenia.uzupelnij_kurs_zakupu(
            cfg,
            conn,
            args.faktura,
            kontekst=_kontekst(cfg, "kurs uzupelnij"),
            kurs=args.kurs,
            tabela=args.tabela,
            z_nbp=args.z_nbp,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    kurs = str(wynik.kurs).replace(".", ",")
    if wynik.zrodlo == "zapisany":
        print(f"Faktura {wynik.numer_faktury}: kurs PIT był już zapisany ({kurs}, tabela {wynik.tabela}).")
    else:
        if wynik.zrodlo == "nbp":
            # Kurs z NBP zawsze niesie dzień tabeli, wpis ręczny go nie ma.
            assert wynik.data_publikacji is not None
            zrodlo = f"z NBP, tabela {wynik.tabela} z dnia {wynik.data_publikacji.isoformat()}"
        else:
            zrodlo = f"wpisany ręcznie, tabela {wynik.tabela}"
        print(f"Uzupełniono kurs faktury {wynik.numer_faktury}: {kurs} ({zrodlo}).")
    print(f"  netto w złotych dla KPiR: {wynik.netto_pln} zł")
    if wynik.kurs_vat is not None:
        # Kurs VAT (art. 31a ustawy o VAT) zapisuje się tylko z NBP, gdy dzień tabeli VAT różni się od dnia PIT.
        assert wynik.data_publikacji_vat is not None
        print(
            f"  kurs VAT (art. 31a ustawy o VAT): {str(wynik.kurs_vat).replace('.', ',')} "
            f"(z NBP, tabela {wynik.tabela_vat} z dnia {wynik.data_publikacji_vat.isoformat()})."
        )
    return 0


def _polecenie_kurs_nbp(
    args: argparse.Namespace, client: httpx.Client | None = None
) -> int:
    """`kurs nbp {WALUTA} [--data]` — kurs średni NBP tabeli A z ostatniego
    dnia roboczego poprzedzającego podany dzień (art. 31a ust. 1 ustawy o
    VAT; ten sam kurs dla kosztu w KPiR — art. 11a ust. 2 ustawy o PIT),
    z numerem tabeli i datą publikacji. Wartość jest PROPOZYCJĄ:
    program niczego nie wpisuje do faktur, kurs i tabelę przepisuje
    człowiek (`kpir zaksieguj zakup-zagraniczny --kurs --tabela`, formularz
    okna albo strony) i sam zatwierdza zapis. Kod wyjścia 1 to odmowa
    pobrania (sieć, brak publikacji, waluty nie ma w tabeli A) — skrypt
    z `&&` nie policzy niczego na kursie, którego nie ma."""
    from eliczydlo.uslugi import kursy as uslugi_kursy

    try:
        na_dzien = date.fromisoformat(args.data) if args.data else date.today()
    except ValueError:
        print(f"BŁĄD: --data {args.data!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kursy.pobierz_kurs_nbp(
            cfg,
            conn,
            args.waluta,
            na_dzien,
            kontekst=_kontekst(cfg, "kurs nbp"),
            client=client,
        )
    except ValueError as e:
        # Złe wejście (kod waluty, data z przyszłości) to odmowa przed
        # siecią; zamknięcie bazy robi `finally`.
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()

    print(wynik.komunikat)
    if wynik.blad is None:
        print(
            f"  gotowe do przepisania: --kurs {wynik.kurs_do_wpisania} "
            f"--tabela {wynik.tabela}"
        )
    return 0 if wynik.blad is None else 1


# --- edeklaracje (handler) ---


def _polecenie_kontrahenci_sprawdz_gus(args: argparse.Namespace) -> int:
    """`kontrahenci sprawdz-gus {nip}` — sprawdza kontrahenta w REGON (BIR1)
    i, gdy podmiot jest znaleziony z adresem, zapisuje go do
    `kontrahenci_cache`, jak `kontrahenci sprawdz` (biała lista), TYLKO
    dla `--srodowisko prod`. Środowisko testowe GUS ma klucz publiczny i
    daje dane testowe: wynik jest wyświetlany, a cache zostaje bez zmian.
    Produkcyjne czyta klucz użytkownika z sekretów i bez niego odmawia."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg,
            conn,
            args.nip,
            srodowisko=args.srodowisko,
            kontekst=_kontekst(cfg, "kontrahenci sprawdź GUS"),
        )
    except (NieprawidloweDaneError, SekretyError) as e:
        print(f"BŁĄD: {e}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(f"NIP {wynik.nip} w REGON ({args.srodowisko}):")
    print(f"  znaleziony: {wynik.znaleziony}")
    print(f"  nazwa: {wynik.nazwa or '-'}")
    print(f"  adres: {wynik.adres or '-'}")
    print(f"  REGON: {wynik.regon or '-'}")
    if wynik.blad:
        print(f"  OSTRZEŻENIE: nie udało się sprawdzić: {wynik.blad}")
    elif args.srodowisko == "test":
        print("  DANE TESTOWE GUS: nic nie zapisano do cache kontrahentów (zapis tylko z --srodowisko prod).")
    elif wynik.znaleziony and wynik.adres:
        print("  zapisano do cache kontrahentów (kontrahenci_cache).")
    return 0


def _polecenie_kontrahenci_sprawdz_vies(args: argparse.Namespace) -> int:
    """`kontrahenci sprawdz-vies {kod_vat}` — pyta VIES o rejestrację VAT
    UE kontrahenta i zapisuje dowód sprawdzenia (numer referencyjny, jeśli
    VIES go nadał, plus odpowiedź z datą) w dzienniku zdarzeń. Kod wyjścia
    `0` znaczy „VIES dał odpowiedź" (także odmowną), `1` — „nie udało się
    zapytać": odmowa jest odpowiedzią, awaria sieci jej nie zastępuje."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kontrahenci.sprawdz_vies(
            cfg,
            conn,
            args.kod_vat,
            kontekst=_kontekst(cfg, "kontrahenci sprawdź VIES"),
        )
    except (NieprawidloweDaneError, SekretyError) as e:
        print(f"BŁĄD: {e}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(f"VIES {wynik.kod_vat}:")
    if wynik.wazny is True:
        print("  zarejestrowany jako podatnik VAT UE: TAK")
    elif wynik.wazny is False:
        print("  zarejestrowany jako podatnik VAT UE: NIE")
    else:
        print("  zarejestrowany jako podatnik VAT UE: nie wiadomo")
    print(f"  nazwa: {wynik.nazwa or '-'}")
    print(f"  adres: {wynik.adres or '-'}")
    print(f"  numer referencyjny: {wynik.numer_referencyjny or '-'}")
    print(f"  data sprawdzenia: {wynik.data_sprawdzenia or '-'}")
    if wynik.blad:
        print(f"  OSTRZEŻENIE: {wynik.blad}")
    else:
        print("  dowód sprawdzenia zapisany w dzienniku zdarzeń.")
    return 0 if wynik.wazny is not None else 1


# --- edeklaracje (handler) ---
def _polecenie_edeklaracje(args: argparse.Namespace) -> int:
    """`edeklaracje wyslij|status` — bramka e-Deklaracji, WYŁĄCZNIE środowisko
    testowe (produkcja odmówiona w `edeklaracje.bramka`). Handlery:
    `klienci/edeklaracje_cli.py`. Powód koperty nie zawiera danych
    autoryzujących."""
    from eliczydlo.klienci import edeklaracje_cli

    cfg, conn = _otworz_baze(args)
    try:
        kontekst = _kontekst(cfg, f"edeklaracje {args.edeklaracje_polecenie}")
        if args.edeklaracje_polecenie == "wyslij":
            return edeklaracje_cli.wyslij(args, cfg, conn, kontekst)
        return edeklaracje_cli.status(args, cfg, conn, kontekst)
    finally:
        conn.close()
# --- edeklaracje (koniec handlera) ---


def _polecenie_zlozenia_dodaj(args: argparse.Namespace) -> int:
    """`zlozenia dodaj` — odnotowanie dokumentu złożonego POZA programem.

    ZUS nie ma API dla płatnika, a e-Deklaracje wymagają podpisu, którego
    program nie złoży. Wpis powstaje
    więc z ręki i jest oznaczony `zrodlo = 'recznie'` — rejestr ma mówić,
    KTO złożył, żeby nie sugerował wysyłki, której nie było."""
    from pathlib import Path

    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
    from eliczydlo.uslugi import zus as uslugi_zus

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_zus.sprawdz_reczne_zlozenie(cfg, conn, kanal=args.kanal, rodzaj=args.rodzaj, okres=args.okres)
        id_wpisu = uslugi_zlozenia.odnotuj(
            conn,
            kontekst=_kontekst(cfg, f"zlozenia dodaj {args.kanal} {args.rodzaj}"),
            kanal=args.kanal,
            rodzaj=args.rodzaj,
            zlozono=args.zlozono,
            status=args.status,
            zrodlo=args.zrodlo,
            okres=args.okres,
            identyfikator=args.identyfikator,
            kwota=args.kwota,
            sciezka_potwierdzenia=args.potwierdzenie,
            uwagi=args.uwagi,
            plik_zlozony=Path(args.plik_zlozony) if args.plik_zlozony else None,
        )
    except NieprawidloweDaneError as blad:
        print(str(blad), file=sys.stderr)
        return 1
    finally:
        conn.close()

    okres = f" za {args.okres}" if args.okres else ""
    print(f"Odnotowano złożenie #{id_wpisu}: {args.rodzaj}{okres} ({args.zlozono}).")
    if not args.potwierdzenie:
        print(
            "  Bez ścieżki potwierdzenia wpis jest deklaracją, nie dowodem — "
            "pobierz UPO/poświadczenie i wskaż je przez --potwierdzenie."
        )
    return 0


def _polecenie_zlozenia_status(args: argparse.Namespace) -> int:
    """`zlozenia status --id N --status S` — zmiana stanu wpisu; ta sama usługa co okno i strona."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_zlozenia.zmien_status(
            conn,
            kontekst=_kontekst(cfg, f"zlozenia status #{args.id}"),
            id_wpisu=args.id,
            status=args.status,
        )
    except NieprawidloweDaneError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(f"Złożenie #{args.id}: status ustawiony na {args.status}.")
    return 0


def _polecenie_zlozenia_lista(args: argparse.Namespace) -> int:
    """`zlozenia lista` — wpisy ręczne, bez torów JPK i KSeF."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = _otworz_baze(args)
    try:
        wpisy = uslugi_zlozenia.lista(conn, kanal=args.kanal, okres=args.okres)
    except NieprawidloweDaneError as blad:
        print(str(blad), file=sys.stderr)
        return 1
    finally:
        conn.close()

    if not wpisy:
        print("Rejestr złożeń jest pusty dla podanego filtru.")
        return 0

    for wpis in wpisy:
        okres = wpis.okres or "bez okresu"
        print(f"#{wpis.id}  {wpis.zlozono}  {wpis.rodzaj} ({okres}) — {wpis.status}")
        szczegoly = [f"kanał {wpis.kanal}", f"źródło {wpis.zrodlo}"]
        if wpis.identyfikator:
            szczegoly.append(f"identyfikator {wpis.identyfikator}")
        if wpis.kwota:
            szczegoly.append(f"kwota {wpis.kwota}")
        print("    " + ", ".join(szczegoly))
        if wpis.sciezka_potwierdzenia:
            print(f"    potwierdzenie: {wpis.sciezka_potwierdzenia}")
        if wpis.sha256_pliku:
            print(f"    SHA-256 pliku: {wpis.sha256_pliku}")
        if wpis.uwagi:
            print(f"    uwagi: {wpis.uwagi}")
    return 0


def _polecenie_zlozenia_zestawienie(args: argparse.Namespace) -> int:
    """`zlozenia zestawienie` — wszystko, co poszło do urzędu: rejestr
    ręczny plus wysyłki JPK i KSeF wykonane przez program.

    Nierozstrzygnięta próba KSeF się tu nie pokazuje — próba bez wyniku
    nie dowodzi złożenia (ten sam argument co migracja 0014)."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    cfg, conn = _otworz_baze(args)
    try:
        pozycje = uslugi_zlozenia.zestawienie(conn, okres=args.okres)
    except NieprawidloweDaneError as blad:
        print(str(blad), file=sys.stderr)
        return 1
    finally:
        conn.close()

    if not pozycje:
        zakres = f" za {args.okres}" if args.okres else ""
        print(f"Brak złożeń{zakres}.")
        return 0

    for pozycja in pozycje:
        okres = pozycja.okres or "bez okresu"
        identyfikator = f"  {pozycja.identyfikator}" if pozycja.identyfikator else ""
        print(
            f"{pozycja.zlozono}  {pozycja.rodzaj} ({okres})  {pozycja.status}  "
            f"[{pozycja.zrodlo}]{identyfikator}"
        )
    return 0


def _polecenie_wyposazenie_dodaj(args: argparse.Namespace) -> int:
    """`wyposazenie dodaj` — pozycja ewidencji wyposażenia.

    Żadne pole nie ma wartości domyślnej: brak daty przyjęcia, daty
    nabycia, numeru dowodu, nazwy albo ceny to odmowa z nazwą pola (reguła
    5 README). Flagi nie są `required` w parserze właśnie po to, żeby
    odmowę wypowiadała usługa, jedna dla każdego klienta."""
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        pozycja = klienci_polecenia.dodaj_wyposazenie(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"wyposazenie dodaj {args.nazwa or ''}".strip()),
            data_nabycia=args.data_nabycia,
            data_przyjecia=args.data_przyjecia,
            numer_dowodu_zakupu=args.dowod,
            nazwa=args.nazwa,
            cena_nabycia=args.cena,
            uwagi=args.uwagi,
        )
    except NieprawidloweDaneError as blad:
        print(str(blad), file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(
        f"Dopisano do ewidencji wyposażenia pozycję {pozycja.lp}: {pozycja.nazwa} "
        f"({pozycja.cena_nabycia} zł, przyjęto {pozycja.data_przyjecia})."
    )
    return 0


def _polecenie_wyposazenie_lista(args: argparse.Namespace) -> int:
    """`wyposazenie lista` — ewidencja wyposażenia wg liczby porządkowej."""
    from eliczydlo.uslugi import wyposazenie as uslugi_wyposazenie

    cfg, conn = _otworz_baze(args)
    try:
        pozycje = uslugi_wyposazenie.lista(conn)
    finally:
        conn.close()

    if not pozycje:
        print("Ewidencja wyposażenia jest pusta.")
        return 0

    for pozycja in pozycje:
        print(f"{pozycja.lp}. {pozycja.nazwa} — {pozycja.cena_nabycia} zł")
        print(
            f"    nabyto {pozycja.data_nabycia}, przyjęto {pozycja.data_przyjecia}, "
            f"dowód zakupu {pozycja.numer_dowodu_zakupu}"
        )
        if pozycja.data_likwidacji:
            print(
                f"    likwidacja {pozycja.data_likwidacji}: "
                f"{pozycja.przyczyna_likwidacji}"
            )
        if pozycja.uwagi:
            print(f"    uwagi: {pozycja.uwagi}")
    return 0


def _polecenie_ksef_srodowisko_offline(args: argparse.Namespace) -> int:
    """`ksef srodowisko-offline` — zapis albo poprawka środowiska KSeF faktury offline, dopóki nie została
    wysłana. Ta sama funkcja co okno i strona: `klienci.polecenia.ustaw_srodowisko_offline`."""
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        srodowisko = klienci_polecenia.ustaw_srodowisko_offline(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "ksef srodowisko offline"),
            faktura_id=args.faktura_id,
            srodowisko=args.srodowisko,
        )
    except KsefError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    conn.close()
    print(
        f"Zapisano środowisko {srodowisko} dla faktury id={args.faktura_id}. "
        "Dosyłka wyśle ją tylko do tego środowiska."
    )
    return 0


def _polecenie_ksef_dosylka(args: argparse.Namespace) -> int:
    """`ksef dosylka` — dosłanie faktur wystawionych w trybie offline24
. Kompozycja (uzupełnienie kolumny 3 +
    eksport) mieszka w `uslugi.ksef.dosylka_i_eksportuj`; ta
    funkcja tylko drukuje wynik."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)

    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        conn.close()
        return kod_odmowy

    try:
        pozycje = uslugi_ksef.dosylka_i_eksportuj(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "ksef dosyłka"),
            srodowisko=args.srodowisko,
        )
    except KsefError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    _zapisz_slad_srodowiska_cli(
        cfg, args, opis="ksef dosyłka — jednorazowe środowisko", conn=conn
    )

    if not pozycje:
        print("Brak faktur w trybie offline czekających na dosłanie.")
        conn.close()
        return 0

    # Ostrzeżenie o sekrecie użytym do CAŁEJ partii jedzie wyłącznie na
    # pierwszej pozycji (`ksef.dosylka.WynikDosylkiFaktury.
    # ostrzezenia_bezpieczenstwa`) — wypisane RAZ, przed pętlą, nie raz
    # na fakturę.
    for ostrzezenie in pozycje[0].dosylka.ostrzezenia_bezpieczenstwa:
        print(f"OSTRZEŻENIE (sekrety): {ostrzezenie}")

    for pozycja in pozycje:
        wynik = pozycja.dosylka
        if wynik.status == "pominieta":
            print(f"POMINIĘTO fakturę {wynik.numer} (id={wynik.faktura_id}): {wynik.powod_pominiecia}")
            continue
        print(f"Dosłano fakturę {wynik.numer} — status: {wynik.status}, numer KSeF: {wynik.nr_ksef}")
        if wynik.powod_odrzucenia:
            print(f"  ODRZUCONA przez KSeF: {wynik.powod_odrzucenia}")
        _wypisz_wizualizacje(pozycja.wizualizacja)
        if not wynik.nr_ksef:
            continue
        if pozycja.brak_wpisu_kpir:
            print(f"  UWAGA: brak wpisu KPIR ze zrodlo_id={wynik.faktura_id} — kolumna 3 NIE uzupełniona.")
            continue
        if pozycja.kolumna_juz_wypelniona:
            print(f"  kolumna 3 już uzupełniona ({pozycja.kolumna_juz_wypelniona}) — pomijam.")
            continue
        print(f"  uzupełniono kolumnę 3 w kpir_wpis id={pozycja.kpir_wpis_id}: {wynik.nr_ksef}")
        _wypisz_eksport(pozycja.eksport)

    conn.close()
    return 0


def _polecenie_ksef_identyfikator_zbiorczy(args: argparse.Namespace) -> int:
    """`ksef identyfikator-zbiorczy` — identyfikator zbiorczy KSeF dla faktur zakupu jednego
    dostawcy. Usługę `uslugi.ksef.generuj_identyfikator_zbiorczy` wołają też okno i strona;
    ta funkcja tylko drukuje wynik."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)

    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        conn.close()
        return kod_odmowy

    try:
        wynik = uslugi_ksef.generuj_identyfikator_zbiorczy(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "ksef identyfikator-zbiorczy"),
            faktury_zakupu_ids=args.faktura,
            srodowisko=args.srodowisko,
        )
    except (KsefError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    _zapisz_slad_srodowiska_cli(
        cfg, args, opis="ksef identyfikator-zbiorczy — jednorazowe środowisko", conn=conn
    )
    conn.close()

    print(f"Identyfikator zbiorczy KSeF: {wynik.identyfikator}")
    print(f"  obejmuje {len(wynik.nr_ksef)} faktur: {', '.join(wynik.nr_ksef)}")
    print("  dowód: wpis ksef_identyfikator_zbiorczy_wygenerowany w dzienniku zdarzeń")
    return 0


def _polecenie_ksef_przypadek(args: argparse.Namespace) -> int:
    """`ksef przypadek` — deklaracja albo zmiana przypadku trybu offline
    wystawionej faktury i data zakończenia przyczyny (art. 106nha
    ustawy o VAT). Kompozycja (kolumny faktury, dziennik zdarzeń,
    wyliczenie terminu) mieszka w `uslugi.ksef.zadeklaruj_przypadek_offline`,
    tę samą później zawołają okno i strona (reguła twarda 4); ta funkcja
    tylko drukuje wynik."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)
    try:
        zakonczono = (
            date.fromisoformat(args.zakonczono) if args.zakonczono else None
        )
    except ValueError:
        conn.close()
        print(
            f"BŁĄD: --zakonczono {args.zakonczono!r} nie jest datą "
            "w zapisie RRRR-MM-DD."
        )
        return 1
    try:
        wynik = uslugi_ksef.zadeklaruj_przypadek_offline(
            conn,
            kontekst=_kontekst(cfg, "ksef przypadek"),
            faktura_id=args.faktura,
            offline_przypadek=args.awaria,
            zakonczono=zakonczono,
            dzisiaj=date.today(),
        )
    except KsefError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    conn.close()

    przypadek_nazwa = wynik.offline_przypadek or "offline24 (bez przypadku)"
    print(
        f"Faktura {wynik.numer} (id={wynik.faktura_id}): przypadek "
        f"{przypadek_nazwa}."
    )
    if wynik.zakonczono is not None:
        print(f"  zakończenie przyczyny z komunikatu MF: {wynik.zakonczono.isoformat()}")
    if wynik.offline_przypadek == "komunikat":
        print(
            "  dosyłki nie ma (art. 106ng w zw. z art. 106nf ust. 7 "
            "i art. 106nha pkt 2 ustawy o VAT) — faktura nie wraca na "
            "listę ksef dosylka."
        )
    elif wynik.termin_dosylki is not None:
        print(f"  termin dosyłki: {wynik.termin_dosylki.isoformat()}")
    else:
        print(
            "  termin dosyłki ruszy po wpisaniu daty zakończenia "
            "przyczyny z komunikatu MF: ksef przypadek --faktura "
            f"{wynik.faktura_id} --zakonczono RRRR-MM-DD"
        )
    return 0


def _wypisz_kolumne3(kpir, nr_ksef: str | None) -> None:
    """Formater wspólny dla dosyłki i rozstrzygania — obie ścieżki kończą
    się tym samym: faktura ma numer KSeF, więc księga też powinna."""
    if not nr_ksef:
        return
    if kpir.brak_wpisu_kpir:
        print("  UWAGA: brak odpowiadającego wpisu KPIR — kolumna 3 NIE uzupełniona.")
        return
    if kpir.kolumna_juz_wypelniona:
        print(f"  kolumna 3 już uzupełniona ({kpir.kolumna_juz_wypelniona}) — pomijam.")
        return
    if kpir.uzupelniono_teraz:
        print(f"  uzupełniono kolumnę 3 w kpir_wpis id={kpir.kpir_wpis_id}: {nr_ksef}")
        _wypisz_eksport(kpir.eksport)


def _polecenie_faktury_email(args: argparse.Namespace) -> int:
    """`faktury email` — PDF i XML jednej faktury mailem przez SMTP.

    Połączenie z serwerem pocztowym powstaje TYLKO w tym poleceniu
    (harmonogram i kolejka tej operacji nie mają), a hasło konta nigdy
    nie przechodzi przez config ani argument wiersza poleceń — leży w
    sekretach. Dowodem wysyłki jest wpis `faktura_email_wyslana`
    w dziennik_zdarzen, nie ten napis."""
    from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from eliczydlo.uslugi import mail as uslugi_mail

    cfg, conn = _otworz_baze(args)
    try:
        faktura_id = uslugi_faktury.faktura_po_numerze(conn, args.faktura)
        if faktura_id is None:
            print(f"BŁĄD: Nie ma faktury o numerze {args.faktura}.")
            return 1
        try:
            wynik = uslugi_mail.wyslij_fakture(
                cfg,
                conn,
                faktura_id=faktura_id,
                odbiorcy=tuple(args.do),
                tresc=args.tresc,
                kontekst=_kontekst(cfg, f"faktury email {args.faktura}"),
            )
        except (
            FakturyError,
            NieprawidloweDaneError,
            KonfiguracjaError,
            SekretyError,
        ) as e:
            print(f"BŁĄD: {e}")
            return 1
    finally:
        conn.close()
    print(f"Wysłano fakturę {wynik.numer}:")
    print(f"  odbiorcy:   {', '.join(wynik.odbiorcy)}")
    print(f"  załączniki: {', '.join(wynik.zalaczniki)}")
    print("  dowód:      wpis faktura_email_wyslana w dziennik_zdarzen")
    return 0


def _polecenie_faktury_wezwanie(args: argparse.Namespace) -> int:
    """`faktury wezwanie` — wyliczenie wezwania do zapłaty dla
    nieopłaconej faktury sprzedaży: odsetki ustawowe za opóźnienie
    w transakcjach handlowych (stopa z obwieszczenia w M.P., rejestr
    reguł), próg rekompensaty 40/70/100 euro i dzień pobrania kursu
    NBP dla art. 10 ust. 1a. Niczego nie zapisuje i sieci nie rusza:
    kurs pobiera osobne polecenie `kurs nbp`, tylko na polecenie."""
    from eliczydlo.bledy import FakturyError, PodatkiError
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from eliczydlo.uslugi import wezwania as uslugi_wezwania

    cfg, conn = _otworz_baze(args)
    try:
        try:
            na_dzien = (
                date.fromisoformat(args.na_dzien) if args.na_dzien else None
            )
        except ValueError:
            print(f"BŁĄD: --na-dzien {args.na_dzien!r} nie jest datą w zapisie RRRR-MM-DD.")
            return 1
        try:
            faktura_id = uslugi_faktury.faktura_po_numerze(conn, args.faktura)
            if faktura_id is None:
                print(f"BŁĄD: Nie ma faktury o numerze {args.faktura}.")
                return 1
            propozycja = uslugi_wezwania.przygotuj(
                cfg,
                conn,
                faktura_id,
                na_dzien,
                kontekst=_kontekst(cfg, f"faktury wezwanie {args.faktura}"),
            )
        # ValueError: odtworzenie XML z bazy (brak pliku, zły XML) to zwykły ValueError.
        except (FakturyError, PodatkiError, ValueError) as e:
            print(f"BŁĄD: {e}")
            return 1
    finally:
        conn.close()
    print(uslugi_wezwania.opis_propozycji(propozycja))
    return 0


def _polecenie_faktury_wezwanie_wystaw(args: argparse.Namespace) -> int:
    """`faktury wezwanie-wystaw` — zapis wezwania do zapłaty (PDF) i
    wpis `wezwanie_wystawiono` w dzienniku zdarzeń. Rekompensata
    (art. 10 ustawy o przeciwdziałaniu nadmiernym opóźnieniom) idzie
    tylko z kursem zatwierdzonym przez człowieka: wartość, numer
    tabeli i dzień publikacji z tabeli A NBP — polecenie niczego nie
    pobiera z sieci i niczego nie wymyśla."""
    from eliczydlo.bledy import FakturyError, PodatkiError
    from eliczydlo.core.plik_wyniku import PlikWynikuError
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from eliczydlo.uslugi import wezwania as uslugi_wezwania

    if args.rekompensata and not (args.kurs and args.tabela and args.data_kursu):
        print(
            "BŁĄD: rekompensata wymaga trzech zatwierdzonych pól kursu: "
            "--kurs, --tabela i --data-kursu (pobierz je `kurs nbp EUR` "
            "i zatwierdź wartości, albo wpisz z tabeli A NBP ręcznie)."
        )
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        try:
            na_dzien = (
                date.fromisoformat(args.na_dzien) if args.na_dzien else date.today()
            )
        except ValueError:
            print(f"BŁĄD: --na-dzien {args.na_dzien!r} nie jest datą w zapisie RRRR-MM-DD.")
            return 1
        try:
            faktura_id = uslugi_faktury.faktura_po_numerze(conn, args.faktura)
            if faktura_id is None:
                print(f"BŁĄD: Nie ma faktury o numerze {args.faktura}.")
                return 1
            wynik = uslugi_wezwania.wystaw(
                cfg,
                conn,
                faktura_id,
                na_dzien=na_dzien,
                z_rekompensata=args.rekompensata,
                kurs_tekst=args.kurs or "",
                tabela=args.tabela or "",
                data_kursu_tekst=args.data_kursu or "",
                termin_dni=args.termin_dni,
                zalozenia_potwierdzone=args.potwierdzam_zalozenia,
                kontekst=_kontekst(cfg, f"faktury wezwanie-wystaw {args.faktura}"),
            )
        # ValueError: odtworzenie XML z bazy i NieprawidloweDaneError (też ValueError).
        except (FakturyError, PodatkiError, PlikWynikuError, ValueError) as e:
            print(f"BŁĄD: {e}")
            return 1
    finally:
        conn.close()
    print(uslugi_wezwania.opis_wyniku(wynik))
    return 0


def _polecenie_faktury_teka(args: argparse.Namespace) -> int:
    """`faktury teka` — ZIP miesiąca dla księgowej (faktury, rejestry
    VAT, JPK_V7M) plus spis z sumami SHA-256. Teka niczego nie generuje
    od nowa: bierze pliki, które już istnieją, a braki wypisuje z
    poleceniem, jak je uzupełnić."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import teka as uslugi_teka

    cfg, conn = _otworz_baze(args)
    try:
        try:
            wynik = uslugi_teka.zbuduj_teke_ksiegowa(
                cfg,
                conn,
                rok=args.rok,
                miesiac=args.miesiac,
                kontekst=_kontekst(cfg, f"teka dla księgowej {args.rok}-{args.miesiac:02d}"),
            )
        except (NieprawidloweDaneError, KonfiguracjaError) as e:
            print(f"BŁĄD: {e}")
            return 1
    finally:
        conn.close()
    print(f"Teka zapisana: {wynik.sciezka_zip}")
    print("Zawartość:")
    for plik in wynik.pliki:
        print(f"  {plik}")
    if wynik.braki:
        print("Braki (teka ich nie zawiera):")
        for brak in wynik.braki:
            print(f"  {brak}")
    return 0


def _polecenie_faktury_niezaksiegowane(args: argparse.Namespace) -> int:
    """`faktury niezaksiegowane` — faktury, które wyszły z programu, ale
    nie zostawiły pełnego śladu w księgach (tryb awarii nr 2).

    Bez tego polecenia taki stan jest niewidoczny: faktura wygląda w
    bazie normalnie, brakuje jej tylko odpowiednika po drugiej stronie.

    Wybór gałęzi po `cfg.rodzaj_ksiegi`:
    tor ksiąg rachunkowych pyta o aktywny DEKRET zamiast
    wpisu KPiR — `uslugi.ksiegi_dokumenty.niezaksiegowane_w_ksiegach`."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        w_ksiegach = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    except KonfiguracjaError as e:
        return _odmowa_po_otwarciu_bazy(conn, e)
    braki = (
        uslugi_ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)
        if w_ksiegach
        else uslugi_faktury.niezaksiegowane(cfg, conn)
    )
    zaliczki = [] if w_ksiegach else uslugi_faktury.zaliczki_nierozliczone(conn)
    conn.close()

    if not braki:
        print("Wszystkie wysłane faktury mają komplet wpisów w księgach.")
        _wypisz_zaliczki_nierozliczone(zaliczki)
        return 0

    print(f"Faktury z niedokończonym księgowaniem: {len(braki)}")
    for f in braki:
        print()
        print(f"  faktura {f.numer} (id={f.faktura_id}), status {f.status}")
        print(f"    numer KSeF:  {f.nr_ksef or '(brak — tryb offline24)'}")
        print(f"    kwota netto: {f.netto}")
        # W torze ksiąg `czego_brakuje` mówi „wpisu w KPiR" nawet, gdy
        # naprawdę brakuje dekretu — pole jest współdzielone z torem
        # KPiR (`FakturaNiezaksiegowana`, ten sam kształt w obu torach).
        print(
            "    brakuje:     "
            + (f.czego_brakuje.replace("wpisu w KPiR", "dekretu") if w_ksiegach else f.czego_brakuje)
        )
        if f.miesiac_zamkniety:
            okres_slowo = "okres obrotowy" if w_ksiegach else "miesiąc"
            print(f"    UWAGA: {okres_slowo} {f.miesiac} jest zamknięty — potrzebne storno,")
            print("           szczegóły poda `faktury dokoncz-ksiegowanie`.")
        elif w_ksiegach:
            print(
                "    domknij:     faktury dokoncz-ksiegowanie "
                f"--faktura {f.faktura_id} --termin RRRR-MM-DD"
            )
        else:
            print(f"    domknij:     faktury dokoncz-ksiegowanie --faktura {f.faktura_id}")
    _wypisz_zaliczki_nierozliczone(zaliczki)
    return 0


def _wypisz_zaliczki_nierozliczone(zaliczki) -> None:
    """Zaliczki bez przychodu w KPiR. Informacja, nie blokada zamknięcia miesiąca: zaliczka
    czeka na fakturę ROZ albo na wykonanie (`faktury wykonanie-zaliczki`), gdy pokryła całość."""
    if not zaliczki:
        return
    print()
    print(f"Zaliczki bez przychodu w KPiR: {len(zaliczki)} (nie blokują zamknięcia miesiąca)")
    for z in zaliczki:
        print(f"  zaliczka {z.numer} (id={z.faktura_id}), wystawiona {z.data_wystawienia or '?'}")
    print(
        "    jeśli zamówienie zostało wykonane, a zaliczka pokryła je w całości: "
        "faktury wykonanie-zaliczki --zaliczka ID --data RRRR-MM-DD"
    )


def _polecenie_faktury_wykonanie_zaliczki(args: argparse.Namespace) -> int:
    """`faktury wykonanie-zaliczki` — przychód z zaliczki, która pokryła całe zamówienie.

    Cenę zamówienia program bierze z XML zaliczki; odmawia, gdy zaliczka jej nie pokrywa. Dzień wykonania
    podaje właściciel. Netto zaliczki wpada do KPiR w dniu wykonania (art. 14 ust. 1c PIT)."""
    from eliczydlo.klienci import polecenia

    try:
        data_wykonania = date.fromisoformat(args.data)
    except ValueError:
        print(f"BŁĄD: --data {args.data!r} nie jest datą RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        wynik = polecenia.zaksieguj_wykonanie_zaliczki(
            cfg,
            conn,
            args.zaliczka,
            data_wykonania=data_wykonania,
            kontekst=_kontekst(cfg, "faktury wykonanie zaliczki"),
        )
    except (FakturyError, KpirError) as e:
        print(str(e))
        return 1
    finally:
        conn.close()

    print(f"Przychód z zaliczki {wynik.numer} zaksięgowany w dniu {data_wykonania.isoformat()}.")
    print(f"  wpis w KPiR:          id={wynik.kpir_wpis_id}, netto {wynik.netto} zł")
    for sciezka in wynik.eksport:
        print(f"  eksport: {sciezka}")
    return 0


def _polecenie_faktury_dokoncz_ksiegowanie(args: argparse.Namespace) -> int:
    """`faktury dokoncz-ksiegowanie` — dopisanie brakujących wpisów do
    ksiąg BEZ ponownej wysyłki do KSeF.

    Wybór gałęzi po `cfg.rodzaj_ksiegi`:
    tor ksiąg rachunkowych dopisuje DEKRET zamiast wpisu
    KPiR — `uslugi.ksiegi_dokumenty.dokoncz_dekretacje`. `--termin` jest
    wtedy WYMAGANY: to nie jest fakt księgowy, więc program go nie
    zgaduje (reguła 5) — brak `--termin` kończy się odmową z
    komunikatem, nigdy próbą policzenia terminu samodzielnie."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        w_ksiegach = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    except KonfiguracjaError as e:
        return _odmowa_po_otwarciu_bazy(conn, e)
    from eliczydlo.rejestr_vat import model as rv_model

    try:
        gtu = rv_model.kody_gtu(args.gtu or "")
    except ValueError as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1
    tp = bool(getattr(args, "tp", False))

    if w_ksiegach and not getattr(args, "termin", None):
        conn.close()
        print(
            "BŁĄD: podmiot prowadzi księgi rachunkowe — dekret potrzebuje "
            "terminu płatności, którego program nie zgaduje.\n"
            "    Podaj: faktury dokoncz-ksiegowanie --faktura "
            f"{args.faktura} --termin RRRR-MM-DD"
        )
        return 1

    try:
        if w_ksiegach:
            wynik_dekretacji = uslugi_ksiegi_dokumenty.dokoncz_dekretacje(
                cfg,
                conn,
                args.faktura,
                kontekst=_kontekst(cfg, "faktury dokończ dekretację"),
                termin=date.fromisoformat(args.termin),
                gtu=gtu,
                tp=tp,
            )
        else:
            wynik = uslugi_faktury.dokoncz_ksiegowanie(
                cfg,
                conn,
                args.faktura,
                kontekst=_kontekst(cfg, "faktury dokończ księgowanie"),
                gtu=gtu,
                tp=tp,
            )
    except FakturyError as e:
        print(str(e))
        return 1
    except FakturyError as e:
        print(str(e))
        return 1
    except KsiegiError as e:
        print(str(e))
        return 1
    finally:
        conn.close()

    if w_ksiegach:
        print(f"Domknięto księgowanie faktury {wynik_dekretacji.faktura.numer}.")
        if wynik_dekretacji.dekret_id is not None:
            print(f"  dekret:                id={wynik_dekretacji.dekret_id}")
        if wynik_dekretacji.rejestr_vat_id is not None:
            print(f"  rejestr VAT sprzedaży: id={wynik_dekretacji.rejestr_vat_id}")
        _wypisz_wizualizacje(wynik_dekretacji.wizualizacja)
        return 0

    if wynik.odmowa_kpir is not None:
        print(f"Księgowanie faktury {wynik.faktura.numer} NIE jest domknięte: KPiR odmówił.")
        print(f"  ODMOWA KPiR: {wynik.odmowa_kpir}")
    else:
        print(f"Domknięto księgowanie faktury {wynik.faktura.numer}.")
    if wynik.kpir_wpis_id is not None:
        print(f"  wpis w KPiR:          id={wynik.kpir_wpis_id}")
    if wynik.rejestr_vat_id is not None:
        print(f"  rejestr VAT sprzedaży: id={wynik.rejestr_vat_id}")
    _wypisz_wizualizacje(wynik.wizualizacja)
    for sciezka in wynik.eksport:
        print(f"  eksport: {sciezka}")
    return 1 if wynik.odmowa_kpir is not None else 0


def _polecenie_podatki_reguly(args: argparse.Namespace) -> int:
    """`podatki reguly` — jakie kwoty przepisowe obowiązują danego dnia.

    Pytanie brzmi „co obowiązywało TEGO DNIA", nie „co obowiązuje w tym
    roku": minimalna składka zdrowotna zmienia się 1 lutego, a nie
    1 stycznia. Każda reguła pokazuje źródło, bo reguła bez źródła jest
    cudzą pamięcią, nie przepisem."""
    from datetime import date as _date

    from eliczydlo.podatki import rejestr_regul

    na_dzien = _date.fromisoformat(args.na_dzien) if args.na_dzien else _date.today()
    reguly = rejestr_regul.obowiazujace(na_dzien)

    print(f"Reguły obowiązujące {na_dzien.isoformat()} "
          f"(wersja zestawu: {rejestr_regul.wersja_regul(na_dzien)}):")
    if not reguly:
        print("  BRAK zakodowanych reguł na ten dzień.")
        return 1
    for regula in reguly:
        print(f"\n  {regula.klucz} = {regula.wartosc}")
        print(f"    okres: {regula.opis_okresu}")
        print(f"    źródło: {regula.zrodlo}")
    # Ten wydruk pokazuje, co JEST, i o brakach milczy z natury. Na dniu
    # spoza zakodowanego zakresu wypisze trzy reguły zamiast sześciu, i bez
    # tej linijki czytelnik nie ma jak odróżnić „tyle ich jest" od „tyle
    # ich znam". Znacznik w wersji zestawu widać wyżej, ale sam nie mówi,
    # gdzie iść po resztę.
    if rejestr_regul.nieznane_przepisy(na_dzien):
        print(
            "\n  UWAGA: to nie jest komplet — przepisów na ten dzień program "
            "zna tylko część.\n  Czego brakuje i gdzie tego szukać: "
            f"podatki gotowosc --na-dzien {na_dzien.isoformat()}"
        )
    return 0
def _polecenie_podatki_urzady(args: argparse.Namespace) -> int:
    """`podatki urzady` — wykaz kodów urzędów skarbowych (`TKodUS`).

    Jedyne źródło to plik MF wskazany przez `[sciezki] xsd` tego configu —
    ten sam, z którego `podatki.urzedy` odmawia kodu spoza wykazu, więc
    wydruk pokazuje dokładnie to, co program uznaje, nie drugą kopię.
    `--szukaj` zawęża do wpisów, których kod albo nazwa zawierają napis
    (bez względu na wielkość liter); bez `--szukaj` jest cały wykaz.
    Bez bazy: wykaz to plik statyczny, nie dane podmiotu."""
    from eliczydlo.core import config as core_config
    from eliczydlo.podatki import urzedy

    cfg = core_config.wczytaj(sciezka_config=args.config)
    wpisy = urzedy.szukaj(args.szukaj, wykaz=urzedy.wykaz_dla(cfg))
    if not wpisy:
        print(f"Brak urzędów skarbowych dla szukania \"{args.szukaj}\".")
        return 1
    skrot = urzedy.sha256_zrodla(cfg.sciezka("xsd"))
    print(
        f"Wykaz urzędów skarbowych ({len(wpisy)} pozycji, "
        f"plik {urzedy.PLIK_ZRODLOWY}, sha256 {skrot[:12]}):"
    )
    for wpis in wpisy:
        print(f"{wpis.kod}  {wpis.nazwa}")
    return 0


def _polecenie_podatki_gotowosc(args: argparse.Namespace) -> int:
    """`podatki gotowosc` — czy program umie policzyć zadany dzień.

    Pytanie zadawane nie w dniu liczenia, tylko z wyprzedzeniem: które
    kwoty przepisowe wygasają i czego trzeba poszukać, zanim wygasną.
    Kod wyjścia `1` przy jakimkolwiek braku, żeby dało się to sprawdzać
    maszynowo, a nie tylko czytać
    ."""
    from datetime import date as _date

    from eliczydlo.podatki import rejestr_regul

    na_dzien = _date.fromisoformat(args.na_dzien) if args.na_dzien else _date.today()
    for wiersz in rejestr_regul.raport_gotowosci(na_dzien):
        print(wiersz)
    return 1 if rejestr_regul.brakujace(na_dzien) else 0


def _skladnik_cli(skladnik: SkladnikIleOdlozyc) -> str:
    """Napis składnika „Ile odłożyć” dla terminalu: kwota albo
    „nie dotyczy”/„—” z powodem w nawiasie — powód ma zobaczyć człowiek,
    nie zniknąć w strukturze."""
    napis = skladnik.napis()
    if skladnik.status == "kwota":
        return napis
    return f"{napis} ({skladnik.powod})"


def _polecenie_podatki_ile_odlozyc(args: argparse.Namespace) -> int:
    """`podatki ile-odlozyc` — rezerwa miesiąca przy wpłatach klientów
    i zestawienie „należne a wpłacone" za rok okresu. Czysty odczyt,
    wspólna funkcja domenowa z ekranem okna i strony."""
    from eliczydlo.uslugi import ile_odlozyc as uslugi_ile_odlozyc

    na_dzien = date.fromisoformat(args.na_dzien) if args.na_dzien else date.today()
    cfg, conn = _otworz_baze(args)
    try:
        dane = uslugi_ile_odlozyc.ile_odlozyc(
            cfg, conn, args.okres, dzisiaj=na_dzien
        )
        zestawienie = uslugi_ile_odlozyc.zestawienie_roczne(
            cfg, conn, int(args.okres[:4]), dzisiaj=na_dzien
        )
    finally:
        conn.close()

    print(f"Ile odłożyć — {dane.okres}")
    if dane.wplaty:
        print("Wpłaty klientów w wyciągach:")
        for w in dane.wplaty:
            faktura = w.faktura or "bez dopasowanej faktury"
            print(f"  {w.data}  {w.kwota_tekst:>14}  {faktura}  VAT: {w.vat_tekst}")
    else:
        print("Wpłaty klientów w wyciągach: brak w tym miesiącu.")
    print("Rezerwa miesiąca:")
    print(f"  VAT z dopasowanych wpłat: {_skladnik_cli(dane.vat)}")
    print(f"  PIT — zaliczka miesiąca:  {_skladnik_cli(dane.pit)}")
    print(f"  Składka zdrowotna:        {_skladnik_cli(dane.zdrowotna)}")
    print(f"  Odłóż razem:              {_skladnik_cli(dane.razem)}")
    for uwaga in dane.uwagi:
        print(f"  Uwaga: {uwaga}")

    print()
    print(f"Należne a wpłacone w {zestawienie.rok} (należne do {zestawienie.do_miesiaca or '—'}):")
    for wz in zestawienie.wiersze:
        print(
            f"  {wz.nazwa:<20} należne {_skladnik_cli(wz.nalezne):<24}"
            f"wpłacone {wz.wplacone_tekst():>12} — {wz.roznica_tekst}"
        )
    for uwaga in zestawienie.uwagi:
        print(f"  Uwaga: {uwaga}")
    return 0


def _polecenie_faktury_odrzucone(args: argparse.Namespace) -> int:
    """`faktury odrzucone` — czego KSeF nie przyjął i co z tym zrobić.

    Faktura odrzucona nie istnieje w KSeF, nie jest w księdze, a jej
    numer został zużyty. Jedynym domknięciem jest faktura zastępcza;
    dopóki jej nie ma, polecenie kończy się kodem `1`."""
    from eliczydlo.uslugi import faktury as uslugi_faktury

    _, conn = _otworz_baze(args)
    try:
        lista = uslugi_faktury.odrzucone(conn)
    finally:
        conn.close()

    if not lista:
        print("Brak faktur odrzuconych przez KSeF.")
        return 0

    do_zalatwienia = [f for f in lista if f.do_zalatwienia]
    for f in lista:
        print(f"{f.numer} ({f.data_wystawienia or 'bez daty'}) — {f.nabywca_nazwa or ''}")
        print(f"    powód odmowy KSeF: {f.powod or 'nie podano'}")
        if f.zastapiona_przez:
            print(f"    zastąpiona fakturą {f.zastapiona_przez}")
        else:
            print(
                "    BEZ FAKTURY ZASTĘPCZEJ — popraw dane i wystaw nową: "
                f"`faktury wystaw ... --zastepuje {f.numer}`"
            )

    if not do_zalatwienia:
        return 0
    print(f"\nDo załatwienia: {len(do_zalatwienia)}")
    return 1


def _polecenie_dokumenty_dodaj(args: argparse.Namespace) -> int:
    """`dokumenty dodaj` — wciąga plik do rejestru dokumentów.

    Plik zostaje tam, gdzie leży: rejestr wskazuje na niego, nie
    przenosi go. Przenoszenie jedynego egzemplarza dowodu księgowego
    przy okazji rejestracji byłoby operacją, której nikt nie zamawiał."""
    from pathlib import Path

    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_dokumenty.zarejestruj_plik(
            conn,
            Path(args.plik),
            rodzaj=args.rodzaj,
            kontekst=_kontekst(cfg, f"dokumenty dodaj {args.plik}"),
            numer_dokumentu=args.numer,
            nr_ksef=args.nr_ksef,
            kontrahent_nip=args.nip,
            data_dokumentu=args.data,
            kwota_brutto=args.brutto,
        )
    except DuplikatDokumentuError as e:
        print(f"ODMOWA: {e}")
        return 1
    except FileNotFoundError as e:
        print(f"BŁĄD: {e}")
        return 1
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()

    print(f"Dokument zarejestrowany pod numerem #{wynik.dokument_id}.")
    for ostrzezenie in wynik.ostrzezenia:
        print(f"  {ostrzezenie}")
    return 0


def _polecenie_dokumenty_lezace(args: argparse.Namespace) -> int:
    """`dokumenty lezace` — co przyszło, a nie stało się wpisem."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    _, conn = _otworz_baze(args)
    try:
        lezace = uslugi_dokumenty.lezace_bez_ksiegowania(conn)
    finally:
        conn.close()

    if not lezace:
        print("Wszystkie zarejestrowane dokumenty są zaksięgowane.")
        return 0

    print(f"Dokumenty bez wpisu w księdze: {len(lezace)}")
    for d in lezace:
        print(
            f"  #{d.id} {d.rodzaj} {d.numer_dokumentu or '(bez numeru)'} "
            f"{d.data_dokumentu or ''} {d.kwota_brutto or ''} — {d.sciezka}"
        )
    return 1


def _polecenie_dokumenty_wersje(args: argparse.Namespace) -> int:
    """`dokumenty wersje` — cały łańcuch wersji jednego dokumentu."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    _, conn = _otworz_baze(args)
    try:
        lancuch = uslugi_dokumenty.historia_wersji(conn, args.id)
    finally:
        conn.close()

    if not lancuch:
        print(f"Nie ma dokumentu #{args.id}.")
        return 1
    for d in lancuch:
        stan = (
            f"zaksięgowany jako {d.encja_typ} #{d.encja_id}"
            if d.zaksiegowany
            else "niezaksięgowany"
        )
        print(f"  wersja {d.wersja}: #{d.id} {d.sciezka} ({stan})")
    return 0


def _polecenie_dokumenty_powiaz(args: argparse.Namespace) -> int:
    """`dokumenty powiaz` — odnotowuje, na co dokument leżący bez
    księgowania został zaksięgowany. Droga, którą wskazuje `problem
    .rozwiazanie` dla kodu `dokument_niepowiazany`
    (`uslugi.rozliczenie._problemy_dokumenty`) — do tej zmiany usługa
    `uslugi.dokumenty.powiaz_z_encja` istniała, ale żadne polecenie CLI
    ani przycisk GUI jej nie wołały; jedyną drogą był ręczny `UPDATE`."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            args.id,
            encja_typ=args.encja_typ,
            encja_id=args.encja_id,
            kontekst=_kontekst(cfg, f"dokumenty powiaz #{args.id}"),
        )
    except (ValueError, DokumentyError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()

    print(f"Dokument #{args.id} powiązany jako {args.encja_typ} #{args.encja_id}.")
    return 0


def _polecenie_dokumenty_ustaw_date(args: argparse.Namespace) -> int:
    """`dokumenty ustaw-date` — poprawia/uzupełnia datę dokumentu
    leżącego bez księgowania. Droga, którą wskazuje `problem
    .rozwiazanie` dla kodu `dokument_bez_daty`
    (`uslugi.rozliczenie._problemy_dokumenty`)."""
    from datetime import date as _date

    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        _date.fromisoformat(args.data)
        uslugi_dokumenty.ustaw_date(
            cfg,
            conn,
            args.id,
            data_dokumentu=args.data,
            kontekst=_kontekst(cfg, f"dokumenty ustaw-date #{args.id}"),
        )
    except (
        ValueError,
        DokumentyError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Dokument #{args.id}: data ustawiona na {args.data}.")
    conn.close()
    return 0


def _polecenie_harmonogram_pokaz(args: argparse.Namespace) -> int:
    """`harmonogram pokaz` — gotowa komenda rejestrująca dzienny pull.

    Program nie tworzy zadania systemowego sam. Podaje polecenie ze
    ścieżkami TEJ instalacji, bo komenda przepisana z dokumentacji po
    przeniesieniu katalogu wskazuje nieistniejący interpreter — i wtedy
    zadanie codziennie kończy się błędem, którego nikt nie ogląda."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import harmonogram

    cfg = core_config.wczytaj(sciezka_config=args.config)
    # `[harmonogram] system` wybiera, CO się drukuje:
    # PowerShell dla `schtasks`, pary unitów `.service` + `.timer` dla
    # `systemd`. Brak klucza to odmowa, nie domyślny Windows.
    try:
        system = harmonogram.system_harmonogramu(cfg)
    except KonfiguracjaError as e:
        print(f"BŁĄD: {e}")
        return 1
    if system == harmonogram.SYSTEM_SYSTEMD:
        print("Zapisz te pliki jako root pod podanymi ścieżkami w /etc/systemd/system/")
        print("i włącz timery poleceniem z komentarza na końcu każdego bloku:")
    else:
        print("Wklej to do PowerShella uruchomionego JAKO TEN SAM UŻYTKOWNIK,")
        print("który pracuje w programie — zadanie dziedziczy jego dostęp do plików:")
    print()
    print("# --- 1/2: pobieranie faktur z KSeF ---")
    print(
        harmonogram.polecenie_rejestracji(
            cfg, godzina=args.godzina, srodowisko=args.srodowisko
        )
    )
    print()
    # Dwa bloki naraz, a nie przełącznik `--zadanie`: zadania są dwa i oba
    # są potrzebne. Przełącznik znaczyłby, że właściciel musi WIEDZIEĆ o
    # istnieniu drugiego, żeby o nie poprosić — a nie wie, bo dowiaduje
    # się właśnie z tego wydruku.
    print("# --- 2/2: nocna kopia zapasowa księgi ---")
    print(
        harmonogram.polecenie_rejestracji_backupu(
            cfg,
            godzina=args.godzina_backup or harmonogram.GODZINA_BACKUPU_DOMYSLNA,
            wyslij=not args.backup_bez_wysylki,
        )
    )
    print()
    print("Potem uruchom OBA zadania raz ręcznie i sprawdź `harmonogram sprawdz`.")
    print("Samo zarejestrowanie zadania niczego nie dowodzi.")
    if not args.backup_bez_wysylki:
        print()
        print(
            "Zadanie backupu ma `--wyslij`. Zanim je zarejestrujesz, sprawdź, "
            "że `rclone listremotes` pokazuje `gdrive-crypt:` — bez remote'u "
            "zadanie będzie kończyć się błędem co noc, a codzienny błąd uczy "
            "ignorowania błędów. Jak remote'u jeszcze nie ma, użyj "
            "`--backup-bez-wysylki`."
        )
    return 0


def _polecenie_harmonogram_sprawdz(args: argparse.Namespace) -> int:
    """`harmonogram sprawdz` — czy faktury naprawdę się pobierają.

    Kod wyjścia `1` przy milczeniu automatu jest celowy: to polecenie ma
    się dać wpiąć w cotygodniowe przypomnienie, a przypomnienie, które
    zawsze kończy się zerem, nikogo nigdy nie obudzi."""
    from datetime import UTC, datetime

    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import harmonogram

    cfg, conn = _otworz_baze(args)
    try:
        # Zadanie TEGO podmiotu, nie jedno wspólne —
        # inaczej drugi podmiot widziałby zielony automat pierwszego.
        #
        # `zapytaj_szczegoly` (a nie samo `/Query`) czyta z Harmonogramu
        # także kod ostatniego uruchomienia. Zadanie, które co noc kończy
        # się błędem, odpowiada na samo `/Query` tak samo jak działające —
        # a to polecenie ma budzić, nie uspokajać.
        #
        # `zapytaj_szczegoly_zadania` pyta `schtasks` albo `systemctl show`
        # według `[harmonogram] system`; brak klucza to
        # odmowa z kodem 1, nie domyślny Harmonogram Windows.
        stan = harmonogram.stan_automatu(
            conn,
            teraz=datetime.now(UTC),
            nazwa_zadania_podmiotu=harmonogram.nazwa_zadania(cfg),
            nazwa_zadania_backupu_podmiotu=harmonogram.nazwa_zadania_backupu(cfg),
            zapytaj_szczegoly=lambda nazwa: harmonogram.zapytaj_szczegoly_zadania(cfg, nazwa),
        )
    except KonfiguracjaError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()

    print("=== Pobieranie faktur z KSeF ===")
    print(stan.komunikat)
    print()
    print("=== Nocna kopia zapasowa ===")
    print(stan.komunikat_backupu)
    # Kod 1 także wtedy, gdy milczy SAM BACKUP. Automat, o którym
    # przypomnienie zawsze kończy się zerem, nikogo nigdy nie obudzi — a
    # kopia, która przestała powstawać, jest gorszą ciszą niż nieodebrana
    # faktura.
    powody = [
        etykieta
        for etykieta, w_porzadku in (
            ("pobieranie faktur z KSeF", stan.w_porzadku),
            ("nocna kopia zapasowa", stan.backup_w_porzadku),
        )
        if not w_porzadku
    ]
    if not powody:
        return 0
    # dwie sekcje wyżej kończą się prozą, a
    # cotygodniowe przypomnienie pokazuje zwykle ostatnie linie wydruku
    # albo sam kod wyjścia. Bez tego zdania „1" nie mówi, KTÓRA z nich je
    # spowodowała — a to jest cała informacja, po którą się tu sięga.
    print()
    print("Kod wyjścia 1, bo nie jest w porządku: " + ", ".join(powody) + ".")
    return 1


def _polecenie_backup_zrzut(args: argparse.Namespace) -> int:
    """`backup zrzut` — bezpieczna kopia bazy przez `VACUUM INTO`.

    Do tej pory mechanizm backupu istniał wyłącznie w kodzie i testach:
    właściciel nie miał jak go uruchomić. Kopia, do której nie ma
    komendy, jest kopią, której nikt nie robi.

    **Dlaczego to polecenie otwiera bazę.** Idzie przez
    `uslugi.backup.zrob_kopie`, a nie prosto do `core.backup.zrob_snapshot`,
    więc wymaga połączenia i koperty kontekstu. Powód jest jeden i twardy:
    zadanie nocne Harmonogramu uruchamia WŁAŚNIE TĘ ścieżkę, a droga
    prosto do `core` nie zostawia w dzienniku ani jednego wiersza. Bez
    wiersza `backup_zrzut` `harmonogram sprawdz` codziennie meldowałby
    ciszę o backupie, który naprawdę się wykonuje — i odwrotnie, cisza po
    padniętym zadaniu wyglądałaby identycznie. To ta sama reguła kierunku,
    dla której przycisk w oknie od początku woła `uslugi.backup.zrob_kopie`
    (reguła 4: okno i konsola wołają tę samą funkcję).

    Kosztem jest to, że kopia zapasowa wymaga teraz bazy, którą DA SIĘ
    otworzyć i zmigrować. Świadomie: `VACUUM INTO` na bazie, do której
    program nie potrafi się podłączyć, i tak nie dałby kopii wartej
    zaufania."""
    from eliczydlo.core import backup
    from eliczydlo.uslugi import backup as uslugi_backup

    cfg, conn = _otworz_baze(args)
    kontekst = _kontekst(cfg, "backup zrzut")
    try:
        # `zrob_snapshot` pod spodem odmawia, gdy w config.toml nie ma
        # sekcji [backup] — katalog zrzutów nie ma wartości domyślnej, bo
        # kopia zapisana tam, gdzie właściciel jej nie kazał zapisać, jest
        # gorsza niż jej brak. Ta odmowa mówi wprost, co dopisać do pliku,
        # więc ma dotrzeć jako komunikat, a nie jako traceback.
        try:
            zrzut = uslugi_backup.zrob_kopie(cfg, conn, kontekst=kontekst)
        except BackupError as e:
            print(f"BŁĄD: {e}")
            # Także tutaj: `zrob_kopie` woła retencję na końcu, więc błąd
            # SPRZĄTANIA zostawia za sobą pliki, które już zniknęły
            # Wypisanie ich na tej drodze
            # wyjścia jest jedynym miejscem, w którym właściciel widzi
            # ubytek bez grzebania w `dziennik_zdarzen`.
            for nazwa in uslugi_backup.usuniete_przez_retencje(
                conn, kontekst.command_id
            ):
                print(f"  retencja zdążyła usunąć: {nazwa}")
            return 1
        sciezka = uslugi_backup.katalog_zrzutow_lokalnych(cfg) / zrzut.nazwa_pliku
        print(f"Zrzut bazy: {sciezka}")
        for nazwa in uslugi_backup.usuniete_przez_retencje(conn, kontekst.command_id):
            print(f"  retencja usunęła: {nazwa}")

        if not args.wyslij:
            print(
                "Wysyłka pominięta (dodaj --wyslij, żeby wysłać do celów z config.toml)."
            )
            return 0

        try:
            wyslane = uslugi_backup.wyslij(cfg, conn, sciezka, kontekst=kontekst)
        except BackupError as e:
            print(f"BŁĄD wysyłki backupu: {e}")
            return 1
    finally:
        conn.close()

    for cel in wyslane:
        print(f"  wysłano: {cel}")
    return 0


def _polecenie_aktualizacja_sprawdz(args: argparse.Namespace) -> int:
    """`aktualizacja sprawdz` — jedno zapytanie do GitHub Releases.

    Połączenie powstaje WYŁĄCZNIE na to polecenie: żadne zadanie nocne
    ani automat nie ma prawa go uruchomić. Kod wyjścia mówi, czy
    sprawdzenie się odbyło, nie czy jest nowa wersja — o nowej wersji
    świadczy wypisany wynik i wiersz `aktualizacja_sprawdz` w
    `dziennik_zdarzen` (reguła 3)."""
    from eliczydlo.uslugi import aktualizacje as uslugi_aktualizacje

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_aktualizacje.sprawdz_i_odnotuj(
            cfg, conn, kontekst=_kontekst(cfg, "aktualizacja sprawdz")
        )
    finally:
        conn.close()

    if wynik.blad is not None:
        print(f"BŁĄD: sprawdzenie się nie powiodło: {wynik.blad}")
        return 1
    print(f"Wersja programu: {wynik.lokalna}")
    print(f"Najnowsze wydanie: {wynik.najnowsza} ({wynik.opublikowana or 'data nieznana'})")
    if wynik.adres:
        print(f"Adres wydania: {wynik.adres}")
    if wynik.jest_nowa:
        print()
        print("Jest nowa wersja. Zanim zainstalujesz, zrób kopię bazy:")
        print(f"  eliczydlo aktualizacja kopia --wersja {wynik.najnowsza}")
    else:
        print("Program jest aktualny.")
    return 0


def _polecenie_aktualizacja_kopia(args: argparse.Namespace) -> int:
    """`aktualizacja kopia` — zrzut bazy przed instalacją nowej wersji.

    Ta sama machina co `backup zrzut` (VACUUM INTO, retencja) plus
    wiersz `aktualizacja_kopia` wiążący zrzut z wersją docelową.
    Idzie przez `uslugi.aktualizacje.kopia_przed_aktualizacja`, więc okno
    woła dokładnie tę samą funkcję (reguła 4)."""
    from eliczydlo.uslugi import aktualizacje as uslugi_aktualizacje
    from eliczydlo.uslugi import backup as uslugi_backup

    cfg, conn = _otworz_baze(args)
    kontekst = _kontekst(cfg, "aktualizacja kopia")
    try:
        try:
            zrzut = uslugi_aktualizacje.kopia_przed_aktualizacja(
                cfg, conn, kontekst=kontekst, wersja_docelowa=args.wersja
            )
        except BackupError as e:
            print(f"BŁĄD: {e}")
            for nazwa in uslugi_backup.usuniete_przez_retencje(
                conn, kontekst.command_id
            ):
                print(f"  retencja zdążyła usunąć: {nazwa}")
            return 1
        sciezka = uslugi_backup.katalog_zrzutow_lokalnych(cfg) / zrzut.nazwa_pliku
        print(f"Kopia przed aktualizacją do {args.wersja}: {sciezka}")
        print(f"SHA-256 zrzutu: {zrzut.sha256}")
        for nazwa in uslugi_backup.usuniete_przez_retencje(conn, kontekst.command_id):
            print(f"  retencja usunęła: {nazwa}")
        print("Możesz uruchomić instalator nowej wersji.")
        return 0
    finally:
        conn.close()


def _polecenie_backup_sprawdz(args: argparse.Namespace) -> int:
    """`backup sprawdz` — próbne odtworzenie zrzutu na czystym katalogu.

    Backup, którego nikt nigdy nie odtworzył, nie jest backupem, tylko
    plikiem o uspokajającej nazwie.

    Idzie przez `uslugi.backup.testuj_odtworzenie` — tę samą funkcję, którą
    woła przycisk „Testuj odtworzenie" w oknie. Dopóki schodziło prosto do
    `core.backup.probne_odtworzenie`, sprawdzenie z konsoli NIE odświeżało
    kafla „ostatnie odtworzenie" w oknie, bo nie zostawiało wpisu w
    dzienniku: ten sam rozjazd GUI/CLI, o którym mówi reguła 4.

    Świeży zrzut (bez `--zrzut`) ląduje w `dane/backup/probne/`, poza pulą
    retencji — dziesięć sprawdzeń pod rząd nie ma prawa wypchnąć z puli
    kopii sprzed tygodnia.

    **To polecenie OTWIERA I MIGRUJE bazę roboczą** (`_otworz_baze` ->
    `db.polacz` + `db.migruj`), zanim w ogóle dotknie zrzutu — potrzebuje
    połączenia na wpis w dzienniku, ta sama droga co w `backup zrzut`
    wyżej. Ma to dwa skutki, które lepiej znać przed użyciem: sprawdzenie
    kopii jest niemożliwe, dopóki bieżąca baza się nie otwiera (a to jest
    dokładnie ta sytuacja, w której człowiek sięga po kopię), i sam bieg
    `backup sprawdz` może PODNIEŚĆ SCHEMAT bazy roboczej do najnowszej
    migracji. Kopię z uszkodzonej instalacji odtwarza się wtedy przez
    `--zrzut` na innej maszynie albo ręcznie."""
    import tempfile
    from pathlib import Path

    from eliczydlo.core import backup
    from eliczydlo.uslugi import backup as uslugi_backup

    zrzut = None
    if args.zrzut:
        zrzut = Path(args.zrzut)
        if not zrzut.exists():
            print(f"BŁĄD: nie ma pliku {zrzut}")
            return 1

    katalog = Path(args.katalog) if args.katalog else Path(tempfile.mkdtemp()) / "probne"

    cfg, conn = _otworz_baze(args)
    try:
        try:
            wynik = uslugi_backup.testuj_odtworzenie(
                cfg, conn, katalog, kontekst=_kontekst(cfg, "backup sprawdz"), zrzut=zrzut
            )
        except BackupError as e:
            print(f"BŁĄD: {e}")
            return 1
    finally:
        conn.close()

    if zrzut is None:
        print(f"Zrobiono świeży zrzut do sprawdzenia: {wynik.sciezka_zrzutu}")
    print(wynik.komunikat)
    return 0 if wynik.udane else 1


def _polecenie_ksef_proby(args: argparse.Namespace) -> int:
    """`ksef proby` — nierozstrzygnięte próby wysyłki faktur do KSeF.
    Każdy taki wiersz blokuje wysyłkę swojej faktury, dopóki ktoś go nie
    zamknie."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)
    proby = uslugi_ksef.otwarte_proby(conn)
    conn.close()

    if not proby:
        print("Brak nierozstrzygniętych prób wysyłki do KSeF.")
        return 0

    print(f"Nierozstrzygnięte próby wysyłki do KSeF: {len(proby)}")
    print(
        "Każda z nich blokuje wysyłkę swojej faktury — program nie wie, czy "
        "tamta wysyłka doszła."
    )
    for p in proby:
        print()
        print(f"  próba id={p['proba_id']}  faktura {p['numer']} (id={p['faktura_id']})")
        print(f"    status faktury: {p['status_faktury']}")
        print(f"    środowisko:     {p['srodowisko']}")
        print(f"    rozpoczęto:     {p['rozpoczeto_ts']}")
        if p["szczegoly"]:
            print(f"    błąd z próby:   {p['szczegoly']}")
        print(f"    zapytaj KSeF:   ksef rozstrzygnij --proba {p['proba_id']}")
    return 0


def _polecenie_ksef_rozstrzygnij(args: argparse.Namespace) -> int:
    """`ksef rozstrzygnij` — zapytanie do KSeF o rzeczywisty stan faktury
    z przerwanej wysyłki."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_ksef.rozstrzygnij_probe(
            cfg, conn, args.proba, kontekst=_kontekst(cfg, "ksef rozstrzygnij próbę")
        )
    except KsefError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    conn.close()

    r = wynik.rozstrzygniecie
    for ostrzezenie in r.ostrzezenia_bezpieczenstwa:
        print(f"  OSTRZEŻENIE (sekrety): {ostrzezenie}")
    if r.wynik == "doszla":
        print(f"Faktura {r.numer} JEST w KSeF — numer {r.nr_ksef}.")
        print(f"  {r.powod}")
        print("  Próba zamknięta, faktura oznaczona jako przyjęta.")
        _wypisz_kolumne3(wynik.kpir, r.nr_ksef)
        _wypisz_wizualizacje(wynik.wizualizacja)
        return 0

    if r.wynik == "nie_doszla":
        print(f"Faktury {r.numer} NIE MA w KSeF.")
        print(f"  {r.powod}")
        print("  Próba zamknięta — fakturę można wysłać ponownie.")
        return 0

    print(f"NIE ROZSTRZYGNIĘTO stanu faktury {r.numer}.")
    print(f"  {r.powod}")
    print(
        "  Nic nie zostało zmienione: próba nadal jest otwarta, a faktura nadal "
        "zablokowana. Tak ma być — zamknięcie jej teraz oznaczałoby zgadywanie."
    )
    print(
        f"  Jeżeli nie możesz czekać: sprawdź fakturę {r.numer} w aplikacji KSeF i "
        f"zapisz stan przez `ksef rozstrzygnij-recznie --proba {r.proba_id} ...`."
    )
    return 2


def _polecenie_ksef_pomin(args: argparse.Namespace) -> int:
    """`ksef pomin` — zapis decyzji „nie księguję tej faktury zakupu".

    Ta sama funkcja usługowa, którą woła przycisk w oknie (reguła 4):
    `uslugi.ksef.pomin_fakture_zakupu`. Wiersz poleceń nie ma tu ani
    jednej reguły własnej — argparse pilnuje, że `--powod` w ogóle padł
    (kod 2), reszta odmów mieszka w usłudze."""
    from eliczydlo.core.plik_wyniku import PlikWynikuError
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)
    # `try/finally` wzorem sąsiednich handlerów: dawniej `conn.close`
    # stało na dwóch drogach wyjścia i na ŻADNEJ trzeciej. Wyjątek spoza
    # poza odmową `ksef.pominiecie_faktury_zakupu` (np. `sqlite3.OperationalError`
    # z migracji) zostawiał otwarte połączenie — na Windowsie plik `.db`
    # trzymany do końca procesu.
    try:
        try:
            eksport = uslugi_ksef.pomin_fakture_zakupu(
                cfg,
                conn,
                args.faktura_id,
                powod=args.powod,
                kontekst=_kontekst(cfg, "ksef pomiń fakturę zakupu"),
            )
        except (KsefError, PlikWynikuError) as e:
            print(f"BŁĄD: {e}")
            return 1
    finally:
        conn.close()

    print(f"Faktura zakupu id={args.faktura_id} POMINIĘTA: {args.powod}")
    print("  Zostaje w bazie jako pobrana; przestaje blokować zamknięcie i wysyłkę.")
    print(f"  Eksport odświeżony: {eksport}")
    print(
        "  Cofnięcie: ksef cofnij-pominiecie --faktura-id "
        f"{args.faktura_id}"
    )
    return 0


def _polecenie_ksef_cofnij_pominiecie(args: argparse.Namespace) -> int:
    """`ksef cofnij-pominiecie` — droga powrotna z `ksef pomin`."""
    from eliczydlo.core.plik_wyniku import PlikWynikuError
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)
    # `try/finally` — powód ten sam co w `_polecenie_ksef_pomin` wyżej.
    try:
        try:
            eksport = uslugi_ksef.cofnij_pominiecie(
                cfg,
                conn,
                args.faktura_id,
                kontekst=_kontekst(cfg, "ksef cofnij pominięcie faktury zakupu"),
            )
        except (KsefError, PlikWynikuError) as e:
            print(f"BŁĄD: {e}")
            return 1
    finally:
        conn.close()

    print(f"Pominięcie faktury zakupu id={args.faktura_id} COFNIĘTE.")
    print("  Faktura znów czeka na zaksięgowanie i znów blokuje zamknięcie miesiąca.")
    print(f"  Eksport odświeżony: {eksport}")
    return 0


def _polecenie_ksef_certyfikat_wniosek(args: argparse.Namespace) -> int:
    """`ksef certyfikat-wniosek` — wniosek o certyfikat KSeF typu
    Authentication albo Offline przez API, z zapisem do katalogu sekretów.

    Celowo nie otwiera bazy: wniosek składa się zwykle przed pierwszą
    księgą, a jego dowodem jest plik w katalogu sekretów, nie wiersz w
    bazie."""
    from eliczydlo.bledy import KsefError, SekretyError
    from eliczydlo.core import config as core_config
    from eliczydlo.ksef import certyfikaty

    cfg = core_config.wczytaj(sciezka_config=args.config)
    srodowisko = args.srodowisko or cfg.ksef_srodowisko_domyslne
    if srodowisko not in certyfikaty.SRODOWISKA_WNIOSKU:
        print(
            "ODMOWA: wniosek o certyfikat KSeF wolno złożyć tylko na "
            f"{', '.join(certyfikaty.SRODOWISKA_WNIOSKU)}; środowisko "
            f"{srodowisko!r} (domyślne z configu: {cfg.ksef_srodowisko_domyslne}) "
            "jest poza tym zakresem — produkcja wymaga osobnej decyzji o "
            "pierwszej autoryzacji."
        )
        return 1
    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        return kod_odmowy
    if args.referencja and args.nazwa:
        print(
            "ODMOWA: --referencja i --nazwa nie idą razem — kontynuacja używa "
            "wniosku już złożonego w KSeF i nie składa nowego."
        )
        return 1
    if not args.referencja and not args.nazwa:
        print("ODMOWA: podaj --nazwa (nowy wniosek) albo --referencja (kontynuacja).")
        return 1

    try:
        wynik = certyfikaty.zloz_i_zapisz(
            cfg,
            srodowisko,
            args.typ,
            args.nazwa or "",
            numer_referencyjny=args.referencja,
        )
    except (KsefError, SekretyError) as e:
        print(f"BŁĄD: {e}")
        return 1

    for ostrzezenie in wynik.ostrzezenia:
        print(f"OSTRZEŻENIE (sekrety): {ostrzezenie}")
    print(f"Certyfikat {wynik.typ} wystawiony i zapisany: {wynik.sciezka_p12}")
    print(f"  nazwa własna:    {wynik.nazwa}")
    print(f"  numer seryjny:   {wynik.numer_seryjny}")
    print(f"  wniosek:         {wynik.numer_referencyjny}")
    print(f"  ważny do:        {wynik.wazne_do.isoformat()}")
    if wynik.typ == "authentication":
        print(
            "  Od tego biegu uwierzytelnienie KSeF (wysyłka, pull, dosyłka) "
            "podpisuje tym certyfikatem."
        )
    else:
        print(
            "  Certyfikat offline nie uwierzytelnia — służy podpisowi KOD II "
            "na fakturach wystawionych w trybie offline24."
        )
    return 0

def _polecenie_ksef_rozstrzygnij_recznie(args: argparse.Namespace) -> int:
    """`ksef rozstrzygnij-recznie` — zapis stanu, który człowiek zastał w
    aplikacji KSeF. To jego decyzja, nie ustalenie programu, i tak trafia
    do dziennika zdarzeń."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_ksef.rozstrzygnij_probe_recznie(
            cfg,
            conn,
            args.proba,
            kontekst=_kontekst(cfg, "ksef rozstrzygnij próbę ręcznie"),
            doszla=args.doszla,
            nr_ksef=args.nr_ksef,
            uzasadnienie=args.uzasadnienie,
            potwierdzono=args.potwierdzam,
        )
    except KsefError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    conn.close()

    r = wynik.rozstrzygniecie
    print(
        f"Zapisano ręczne rozstrzygnięcie próby id={r.proba_id} (faktura {r.numer}): "
        + ("faktura JEST w KSeF." if r.wynik == "doszla" else "faktury NIE MA w KSeF.")
    )
    print(f"  uzasadnienie: {args.uzasadnienie}")
    print(
        "  W dzienniku zdarzeń zapisane jako rozstrzygnięcie RĘCZNE "
        "(faktura_proba_rozstrzygnieta_recznie) — odróżnialne od zapytania do KSeF."
    )
    if r.wynik == "doszla":
        print(f"  Faktura oznaczona jako przyjęta, numer KSeF: {r.nr_ksef}")
        _wypisz_kolumne3(wynik.kpir, r.nr_ksef)
        _wypisz_wizualizacje(wynik.wizualizacja)
    else:
        print("  Próba zamknięta — fakturę można wysłać ponownie.")
    return 0


def _polecenie_kpir_remanent_koncowy(args: argparse.Namespace) -> int:
    from decimal import Decimal, InvalidOperation

    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        wartosc = Decimal(args.wartosc)
    except InvalidOperation:
        print(f"BŁĄD: --wartosc {args.wartosc!r} nie jest poprawną liczbą.")
        return 1

    # — patrz `_polecenie_kpir_remanent` wyżej dla pełnego wyjaśnienia
    # trzech stanów. Tu dodatkowo: spisu na 31.12 nie da się sporządzić
    # wstecz, więc brak wyboru między --pozycja i --spis-pusty odmawia
    # zapisu z tym samym powodem co brak samej daty 31.12 wyżej w tej
    # funkcji (patrz `kpir.zamkniecie_roku.zapisz_remanent_koncowy`).
    if not args.pozycja and not args.spis_pusty:
        print(
            "BŁĄD: podaj --pozycja (co najmniej raz) albo --spis-pusty. "
            "Spis na 31.12 nie da się sporządzić wstecz, a remanent bez "
            "żadnego z nich nie jest spisem sporządzonym na tę datę (§ 21 ust. 2 "
            "rozporządzenia DU/2025/1299: spis wymienia towary, nie samą sumę)."
        )
        return 1
    if args.pozycja and args.spis_pusty:
        print(
            "BŁĄD: --pozycja i --spis-pusty razem są sprzecznością — spis "
            "albo wymienia towary, albo stwierdza, że nic nie było do "
            "wymienienia. Podaj jedno z dwóch."
        )
        return 1

    if args.spis_pusty:
        pozycje: list = []
    else:
        try:
            pozycje = _parsuj_pozycje_remanentu(args.pozycja)
        except ValueError as e:
            print(f"BŁĄD: {e}")
            return 1

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "kpir remanent końcowy"),
            rok=args.rok,
            data_spisu=date.fromisoformat(args.data),
            wartosc=wartosc,
            sciezka_dokumentu=args.dokument,
            pozycje=pozycje,
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Remanent końcowy zapisany: remanent id={wynik.remanent_id}, "
        f"rok {args.rok}, wartość {wartosc} zł."
    )
    _wypisz_ciaglosc_remanentow(wynik.ciaglosc)
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_kpir_zamknij_rok(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kpir.zamknij_rok_i_eksportuj(
            cfg, conn, args.rok, kontekst=_kontekst(cfg, "kpir zamknij rok")
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Rok {wynik.rok} zamknięty.")
    print(f"  remanent początkowy: {wynik.remanent_poczatkowy} zł")
    print(f"  remanent końcowy:    {wynik.remanent_koncowy} zł")
    print(f"  dochód roczny:       {wynik.dochod_roczny} zł")
    print(f"  suma kontrolna:      {wynik.suma_kontrolna}")
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_kpir_eksportuj_srodki_trwale(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    plik = uslugi_kpir.eksportuj_srodki_trwale(cfg, conn)
    if plik is None:
        print("Brak środków trwałych w bazie — nic do wyeksportowania.")
    else:
        _wypisz_eksport([plik])
    conn.close()
    return 0


def _polecenie_kpir_eksportuj_remanenty(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    plik = uslugi_kpir.eksportuj_remanenty(cfg, conn)
    if plik is None:
        print("Brak remanentów w bazie — nic do wyeksportowania.")
    else:
        _wypisz_eksport([plik])
    conn.close()
    return 0


def _polecenie_kpir_eksportuj_zamkniecia(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    plik = uslugi_kpir.eksportuj_zamkniecia(cfg, conn)
    if plik is None:
        print("Brak zamknięć miesięcy w bazie — nic do wyeksportowania.")
    else:
        _wypisz_eksport([plik])
    conn.close()
    return 0


def _polecenie_dzialalnosc_zakonczenie(args: argparse.Namespace) -> int:
    """`dzialalnosc zakonczenie --data`: zapis w dzienniku i blok do wklejenia do config.toml."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie

    try:
        data = date.fromisoformat(args.data)
    except ValueError:
        print(f"BŁĄD: --data {args.data!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zakonczenie.zapisz_zakonczenie(
            cfg, conn, data, kontekst=_kontekst(cfg, "dzialalnosc zakonczenie")
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Zakończenie zapisane w dzienniku (id={wynik.dziennik_id}).")
    print("Wklej do config.toml (program pliku nie zmienia sam):")
    print(wynik.do_recznego_wklejenia)
    print("Z tej daty wynika:")
    for zdanie in wynik.konsekwencje:
        print(f"  - {zdanie}")
    conn.close()
    return 0


def _wypisz_pozycje_spisu(cfg, conn, remanent_id: int, opis: str) -> None:
    """Pozycje zapisanego spisu z jego zbiorem. Ten sam odczyt co okno i strona (`klienci.polecenia`),
    więc zbiór pisze się tak samo we wszystkich trzech klientach."""
    from eliczydlo.klienci import polecenia

    for p in polecenia.pobierz_pozycje_remanentu(cfg, conn, remanent_id, kontekst=_kontekst(cfg, opis)):
        print(f"  {p.lp}. {p.nazwa}: {p.wartosc_tekst} zł, zbiór: {p.zbior_tekst}")


def _polecenie_dzialalnosc_spis(args: argparse.Namespace) -> int:
    """`dzialalnosc spis`: spis z natury na dzień zakończenia, każda pozycja z
    stawką VAT (art. 14 ust. 5 ustawy o VAT). Ta sama funkcja co okno i strona."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zakonczenie.zapisz_spis_zakonczenia(
            cfg,
            conn,
            tuple(args.pozycja or ()),
            kontekst=_kontekst(cfg, "dzialalnosc spis"),
            spis_pusty=args.spis_pusty,
        )
    except (BladProgramuError, ValueError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Spis z natury na {wynik.dzien.isoformat()} zapisany: wartość "
        f"{formatuj_kwote(wynik.wartosc)} zł, podatek należny VAT {formatuj_kwote(wynik.podatek_vat)} zł."
    )
    _wypisz_pozycje_spisu(cfg, conn, wynik.remanent_id, "dzialalnosc spis: odczyt pozycji")
    conn.close()
    return 0


def _polecenie_dzialalnosc_stan(args: argparse.Namespace) -> int:
    """`dzialalnosc stan`: odczyt daty zakończenia z configu i jej skutków; nic nie zapisuje."""
    from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie

    cfg, conn = _otworz_baze(args)
    stan = uslugi_zakonczenie.stan_zakonczenia(cfg)
    conn.close()
    if stan.data_zakonczenia is None:
        print("Działalność trwa: w configu nie ma data_zakonczenia.")
        return 0
    print(f"Działalność kończy się {stan.data_zakonczenia.isoformat()}. Z tej daty wynika:")
    for zdanie in stan.konsekwencje:
        print(f"  - {zdanie}")
    return 0


def _polecenie_dzialalnosc_wykaz(args: argparse.Namespace) -> int:
    """`dzialalnosc wykaz`: wykaz składników majątku na dzień zakończenia, średnik CSV."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie

    cfg, conn = _otworz_baze(args)
    try:
        wiersze = uslugi_zakonczenie.wykaz_skladnikow(cfg, conn)
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print("lp;nazwa;data_nabycia;wydatki;wartosc_poczatkowa;metoda_amortyzacji;suma_odpisow")
    for w in wiersze:
        print(
            f"{w.lp};{w.nazwa};{w.data_nabycia.isoformat()};{w.wydatki};"
            f"{w.wartosc_poczatkowa};{w.metoda_amortyzacji};{w.suma_odpisow}"
        )
    conn.close()
    return 0


def _polecenie_przeksztalcenie(args: argparse.Namespace) -> int:
    """`przeksztalcenie zapisz|stan|spis|wykaz`: te same funkcje co okno i strona
    (`uslugi.przeksztalcenie`). Wpis działa w obu bazach; spis i wykaz tylko w bazie JDG."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import przeksztalcenie as uslugi_przeksztalcenie

    polecenie = args.przeksztalcenie_polecenie
    cfg, conn = _otworz_baze(args)
    try:
        if polecenie == "zapisz":
            try:
                data = date.fromisoformat(args.data)
            except ValueError:
                print(f"BŁĄD: --data {args.data!r} nie jest datą w zapisie RRRR-MM-DD.")
                return 1
            wynik = uslugi_przeksztalcenie.zapisz(
                cfg, conn, data, kontekst=_kontekst(cfg, "przeksztalcenie zapisz")
            )
            print(f"Wpis przekształcenia {wynik.data_wpisu.isoformat()} zapisany w dzienniku (id={wynik.dziennik_id}).")
            print("Z tej daty wynika:")
            for zdanie in wynik.konsekwencje:
                print(f"  - {zdanie}")
            return 0
        if polecenie == "stan":
            stan = uslugi_przeksztalcenie.stan(cfg, conn)
            if stan.data_wpisu is None:
                print("Brak wpisu przekształcenia: w bazie nie ma daty wpisu do KRS.")
                return 0
            print(f"Wpis do KRS: {stan.data_wpisu.isoformat()}. Z tej daty wynika:")
            for zdanie in stan.konsekwencje:
                print(f"  - {zdanie}")
            return 0
        if polecenie == "spis":
            wynik_spisu = uslugi_przeksztalcenie.zapisz_spis(
                cfg,
                conn,
                tuple(args.pozycja or ()),
                kontekst=_kontekst(cfg, "przeksztalcenie spis"),
                spis_pusty=args.spis_pusty,
            )
            print(
                f"Spis z natury na {wynik_spisu.dzien.isoformat()} zapisany: wartość "
                f"{formatuj_kwote(wynik_spisu.wartosc)} zł, podatek należny VAT "
                f"{formatuj_kwote(wynik_spisu.podatek_vat)} zł."
            )
            _wypisz_pozycje_spisu(cfg, conn, wynik_spisu.remanent_id, "przeksztalcenie spis: odczyt pozycji")
            return 0
        wiersze = uslugi_przeksztalcenie.wykaz(cfg, conn)
        print("lp;nazwa;data_nabycia;wydatki;wartosc_poczatkowa;metoda_amortyzacji;suma_odpisow")
        for w in wiersze:
            print(
                f"{w.lp};{w.nazwa};{w.data_nabycia.isoformat()};{w.wydatki};"
                f"{w.wartosc_poczatkowa};{w.metoda_amortyzacji};{w.suma_odpisow}"
            )
        return 0
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()


def _polecenie_kpir_wydruk(args: argparse.Namespace) -> int:
    """`kpir wydruk` — PDF księgi KPiR za rok: te same wiersze i sumy co
    `kpir-{rok}.csv` (`uslugi.kpir.drukuj_ksiege`)."""
    from pathlib import Path

    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        plik = uslugi_kpir.drukuj_ksiege(
            cfg, conn, args.rok, Path(args.plik) if args.plik else None
        )
    except OSError as e:
        # Windows: PDF otwarty w przeglądarce nie da się podmienić. Zapis
        # idzie przez plik tymczasowy, więc poprzedni dobry plik został.
        print(
            f"BŁĄD: nie udało się zapisać wydruku KPiR {args.rok}: {e}. "
            "Poprzedni plik (jeśli był) został bez zmian. Zamknij PDF, jeśli "
            "jest otwarty w przeglądarce lub czytniku, i powtórz polecenie."
        )
        return 1
    finally:
        conn.close()
    if plik is None:
        print(f"BŁĄD: księga KPiR za rok {args.rok} nie ma wpisów — nie ma czego wydrukować.")
        return 1
    print(f"Wydruk KPiR {args.rok}: {plik}")
    return 0


def _polecenie_jpk_pkpir(args: argparse.Namespace) -> int:
    from eliczydlo.core import config as core_config
    from eliczydlo.jpk import pkpir as jpk_pkpir
    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = _otworz_baze(args)

    if args.podglad:
        # Podgląd nie zapisuje pliku i nie waliduje wobec XSD — ma
        # odpowiedzieć na jedno pytanie: "czy kwoty roczne się zgadzają",
        # zanim rok zostanie formalnie zamknięty.
        try:
            dane = jpk_pkpir.zbierz(conn, cfg, args.rok)
        except (ValueError, RuntimeError) as e:
            print(f"BŁĄD: {e}")
            conn.close()
            return 1
        print(f"JPK_PKPiR {args.rok} — podgląd (bez zapisu, bez walidacji XSD)")
        print(f"  P_1 (remanent początkowy): {dane.remanent_poczatkowy}")
        print(f"  P_2 (remanent końcowy):    {dane.remanent_koncowy}")
        print(f"  P_3 (koszty razem):        {dane.koszty_razem}")
        print(f"  P_4 (dochód):              {dane.dochod}")
        print(f"  wierszy księgi:            {len(dane.wiersze)}")
        conn.close()
        return 0

    # Przez `uslugi/`, nie prosto do `jpk.pkpir.generuj`. Ten plik idzie
    # na żądanie do urzędu skarbowego, a `jpk.pkpir.generuj` nie dotyka
    # bazy — zapisuje wyłącznie XML na dysk — więc bez tej bramy generacja
    # nie zostawiała ŻADNEGO śladu: ani wiersza, ani wpisu w dzienniku.
    # Okno przestawiono wcześniej; terminal był drugimi drzwiami do tej
    # samej dziury i zamknięcie jednych bez drugich dawało tylko złudzenie
    # kompletnego śladu.
    try:
        wynik = uslugi_jpk.generuj_pkpir(
            cfg,
            conn,
            args.rok,
            kontekst=_kontekst(cfg, f"jpk pkpir generuj za rok {args.rok}"),
        )
    except KonfiguracjaError as e:
        print(f"BŁĄD KONFIGURACJI: {e}")
        conn.close()
        return 1
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"JPK_PKPiR za {wynik.rok} zapisany: {wynik.sciezka_xml}")
    print(f"  P_1 (remanent początkowy): {wynik.dane.remanent_poczatkowy}")
    print(f"  P_2 (remanent końcowy):    {wynik.dane.remanent_koncowy}")
    print(f"  P_3 (koszty razem):        {wynik.dane.koszty_razem}")
    print(f"  P_4 (dochód):              {wynik.dane.dochod}")
    conn.close()
    return 0


def _polecenie_plik_ponow(args: argparse.Namespace) -> int:
    """`plik ponow`: ponawia zapis plików, których wpis w dzienniku jest
    zapisany, a plik na dysku nie wyszedł (zamknięty w Excelu, brak miejsca).
    Bajty leżą w bazie (`plik_oczekujacy`), więc nic nie jest regenerowane."""
    from eliczydlo.core import plik_wyniku

    cfg, conn = _otworz_baze(args)
    try:
        zapisane, bledy = plik_wyniku.ponow_oczekujace(conn)
    finally:
        conn.close()
    if not zapisane and not bledy:
        print("Brak plików czekających na zapis.")
        return 0
    for sciezka in zapisane:
        print(f"Zapisano: {sciezka}")
    for blad in bledy:
        print(f"BŁĄD: {blad}")
    return 1 if bledy else 0


def _polecenie_podatki_pit36l(args: argparse.Namespace) -> int:
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        sciezka_pliku = polecenia.zapisz_wydruk_pit36l(
            cfg, conn, args.rok, kontekst=_kontekst(cfg, f"podatki pit36l {args.rok}")
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(sciezka_pliku.read_text(encoding="utf-8"))
    print(f"Zapisano: {sciezka_pliku}")
    conn.close()
    return 0


# --- XML PIT-36L ---


def _polecenie_podatki_pit36_xml(args: argparse.Namespace) -> int:
    """`podatki pit36-xml --rok RRRR`: zapisuje XML zeznania PIT-36(32) za rok i
    wypisuje, co w nim jest (podatek, dopłata albo nadpłata). Ta sama funkcja co
    w oknie i na stronie; program pliku nie wysyła."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.zeznanie_pit36_xml(cfg, conn, args.rok, dzis=date.today())
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik zeznania NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_podatki.wydruk_zeznania_pit36(wynik))
    return 0


def _polecenie_podatki_pit36_ulgi(args: argparse.Namespace) -> int:
    """`podatki pit36-ulgi dodaj|usun|pokaz --rok RRRR`: ulgi zeznania PIT-36 za rok, których
    program nie zna z księgi (migracja 0218): dzieci do ulgi na dzieci, wpłaty na IKZE,
    darowizny i wydatki na internet. Ta sama funkcja co w oknie i na stronie."""
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.podatki import pit36_ulgi
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        if args.akcja == "pokaz":
            _wypisz_ulgi_pit36(uslugi_podatki.pokaz_ulgi_pit36(cfg, conn, args.rok))
            return 0
        if args.rodzaj is None:
            print("BŁĄD: wymagany --rodzaj (dziecko, ikze, darowizna, internet).")
            return 1
        if args.akcja == "usun":
            uslugi_podatki.usun_ulge_pit36(
                cfg,
                conn,
                args.rok,
                args.rodzaj,
                args.id,
                kontekst=_kontekst(cfg, f"podatki pit36-ulgi usun {args.rodzaj} za {args.rok}"),
            )
            print(f"Usunięto wpis ({args.rodzaj}) za {args.rok}.")
            return 0
        if args.rodzaj == "dziecko":
            dane = {
                "imie": args.imie,
                "nazwisko": args.nazwisko,
                "data_urodzenia": args.data_urodzenia,
                "pesel": args.pesel,
                "miesiace": args.miesiace,
                "odlicza": args.odlicza,
                "samotnie_wychowuje": pit36_ulgi.flaga_z_tekstu(args.samotnie_wychowuje, "samotne wychowywanie dziecka"),
                "ma_orzeczenie": pit36_ulgi.flaga_z_tekstu(args.ma_orzeczenie, "orzeczenie dziecka"),
            }
        elif args.rodzaj == "ikze":
            dane = {"data_wplaty": args.data, "kwota": parsuj_kwote(args.kwota)}
        elif args.rodzaj == "darowizna":
            dane = {
                "rodzaj": args.rodzaj_darowizny,
                "nazwa_obdarowanego": args.nazwa,
                "identyfikator": args.identyfikator,
                "kraj": args.kraj,
                "kwota": parsuj_kwote(args.kwota),
            }
        else:
            dane = {
                "wydatki": parsuj_kwote(args.wydatki),
                "rok_pierwszego_odliczenia": args.rok_pierwszego,
            }
        uslugi_podatki.dodaj_ulge_pit36(
            cfg,
            conn,
            args.rok,
            args.rodzaj,
            kontekst=_kontekst(cfg, f"podatki pit36-ulgi dodaj {args.rodzaj} za {args.rok}"),
            **dane,
        )
        print(f"Zapisano ulgę ({args.rodzaj}) za {args.rok}.")
    except (ValueError, RuntimeError, ArithmeticError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        return 1
    finally:
        conn.close()
    return 0


def _wypisz_ulgi_pit36(ulgi) -> None:
    print(f"Wpisy dzieci do ulgi na dzieci (art. 27f): {len(ulgi.dzieci)}")
    for d in ulgi.dzieci:
        pesel = d.pesel or "bez PESEL"
        print(
            f"  id={d.id} {d.imie} {d.nazwisko}, ur. {d.data_urodzenia.isoformat()}, {pesel}, "
            f"miesięcy {d.miesiace}, odlicza: {d.odlicza}"
        )
    print(f"Wpłaty na IKZE (art. 26 ust. 1 pkt 2b): {len(ulgi.ikze)}")
    for w in ulgi.ikze:
        print(f"  id={w.id} {w.data_wplaty.isoformat()} {w.kwota} zł")
    print(f"Darowizny (art. 26 ust. 1 pkt 9): {len(ulgi.darowizny)}")
    for dar in ulgi.darowizny:
        print(
            f"  id={dar.id} {dar.rodzaj}, {dar.nazwa_obdarowanego}, {dar.identyfikator}, "
            f"{dar.kraj}, {dar.kwota} zł"
        )
    if ulgi.internet is None:
        print("Internet (art. 26 ust. 1 pkt 6a): brak")
    else:
        print(
            f"Internet (art. 26 ust. 1 pkt 6a): wydatki {ulgi.internet.wydatki} zł, "
            f"rok pierwszego odliczenia {ulgi.internet.rok_pierwszego_odliczenia}"
        )


def _polecenie_podatki_pit36_dane(args: argparse.Namespace) -> int:
    """`podatki pit36-dane ustaw|pokaz --rok RRRR`: adres zamieszkania i małżonek
    przy wspólnym rozliczeniu, których program nie zna z księgi (migracja 0120).
    Okno i strona zapisują te dane tymi samymi funkcjami usługi."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        if args.akcja == "pokaz":
            print(uslugi_podatki.opis_dane_pit36(cfg, conn, args.rok))
            return 0
        uslugi_podatki.zapisz_dane_pit36_z_napisow(
            cfg,
            conn,
            args.rok,
            wojewodztwo=args.wojewodztwo or "",
            powiat=args.powiat or "",
            gmina=args.gmina or "",
            miejscowosc=args.miejscowosc or "",
            kod_pocztowy=args.kod_pocztowy or "",
            nr_domu=args.nr_domu or "",
            ulica=args.ulica or "",
            nr_lokalu=args.nr_lokalu or "",
            malzonek_nip=args.malzonek_nip or "",
            malzonek_imie=args.malzonek_imie or "",
            malzonek_nazwisko=args.malzonek_nazwisko or "",
            malzonek_data_urodzenia=args.malzonek_data_urodzenia or "",
            malzonek_przychod=args.malzonek_przychod or "",
            malzonek_koszty=args.malzonek_koszty or "",
            malzonek_zaliczka=args.malzonek_zaliczka or "",
            malzonek_skladki_spoleczne=args.malzonek_skladki_spoleczne or "",
        )
    except (ValueError, RuntimeError, ArithmeticError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Dane zeznania PIT-36 za {args.rok} zapisane.")
    return 0


def _polecenie_podatki_pit36l_xml(args: argparse.Namespace) -> int:
    """`podatki pit36l-xml --rok RRRR`: zapisuje XML zeznania PIT-36L i
    wypisuje wydruk kontrolny (dane podatnika, urząd, adres i każda
    pozycja pliku). Ta sama funkcja i ten sam tekst co w oknie i na
    stronie (`klienci.polecenia.zapisz_xml_pit36l`); program pliku nie
    wysyła."""
    from eliczydlo.uslugi import podatki as uslugi_podatki
    from eliczydlo.uslugi import wydruk_pit36l_xml

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.zeznanie_pit36l_xml(
            cfg,
            conn,
            args.rok,
            dzis=date.today(),
            cel_zlozenia=2 if args.korekta else 1,
            uzasadnienie=args.uzasadnienie,
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik zeznania NIE powstał.")
        return 1
    finally:
        conn.close()
    print(wydruk_pit36l_xml.wydruk_kontrolny(wynik))
    return 0


# --- koniec: ---


# --- DRA w KEDU 5.7 ---


def _polecenie_zus_dra_kedu(args: argparse.Namespace) -> int:
    """`zus dra-kedu --okres RRRR-MM`: zapisuje plik KEDU 5.7 z deklaracją
    ZUS DRA (tylko składka zdrowotna, kod 05 10) i wypisuje kwoty, ścieżkę
    i SHA-256. Ta sama funkcja co w oknie i na stronie (`uslugi.zus
    .dra_kedu`); import do ePłatnika i wysyłkę robi właściciel."""
    from eliczydlo.uslugi import zus as uslugi_zus

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, args.okres, dzis=date.today(), korekta=args.korekta)
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik DRA NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_zus.opis_wyniku(wynik))
    return 0


def _polecenie_zus_zgloszenie(args: argparse.Namespace) -> int:
    """`zus zgloszenie --rodzaj ZUA|ZZA [--umowa ID]`: plik KEDU 5.7 ze zgłoszeniem do ubezpieczeń właściciela
    (bez `--umowa`) albo osoby z umowy z list płac. Ta sama funkcja co w oknie i na stronie
    (`uslugi.zus.zgloszenie_zus`); wysyłkę i wpis w rejestrze robi człowiek."""
    from eliczydlo.uslugi import zus as uslugi_zus

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zus.zgloszenie_zus(
            cfg,
            conn,
            rodzaj=args.rodzaj,
            umowa_id=args.umowa,
            kod_przyczyny="",
            data_wpisu_tekst="",
            organ="",
            data_skladek_tekst="",
            dzis=date.today(),
            kontekst=_kontekst(cfg, f"zus zgloszenie {args.rodzaj}"),
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik zgłoszenia NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_zus.opis_zgloszenia(wynik))
    return 0


def _polecenie_zus_wyrejestrowanie(args: argparse.Namespace) -> int:
    """`zus wyrejestrowanie --przyczyna KOD [--umowa ID]`: plik KEDU 5.7 ZWUA z wyrejestrowaniem z ostatniego dnia
    tytułu z kartoteki. Ta sama funkcja co w oknie i na stronie (`uslugi.zus.zgloszenie_zus`)."""
    from eliczydlo.uslugi import zus as uslugi_zus

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zus.zgloszenie_zus(
            cfg,
            conn,
            rodzaj="ZWUA",
            umowa_id=args.umowa,
            kod_przyczyny=args.przyczyna,
            data_wpisu_tekst="",
            organ="",
            data_skladek_tekst="",
            dzis=date.today(),
            kontekst=_kontekst(cfg, "zus wyrejestrowanie"),
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik ZWUA NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_zus.opis_zgloszenia(wynik))
    return 0


def _polecenie_zus_zgloszenie_wspolnika(args: argparse.Namespace) -> int:
    """`zus zgloszenie-wspolnika --rodzaj ZUA|ZWUA [--przyczyna KOD]`: plik KEDU 5.7 dla wspólnika z kartoteki
    okresów wspólnika. Ta sama funkcja co w oknie i na stronie (`uslugi.zus.zgloszenie_zus`, `wspolnik=True`)."""
    from eliczydlo.uslugi import zus as uslugi_zus

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zus.zgloszenie_zus(
            cfg,
            conn,
            rodzaj=args.rodzaj,
            umowa_id=None,
            kod_przyczyny=args.przyczyna,
            data_wpisu_tekst="",
            organ="",
            data_skladek_tekst="",
            dzis=date.today(),
            kontekst=_kontekst(cfg, f"zus zgloszenie-wspolnika {args.rodzaj}"),
            wspolnik=True,
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik zgłoszenia NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_zus.opis_zgloszenia(wynik))
    return 0


def _polecenie_zus_zgloszenie_platnika(args: argparse.Namespace) -> int:
    """`zus zgloszenie-platnika --data-wpisu --organ --data-skladek`: plik KEDU 5.7 ZPA społki z KRS. Nazwa, NIP i KRS
    z configu, resztę podaje człowiek. Ta sama funkcja co w oknie i na stronie (`uslugi.zus.zgloszenie_zus`)."""
    from eliczydlo.uslugi import zus as uslugi_zus

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zus.zgloszenie_zus(
            cfg,
            conn,
            rodzaj="ZPA",
            umowa_id=None,
            kod_przyczyny="",
            data_wpisu_tekst=args.data_wpisu,
            organ=args.organ,
            data_skladek_tekst=args.data_skladek,
            dzis=date.today(),
            kontekst=_kontekst(cfg, "zus zgloszenie-platnika"),
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik ZPA NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_zus.opis_zgloszenia(wynik))
    return 0


def _polecenie_zus_dra_rca_kedu(args: argparse.Namespace) -> int:
    """`zus dra-rca-kedu --okres RRRR-MM`: plik KEDU 5.7 płatnika z osobami
    zgłoszonymi (ZUSDRA z sumami i ZUSRCA na każdą parę osoba + kod tytułu)
    z zatwierdzonych list płac za wypłaty w okresie. Ta sama funkcja co
    w oknie i na stronie (`uslugi.zus.dra_rca_kedu_platnika`); import do
    ePłatnika i wysyłkę robi właściciel."""
    from eliczydlo.uslugi import zus as uslugi_zus

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zus.dra_rca_kedu_platnika(
            cfg, conn, args.okres, dzis=date.today(), stanowiska_fep_tekst=args.stanowiska_fep or ""
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        print("Plik DRA płatnika NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_zus.opis_wyniku_platnika(wynik))
    return 0


# --- koniec: ---


def _polecenie_zus_dra_rca_kedu_zlozenie(args: argparse.Namespace) -> int:
    """`zus dra-rca-kedu-zlozenie --okres RRRR-MM --zlozono RRRR-MM-DD`: odnotowanie złożenia DRA
    płatnika z osobami zgłoszonymi i ujęcie wynagrodzenia płatnika (V.02) w księgach. Ta sama
    funkcja co w oknie i na stronie (`uslugi.wynagrodzenie_platnika.odnotuj_zlozenie_dra_rca`),
    `--sha256` to skrót z wydruku `zus dra-rca-kedu`: ten sam warunek co w oknie i na stronie."""
    from eliczydlo.uslugi import wynagrodzenie_platnika as uslugi_wynagrodzenie

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_wynagrodzenie.odnotuj_zlozenie_dra_rca(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"zus dra-rca-kedu-zlozenie {args.okres}"),
            okres=args.okres,
            zlozono=args.zlozono,
            identyfikator=args.identyfikator,
            oczekiwany_sha256=args.sha256,
        )
    except (NieprawidloweDaneError, ValueError) as blad:
        print(str(blad), file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(wynik.zdanie)
    return 0


def _polecenie_vat_ue(args: argparse.Namespace) -> int:
    """`vat-ue generuj|zloz|lista|posrednik`: informacja VAT-UE/VAT-UEK za okres.
    Ta sama funkcja co w oknie i na stronie (`klienci.polecenia`). Program
    niczego nie wysyła; składa właściciel, a `zloz` odnotowuje złożenie."""
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import vat_ue as uslugi_vat_ue

    cfg, conn = _otworz_baze(args)
    try:
        if args.vat_ue_polecenie == "generuj":
            wynik = uslugi_vat_ue.generuj(
                cfg,
                conn,
                args.okres,
                args.rodzaj,
                kontekst=_kontekst(cfg, f"vat-ue generuj {args.rodzaj} {args.okres}"),
            )
            print(polecenia.wydruk_kontrolny_vat_ue(wynik))
        elif args.vat_ue_polecenie == "zloz":
            id_wpisu = uslugi_vat_ue.odnotuj(
                conn,
                kontekst=_kontekst(cfg, f"vat-ue zloz {args.okres}"),
                okres=args.okres,
                sha256=args.sha256,
                zlozono=args.zlozono,
                identyfikator=args.identyfikator,
            )
            print(f"Złożenie odnotowane: wpis rejestru złożeń id={id_wpisu}.")
        elif args.vat_ue_polecenie == "lista":
            stan_okresu = uslugi_vat_ue.stan(conn, args.okres)
            for wpis in stan_okresu:
                stan = "złożona" if wpis.zlozono else "nie złożona"
                print(f"{wpis.id}  {wpis.rodzaj}  {stan}  sha256={wpis.sha256}  {wpis.sciezka_xml}")
        elif args.vat_ue_polecenie == "posrednik":
            uslugi_vat_ue.ustaw_posrednika(
                conn,
                kontekst=_kontekst(cfg, f"vat-ue posrednik faktura {args.faktura}"),
                faktura_id=args.faktura,
                posrednik=args.stan == "tak",
            )
            print(f"Faktura id={args.faktura}: pośrednik w procedurze trójstronnej = {args.stan}.")
        else:
            print("BŁĄD: podaj polecenie: generuj, zloz, lista albo posrednik.")
            return 2
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        return 1
    finally:
        conn.close()
    return 0


def _polecenie_oss(args: argparse.Namespace) -> int:
    """`oss stan|zarejestruj|kurs-ebc|deklaracja|zloz`: procedura OSS (art. 130a-130d ustawy o VAT).
    Ta sama funkcja co w oknie i na stronie (`klienci.polecenia`). Program niczego nie wysyła."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        if args.oss_polecenie == "stan":
            na_dzien = args.na_dzien or date.today().isoformat()
            print(polecenia.stan_oss(cfg, conn, na_dzien=na_dzien, kontekst=_kontekst(cfg, f"oss stan {na_dzien}")))
        elif args.oss_polecenie == "zarejestruj":
            polecenia.zarejestruj_oss(
                cfg,
                conn,
                data_rejestracji=args.data,
                kontekst=_kontekst(cfg, f"oss zarejestruj {args.data}"),
            )
            print(f"OSS: rejestracja od {args.data} zapisana.")
        elif args.oss_polecenie == "kurs-ebc":
            polecenia.ustaw_kurs_ebc_oss(
                cfg,
                conn,
                dzien=args.dzien,
                kurs=args.kurs,
                zrodlo=args.zrodlo,
                kontekst=_kontekst(cfg, f"oss kurs-ebc {args.dzien}"),
            )
            print(f"OSS: kurs EBC z {args.dzien} zapisany.")
        elif args.oss_polecenie == "deklaracja":
            print(
                polecenia.wydruk_viu_do(
                    cfg,
                    conn,
                    rok=args.rok,
                    kwartal=args.kwartal,
                    kontekst=_kontekst(cfg, f"oss deklaracja {args.rok}-K{args.kwartal}"),
                )
            )
        elif args.oss_polecenie == "zloz":
            id_wpisu = polecenia.zloz_viu_do(
                cfg,
                conn,
                rok=args.rok,
                kwartal=args.kwartal,
                zlozono=args.zlozono,
                identyfikator=args.identyfikator,
                kontekst=_kontekst(cfg, f"oss zloz {args.rok}-K{args.kwartal}"),
            )
            print(f"Złożenie VIU-DO odnotowane: wpis rejestru złożeń id={id_wpisu}.")
        elif args.oss_polecenie == "ioss-stan":
            na_dzien = args.na_dzien or date.today().isoformat()
            print(polecenia.stan_ioss(cfg, conn, na_dzien=na_dzien, kontekst=_kontekst(cfg, f"oss ioss-stan {na_dzien}")))
        elif args.oss_polecenie == "ioss-zgloszenie":
            polecenia.zarejestruj_ioss(
                cfg,
                conn,
                numer_im=args.numer_im,
                data_zgloszenia=args.data,
                posrednik_numer_im=args.posrednik,
                kontekst=_kontekst(cfg, f"oss ioss-zgloszenie {args.data}"),
            )
            print(f"IOSS: zgłoszenie z numerem IM {args.numer_im.strip().upper()} od {args.data} zapisane.")
        elif args.oss_polecenie == "ioss-deklaracja":
            print(
                polecenia.wydruk_ioss(
                    cfg,
                    conn,
                    rok=args.rok,
                    miesiac=args.miesiac,
                    kontekst=_kontekst(cfg, f"oss ioss-deklaracja {args.rok}-{args.miesiac:02d}"),
                )
            )
        elif args.oss_polecenie == "ioss-zloz":
            id_wpisu = polecenia.zloz_ioss(
                cfg,
                conn,
                rok=args.rok,
                miesiac=args.miesiac,
                zlozono=args.zlozono,
                identyfikator=args.identyfikator,
                kontekst=_kontekst(cfg, f"oss ioss-zloz {args.rok}-{args.miesiac:02d}"),
            )
            print(f"Złożenie VIOSS-DO odnotowane: wpis rejestru złożeń id={id_wpisu}.")
        elif args.oss_polecenie == "ioss-zestawienie-dodaj":
            id_wpisu = polecenia.zapisz_zestawienie_ioss(
                cfg,
                conn,
                rok=args.rok,
                miesiac=args.miesiac,
                kraj=args.kraj,
                stawka_panstwa=args.stawka,
                netto=args.netto,
                waluta=args.waluta,
                kurs_pln=args.kurs,
                kontekst=_kontekst(cfg, f"oss ioss-zestawienie-dodaj {args.rok}-{args.miesiac:02d}"),
            )
            print(f"Zestawienie IOSS: wpis nr {id_wpisu} za {args.miesiac:02d}.{args.rok} zapisany.")
        elif args.oss_polecenie == "ioss-zestawienie-lista":
            print(
                polecenia.lista_zestawienia_ioss(
                    cfg,
                    conn,
                    rok=args.rok,
                    miesiac=args.miesiac,
                    kontekst=_kontekst(cfg, f"oss ioss-zestawienie-lista {args.rok}-{args.miesiac:02d}"),
                )
            )
        elif args.oss_polecenie == "ioss-zestawienie-usun":
            polecenia.usun_zestawienie_ioss(
                cfg, conn, id_wpisu=args.id, kontekst=_kontekst(cfg, f"oss ioss-zestawienie-usun {args.id}")
            )
            print(f"Zestawienie IOSS: wpis nr {args.id} usunięty.")
        elif args.oss_polecenie == "ioss-brak-sprzedazy":
            polecenia.potwierdz_brak_sprzedazy_ioss(
                cfg,
                conn,
                rok=args.rok,
                miesiac=args.miesiac,
                potwierdzono=args.potwierdzono,
                kontekst=_kontekst(cfg, f"oss ioss-brak-sprzedazy {args.rok}-{args.miesiac:02d}"),
            )
            print(f"Brak sprzedaży IOSS za {args.miesiac:02d}.{args.rok} potwierdzony {args.potwierdzono}.")
        elif args.oss_polecenie == "ioss-brak-sprzedazy-cofnij":
            polecenia.cofnij_brak_sprzedazy_ioss(
                cfg,
                conn,
                rok=args.rok,
                miesiac=args.miesiac,
                kontekst=_kontekst(cfg, f"oss ioss-brak-sprzedazy-cofnij {args.rok}-{args.miesiac:02d}"),
            )
            print(f"Potwierdzenie braku sprzedaży IOSS za {args.miesiac:02d}.{args.rok} cofnięte.")
        elif args.oss_polecenie == "ioss-ewidencja":
            print(
                polecenia.ewidencja_ioss(
                    cfg, conn, rok=args.rok, kontekst=_kontekst(cfg, f"oss ioss-ewidencja {args.rok}")
                )
            )
        else:
            print(
                "BŁĄD: podaj polecenie: stan, zarejestruj, kurs-ebc, deklaracja, zloz, "
                "ioss-stan, ioss-zgloszenie, ioss-deklaracja, ioss-zloz, ioss-ewidencja, ioss-zestawienie-dodaj, "
                "ioss-zestawienie-lista, ioss-zestawienie-usun, ioss-brak-sprzedazy albo ioss-brak-sprzedazy-cofnij."
            )
            return 2
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        for notatka in getattr(e, "__notes__", ()):
            print(f"UWAGA: {notatka}")
        return 1
    finally:
        conn.close()
    return 0


def _polecenie_podatki_pit36(args: argparse.Namespace) -> int:
    """PIT-36 (skala) — odpowiednik `_polecenie_podatki_pit36l` dla
    skali podatkowej: ten sam adapter co okno i strona."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        sciezka_pliku = polecenia.zapisz_wydruk_pit36(
            cfg, conn, args.rok, kontekst=_kontekst(cfg, f"podatki pit36 {args.rok}")
        )
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(sciezka_pliku.read_text(encoding="utf-8"))
    print(f"Zapisano: {sciezka_pliku}")
    conn.close()
    return 0


def _polecenie_podatki_danina(args: argparse.Namespace) -> int:
    """Danina solidarnościowa — ten sam wzorzec co `_polecenie_
    podatki_pit36` wyżej (od razu przez warstwę usług, `uslugi.podatki
    .zapisz_wydruk_danina_solidarnosciowa`) — bez tego wywołania funkcja
    warstwy usług nie miałaby dziś żadnego wołającego (zasada z: nie
    zbudowane-i-przetestowane-a-niewołane)."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        sciezka_pliku = uslugi_podatki.zapisz_wydruk_danina_solidarnosciowa(cfg, conn, args.rok)
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(sciezka_pliku.read_text(encoding="utf-8"))
    print(f"Zapisano: {sciezka_pliku}")
    conn.close()
    return 0


def _polecenie_podatki_skladka_roczna(args: argparse.Namespace) -> int:
    from datetime import date as _date

    from eliczydlo.podatki import skladka_roczna

    cfg, conn = _otworz_baze(args)
    rok_skladkowy = args.rok_skladkowy
    miesiac_startowy = cfg.data_rozpoczecia.strftime("%Y-%m")
    # Dzień liczenia jest jawny, bo rozstrzyga o dwóch rzeczach naraz: czy
    # rok składkowy już się skończył i które miesiące są jeszcze projekcją.
    # Wynik ma dać się odtworzyć „na dzień", a nie tylko na teraz.
    dzis = _date.fromisoformat(args.na_dzien) if args.na_dzien else _date.today()

    try:
        rozliczenie = skladka_roczna.wylicz(
            conn,
            rok_skladkowy=rok_skladkowy,
            miesiac_startowy=miesiac_startowy,
            dzis=dzis,
            wlicz_zbycie_majatku=args.wlicz_zbycie_majatku,
        )
    except PodatkiError as e:
        if e.kod != "podatki.rozliczenie_niemozliwe":
            # Pozostałe odmowy domeny: brak stawek albo reguł, tryb składek
            # miesiąca nierozstrzygnięty (`podatki.skladki_spoleczne.tryb_skladek_w_miesiacu`).
            conn.close()
            print(f"BŁĄD: {e}")
            return 1
        # Odmowa nie kończy rozmowy: tabela składek miesięcznych jest
        # policzalna zawsze, gdy są reguły, stawki i zbieg tytułów, i to
        # ona jest tym, po co się tu przychodzi w trakcie roku. Kod wyjścia
        # zostaje niezerowy, bo rozliczenia rocznego NIE policzono.
        try:
            miesiace = skladka_roczna.skladki_miesieczne(
                conn,
                rok_skladkowy=rok_skladkowy,
                miesiac_startowy=miesiac_startowy,
                dzis=dzis,
            )
        except (ValueError, RuntimeError) as blad:
            conn.close()
            print(f"BŁĄD: {blad}")
            return 1
        conn.close()
        if not miesiace:
            print(f"BŁĄD: {e}")
            return 1
        print(
            skladka_roczna.formatuj_podglad(
                miesiace, rok_skladkowy=rok_skladkowy, powod=str(e)
            )
        )
        return 1
    except (ValueError, RuntimeError) as e:
        conn.close()
        print(f"BŁĄD: {e}")
        return 1

    print(skladka_roczna.formatuj_wydruk(rozliczenie))
    conn.close()
    return 0


def _polecenie_podatki_os_progi(args: argparse.Namespace) -> int:
    """Oś podatków i progów do końca roku — czysty odczyt. Funkcja domenowa
    wołana WPROST (`uslugi.os_podatkow.os_podatkow`), ta sama, którą przez
    adapter `klienci.polecenia.pobierz_os_podatkow` wołają okno i strona;
    wydruk `uslugi.os_podatkow.formatuj` jest konsolowy; okno i strona
    renderują tę samą `DaneOsiPodatkow` przez adapter.
    `--na-dzien` jest jawny, żeby wynik dało się odtworzyć „na dzień"
    (ten sam argument co `skladka-roczna --na-dzien` wyżej)."""
    from datetime import date as _date

    from eliczydlo.uslugi import os_podatkow as uslugi_os_podatkow

    cfg, conn = _otworz_baze(args)
    try:
        dzis = _date.fromisoformat(args.na_dzien) if args.na_dzien else _date.today()
        dane = uslugi_os_podatkow.os_podatkow(cfg, conn, args.rok, dzisiaj=dzis)
    except (ValueError, RuntimeError) as e:
        # Odmowy domeny: spółka (brama toru KPiR), brak zbiegu tytułów,
        # zły format daty. Bez śladu kwoty „na wszelki wypadek".
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(uslugi_os_podatkow.formatuj(dane))
    conn.close()
    return 0


def _wypisz_problem(p: object) -> None:
    """Jedna pozycja listy problemów: `opis` w jednej linii, a pod nim
    `rozwiazanie` (gdy jest) — wcięte, linia po linii.

    `opis` jest jednolinijkowy, bo ekrany wkładają go do komórki tabeli;
    gotowe polecenie do wpisania mieszka w `rozwiazanie`. Konsola nie ma
    komórek, więc pokazuje oba — inaczej ten, kto patrzy na `rozliczenie
    status`, widziałby blokadę bez drogi wyjścia."""
    opis = getattr(p, "opis", "")
    print(f"  {opis}")
    rozwiazanie = getattr(p, "rozwiazanie", "") or ""
    for linia in rozwiazanie.splitlines():
        if linia.strip():
            print(f"      {linia.strip()}")


def _polecenie_rozliczenie_status(args: argparse.Namespace) -> int:
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg, conn = _otworz_baze(args)
    try:
        ksiegi_handlowe = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    except KonfiguracjaError as e:
        return _odmowa_po_otwarciu_bazy(conn, e)
    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, args.okres)
    blokujace_zamkniecie = [p for p in stan.problemy if p.blokuje_zamkniecie]
    blokujace_wysylke = [p for p in stan.problemy if p.blokuje_wysylke]

    print(f"Stan rozliczenia miesiąca {args.okres}")
    print(f"Blokują zamknięcie miesiąca ({len(blokujace_zamkniecie)})")
    for p in blokujace_zamkniecie:
        _wypisz_problem(p)
    print(f"Blokują wysyłkę deklaracji ({len(blokujace_wysylke)})")
    for p in blokujace_wysylke:
        _wypisz_problem(p)

    # Faktury zakupu POMINIĘTE (migracja 0039).
    # Blokadą nie są i być nie mają — ale cichy, czysty miesiąc bez ani
    # jednego zdania o nich byłby ukryciem decyzji przed tym, kto ją
    # podjął. Blok osobny, nie wtopiony w listy blokad wyżej: pomieszanie
    # „to cię zatrzymuje" z „to już postanowiłeś" zamazuje jedyną
    # różnicę, która się tu liczy.
    pominiete = [p for p in stan.problemy if p.kod == "zakup_pominiety"]
    if pominiete:
        print(f"Pominięte (nieblokujące): {len(pominiete)}")
        for p in pominiete:
            _wypisz_problem(p)

    # Siedem kroków, nie tylko dwie listy blokad. Do wydruk
    # pokazywał wyłącznie problemy — czyli to, co NIE działa — a pasek
    # kroków, który rysuje okno, nie miał odpowiednika w terminalu. To był
    # rozjazd GUI/CLI w rozumieniu reguły twardej 4: obie drogi wołają tę
    # samą `stan_miesiaca`, więc obie mają pokazać ten sam stan procesu.
    print("Kroki procesu:")
    for krok in stan.kroki:
        print(f"  {krok.numer}. {krok.nazwa}: {krok.status}")
        if krok.powod_blokady:
            print(f"      {krok.powod_blokady}")

    # Kwoty kroku 4 liczone WYŁĄCZNIE wtedy, gdy krok 4 nie jest
    # zablokowany: powód blokady wypisał już pasek kroków wyżej, a
    # `wyliczenia_miesiaca` wołane mimo blokady podniosłoby wyjątek
    # zamiast powiedzieć to samo drugi raz. Odmowa `podatki.brak_stawek_
    # dla_roku` łapana jest MIMO tego warunku, z tego samego powodu, dla którego
    # łapie go `uslugi.rozliczenie._kwoty_zamkniecia`: predykat pyta o rok
    # okresu, a wyliczenie narastające sięga też innych miesięcy.
    if stan.kroki[3].status != "Zablokowane":
        try:
            wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, args.okres)
        except PodatkiError as e:
            if e.kod != "podatki.brak_stawek_dla_roku":
                raise
            print(f"Wyliczenia (krok 4) niepoliczalne: {e}")
        else:
            print("Wyliczenia (krok 4):")
            for pozycja in wyliczenia.pozycje:
                print(f"  {pozycja.nazwa}: {pozycja.kwota_tekst}")
                if pozycja.zastrzezenie:
                    print(f"      {pozycja.zastrzezenie}")
            # Zdania „nie dotyczy": karta z
            # kwotą znika, a na jej miejsce wchodzi zdanie z podstawą
            # prawną. Puste miejsce byłoby gorsze — właściciel nie
            # odróżniłby „nie dotyczy" od „program tego jeszcze nie liczy".
            for zdanie in wyliczenia.nie_dotyczy:
                print(f"  {zdanie}")
            print(f"  Razem: {wyliczenia.razem_tekst}")

    # Społka miesiąca nie ZAMYKA — domyka go miękko, a
    # pieczętuje OKRES OBROTOWY. Napis „można zamknąć miesiąc" obiecywałby
    # jej czynność, której w jej torze nie ma — a wybrać słowo umie tylko
    # ten, kto zna formę prawną, czyli dyspozytor, nie model widoku.
    czynnosc = "domknąć" if ksiegi_handlowe else "zamknąć"
    print(f"Można {czynnosc} miesiąc: {'TAK' if stan.mozna_zamknac else 'NIE'}")

    conn.close()
    return 0 if stan.mozna_zamknac else 1


def _polecenie_rozliczenie_domknij(args: argparse.Namespace) -> int:
    """Miękkie domknięcie miesiąca ksiąg rachunkowych.

    Kod wyjścia 0 znaczy „ślad powstał", a nie „miesiąc zapieczętowany":
    pieczęć stawia dopiero `ksiegi zamknij --okres N` i obejmuje CAŁY
    okres obrotowy. Wydruk mówi to wprost, żeby kod 0 nie został wzięty
    za coś, czym nie jest."""
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg, conn = _otworz_baze(args)
    try:
        obchodzone = uslugi_rozliczenie.domknij_miesiac(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, "rozliczenie domknij miesiąc"),
            mimo_ostrzezen=args.mimo_ostrzezen,
            uzasadnienie=args.uzasadnienie,
        )
    except (
        KonfiguracjaError,
        RozliczenieError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Miesiąc {args.okres} domknięty miękko — w dzienniku zdarzeń "
        f"powstał wpis `{uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA}`."
    )
    print(
        "To NIE jest pieczęć: dopisanie dekretu do tego miesiąca nadal jest "
        "możliwe, a księgi za okres obrotowy zamyka `ksiegi zamknij --okres N`."
    )
    if obchodzone:
        print(f"Domknięto WBREW {len(obchodzone)} blokadom obchodzalnym:")
        for problem in obchodzone:
            _wypisz_problem(problem)
    conn.close()
    return 0


def _polecenie_rozliczenie_skrzynka(args: argparse.Namespace) -> int:
    """`rozliczenie skrzynka` — czysty odczyt listy „Zadania".

    Woła DOKŁADNIE tę funkcję, którą woła ekran Skrzynki pracy
    (`uslugi.skrzynka.skrzynka_pracy`), i nie liczy niczego sama —
    reguła twarda 4. Do tej zmiany usługa nie miała ani jednego
    wołającego spoza okna i pytest, więc kryterium odbioru 
    („`rozliczenie skrzynka --na-dzien …` > plik, `grep -c`") było
    niewykonalne: dowodem był napis składany przez test, a nie wyjście
    programu.

    NIC nie mutuje — ani bazy, ani plików. `bledy_zrodel` wypisywane są
    ZAWSZE, gdy są: skrzynka, która po awarii jednego źródła wygląda na
    pustą, kłamałaby o spokojnym dniu."""
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    cfg, conn = _otworz_baze(args)
    dzisiaj = None if args.na_dzien is None else date.fromisoformat(args.na_dzien)
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    conn.close()

    print(
        f"Skrzynka pracy — okres {skrzynka.okres}, rok {skrzynka.rok}"
        + ("" if dzisiaj is None else f", na dzień {dzisiaj.isoformat()}")
    )
    print(
        "Liczniki: "
        + ", ".join(f"{nazwa} {ile}" for nazwa, ile in skrzynka.liczniki)
    )
    for pozycja in skrzynka.pozycje:
        print()
        print(f"  [{pozycja.waga}] {pozycja.kategoria}: {pozycja.tytul}")
        print(f"    {pozycja.zdanie}")
        if pozycja.termin_tekst:
            print(f"    termin:  {pozycja.termin_tekst}")
        print(f"    źródło:  {pozycja.zrodlo}")
        if pozycja.naprawa:
            print(f"    naprawa: {pozycja.naprawa}")
    if skrzynka.bledy_zrodel:
        print()
        print(f"Źródła, które padły ({len(skrzynka.bledy_zrodel)}):")
        for nazwa, komunikat in skrzynka.bledy_zrodel:
            print(f"  {nazwa}: {komunikat}")
    return 0


def _wypisz_zaleglosci(wynik: Zaleglosci) -> None:
    """Wspólny wydruk zaległości — `rozliczenie zaleglosci` i `rozliczenie
    pulpit` wypisują DOKŁADNIE to samo z tej samej struktury."""
    print(f"Po terminie ({len(wynik.pozycje)}), stan na {wynik.na_dzien.isoformat()}:")
    for z in wynik.pozycje:
        print(f"  {z.obowiazek} za {z.okres}: czego brakuje: {z.czego_brak}, po terminie {z.dni_po_terminie} dni")
        print(f"    {z.zdanie}")
        print(f"    naprawa: {z.naprawa}")
    if wynik.nie_sprawdzono:
        print(f"Nie sprawdzono ({len(wynik.nie_sprawdzono)}):")
        for n in wynik.nie_sprawdzono:
            print(f"  {n.okres}: {n.powod}")


def _polecenie_rozliczenie_zaleglosci(args: argparse.Namespace) -> int:
    """`rozliczenie zaleglosci` — czysty odczyt obowiązków po terminie.

    Ta sama funkcja, co karta Pulpitu i źródło „Zaległości” Skrzynki
    (`uslugi.zaleglosci.zaleglosci`, reguła twarda 4); nic nie mutuje."""
    from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci

    try:
        dzisiaj = None if args.na_dzien is None else date.fromisoformat(args.na_dzien)
    except ValueError:
        print(
            f"Niepoprawna data w --na-dzien: {args.na_dzien!r} (oczekiwany format RRRR-MM-DD).",
            file=sys.stderr,
        )
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj)
    finally:
        conn.close()
    _wypisz_zaleglosci(wynik)
    return 0


def _polecenie_rozliczenie_pulpit(args: argparse.Namespace) -> int:
    """`rozliczenie pulpit --rok` — czysty odczyt kart Pulpitu.

    Ta sama funkcja, co ekran Pulpitu (`uslugi.pulpit.dane_pulpitu`), z
    tego samego powodu co wyżej: kryterium odbioru mówiło
    „`rozliczenie pulpit --rok 2026` > plik", a polecenia nie było.

    `rodzaj_ksiegi` rozstrzyga tylko o NAPISIE nagłówka listy miesięcy
    („wpisy" kontra „dekrety") — dokładnie tak, jak w oknie
    (`gui/screens/pulpit.py`); liczba miesięcy przychodzi policzona z
    usługi, a nie z filtra w tej funkcji."""
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
    from eliczydlo.uslugi import pulpit as uslugi_pulpit

    cfg, conn = _otworz_baze(args)
    dane = uslugi_pulpit.dane_pulpitu(cfg, conn, args.rok)
    conn.close()

    print(f"Pulpit — rok {dane.rok} ({dane.rodzaj_ksiegi})")
    print(f"Terminy ({len(dane.terminy)}):")
    for termin in dane.terminy:
        przesuniety = (
            ""
            if termin.data == termin.data_ustawowa
            else f" (termin ustawowy {termin.data_ustawowa.isoformat()})"
        )
        # `opis` bywa wielolinijkowy (terminy roczne dopisują zdanie o
        # `zlozenia dodaj`). Bez wcięcia dalsze linie zaczynałyby się w
        # kolumnie 0 i czytałyby się jak kolejny nagłówek sekcji.
        pierwsza, *dalsze = termin.opis.splitlines() or [""]
        print(f"  {termin.data.isoformat()}  {pierwsza}{przesuniety}")
        for linia in dalsze:
            if linia.strip():
                print(f"                {linia.strip()}")
    # Powód niepełnej listy terminów (spółka bez okresu obrotowego albo
    # bez kartoteki CIT) — okno pokazuje go pigułką pod kartą terminów,
    # więc terminal też ma go wypisać (reguła twarda 4), inaczej pusta
    # lista wygląda jak „nic nie czeka".
    if dane.terminy_uwaga:
        print(f"  Uwaga: {dane.terminy_uwaga}")
    if dane.zaleglosci is not None:
        _wypisz_zaleglosci(dane.zaleglosci)

    naglowek_bez_wpisow = (
        "Miesiące bez dekretów"
        if dane.rodzaj_ksiegi == uslugi_ksiegi_dokumenty.RODZAJ_KSIEGI_DEKRETOWANEJ
        else "Miesiące bez wpisów"
    )
    print(f"{naglowek_bez_wpisow} ({len(dane.miesiace_bez_wpisow)}):")
    for miesiac in dane.miesiace_bez_wpisow:
        print(f"  {miesiac}")

    print(f"Do uzupełnienia w config.toml ({len(dane.blokady)}):")
    for blokada in dane.blokady:
        print(f"  {blokada}")

    if dane.automat_pobierania:
        print(f"Automat pobierania KSeF: {dane.automat_pobierania}")
    return 0


def _polecenie_rozliczenie_kalendarz(args: argparse.Namespace) -> int:
    """`rozliczenie kalendarz --od RRRR-MM-DD --do RRRR-MM-DD`: zapisuje
    plik iCalendar (.ics) z terminami podmiotu za okres i wypisuje liczbę
    wydarzeń, ścieżkę oraz SHA-256. Ta sama funkcja i ten sam tekst co w
    oknie i na stronie (`klienci.polecenia.zapisz_kalendarz`); program
    niczego nie wysyła, plik importuje się do kalendarza właściciela.
    Odmowa (zły napis daty, `od` po `do`) kończy polecenie kodem 1 i
    pliku nie zostawia."""
    from eliczydlo.uslugi import kalendarz as uslugi_kalendarz

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kalendarz.zapisz_kalendarz(
            cfg,
            conn,
            args.od,
            args.do,
            kontekst=_kontekst(cfg, f"rozliczenie kalendarz od {args.od} do {args.do}"),
        )
    except ValueError as blad:
        print(f"BŁĄD: {blad}")
        print("Plik NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_kalendarz.opis_wyniku(wynik))
    return 0


def _polecenie_bank_import(args: argparse.Namespace) -> int:
    from pathlib import Path

    from eliczydlo.klienci import polecenia as klienci_polecenia

    sciezka_pliku = Path(args.plik)
    if not sciezka_pliku.is_file():
        print(f"BŁĄD: plik {sciezka_pliku} nie istnieje.")
        return 1

    cfg, conn = _otworz_baze(args)
    # Jedno polecenie, jedna koperta — mimo dwóch gałęzi formatu wyciągu.
    kontekst = _kontekst(
        cfg,
        "bank import MT940"
        if args.bank_polecenie == "import-mt940"
        else "bank import CSV",
    )
    try:
        if args.bank_polecenie == "import-mt940":
            wynik = klienci_polecenia.importuj_mt940_wyciagu(cfg, conn, sciezka_pliku, kontekst=kontekst)
        else:
            wynik = klienci_polecenia.importuj_csv_wyciagu(
                cfg,
                conn,
                sciezka_pliku,
                kontekst=kontekst,
                rachunek_wlasny=args.rachunek,
            )
    except (ValueError, RuntimeError) as e:
        # BankError i NieprawidloweDaneError są podklasami tych dwóch (bledy.py),
        # więc nie wymieniamy ich osobno. Nierozpoznana pozycja wyciągu jest błędem
        # z numerem linii, nie cichym pominięciem — treść wyjątku idzie do użytkownika bez zmian.
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Wyciąg {sciezka_pliku.name}: {wynik.liczba_pozycji} pozycji w pliku.")
    print(f"  zaimportowane:        {len(wynik.zaimportowane)}")
    print(f"  pominięte duplikaty:  {wynik.pominiete_duplikaty}")
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_bank_dopasuj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    wynik = uslugi_bank.dopasuj_i_eksportuj(
        cfg, conn, kontekst=_kontekst(cfg, "bank dopasuj wyciąg do dokumentów")
    )

    print(f"Dopasowane automatycznie: {len(wynik.dopasowane_automatycznie)}")
    print(f"Do ręcznego przejrzenia:  {len(wynik.do_przejrzenia)}")
    for wiersz in wynik.do_przejrzenia:
        if wiersz.kandydat is None:
            powod = "brak propozycji"
        else:
            powod = (
                f"propozycja: {wiersz.kandydat.typ} {wiersz.kandydat.numer} "
                f"(pewność {wiersz.kandydat.pewnosc}) — {wiersz.kandydat.powod}"
            )
        print(f"  poz. {wiersz.pozycja_id}  {wiersz.kwota}  {wiersz.opis}")
        print(f"      {powod}")
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_bank_rozstrzygnij(args: argparse.Namespace) -> int:
    """Rozstrzyga JEDNĄ niepewną pozycję z `bank dopasuj` —
    `bank dopasuj --help` mówił „niepewne zostają do ręcznego przejrzenia",
    a polecenia kończącego to przejrzenie nie było. Dwie czynności, jedna
    komenda: `--faktura-sprzedaz`/`--faktura-zakup` łączy z konkretnym
    kandydatem, `--brak-dopasowania` zapisuje, że żaden nie pasuje (to
    też jest 
    zapisana, żeby pozycja nie wracała do przejrzenia w nieskończoność)."""
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    powod = f"bank rozstrzygnij --pozycja {args.pozycja}"
    try:
        if args.brak_dopasowania:
            uslugi_bank.oznacz_bez_dopasowania(conn, args.pozycja, kontekst=_kontekst(cfg, powod))
            print(f"Pozycja {args.pozycja}: zapisano rozstrzygnięcie „brak dopasowania”.")
            conn.close()
            return 0

        typ = "sprzedaz" if args.faktura_sprzedaz is not None else "zakup"
        faktura_id = args.faktura_sprzedaz if args.faktura_sprzedaz is not None else args.faktura_zakup
        pliki = uslugi_bank.zatwierdz_dopasowanie(
            cfg,
            conn,
            args.pozycja,
            faktura_id=faktura_id,
            typ=typ,
            kontekst=_kontekst(cfg, powod),
            kurs_platnosci=None if args.kurs is None else parsuj_kwote(args.kurs),
            zaplata_mpp=None if args.mpp is None else args.mpp == "tak",
            kwota_waluty=None if args.kwota_waluty is None else parsuj_kwote(args.kwota_waluty),
        )
    except (BankError, KpirError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Pozycja {args.pozycja}: dopasowana ręcznie do faktury {typ} id={faktura_id}.")
    if typ == "zakup":
        from eliczydlo.bank import dopasowanie as bank_dopasowanie

        uwagi = bank_dopasowanie.uwagi_zakupu_przy_rozstrzygnieciu(conn, args.pozycja, faktura_id)
        if uwagi:
            print(uwagi)
    _wypisz_eksport(pliki)
    conn.close()
    return 0


def _polecenie_bank_eksportuj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    pliki = uslugi_bank.eksportuj_wyciagi(cfg, conn)
    if not pliki:
        print("Brak pozycji wyciągów w bazie — nic do wyeksportowania.")
    _wypisz_eksport(pliki)
    conn.close()
    return 0


def _polecenie_rejestr_vat_eksportuj_sprzedaz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat

    cfg, conn = _otworz_baze(args)
    pliki = uslugi_rejestr_vat.eksportuj_sprzedaz(cfg, conn)
    if not pliki:
        print("Brak pozycji w rejestrze VAT sprzedaży — nic do wyeksportowania.")
    _wypisz_eksport(pliki)
    conn.close()
    return 0


def _polecenie_rejestr_vat_eksportuj_zakup(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat

    cfg, conn = _otworz_baze(args)
    pliki = uslugi_rejestr_vat.eksportuj_zakup(cfg, conn)
    if not pliki:
        print("Brak pozycji w rejestrze VAT zakupu — nic do wyeksportowania.")
    _wypisz_eksport(pliki)
    conn.close()
    return 0


def _polecenie_rejestr_vat_dokument_wewnetrzny_anuluj(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat

    cfg, conn = _otworz_baze(args)
    try:
        komunikat = uslugi_rejestr_vat.anuluj_dokument_wewnetrzny(
            conn,
            kontekst=_kontekst(cfg, "rejestr-vat dokument-wewnetrzny-anuluj"),
            dowod=args.dowod,
            powod=args.powod,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(komunikat)
    conn.close()
    return 0


def _polecenie_rejestr_vat_dokument_wewnetrzny(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
    from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_rejestr_vat.zapisz_dokument_wewnetrzny(
            conn,
            kontekst=_kontekst(cfg, "rejestr-vat dokument-wewnetrzny"),
            rodzaj=args.rodzaj,
            data_zdarzenia=args.data,
            nazwa_odbiorcy=args.odbiorca,
            wartosc=args.wartosc,
            stawka=args.stawka,
            ilosc=args.ilosc,
            odliczenie=args.odliczenie,
            ewidencja=args.ewidencja,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(wynik.opis)
    if wynik.kwoty:
        pola = ", ".join(f"{k.upper()} {v}" for k, v in wynik.kwoty.items())
        print(f"  {pola} (rejestr_vat_wewnetrzny id={wynik.rejestr_id})")
    conn.close()
    return 0


def _polecenie_rejestr_vat_nabycie_wnt(args: argparse.Namespace) -> int:
    """`rejestr-vat nabycie-wnt`: WNT z faktury dostawcy z UE. Ta sama funkcja co
    okno i strona (`uslugi.towary_ue`)."""
    from eliczydlo.uslugi import towary_ue as uslugi_towary_ue

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_towary_ue.zapisz_wnt(
            conn,
            kontekst=_kontekst(cfg, f"rejestr-vat nabycie-wnt {args.dowod}"),
            dowod=args.dowod,
            nazwa_dostawcy=args.dostawca,
            kraj_dostawcy=args.kraj,
            nr_vat_dostawcy=args.nr_vat,
            data_dostawy=args.data_dostawy,
            data_wystawienia=args.data_wystawienia,
            waluta=args.waluta,
            kwota=args.kwota,
            stawka_vat=args.stawka,
            odliczenie=args.odliczenie,
            kurs=args.kurs,
            tabela_nbp=args.tabela,
        )
        print(
            f"WNT zapisany: id={wynik.id}, okres {wynik.okres}, podstawa {wynik.netto_pln} zł "
            f"(K_23, K_42), VAT {wynik.podatek_pln} zł (K_24), {wynik.opis_odliczenia}."
        )
    finally:
        conn.close()
    return 0


def _polecenie_rejestr_vat_nabycie_import(args: argparse.Namespace) -> int:
    """`rejestr-vat nabycie-import`: import towarów z art. 33a. Ta sama funkcja co
    okno i strona (`uslugi.towary_ue`)."""
    from eliczydlo.uslugi import towary_ue as uslugi_towary_ue

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_towary_ue.zapisz_import(
            conn,
            kontekst=_kontekst(cfg, f"rejestr-vat nabycie-import {args.dowod}"),
            dowod=args.dowod,
            nazwa_dostawcy=args.dostawca,
            data_dopuszczenia=args.data_dopuszczenia,
            waluta=args.waluta,
            kwota=args.kwota,
            stawka_vat=args.stawka,
            odliczenie=args.odliczenie,
            kurs=args.kurs,
            tabela_nbp=args.tabela,
        )
        print(
            f"Import zapisany: id={wynik.id}, okres {wynik.okres}, podstawa {wynik.netto_pln} zł "
            f"(K_25, K_42), VAT {wynik.podatek_pln} zł (K_26), {wynik.opis_odliczenia}."
        )
    finally:
        conn.close()
    return 0


def _polecenie_rejestr_vat_nabycie_odliczenie(args: argparse.Namespace) -> int:
    """`rejestr-vat nabycie-odliczenie`: prawo do odliczenia dla nabycia z UE zapisanego bez niego.
    Ta sama funkcja co okno i strona (`uslugi.towary_ue`)."""
    from eliczydlo.uslugi import towary_ue as uslugi_towary_ue

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_towary_ue.ustaw_odliczenie(
            conn,
            kontekst=_kontekst(cfg, f"rejestr-vat nabycie-odliczenie {args.id}"),
            nabycie_id=args.id,
            odliczenie=args.odliczenie,
        )
        print(f"Prawo do odliczenia zapisane dla nabycia id={args.id}: {args.odliczenie}.")
    finally:
        conn.close()
    return 0


def _polecenie_rejestr_vat_import_uslug_odliczenie(args: argparse.Namespace) -> int:
    """`rejestr-vat import-uslug-odliczenie`: prawo do odliczenia importu usług z faktury spoza KSeF
    zapisanej bez niego (sprzed migracji 0216). Ta sama funkcja co okno i strona (`uslugi.zakupy_zagraniczne`)."""
    from eliczydlo.uslugi import zakupy_zagraniczne as uslugi_zakupy_zagraniczne

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_zakupy_zagraniczne.ustaw_odliczenie(
            conn,
            kontekst=_kontekst(cfg, f"rejestr-vat import-uslug-odliczenie {args.faktura}"),
            faktura_zakupu_id=args.faktura,
            odliczenie=args.odliczenie,
            rodzaj_zmiany=args.rodzaj.replace("-", "_") if args.rodzaj else None,
            vat_zaksiegowany=args.vat_zaksiegowany,
        )
        print(f"Prawo do odliczenia importu usług zapisane dla faktury zakupu id={args.faktura}: {args.odliczenie}.")
    finally:
        conn.close()
    return 0


def _polecenie_rejestr_vat_dowod_wdt(args: argparse.Namespace) -> int:
    """`rejestr-vat dowod-wdt`: dowód wywozu dla WDT albo eksportu. Ta sama funkcja
    co okno i strona (`uslugi.towary_ue`)."""
    from eliczydlo.uslugi import towary_ue as uslugi_towary_ue

    cfg, conn = _otworz_baze(args)
    try:
        id_dowodu = uslugi_towary_ue.zapisz_dowod(
            conn,
            kontekst=_kontekst(cfg, f"rejestr-vat dowod-wdt faktura {args.faktura}"),
            faktura_sprzedazy_id=args.faktura,
            rodzaj=args.rodzaj,
            data_otrzymania=args.data_otrzymania,
            dokument=args.dokument,
        )
        print(f"Dowód wywozu zapisany: id={id_dowodu} dla faktury id={args.faktura}.")
    finally:
        conn.close()
    return 0


def _polecenie_rejestr_vat_stawka_krajowa(args: argparse.Namespace) -> int:
    """`rejestr-vat stawka-krajowa`: stawka krajowa dla dostawy wykazanej ze stawką krajową.
    Ta sama funkcja co okno i strona (`uslugi.towary_ue`)."""
    from eliczydlo.uslugi import towary_ue as uslugi_towary_ue

    cfg, conn = _otworz_baze(args)
    try:
        if args.stawka is None and not args.pozycja:
            # Bez stawki nic nie zapisujemy: lista pozycji pokazuje, którą stawkę wpisać i przy której pozycji.
            print(uslugi_towary_ue.lista_pozycji_wywozu(conn, faktura_sprzedazy_id=args.faktura))
            print("Nic nie zapisano: wpisz --stawka albo --pozycja ID=STAWKA dla każdej pozycji z listy.")
            return 1
        uslugi_towary_ue.zapisz_stawke_krajowa(
            conn,
            kontekst=_kontekst(cfg, f"rejestr-vat stawka-krajowa faktura {args.faktura}"),
            faktura_sprzedazy_id=args.faktura,
            stawka_vat=args.stawka,
            stawki_pozycji=" ".join(args.pozycja) if args.pozycja else None,
        )
    finally:
        conn.close()
    if args.pozycja:
        print(f"Stawki krajowe zapisane dla pozycji faktury id={args.faktura}.")
    else:
        print(f"Stawka krajowa {args.stawka} zapisana dla faktury id={args.faktura}.")
    return 0


def _polecenie_rejestr_vat_raport_kasy(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_rejestr_vat.zapisz_raport_kasy(
            conn,
            kontekst=_kontekst(cfg, "rejestr-vat raport-kasy"),
            data_raportu=args.data,
            brutto=args.brutto,
            stawka=args.stawka,
            potwierdz_druga_kase=args.potwierdzam_druga_kase,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(wynik.opis)
    conn.close()
    return 0


def _polecenie_rejestr_vat_raport_kasy_usun(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat

    cfg, conn = _otworz_baze(args)
    try:
        numer = uslugi_rejestr_vat.usun_raport_kasy(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "rejestr-vat raport-kasy-usun"),
            dowod=args.numer,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Usunięto raport {numer}. Ślad zostaje w dzienniku zdarzeń.")
    conn.close()
    return 0


def _polecenie_bank_rozrachunki(args: argparse.Namespace) -> int:
    from eliczydlo.bank import rozrachunki

    _cfg, conn = _otworz_baze(args)
    dzien = date.fromisoformat(args.dzien) if args.dzien else date.today()
    raport = rozrachunki.zbuduj_raport(conn, dzien_kontrolny=dzien)
    print(rozrachunki.sformatuj_tekstowo(raport))
    conn.close()
    return 0


def _polecenie_bank_propozycje(args: argparse.Namespace) -> int:
    """`bank propozycje lista` — czysty odczyt propozycji wpisów."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    propozycje = uslugi_bank.propozycje_wpisow(cfg, conn, okres=args.okres)
    if not propozycje:
        print("Brak propozycji: pozycje bez faktury nie pasują do mikrorachunku, rachunku składkowego ani żadnej reguły.")
    for p in propozycje:
        okres = p.okres if p.okres is not None else "nieznany"
        rodzaj_wplaty = p.rodzaj_wplaty if p.rodzaj_wplaty is not None else "do wyboru"
        print(
            f"pozycja #{p.pozycja_id} z {p.data_wplaty} — {p.rodzaj} "
            f"{formatuj_kwote(p.kwota)} zł, okres {okres}, rodzaj wpłaty: {rodzaj_wplaty}"
        )
        print(f"  tytuł: {p.opis}")
        print(f"  uzasadnienie: {p.uzasadnienie}")
    conn.close()
    return 0


def _polecenie_bank_propozycje_zatwierdz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    powod = f"bank propozycje zatwierdz --pozycja {args.pozycja}"
    try:
        wynik = uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            args.pozycja,
            kontekst=_kontekst(cfg, powod),
            okres=args.okres,
            rodzaj_wplaty=args.rodzaj,
            data_wplaty=args.data,
            kwota_zdrowotnej=args.kwota_zdrowotnej,
        )
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    if wynik.wplata_id is not None:
        print(
            f"pozycja #{wynik.pozycja_id}: zatwierdzona — "
            f"{'dowiązano istniejącą wpłatę' if wynik.dowiazana else 'wpłata'} id={wynik.wplata_id} "
            f"({wynik.rodzaj_wplaty}, okres {wynik.okres})."
        )
    else:
        print(f"pozycja #{wynik.pozycja_id}: zapisano klasyfikację „{wynik.rodzaj}”.")
    conn.close()
    return 0


def _polecenie_bank_propozycje_odrzuc(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    powod = f"bank propozycje odrzuc --pozycja {args.pozycja}"
    try:
        uslugi_bank.odrzuc_propozycje(cfg, conn, args.pozycja, kontekst=_kontekst(cfg, powod))
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"pozycja #{args.pozycja}: propozycja odrzucona — cofnąć ją można przez „bank propozycje cofnij”.")
    conn.close()
    return 0


def _polecenie_bank_propozycje_cofnij(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    powod = f"bank propozycje cofnij --pozycja {args.pozycja}"
    try:
        uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, args.pozycja, kontekst=_kontekst(cfg, powod))
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"pozycja #{args.pozycja}: decyzja cofnięta — pozycja wróciła do nierozliczonych.")
    conn.close()
    return 0


def _polecenie_bank_propozycje_decyzje(args: argparse.Namespace) -> int:
    """`bank propozycje decyzje` — czysty odczyt rozstrzygniętych propozycji;
    podaje numery pozycji dla `propozycje cofnij`."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    decyzje = uslugi_bank.decyzje_propozycji(conn, okres=args.okres)
    if not decyzje:
        print("Brak rozstrzygniętych propozycji.")
    for d in decyzje:
        okres = d.okres if d.okres is not None else "nieznany"
        rodzaj_wplaty = d.rodzaj_wplaty if d.rodzaj_wplaty is not None else "brak"
        if d.wplata_id is None:
            wplata = "bez wpłaty"
        elif d.wplata_utworzona:
            wplata = f"wpłata #{d.wplata_id} utworzona"
        else:
            wplata = f"wpłata #{d.wplata_id} dowiązana"
        print(
            f"pozycja #{d.pozycja_id} z {d.data} — {d.decyzja}, {formatuj_kwote(d.kwota)} zł, "
            f"okres {okres}, rodzaj wpłaty: {rodzaj_wplaty}, {wplata}"
        )
        print(f"  tytuł: {d.opis}")
    conn.close()
    return 0


def _polecenie_bank_regula_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    reguly = uslugi_bank.reguly_tytulow(conn)
    if not reguly:
        print("Brak reguł tytułów — dodaj je przez `bank regula dodaj`.")
    for r in reguly:
        stan = "aktywna" if r.aktywna else "nieaktywna"
        print(f"reguła #{r.regula_id} [{stan}] {r.rodzaj} — „{r.wzorzec}” ({r.etykieta})")
    conn.close()
    return 0


def _polecenie_bank_regula_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    try:
        regula_id = uslugi_bank.dodaj_regule(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"bank regula dodaj {args.wzorzec}"),
            wzorzec=args.wzorzec,
            rodzaj=args.rodzaj,
            etykieta=args.etykieta,
        )
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Reguła #{regula_id} dodana.")
    conn.close()
    return 0


def _polecenie_bank_regula_usun(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_bank.usun_regule(cfg, conn, args.id, kontekst=_kontekst(cfg, f"bank regula usun --id {args.id}"))
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Reguła #{args.id} usunięta.")
    conn.close()
    return 0


def _polecenie_bank_salda_rozstrzygnij(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    powod = f"bank salda rozstrzygnij --wyciag {args.wyciag}"
    try:
        uslugi_bank.rozstrzygnij_rozjazd_salda(
            conn, args.wyciag, uzasadnienie=args.uzasadnienie, kontekst=_kontekst(cfg, powod)
        )
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"wyciąg #{args.wyciag}: rozjazd sald rozstrzygnięty — pozycje nie zostały przepięte.")
    conn.close()
    return 0


def _polecenie_bank_salda(args: argparse.Namespace) -> int:
    from eliczydlo.bank import salda as bank_salda
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    wyciagi = bank_salda.wyciagi(conn)
    if not wyciagi:
        print(
            "Brak wyciągów z saldami — wyciągi MT940 (pola :60F:/:62F:) zapisują się przy imporcie; "
            "pozycje CSV sald nie podają, więc nie mają czego sprawdzać."
        )
    for w in wyciagi:
        zamkniecie = (
            formatuj_kwote(w.saldo_zamkniecia) + " zł"
            if w.saldo_zamkniecia is not None
            else "nieznane (brak :62F: w pliku)"
        )
        print(
            f"wyciąg #{w.wyciag_id} rachunek {w.rachunek_wlasny} "
            f"(numer {w.numer or '—'}, zamknięcie {w.data_zamkniecia or '—'}): "
            f"otwarcie {formatuj_kwote(w.saldo_otwarcia)} zł, zamknięcie {zamkniecie}"
        )

    rozjazdy = uslugi_bank.rozjazdy_sald(conn)
    if not rozjazdy:
        print("Rozjazdy sald: brak nierozstrzygniętych (albo brak danych do sprawdzenia).")
    else:
        for r in rozjazdy:
            print(f"ROZJAZD: {r.opis}")
    conn.close()
    return 0


def _polecenie_prognoza_gotowki(args: argparse.Namespace) -> int:
    """`prognoza gotowki` — saldo z wyciągów, wpływy z nieopłaconych
    faktur sprzedaży, wydatki z faktur zakupu i z wpłat podatków oraz
    ZUS z terminarza, w oknach 30 i 90 dni. Czysty odczyt tą samą usługą
    co ekran i strona (`uslugi.prognoza_gotowki.prognoza_gotowki`);
    kwoty idą jako gotowe napisy `*_tekst`, bez liczenia tutaj."""
    from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza_gotowki

    na_dzien = date.fromisoformat(args.na_dzien) if args.na_dzien else date.today()
    cfg, conn = _otworz_baze(args)
    try:
        dane = uslugi_prognoza_gotowki.prognoza_gotowki(cfg, conn, dzisiaj=na_dzien)
    finally:
        conn.close()

    print(
        f"Prognoza gotówki na {dane.na_dzien.isoformat()} "
        f"(horyzont {dane.horyzont.isoformat()})"
    )
    if dane.saldo_razem is not None:
        print(f"  saldo z wyciągów: {dane.saldo_razem_tekst}")
    else:
        print(f"  saldo z wyciągów: — ({dane.saldo_powod})")
    for saldo in dane.salda:
        stan = f" (stan {saldo.na_dzien.isoformat()})" if saldo.na_dzien else ""
        print(f"    {saldo.rachunek}: {saldo.saldo_tekst or '—'}{stan}")
        if saldo.powod:
            print(f"      {saldo.powod}")
    for okno in (dane.okno_30, dane.okno_90):
        print(f"  okno {okno.etykieta} (do {okno.do_dnia.isoformat()}):")
        print(f"    wpływy: {okno.wplywy_tekst}")
        print(f"    wydatki: {okno.wydatki_tekst}")
        print(f"    prognoza salda: {okno.prognoza_tekst}")
        for uzupelnienie in okno.uzupelnienia:
            print(f"    {uzupelnienie}")
    for uwaga in dane.uwagi:
        print(f"  uwaga: {uwaga}")

    if dane.wplaty:
        print("Wpłaty podatków i ZUS:")
        for w in dane.wplaty:
            dopisek = f" [{w.szacunek_tekst}]" if w.szacunek else ""
            print(
                f"  [{w.okno}] {w.termin.isoformat()}  {w.nazwa} za {w.okres} "
                f"— do zapłaty {w.pozostalo_tekst or '—'}{dopisek}"
            )
    else:
        print("Wpłaty podatków i ZUS: brak w oknach prognozy.")
    if dane.naleznosci:
        print("Należności (nieopłacone faktury sprzedaży):")
        for n in dane.naleznosci:
            termin = n.termin.isoformat() if n.termin else "bez terminu"
            print(f"  [{n.okno}] {termin}  {n.numer}  {n.kontrahent} — {n.brutto_tekst}")
            if n.powod_bez_terminu:
                print(f"    bez terminu: {n.powod_bez_terminu}")
    else:
        print("Należności: brak nieopłaconych faktur sprzedaży.")
    if dane.zakupy:
        print("Faktury zakupu nieopłacone (termin z dokumentu KSeF):")
        for z in dane.zakupy:
            termin = z.termin.isoformat() if z.termin else "bez terminu"
            print(f"  [{z.okno}] {termin}  {z.numer}  {z.sprzedawca} — {z.brutto_tekst}")
            if z.powod_bez_terminu:
                print(f"    bez terminu: {z.powod_bez_terminu}")
    else:
        print("Faktury zakupu nieopłacone: brak.")
    if dane.bez_kwoty:
        print("Bez kwoty (złożenia, terminy obowiązków, wpłaty bez kwoty):")
        for p in dane.bez_kwoty:
            termin = p.termin.isoformat() if p.termin else "—"
            print(f"  [{p.rodzaj}] {termin}  {p.opis}")
    return 0


def _polecenie_bank_rachunek_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    try:
        rachunek_id = uslugi_bank.dodaj_rachunek(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"bank rachunek dodaj {args.iban}"),
            wlasciciel_typ="wlasny",
            wlasciciel_nazwa=args.nazwa,
            iban=args.iban,
            wlasciciel_nip=None,
            nazwa_banku=args.bank,
            waluta=args.waluta,
            zrodlo="recznie",
            domyslny=args.domyslny,
        )
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Rachunek #{rachunek_id} dodany do kartoteki.")
    conn.close()
    return 0


def _polecenie_bank_rachunek_ustaw_walute(args: argparse.Namespace) -> int:
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        klienci_polecenia.ustaw_walute_rachunku(
            cfg,
            conn,
            args.id,
            args.waluta,
            kontekst=_kontekst(cfg, f"bank rachunek ustaw-walute #{args.id}"),
        )
    except BankError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Rachunek #{args.id}: waluta {args.waluta}.")
    conn.close()
    return 0


def _polecenie_bank_rachunek_ustaw_domyslny(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_bank.ustaw_rachunek_domyslny(
            cfg, conn, args.id, kontekst=_kontekst(cfg, f"bank rachunek ustaw-domyslny #{args.id}")
        )
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Rachunek #{args.id} ustawiony jako domyślny.")
    conn.close()
    return 0


def _polecenie_bank_rachunek_lista(args: argparse.Namespace) -> int:
    """`bank rachunek lista` — kartoteka rachunków bankowych (ekran
    Rachunki bankowe): własne rachunki i który z nich jest domyślny,
    przez `uslugi.bank.wiersze_rachunkow`."""
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    wiersze = uslugi_bank.wiersze_rachunkow(cfg, conn, wlasciciel_typ=args.wlasciciel_typ)
    conn.close()

    if not wiersze:
        print("Kartoteka rachunków bankowych jest pusta.")
        return 0

    for w in wiersze:
        stan = "aktywny" if w.aktywny else "NIEAKTYWNY"
        if w.domyslny:
            stan += ", DOMYŚLNY"
        print(f"[{w.rachunek_id}] {w.wlasciciel_typ} — {w.wlasciciel_nazwa} ({stan})")
        szczegoly = f"IBAN {w.iban}"
        if w.nazwa_banku:
            szczegoly += f", bank {w.nazwa_banku}"
        if w.waluta:
            szczegoly += f", waluta {w.waluta}"
        print(f"      {szczegoly}")
        biala_lista = f"biała lista: {w.biala_lista_status}"
        if w.biala_lista_data:
            biala_lista += f" ({w.biala_lista_data.isoformat()})"
        print(f"      NIP właściciela: {w.wlasciciel_nip or '(nieznany)'} | {biala_lista}")

    return 0


def _polecenie_bank_rachunek_dezaktywuj(args: argparse.Namespace) -> int:
    """`bank rachunek dezaktywuj` — wycofuje rachunek Z UŻYCIA.
    NIGDY nie usuwa wiersza (`bank.rachunki.
    dezaktywuj_rachunek` robi wyłącznie `UPDATE aktywny = 0` —
    sprawdzone w kodzie, nie założone): rachunek widniejący na już
    wystawionej fakturze albo zaksięgowanym wyciągu musi zostać w
    kartotece, migawka faktury (migracja 0027) niesie wyłącznie IBAN, a
    nazwa banku i właściciel żyją TYLKO w tym wierszu. Komunikat mówi
    „wycofany z użycia", nigdy „usunięty" — inaczej właściciel dodałby
    ten sam rachunek drugi raz, myśląc, że pierwszy zniknął.

    Rachunek DOMYŚLNY: `bank.rachunki.dezaktywuj_rachunek` ODMAWIA,
    zanim dojdzie do CHECK-u schematu (`domyslny=0 OR aktywny=1`,
    migracja 0026) — sprawdzone w kodzie tej funkcji, nie założone z
    docstringu. CLI nie dubluje tej reguły, tylko przepuszcza
    `BankError` (kod `bank.rachunek_bankowy`) jako czytelny `BŁĄD:` zamiast
    tracebacku."""
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_bank.dezaktywuj_rachunek(
            cfg,
            conn,
            args.id,
            kontekst=_kontekst(cfg, f"bank rachunek dezaktywuj #{args.id}"),
            powod=args.powod,
        )
    except (BankError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Rachunek #{args.id} wycofany z użycia — ZOSTAJE w kartotece "
        "(historia faktur i wyciągów go potrzebuje)."
    )
    conn.close()
    return 0


def _polecenie_kpir_srodek_lista(args: argparse.Namespace) -> int:
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale

    _cfg, conn = _otworz_baze(args)
    pozycje = kpir_srodki_trwale.wszystkie_srodki_trwale(conn)
    conn.close()

    if not pozycje:
        print("Ewidencja środków trwałych jest pusta.")
        return 0

    for p in pozycje:
        print(f"[{p.id}] {p.nazwa}  (KŚT {p.kst}, przyjęty {p.data_przyjecia})")
        print(
            f"      wartość początkowa {formatuj_kwote(p.wartosc_poczatkowa)} zł, "
            f"stawka roczna {p.stawka_amortyzacji_roczna}, "
            f"odpis miesięczny {formatuj_kwote(p.odpis_miesieczny)} zł"
        )
        print(
            f"      dotychczasowe odpisy {formatuj_kwote(p.dotychczasowe_odpisy)} zł, "
            f"wartość netto {formatuj_kwote(p.wartosc_netto)} zł"
        )
        # Bez tej linii składnik sprzedany wygląda jak składnik nadal w
        # firmie — razem z „odpisem miesięcznym", którego już nigdy nie
        # będzie.
        if p.data_zbycia:
            print(
                f"      ZBYTY {p.data_zbycia} — {p.przyczyna_zbycia}; "
                "amortyzacja zakończona"
            )
    return 0


def _polecenie_kpir_srodek_przyjmij(args: argparse.Namespace) -> int:
    from decimal import Decimal, InvalidOperation

    from eliczydlo.bledy import KpirError
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        wartosc = parsuj_kwote(args.wartosc)
        stawka = Decimal(args.stawka) if args.stawka is not None else None
    except (InvalidOperation, ValueError) as e:
        print(f"BŁĄD: {e}")
        return 1

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "kpir środek trwały przyjmij"),
            nazwa=args.nazwa,
            kst=args.kst,
            data_przyjecia=date.fromisoformat(args.data),
            wartosc_poczatkowa=wartosc,
            stawka_amortyzacji_roczna=stawka,
            rodzaj_skladnika=args.rodzaj,
            data_nabycia=(
                date.fromisoformat(args.data_nabycia) if args.data_nabycia else None
            ),
            sposob_nabycia=args.sposob_nabycia,
            dokument_przyjecia=args.dokument,
            faktura_zakupu_id=args.faktura_id,
            metoda=args.metoda,
            kategoria_samochodu=args.kategoria_samochodu,
            uzywany=args.uzywany,
            uprawnienie_jednorazowe=args.potwierdzam_uprawnienie_jednorazowe,
            rodzaj_wnip=args.rodzaj_wnip,
        )
    except (ValueError, KpirError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Przyjęto środek trwały id={wynik.srodek_trwaly_id}: {args.nazwa} "
        f"(KŚT {args.kst}), wartość początkowa {args.wartosc} zł."
    )
    print(
        "Przyjęcie NIE jest wpisem w księdze — trafiają do niej dopiero "
        "miesięczne odpisy (`srodki-trwale odpis`)."
    )
    _ostrzez_o_brakach_jpk_st(args)
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _ostrzez_o_brakach_jpk_st(args: argparse.Namespace) -> None:
    """Mówi od razu, czego zabraknie w JPK_ST — a nie za rok, przy
    generowaniu pliku.

    Ostrzeżenie, nie odmowa: środek trzeba dać się przyjąć i
    amortyzować także wtedy, gdy dokumentu nabycia jeszcze nie ma pod
    ręką. Odmowa przychodzi dopiero przy generowaniu deklaracji, kiedy
    brak przestaje być tymczasowy."""
    braki = []
    if not args.rodzaj:
        braki.append("--rodzaj")
    if not args.data_nabycia:
        braki.append("--data-nabycia")
    if not args.sposob_nabycia:
        braki.append("--sposob-nabycia")
    if not braki:
        return
    print(
        f"UWAGA: bez {', '.join(braki)} tego środka nie da się ująć w "
        "JPK_ST(1), czyli ewidencji środków trwałych składanej po zakończeniu "
        "roku. Za 2026–2028 JDG tego obowiązku nie ma (DU/2026/1695 § 1 pkt 2), "
        "ale plik można złożyć dobrowolnie, a od 2029 r. obowiązek wraca. "
        "Uzupełnij: `srodki-trwale uzupelnij --id ...`."
    )


def _polecenie_kpir_srodek_uzupelnij(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kpir as uslugi_kpir

    if not (args.rodzaj or args.data_nabycia or args.sposob_nabycia or args.dokument):
        print(
            "BŁĄD: nie podano żadnej danej do uzupełnienia (--rodzaj, "
            "--data-nabycia, --sposob-nabycia, --dokument)."
        )
        return 1

    cfg, conn = _otworz_baze(args)
    try:
        eksport = uslugi_kpir.uzupelnij_dane_jpk_st_i_eksportuj(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "kpir środek trwały uzupełnij"),
            srodek_trwaly_id=args.id,
            rok_eksportu=args.rok_eksportu,
            rodzaj_skladnika=args.rodzaj,
            data_nabycia=(
                date.fromisoformat(args.data_nabycia) if args.data_nabycia else None
            ),
            sposob_nabycia=args.sposob_nabycia,
            dokument_przyjecia=args.dokument,
        )
    except ValueError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"Uzupełniono dane środka trwałego id={args.id}.")
    _wypisz_eksport(eksport)
    conn.close()
    return 0


def _polecenie_jpk_st(args: argparse.Namespace) -> int:
    from eliczydlo.core import config as core_config
    from eliczydlo.jpk import st as jpk_st
    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = _otworz_baze(args)

    try:
        if args.podglad:
            # Podgląd nie zapisuje pliku i nie waliduje wobec XSD, ale
            # ZBIERA dane — czyli sprawdza dokładnie to, o co pyta się
            # przed terminem: czy któremuś środkowi brakuje danych. Sam
            # odczyt nie jest zdarzeniem (nie idzie przez `uslugi/`, nie
            # zostawia wpisu w dzienniku) — ten sam wybór, co przy
            # `jpk pkpir --podglad`.
            dane = jpk_st.zbierz(conn, args.rok)
            print(f"JPK_ST {args.rok} — podgląd (bez zapisu, bez walidacji XSD)")
            for w in dane.wiersze:
                print(
                    f"  [{w.lp}] {w.nazwa} — nabycie {w.data_nabycia} "
                    f"({w.sposob_nabycia}), przyjęcie {w.data_przyjecia}, "
                    f"odpisy za rok {w.odpisy_za_rok}, narastająco "
                    f"{w.odpisy_narastajaco}"
                )
            print(f"  pozycji ewidencji: {len(dane.wiersze)}")
            conn.close()
            return 0

        # Przez `uslugi/`, nie prosto do `jpk.st.generuj`. Ten plik idzie
        # na żądanie do urzędu skarbowego razem z zeznaniem rocznym, a
        # `jpk.st.generuj` nie dotyka bazy — zapisuje wyłącznie XML na
        # dysk — więc bez tej bramy generacja z terminala nie zostawiała
        # ŻADNEGO śladu: ani wiersza, ani wpisu w dzienniku (ten sam
        # rodzaj luki, co przy JPK_PKPiR).
        wynik = uslugi_jpk.generuj_st(
            cfg,
            conn,
            args.rok,
            kontekst=_kontekst(cfg, f"jpk st generuj za rok {args.rok}"),
        )
    except KonfiguracjaError as e:
        print(f"BŁĄD KONFIGURACJI: {e}")
        conn.close()
        return 1
    except VatJpkError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    except (ValueError, RuntimeError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(f"JPK_ST za {wynik.rok} zapisany: {wynik.sciezka_xml}")
    print(f"  pozycji ewidencji: {len(wynik.dane.wiersze)}")
    conn.close()
    return 0


def _polecenie_srodek_odpis(args: argparse.Namespace) -> int:
    """`srodki-trwale odpis` (i alias `kpir srodek-trwaly odpis`) —
    JEDYNE rozgałęzienie tej grupy po rodzaju księgi.

    Ta sama czynność właściciela ma dwa różne skutki księgowe, bo to są
    dwie różne księgi: w KPiR odpis jest wpisem w kolumnie 15, w
    księgach rachunkowych — dekretem Wn 400 / Ma 070 (albo 075 dla
    WNiP). Wybór stoi TUTAJ, w powłoce, a nie w module domenowym: ten
    sam kształt mają `_polecenie_faktury_wystaw` i
    `_polecenie_faktury_niezaksiegowane`. Żadna z dwóch kompozycji
    usługowych nie ma prawa zawołać drugiej — obie zaczynają się od
    własnej bramy.

    Do spółka dostawała na to polecenie odmowę bramy CLI, a
    przycisk „Zaksięguj odpis" w oknie pisał jej wprost do `kpir_wpis`
    (`kpir/srodki_trwale.py`) — to jest i zamyka się tutaj."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        w_ksiegach = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    except KonfiguracjaError as e:
        return _odmowa_po_otwarciu_bazy(conn, e)
    if w_ksiegach:
        return _odpis_w_ksiegach(cfg, conn, args)
    return _odpis_w_kpir(cfg, conn, args)


def _odpis_w_kpir(cfg, conn, args: argparse.Namespace) -> int:
    """Gałąź podatkowa: odpis jako wpis w kolumnie 15 KPiR. Treść
    niezmieniona od — zmienił się tylko wołający."""
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        wynik = uslugi_kpir.zaksieguj_odpis_i_eksportuj(
            cfg,
            conn,
            args.id,
            args.miesiac,
            kontekst=_kontekst(cfg, "kpir środek trwały odpis"),
        )
    except (
        ValueError,
        KpirError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Zaksięgowano odpis amortyzacyjny za {args.miesiac} "
        f"jako kpir_wpis id={wynik.kpir_wpis_id} (kolumna 15 — pozostałe wydatki)."
    )
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _odpis_w_ksiegach(cfg, conn, args: argparse.Namespace) -> int:
    """Gałąź bilansowa: rata amortyzacji jako dekret w dzienniku i wiersz
    w `odpis_amortyzacyjny` — ZERO wierszy w `kpir_wpis`.

    Komunikaty błędu mają kształt `BŁĄD:` i kod 1 jak odmowy pozostałych
    poleceń: to jest JEDNO polecenie właściciela i nie wolno mu odpowiadać
    raz zdaniem, a raz śladem stosu, zależnie od formy prawnej podmiotu."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    try:
        wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn,
            kontekst=_kontekst(
                cfg, f"srodki-trwale odpis {args.id} {args.miesiac}"
            ),
            srodek_trwaly_id=args.id,
            miesiac=args.miesiac,
        )
    except (
        ValueError,
        KsiegiError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    print(
        f"Zaksięgowano odpis amortyzacyjny {wynik.kwota} zł za {wynik.miesiac} "
        f"dekretem {wynik.dekret_id}: Wn 400, Ma {wynik.konto_umorzenia}."
    )
    print(
        "Odpis bilansowy NIE jest wpisem w KPiR — podmiot na księgach "
        "rachunkowych nie prowadzi podatkowej księgi przychodów i rozchodów."
    )
    conn.close()
    return 0


def _dyspozytor_srodkow_trwalych(args: argparse.Namespace) -> int | None:
    """Jedna droga dla grupy `srodki-trwale` i dla jej aliasu `kpir
    srodek-trwaly`.

    Nie „dwa dyspozytory robiące to samo", tylko jeden wołany z dwóch
    miejsc — bo alias, który z czasem zaczyna zachowywać się inaczej niż
    polecenie właściwe, jest gorszy niż brak aliasu: unieważnia notatki
    właściciela po cichu, bez komunikatu.

    Brama biegnie WEWNĄTRZ grupy (`_SRODEK_TRWALY_POZA_BRAMA`) i pada
    PRZED otwarciem bazy — `_brama_kpir` czyta sam `config.toml`.

    `None`, gdy podpolecenia nie podano: samo `eliczydlo srodki-trwale`
    nie jest poleceniem, więc nie ma czego odmawiać ani wykonywać, a
    wołający spada na `parser.print_help`."""
    if (
        args.srodek_polecenie is not None
        and args.srodek_polecenie not in _SRODEK_TRWALY_POZA_BRAMA
    ):
        odmowa = _brama_ksiege_kpir(args)
        if odmowa is not None:
            return odmowa

    if args.srodek_polecenie == "lista":
        return _polecenie_kpir_srodek_lista(args)
    if args.srodek_polecenie == "przyjmij":
        return _polecenie_kpir_srodek_przyjmij(args)
    if args.srodek_polecenie == "uzupelnij":
        return _polecenie_kpir_srodek_uzupelnij(args)
    if args.srodek_polecenie == "odpis":
        return _polecenie_srodek_odpis(args)
    if args.srodek_polecenie == "zmien-stawke":
        return _polecenie_kpir_srodek_zmien_stawke(args)
    if args.srodek_polecenie == "wpisy-zbycia":
        return _polecenie_kpir_srodek_wpisy_zbycia(args)
    if args.srodek_polecenie == "zbycie":
        return _polecenie_kpir_srodek_trwaly_zbycie(args)
    if args.srodek_polecenie == "eksportuj":
        return _polecenie_kpir_eksportuj_srodki_trwale(args)
    if args.srodek_polecenie == "nie-srodek":
        return _polecenie_kpir_srodek_nie_srodek(args)
    return None


def _polecenie_kpir_srodek_wpisy_zbycia(args: argparse.Namespace) -> int:
    """`srodki-trwale wpisy-zbycia` — te same wpisy, które okno i strona podają przy zbyciu
    sprzedaży z faktury. Id wpisu idzie do `zbycie --przychod-z-wpisu`."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale

    _cfg, conn = _otworz_baze(args)
    wpisy = kpir_srodki_trwale.wpisy_faktur_do_zbycia(conn)
    conn.close()

    if not wpisy:
        print("Brak wpisów faktur sprzedaży z przychodem do wskazania przy zbyciu.")
        return 0
    for w in wpisy:
        print(f"[{w.id}] {w.miesiac}  {w.dowod or 'bez numeru'}  {w.zrodlo}  {w.opis}")
        print(
            f"      przychód {formatuj_kwote(w.przychod)} zł, "
            f"dostępne {formatuj_kwote(w.dostepny)} zł"
        )
    return 0


def _polecenie_kpir_srodek_zmien_stawke(args: argparse.Namespace) -> int:
    """`srodki-trwale zmien-stawke` — stawka amortyzacyjna składnika na jeden rok podatkowy
    (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT). Tor KPiR albo ksiąg wybiera usługa po formie
    prawnej, a nie ta funkcja."""
    from decimal import Decimal, InvalidOperation

    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import kpir as uslugi_kpir

    try:
        stawka = Decimal(args.stawka)
    except InvalidOperation as e:
        print(f"BŁĄD: stawka {args.stawka!r} nie jest liczbą: {e}")
        return 1

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_kpir.zmien_stawke_roku(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"srodki-trwale zmien-stawke {args.id} {args.rok}"),
            srodek_trwaly_id=args.id,
            rok=args.rok,
            stawka=stawka,
            podstawa=args.podstawa,
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    podstawa = f", przypadek {args.podstawa}" if args.podstawa else ", obniżenie"
    print(
        f"Ustalono stawkę {args.stawka} dla składnika id={args.id} za {args.rok} rok"
        f"{podstawa}. Odpisy za ten rok liczą się z tej stawki."
    )
    conn.close()
    return 0


def _polecenie_kpir_srodek_nie_srodek(args: argparse.Namespace) -> int:
    """`kpir srodek-trwaly nie-srodek` — decyzja, że zakup oznaczony jako
    środek był towarem. Zamyka pozycję skrzynki wpisem w dzienniku; koszt
    w KPiR zostaje jaki jest (zaksięgowany wpis nie ma przeksięgowania)."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_kpir.oznacz_zakup_jako_nie_srodek(
            conn,
            kontekst=_kontekst(cfg, "kpir srodek-trwaly nie-srodek"),
            faktura_zakupu_id=args.faktura_id,
            uzasadnienie=args.uzasadnienie,
        )
    except ValueError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Zakup id={args.faktura_id} oznaczony jako nie-środek. Pozycja skrzynki zamknięta; "
        "koszt w KPiR bez zmian."
    )
    conn.close()
    return 0


def _polecenie_kpir_korekta_vat(args: argparse.Namespace) -> int:
    """`kpir korekta-vat --rok R`: korekta kosztu o VAT odliczony po utracie zwolnienia
    (art. 113 ust. 5 VAT, objaśnienie 15). Wpis idzie do miesiąca po miesiącu utraty."""
    from eliczydlo.bledy import KpirError
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
            cfg, conn, kontekst=_kontekst(cfg, "kpir korekta-vat"), rok=args.rok
        )
    except (ValueError, KpirError) as e:
        print(f"BLĄD: {e}")
        conn.close()
        return 1
    print(
        f"Korekta kosztu o VAT wpisana jako kpir_wpis id={wynik.wpis_id} za {wynik.miesiac}: "
        f"VAT {wynik.kwota_vat} zł, koszty zmniejszone o {wynik.redukcja} zł, "
        f"przychód {wynik.przychod} zł."
    )
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_kpir_reprezentacja(args: argparse.Namespace) -> int:
    """`kpir reprezentacja --faktura-id N`: człowiek oznacza zakup jako reprezentację
    (art. 23 ust. 1 pkt 23 PIT), koszt w KPiR przy księgowaniu wyniesie zero."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_kpir.oznacz_zakup_jako_reprezentacje(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "kpir reprezentacja"),
            faktura_zakupu_id=args.faktura_id,
            reprezentacja=not args.cofnij,
        )
    except ValueError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    if args.cofnij:
        print(f"Zakup id={args.faktura_id}: cofnięto oznaczenie reprezentacji.")
    else:
        print(
            f"Zakup id={args.faktura_id} oznaczony jako reprezentacja. Przy księgowaniu "
            "koszt w KPiR wyniesie zero."
        )
    conn.close()
    return 0


def _polecenie_kpir_srodek_trwaly_zbycie(args: argparse.Namespace) -> int:
    """`srodki-trwale zbycie` (i alias `kpir srodek-trwaly zbycie`)
    — wyjście składnika majątku z firmy.

    Polecenie TORU KPiR i tylko jego: zapisuje skutki zbycia w księdze i
    wyłączenie z podstawy składki zdrowotnej PRZEDSIĘBIORCY. Podmiot na
    księgach rachunkowych dostaje tu odmowę bramy — nie dlatego, że mu
    tej czynności zabroniono, tylko dlatego, że tor bilansowy nie ma jej
    jeszcze wcale (`_SRODEK_TRWALY_POZA_BRAMA`)."""
    from datetime import date as _date
    from decimal import Decimal as _Decimal

    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_kpir.zbadz_skladnik_i_eksportuj(
            cfg,
            conn,
            args.id,
            kontekst=_kontekst(cfg, "kpir środek trwały zbycie"),
            data_zbycia=_date.fromisoformat(args.data),
            przyczyna=args.przyczyna,
            dokument=args.dokument,
            przychod=_Decimal(args.przychod) if args.przychod else _Decimal("0"),
            przychod_z_kpir_wpisu_id=args.przychod_z_wpisu,
        )
    except (
        ValueError,
        KpirError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    z = wynik.zbycie
    print(f"Składnik id={z.srodek_trwaly_id} zbyty {args.data} ({args.przyczyna}).")
    print(f"  wartość niezamortyzowana: {z.wartosc_niezamortyzowana} zł")
    print(f"  przychód ze zbycia:       {z.przychod} zł")
    print(f"  amortyzacja kończy się na miesiącu {z.miesiac} (art. 22h ust. 1 pkt 1)")
    if z.kpir_wpis_id is not None:
        print(f"  wpis w księdze: kpir_wpis id={z.kpir_wpis_id}")
    if z.wylaczenie_id is not None:
        print(
            "  przychód i koszt WYŁĄCZONE z podstawy składki zdrowotnej "
            "(art. 81 ust. 2zd pkt 3 u.ś.o.z.)"
        )
    if z.koszt_pominiety_powod:
        print(f"  UWAGA: {z.koszt_pominiety_powod}")
    _wypisz_eksport(wynik.eksport)
    conn.close()
    return 0


def _polecenie_podmiot_zaloz(args: argparse.Namespace) -> int:
    """`eliczydlo podmiot zaloz` — procedura startu nowego podmiotu.

    Cienki formater, jak każde inne polecenie: całą pracę robi adapter
    `klienci.polecenia.zaloz_podmiot` (czyli `uslugi.inicjacja.zaloz_podmiot`), tutaj zostaje wypisanie tego, co
    powstało, i tego, co zostało człowiekowi. Lista czynności właściciela
    jest DRUKOWANA, nie wykonywana — wniosek o certyfikat KSeF, VAT-R i
    rejestracja zadania w Harmonogramie są czynnościami wobec urzędów i
    systemu, nie wobec bazy."""
    from datetime import date as _date
    from pathlib import Path

    from eliczydlo.core import kontekst as core_kontekst
    from eliczydlo.klienci import polecenia as klienci_polecenia
    from eliczydlo.uslugi import inicjacja, rejestr_podmiotow

    try:
        data_rozpoczecia = _date.fromisoformat(args.data_rozpoczecia)
    except ValueError:
        print(
            f"BŁĄD: --data-rozpoczecia {args.data_rozpoczecia!r} nie jest datą "
            "w formacie RRRR-MM-DD."
        )
        return 1

    try:
        nip = inicjacja.normalizuj_nip(args.nip)
        wynik = klienci_polecenia.zaloz_podmiot(
            Path(args.katalog),
            kontekst=core_kontekst.Kontekst.nowy(
                entity_id=nip, source="cli", reason="podmiot zaloz"
            ),
            nip=nip,
            nazwa=args.nazwa,
            data_rozpoczecia=data_rozpoczecia,
            sekrety_katalog=args.sekrety,
            forma_prawna=args.forma,
        )
    except (InicjacjaError, RejestrError) as e:
        print(f"BŁĄD: {e}")
        return 1

    ksiega_slownie = {
        "kpir": "podatkowa księga przychodów i rozchodów",
        "ksiegi_handlowe": "pełne księgi rachunkowe",
    }[wynik.rodzaj_ksiegi]

    print(f"podmiot założony: {wynik.entity_id} — {wynik.nazwa}")
    print(f"  forma prawna:         {wynik.forma_prawna}")
    print(f"  księga:               {ksiega_slownie}")
    print(f"  katalog:              {wynik.katalog}")
    print(f"  config:               {wynik.plik_config}")
    print(f"  baza:                 {wynik.sciezka_bazy}")
    print(f"  migracje zastosowane: {len(wynik.migracje)}")
    print(f"  katalog sekretów:     {wynik.sekrety_katalog}")
    print(f"  zadanie Harmonogramu: {wynik.nazwa_zadania_harmonogramu}")
    print(f"  segment kopii:        {wynik.segment_backupu}")
    print(f"  rejestr podmiotów:    {rejestr_podmiotow.sciezka_rejestru()}")

    if wynik.braki_konfiguracji:
        print("\nPOLA DO UZUPEŁNIENIA w config.toml:")
        for pole in wynik.braki_konfiguracji:
            print(f"  {pole}")

    print("\nCZYNNOŚCI, KTÓRYCH PROGRAM NIE WYKONA ZA CIEBIE:")
    for numer, czynnosc in enumerate(wynik.czynnosci_wlasciciela, start=1):
        print(f"  {numer}. {czynnosc}")
    return 0


def _polecenie_podmiot_lista(args: argparse.Namespace) -> int:
    """Spis podmiotów, które program zna.

    Pusty rejestr nie jest tu milczeniem: instalacja sprzed rejestru ma
    zobaczyć, czym go zapełnić, a nie pustą listę bez wyjaśnienia."""
    from pathlib import Path

    from eliczydlo.uslugi import rejestr_podmiotow

    plik = rejestr_podmiotow.sciezka_rejestru()
    try:
        wpisy = rejestr_podmiotow.wczytaj()
    except RejestrError as e:
        print(f"BŁĄD: {e}")
        return 1

    print(f"rejestr: {plik}")
    if not wpisy:
        print("Rejestr jest pusty — program nie zna jeszcze żadnego podmiotu.")
        print(
            "  nowy podmiot:        eliczydlo podmiot zaloz --katalog <pusty "
            "katalog> --nip <NIP> --nazwa <nazwa> --forma jdg|sp_zoo "
            "--data-rozpoczecia RRRR-MM-DD"
        )
        print(
            "  podmiot istniejący:  eliczydlo --config <ścieżka do "
            "config.toml> podmiot zarejestruj"
        )
        return 0

    biezacy = Path(args.config).resolve() if args.config else None
    for wpis in wpisy:
        znacznik = "  <- wskazany --config" if wpis.plik_config == biezacy else ""
        print(f"  {wpis.entity_id}  {wpis.nazwa}{znacznik}")
        print(f"      config: {wpis.plik_config}")
    return 0


def _polecenie_podmiot_zarejestruj(args: argparse.Namespace) -> int:
    """Dopisuje do rejestru podmiot, który JUŻ istnieje.

    Instalacja właściciela jest starsza niż rejestr, więc bez tego
    polecenia rejestr zawierałby wyłącznie podmioty założone po tej
    zmianie — a spis, który pomija pierwszą firmę, jest gorszy niż brak
    spisu, bo wygląda na kompletny."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import rejestr_podmiotow

    cfg = core_config.wczytaj(sciezka_config=args.config)
    nazwa: str = cfg.dane_surowe["firma"]["nazwa"]
    try:
        rejestr_podmiotow.dopisz(cfg.firma_nip, nazwa, cfg.plik_config)
    except RejestrError as e:
        print(f"BŁĄD: {e}")
        return 1

    print(f"dopisano do rejestru: {cfg.firma_nip} — {nazwa}")
    print(f"  config:  {cfg.plik_config}")
    print(f"  rejestr: {rejestr_podmiotow.sciezka_rejestru()}")
    return 0


def _dodaj_podpolecenia_srodkow_trwalych(srodek_sub, *, z_eksportem: bool) -> None:
    """Podpolecenia ewidencji środków trwałych — budowane DWA razy z
    jednego miejsca: raz pod grupą najwyższego poziomu `srodki-trwale`,
    raz pod aliasem `kpir srodek-trwaly`.

    Wspólny budowniczy zamiast dwóch kopii argumentów jest tu dowodem
    samego aliasu: rozjazd flag między dwiema drogami do tej samej
    ewidencji nie ma jak powstać. Alias NIE dostaje `eksportuj` — pod
    `kpir` ten eksport stoi od dawna gdzie indziej (`kpir eksportuj
    srodki-trwale`), a drugie wejście do niego byłoby nową ścieżką pod
    starą nazwą, nie zachowaniem starej."""
    from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale

    srodek_lista = srodek_sub.add_parser("lista", help="pokaż ewidencję środków trwałych")
    srodek_lista.set_defaults(srodek_polecenie="lista")

    srodek_przyjmij = srodek_sub.add_parser(
        "przyjmij", help="wprowadź środek trwały do ewidencji"
    )
    srodek_przyjmij.add_argument("--nazwa", required=True)
    srodek_przyjmij.add_argument("--kst", required=True, help="symbol Klasyfikacji Środków Trwałych")
    srodek_przyjmij.add_argument("--data", required=True, metavar="YYYY-MM-DD", help="data przyjęcia do używania")
    srodek_przyjmij.add_argument("--wartosc", required=True, help="wartość początkowa w zł")
    srodek_przyjmij.add_argument(
        "--stawka",
        default=None,
        help=(
            "roczna stawka amortyzacji jako ułamek, np. 0.20 dla 20%%; bez podania "
            "stawka z Wykazu stawek dla KŚT (art. 22i), a przy niejednoznacznym symbolu odmowa"
        ),
    )
    srodek_przyjmij.add_argument(
        "--metoda",
        choices=["liniowa", "degresywna", "jednorazowa"],
        default="liniowa",
        help=(
            "metoda amortyzacji: liniowa (art. 22i), degresywna (art. 22k ust. 1); "
            "jednorazowa (art. 22k ust. 7) z limitem "
            f"{rejestr_regul.liczba_tekst(rejestr_regul.AMORT_JEDNORAZOWY_LIMIT_EURO, date.today())} euro w złotych po kursie NBP "
            "z art. 22k ust. 12, który program pobiera przy przyjęciu"
        ),
    )
    srodek_przyjmij.add_argument(
        "--kategoria-samochodu",
        choices=["a", "b", "c"],
        default=None,
        help="dla samochodu osobowego: lit. a, b albo c art. 23 ust. 1 pkt 4 ustawy o PIT",
    )
    srodek_przyjmij.add_argument(
        "--uzywany",
        action="store_true",
        help="środek używany albo ulepszony przed wprowadzeniem do ewidencji (art. 22j)",
    )
    srodek_przyjmij.add_argument(
        "--potwierdzam-uprawnienie-jednorazowe",
        action="store_true",
        help="podatnik potwierdza prawo do jednorazowego odpisu (art. 22k ust. 7)",
    )

    srodek_przyjmij.add_argument(
        "--rodzaj",
        choices=["srodek_trwaly", "wnip"],
        help="środek trwały czy wartość niematerialna i prawna (JPK_ST: G_2 albo G_3)",
    )
    srodek_przyjmij.add_argument(
        "--rodzaj-wnip",
        choices=list(kpir_srodki_trwale.RODZAJE_WNIP),
        default=None,
        help=(
            "dla WNiP (--rodzaj wnip): okres z art. 22m ust. 1 ustawy o PIT zależy od rodzaju; "
            f"licencja_program {rejestr_regul.liczba_tekst(rejestr_regul.WNIP_OKRES_LICENCJA_PROGRAM, date.today())} miesiące, "
            f"licencja_film_emisja {rejestr_regul.liczba_tekst(rejestr_regul.WNIP_OKRES_LICENCJA_FILM_EMISJA, date.today())}, "
            f"prace_rozwojowe {rejestr_regul.liczba_tekst(rejestr_regul.WNIP_OKRES_PRACE_ROZWOJOWE, date.today())}, "
            f"pozostale {rejestr_regul.liczba_tekst(rejestr_regul.WNIP_OKRES_POZOSTALE, date.today())}"
        ),
    )
    srodek_przyjmij.add_argument(
        "--data-nabycia",
        metavar="YYYY-MM-DD",
        help="data nabycia/wytworzenia (JPK_ST G_2/G_3) — to NIE jest data przyjęcia do używania",
    )
    srodek_przyjmij.add_argument(
        "--sposob-nabycia",
        choices=["S", "D", "N", "W", "F", "I"],
        help=(
            "sposób nabycia (JPK_ST G_6): S umowa sprzedaży, D darowizna, "
            "N wkład niepieniężny, W wytworzenie, F faktura VAT, I inne"
        ),
    )
    srodek_przyjmij.add_argument(
        "--dokument", help="numer dokumentu przyjęcia, np. OT/1/2026 (JPK_ST G_5, opcjonalny)"
    )
    srodek_przyjmij.add_argument(
        "--faktura-id",
        type=int,
        default=None,
        metavar="ID",
        help=(
            "id faktury zakupu (`faktura_zakupu.id`), której ten środek jest kosztem; "
            "zamyka pozycję skrzynki. Wartość może być wyższa niż netto plus VAT "
            "nieodliczony (koszty dodatkowe), niższa jest odrzucana"
        ),
    )

    srodek_nie = srodek_sub.add_parser(
        "nie-srodek",
        help="zakup oznaczony jako środek był towarem: zamyka pozycję skrzynki, koszt w KPiR bez zmian",
    )
    srodek_nie.add_argument("--faktura-id", type=int, required=True, metavar="ID")
    srodek_nie.add_argument(
        "--uzasadnienie", required=True, help="dlaczego zakup nie jest środkiem trwałym (wpis w dzienniku)"
    )

    srodek_uzupelnij = srodek_sub.add_parser(
        "uzupelnij",
        help="uzupełnij dane wymagane przez JPK_ST dla środka już przyjętego",
    )
    srodek_uzupelnij.add_argument("--id", type=int, required=True, help="id środka trwałego")
    srodek_uzupelnij.add_argument("--rodzaj", choices=["srodek_trwaly", "wnip"])
    srodek_uzupelnij.add_argument("--data-nabycia", metavar="YYYY-MM-DD")
    srodek_uzupelnij.add_argument("--sposob-nabycia", choices=["S", "D", "N", "W", "F", "I"])
    srodek_uzupelnij.add_argument("--dokument", help="numer dokumentu przyjęcia (G_5)")
    srodek_uzupelnij.add_argument(
        "--rok-eksportu",
        type=int,
        required=True,
        help="rok, którego katalog eksportu audytowego ma zostać odświeżony",
    )

    srodek_odpis = srodek_sub.add_parser(
        "odpis",
        help=(
            "zaksięguj miesięczny odpis amortyzacyjny — KPiR: wpis w "
            "kolumnie 15; księgi rachunkowe: dekret Wn 400 / Ma 070"
        ),
    )
    srodek_odpis.add_argument("--id", type=int, required=True, help="id środka trwałego")
    srodek_odpis.add_argument("--miesiac", required=True, metavar="YYYY-MM")

    from eliczydlo.podatki.amortyzacja_stawki import PODSTAWY_PODWYZSZENIA

    srodek_zmien_stawke = srodek_sub.add_parser(
        "zmien-stawke",
        help=(
            "ustaw stawkę amortyzacyjną składnika na jeden rok podatkowy od 2027 "
            "(art. 22i ust. 9 PIT, art. 16i ust. 9 CIT); stawka ułamkiem, 0.20 = 20%%"
        ),
    )
    srodek_zmien_stawke.add_argument("--id", type=int, required=True, help="id środka trwałego")
    srodek_zmien_stawke.add_argument("--rok", type=int, required=True, metavar="RRRR")
    srodek_zmien_stawke.add_argument("--stawka", required=True, metavar="0.20")
    srodek_zmien_stawke.add_argument(
        "--podstawa",
        choices=sorted(PODSTAWY_PODWYZSZENIA),
        default=None,
        help="przypadek podwyższenia z art. 22i ust. 2; przy obniżeniu pomiń",
    )

    srodek_zbycie = srodek_sub.add_parser(
        "zbycie",
        help=(
            "zapisz wyjście składnika z firmy (tor KPiR): zatrzymaj "
            "amortyzację, zaksięguj skutki i wyłącz je z podstawy składki "
            "zdrowotnej przedsiębiorcy"
        ),
    )
    srodek_zbycie.add_argument("--id", type=int, required=True, help="id składnika")
    srodek_zbycie.add_argument(
        "--data", required=True, metavar="YYYY-MM-DD", help="data zbycia"
    )
    srodek_zbycie.add_argument(
        "--przyczyna",
        required=True,
        choices=sorted(kpir_srodki_trwale.PRZYCZYNY_ZBYCIA),
        help=(
            "kod ze słownika JPK_ST: "
            + ", ".join(
                f"{k} ({v})" for k, v in kpir_srodki_trwale.PRZYCZYNY_ZBYCIA.items()
            )
            + ". Tylko przy S wartość niezamortyzowana idzie do księgi jako "
            "koszt (art. 23 ust. 1 pkt 1 ustawy o PIT)"
        ),
    )
    srodek_zbycie.add_argument(
        "--dokument", required=True, help="numer/opis dokumentu zbycia"
    )
    srodek_zbycie.add_argument(
        "--przychod",
        default=None,
        help=(
            "kwota przychodu ze zbycia. Bez `--przychod-z-wpisu` trafia do "
            "kolumny 10 księgi. Razem z nim znaczy: tyle z tego wpisu "
            "przypada na ten składnik, reszta wpisu zostaje w podstawie "
            "składki"
        ),
    )
    srodek_zbycie.add_argument(
        "--przychod-z-wpisu",
        type=int,
        default=None,
        metavar="ID",
        help=(
            "id wpisu KPiR, który już zaksięgował ten przychód — "
            "musi być z tego samego miesiąca co zbycie. Lista id: `srodki-trwale wpisy-zbycia`. "
            "Bez `--przychod` wyłączana jest cała kwota tego wpisu"
        ),
    )

    srodek_sub.add_parser(
        "wpisy-zbycia",
        help=(
            "wpisy KPiR faktur sprzedaży z przychodem, którego jeszcze nie wyłączono z podstawy "
            "składki; id podaje się w `zbycie --przychod-z-wpisu`"
        ),
    )

    if z_eksportem:
        # Pod `kpir` ten sam eksport stoi jako `kpir eksportuj
        # srodki-trwale` i tam zostaje; tutaj jest szóstym podpoleceniem
        # grupy, bo ewidencja i jej ślad na dysku to jedna czynność.
        srodek_sub.add_parser(
            "eksportuj", help="zregeneruj dane/eksport/srodki-trwale.csv"
        )


# ---------------------------------------------------------------------
# Parytet CLI z oknem
# ---------------------------------------------------------------------
#
# Każde polecenie niżej woła TĘ SAMĄ funkcję domenową co adapter okna w
# `klienci/polecenia.py` (reguła 4). Kompletności pilnuje
# `tests/test_parytet_cli.py`: funkcja mutująca wołana przez okno, a nie
# przez `__main__.py`, czerwieni bramkę.


def _polecenie_rozliczenie_kontrola_zakoncz(args: argparse.Namespace) -> int:
    """`rozliczenie kontrola-zakoncz` — krok 3 procesu miesięcznego (ekran
    Kontrola, `uslugi.rozliczenie.oznacz_kontrole_zakonczona`). Odmowa
    `RozliczenieError` z kodem `rozliczenie.kontrola_niegotowa`, gdy krok 3 ma otwarte problemy."""
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_rozliczenie.oznacz_kontrole_zakonczona(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, f"rozliczenie kontrola-zakoncz {args.okres}"),
        )
    except RozliczenieError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Kontrola miesiąca {args.okres} oznaczona jako zakończona.")
    return 0


def _polecenie_podatki_profil_ubezpieczonego(args: argparse.Namespace) -> int:
    """`podatki profil-ubezpieczonego` — osoba w kartotece ubezpieczeń
    (ekran 22, „+ Dodaj profil ubezpieczonego”).

    PESEL czyta się z wejścia standardowego, nie z argumentu: argument
    zostaje w historii powłoki i jest widoczny na liście procesów, a na
    serwerze także w dzienniku `systemd-run`."""
    from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
    from eliczydlo.uslugi import podatki as uslugi_podatki

    pesel = sys.stdin.readline().strip()
    if not pesel:
        print("BŁĄD: podaj PESEL na wejściu standardowym (jedna linia).")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_podatki.zapisz_profil_ubezpieczonego(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "podatki profil-ubezpieczonego"),
            imie=args.imie,
            nazwisko=args.nazwisko,
            pesel=pesel,
            rola=args.rola,
        )
    except (
        NieprawidloweDaneError,
        PodatkiError,
    ) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano ubezpieczonego nr {nowy_id}: {args.imie} {args.nazwisko}, rola {args.rola}.")
    return 0


def _polecenie_podatki_wspolnik_okres(args: argparse.Namespace) -> int:
    """`podatki wspolnik-okres --od RRRR-MM-DD [--do RRRR-MM-DD] [--tytul-skladek jdg|wspolnik]`: wpis do KRS jedynego
    wspólnika w kartotece właściciela. Bez `--od` z `--tytul-skladek` wybiera tytuł składek w najnowszym okresie.
    Ta sama usługa co okno i strona (`uslugi.podatki.zapisz_okres_wspolnika`, `ustaw_tytul_skladek_wspolnika`)."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        if args.od is None:
            if args.tytul_skladek is None:
                print("BŁĄD: podaj --od (wpis do KRS) albo --tytul-skladek (wybór w najnowszym okresie wspólnika).")
                return 1
            id_okresu = uslugi_podatki.ustaw_tytul_skladek_wspolnika(
                cfg,
                conn,
                kontekst=_kontekst(cfg, f"podatki wspolnik-okres --tytul-skladek {args.tytul_skladek}"),
                tytul_skladek_tekst=args.tytul_skladek,
            )
            print(f"Ustawiono tytuł składek {args.tytul_skladek} w okresie wspólnika nr {id_okresu}.")
            return 0
        nowy_id = uslugi_podatki.zapisz_okres_wspolnika(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki wspolnik-okres od {args.od}"),
            obowiazuje_od_tekst=args.od,
            obowiazuje_do_tekst=args.do,
            tytul_skladek_tekst=args.tytul_skladek or "",
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano okres wspólnika nr {nowy_id} od {args.od}.")
    return 0


def _polecenie_podatki_wspolnik_zamknij(args: argparse.Namespace) -> int:
    """`podatki wspolnik-zamknij --do RRRR-MM-DD`: wykreślenie z KRS w okresie wspólnika, który trwa."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        id_okresu = uslugi_podatki.zamknij_okres_wspolnika(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki wspolnik-zamknij do {args.do}"),
            obowiazuje_do_tekst=args.do,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zamknięto okres wspólnika nr {id_okresu} wykreśleniem {args.do}.")
    return 0


def _polecenie_podatki_wspolnik_skladka(args: argparse.Namespace) -> int:
    """`podatki wspolnik-skladka --miesiac RRRR-MM`: składka zdrowotna wspólnika za miesiąc, odrębna od JDG."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.skladka_zdrowotna_wspolnika(cfg, conn, miesiac=args.miesiac)
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    if wynik is None:
        print(f"Wspólnik nie podlega składce zdrowotnej w miesiącu {args.miesiac}: brak okresu wspólnika.")
        return 0
    print(uslugi_podatki.opis_skladki_zdrowotnej_wspolnika(wynik))
    return 0


def _polecenie_podatki_okres_ubezpieczenia(args: argparse.Namespace) -> int:
    """`podatki okres-ubezpieczenia` — okres ubezpieczenia istniejącej
    osoby (ekran 22, „+ Dodaj okres ubezpieczenia”)."""
    from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_podatki.zapisz_okres_ubezpieczenia(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki okres-ubezpieczenia od {args.od}"),
            ubezpieczony_id=args.ubezpieczony,
            kod_tytulu=args.kod_tytulu,
            obowiazuje_od_tekst=args.od,
            obowiazuje_do_tekst=args.do,
            zakres_skladek=tuple(args.zakres),
            podstawa_zdrowotnej=args.podstawa_zdrowotnej,
            podstawa_deklarowana=args.podstawa_deklarowana,
        )
    except (
        NieprawidloweDaneError,
        PodatkiError,
    ) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano okres ubezpieczenia nr {nowy_id} od {args.od}.")
    return 0


def _polecenie_podatki_okres_zamknij(args: argparse.Namespace) -> int:
    """`podatki okres-zamknij` — zamknięcie okresu, który trwa (ustanie obowiązku od dnia po
    ostatnim dniu okresu). Okno i strona wołają tę samą usługę."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        komunikat = uslugi_podatki.zamknij_okres_ubezpieczenia(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki okres-zamknij nr {args.okres} do {args.do}"),
            okres_id=args.okres,
            obowiazuje_do_tekst=args.do,
            potwierdzam_korekte_dra=args.potwierdzam_korekte_dra,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(komunikat)
    return 0


def _polecenie_podatki_okres_podstawa(args: argparse.Namespace) -> int:
    """`podatki okres-podstawa` — poprawa zadeklarowanej podstawy okresu. Bez `--kwota` to brak
    deklaracji, a tryb składek wtedy odmawia."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        komunikat = uslugi_podatki.popraw_podstawe_okresu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki okres-podstawa nr {args.okres}"),
            okres_id=args.okres,
            podstawa_tekst=args.kwota or "",
            potwierdzam_korekte_dra=args.potwierdzam_korekte_dra,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(komunikat)
    return 0


def _polecenie_podatki_mzp_zapisz(args: argparse.Namespace) -> int:
    """`podatki mzp-zapisz` — podstawa Małego ZUS Plus na rok kalendarzowy, zatwierdzona przez
    właściciela (art. 18c ust. 3 u.s.u.s.). Okno i strona wołają tę samą usługę."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        komunikat = uslugi_podatki.zapisz_podstawe_mzp(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki mzp-zapisz rok {args.rok}"),
            ubezpieczony_id=args.ubezpieczony,
            rok=args.rok,
            kwota_tekst=args.kwota,
            potwierdzam_korekte_dra=args.potwierdzam_korekte_dra,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(komunikat)
    return 0


def _polecenie_podatki_ulga_skladkowa(args: argparse.Namespace) -> int:
    """`podatki ulga-skladkowa` — ulga w składkach dla okresu
    ubezpieczenia (ekran 22, „+ Dodaj ulgę”)."""
    from eliczydlo.podatki import rejestr_regul
    from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_podatki.zapisz_ulge_skladkowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki ulga-skladkowa {args.rodzaj} od {args.od}"),
            okres_ubezpieczenia_id=args.okres_ubezpieczenia,
            rodzaj=args.rodzaj,
            obowiazuje_od_tekst=args.od,
            obowiazuje_do_tekst=args.do,
            podstawa_prawna=args.podstawa_prawna,
            byly_pracodawca=None if args.byly_pracodawca is None else args.byly_pracodawca == "tak",
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano ulgę składkową nr {nowy_id} ({args.rodzaj}) od {args.od}.")
    return 0


def _polecenie_podatki_mzp_podstawa(args: argparse.Namespace) -> int:
    """`podatki mzp-podstawa` — wyliczenie podstawy Małego ZUS Plus na
    `--rok` z danych za rok poprzedni (wzór art. 18c ust. 3–4 u.s.u.s.).
    Kwota WYŁĄCZNIE do zatwierdzenia: zapis robi właściciel przez
    `podatki mzp-zapisz`."""
    from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
    from decimal import Decimal, InvalidOperation

    from eliczydlo.uslugi import podatki as uslugi_podatki

    def _kwota(napis: str | None) -> Decimal | None:
        if napis is None:
            return None
        try:
            return Decimal(napis.replace(" ", "").replace("zł", ""))
        except InvalidOperation:
            raise SystemExit(
                f"BŁĄD: kwota „{napis}” nie jest liczbą — zapisz dziesiętnie, "
                "np. 60000 albo 60000.00."
            ) from None

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podatki.wylicz_podstawe_mzp(
            cfg,
            conn,
            rok=args.rok,
            forma_opodatkowania=args.forma,
            dochod_roczny=_kwota(args.dochod),
            przychod_roczny=_kwota(args.przychod),
            dni=args.dni,
            skladki_w_kup=_kwota(args.skladki_w_kup),
        )
    except (PodatkiError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Podstawa Małego ZUS Plus na {args.rok} (wzór art. 18c ust. 3–4): "
          f"{wynik.wyliczona} zł")
    print(f"Widełki art. 18c ust. 2: od {wynik.dolna} zł "
          f"do {wynik.gorna} zł.")
    print(f"Podstawa po widełkach (granica zamiast wyniku poza nimi): "
          f"{wynik.podstawa} zł.")
    print(f"Składki zaliczone w KUP, dodane do dochodu (art. 18c ust. 4a): "
          f"{wynik.skladki_w_kup} zł.")
    print("Podstawą z art. 18c ust. 8 może być kwota wyższa, nie niższa niż "
          "wynik wzoru; program tego nie pilnuje przy zapisie z ręki — "
          "o wysokości podstawy decyduje wyłącznie właściciel.")
    print("Zapis na rok: `podatki mzp-zapisz --ubezpieczony ID --rok "
          f"{args.rok} --kwota {wynik.podstawa}` (ID osoby z kartoteki).")
    return 0


def _polecenie_podatki_skladka_reczna(args: argparse.Namespace) -> int:
    """`podatki skladka-reczna`: suma składek społecznych za pierwszy niepełny
    miesiąc wpisana przez właściciela (okno i strona robią to samo)."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        id_wpisu = uslugi_podatki.zapisz_skladke_reczna(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki skladka-reczna {args.miesiac}"),
            miesiac=args.miesiac,
            kwota_tekst=args.kwota,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano składki za {args.miesiac}: {args.kwota} zł (wpis nr {id_wpisu}).")
    return 0


def _polecenie_sme(args: argparse.Namespace) -> int:
    """`sme`: zwolnienie SME (art. 113b ustawy o VAT). Okno i strona wołają te same funkcje
    domenowe przez `klienci/polecenia.py`."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        if args.sme_polecenie == "pokaz":
            zw = polecenia.pobierz_zwolnienie_sme(cfg, conn, kontekst=_kontekst(cfg, "sme pokaz"))
            if zw is None:
                print("Brak numeru EX: zwolnienie SME nie jest wpisane.")
            else:
                print(f"Numer EX: {zw.numer_ex}")
                print(f"Państwa: {', '.join(zw.panstwa)}")
                print(f"Od: {zw.od.isoformat()}")
            if args.rok is not None:
                stan = polecenia.pobierz_stan_sme(
                    cfg, conn, rok=args.rok, kontekst=_kontekst(cfg, f"sme pokaz {args.rok}")
                )
                if stan.limit is None:
                    print(f"Limit obrotu UE w {args.rok}: brak w rejestrze. {stan.brak_limitu}")
                else:
                    print(f"Limit obrotu UE w {args.rok}: {formatuj_kwote(stan.limit)} euro")
                if stan.kurs_tekst is None or stan.kurs_dzien is None or stan.kurs_zrodlo is None:
                    print(f"Kurs euro EBC na rok {args.rok}: brak, wpisz go poleceniem `sme kurs`.")
                else:
                    print(
                        f"Kurs euro EBC na rok {args.rok}: {stan.kurs_tekst} z {stan.kurs_dzien.isoformat()}, "
                        f"źródło: {stan.kurs_zrodlo}"
                    )
                if stan.obrot is None:
                    print(f"Obrót UE w roku: nie da się policzyć. {stan.brak_obrotu or ''}".rstrip())
                else:
                    print(f"Obrót UE w roku: {formatuj_kwote(stan.obrot)} euro")
                przekroczenie = stan.opis_przekroczenia()
                if przekroczenie is not None:
                    print(przekroczenie)
            return 0
        if args.sme_polecenie == "ustaw":
            zw = polecenia.zapisz_zwolnienie_sme(
                cfg,
                conn,
                numer_ex=args.ex,
                panstwa_tekst=args.panstwa,
                od_tekst=args.od,
                kontekst=_kontekst(cfg, f"sme ustaw {args.ex}"),
            )
            print(f"Zapisano numer EX {zw.numer_ex} dla państw {', '.join(zw.panstwa)} od {zw.od.isoformat()}.")
            return 0
        if args.sme_polecenie == "kurs":
            polecenia.zapisz_kurs_euro_sme(
                cfg,
                conn,
                rok=args.rok,
                dzien_kursu_tekst=args.dzien,
                kurs_tekst=args.kurs,
                zrodlo=args.zrodlo,
                kontekst=_kontekst(cfg, f"sme kurs {args.rok}"),
            )
            print(f"Zapisano kurs euro EBC {args.kurs} na rok {args.rok} (dzień kursu {args.dzien}).")
            return 0
        if args.sme_polecenie == "kurs-waluty":
            polecenia.zapisz_kurs_waluty_sme(
                cfg,
                conn,
                rok=args.rok,
                waluta=args.waluta,
                dzien_kursu_tekst=args.dzien,
                kurs_tekst=args.kurs,
                zrodlo=args.zrodlo,
                kontekst=_kontekst(cfg, f"sme kurs-waluty {args.rok} {args.waluta}"),
            )
            print(
                f"Zapisano kurs EBC {args.waluta} {args.kurs} na rok {args.rok} (dzień kursu {args.dzien})."
            )
            return 0
        if args.sme_polecenie == "zlozenie":
            polecenia.zapisz_zlozenie_informacji_sme(
                cfg,
                conn,
                rok=args.rok,
                kwartal=args.kwartal,
                data_tekst=args.data,
                kontekst=_kontekst(cfg, f"sme zlozenie {args.rok} {args.kwartal}"),
            )
            print(
                f"Odnotowano złożenie informacji kwartalnej za {args.kwartal}. kwartał {args.rok} r. "
                f"z dnia {args.data}."
            )
            return 0
        sciezka = polecenia.wydruk_informacji_sme(
            cfg,
            conn,
            rok=args.rok,
            kwartal=args.kwartal,
            kontekst=_kontekst(cfg, f"sme informacja {args.rok} {args.kwartal}"),
        )
        print(f"Informacja kwartalna SME zapisana w pliku: {sciezka}")
        return 0
    except (BladProgramuError, ValueError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()


def _polecenie_podatki_podstawa_etatu(args: argparse.Namespace) -> int:
    """`podatki podstawa-etatu`: podstawa z etatu osoby w czasie (okno profilu i
    strona przechodzą przez te same adaptery). `--lista` wypisuje okna, bez
    `--lista` dodaje okno z `--od` i `--kwota`."""
    from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        if args.lista:
            okna = polecenia.lista_podstaw_etatu(
                cfg,
                conn,
                kontekst=_kontekst(cfg, f"podatki podstawa-etatu --lista {args.ubezpieczony}"),
                ubezpieczony_id=args.ubezpieczony,
            )
            if not okna:
                print("Brak okien podstawy z etatu tej osoby.")
            for okno in okna:
                print(
                    f"od {okno.miesiac_od} do {okno.miesiac_do or 'nadal'}: "
                    f"{okno.kwota_tekst} zł (okno nr {okno.id})"
                )
            return 0
        if args.od is None or args.kwota is None:
            print("BŁĄD: dodanie okna podstawy wymaga --od RRRR-MM i --kwota KWOTA (albo --lista).")
            return 1
        id_okna = polecenia.zapisz_podstawe_etatu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"podatki podstawa-etatu od {args.od}"),
            ubezpieczony_id=args.ubezpieczony,
            miesiac_od=args.od,
            miesiac_do=args.do or None,
            kwota_tekst=args.kwota,
        )
    except (NieprawidloweDaneError, PodatkiError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano podstawę z etatu od {args.od}: {args.kwota} zł (okno nr {id_okna}).")
    return 0


def _polecenie_podatki_wydruk_skladki(args: argparse.Namespace) -> int:
    """`podatki wydruk-skladki` — plik „składki miesiąc po miesiącu” roku
    składkowego, do którego należy `--miesiac` (odpowiednik przycisku
    „Drukuj podsumowanie” w oknie). Rok składkowy liczy `skladka_roczna.rok_skladkowy_dla`,
    tak jak adapter okna."""
    from eliczydlo.podatki import skladka_roczna
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _otworz_baze(args)
    try:
        rok_skladkowy = skladka_roczna.rok_skladkowy_dla(args.miesiac)
        sciezka = uslugi_podatki.zapisz_wydruk_skladki(
            cfg, conn, rok_skladkowy=rok_skladkowy, dzis=date.today()
        )
    except PodatkiError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Wydruk składki zdrowotnej: {sciezka}")
    return 0


def _polecenie_podatki_qr_przelew(args: argparse.Namespace) -> int:
    """`podatki qr-przelew --okres RRRR-MM --rodzaj ...`: zapisuje plik PNG
    z kodem QR przelewu (standard ZBP 2D) dla jednego zobowiązania kroku 6
    i wypisuje kwotę, odbiorcę, tytuł, ścieżkę oraz SHA-256. Ta sama
    funkcja i ten sam tekst co w oknie i na stronie
    (`uslugi.przelew_qr.generuj`). Nieustawiony rachunek składkowy ZUS
    wychodzi jako BŁĄD KONFIGURACJI, pozostałe odmowy jako ODMOWA — oba
    kończą polecenie kodem 1 i pliku nie zostawiają."""
    from eliczydlo.bledy import KonfiguracjaError, PodatkiError
    from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_przelew_qr.generuj(
            cfg,
            conn,
            args.okres,
            args.rodzaj,
            kontekst=_kontekst(cfg, f"podatki qr-przelew {args.rodzaj} {args.okres}"),
        )
    except KonfiguracjaError as blad:
        print(f"BŁĄD KONFIGURACJI: {blad}")
        print("Plik NIE powstał.")
        return 1
    except PodatkiError as blad:
        print(f"ODMOWA: {blad}")
        print("Plik NIE powstał.")
        return 1
    finally:
        conn.close()
    print(uslugi_przelew_qr.opis_wyniku(wynik))
    return 0


def _polecenie_podsumowanie_miesiac(args: argparse.Namespace) -> int:
    """`podsumowanie miesiac --okres RRRR-MM`: tekst miesiąca prostym
    językiem — te same zdania, które pokazują okno i strona oraz niosą
    PDF i list (`uslugi.podsumowanie.dane_podsumowania` składa istniejące
    wyliczenia; żaden model językowy nie bierze w tym udziału)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import podsumowanie as uslugi_podsumowanie

    cfg, conn = _otworz_baze(args)
    try:
        dane = uslugi_podsumowanie.dane_podsumowania(cfg, conn, args.okres)
    except BladProgramuError as blad:
        print(f"ODMOWA: {blad}")
        return 1
    finally:
        conn.close()
    print(dane.tekst)
    return 0


def _polecenie_podsumowanie_pdf(args: argparse.Namespace) -> int:
    """`podsumowanie pdf --okres RRRR-MM`: PDF z tym samym tekstem co
    okno, strona i CLI. Plik trafia do `20_BIEZACE/<rok>/podsumowania/`,
    a dowodem zapisu jest wpis `podsumowanie_pdf_zapisane` w
    dziennik_zdarzen, nie napis w konsoli."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import podsumowanie as uslugi_podsumowanie

    cfg, conn = _otworz_baze(args)
    try:
        sciezka = uslugi_podsumowanie.zapisz_pdf(
            cfg,
            conn,
            args.okres,
            kontekst=_kontekst(cfg, f"podsumowanie pdf {args.okres}"),
        )
    except BladProgramuError as blad:
        print(f"ODMOWA: {blad}")
        print("Plik NIE powstał.")
        return 1
    finally:
        conn.close()
    print(f"Zapisano: {sciezka}")
    print("Dowód:     wpis podsumowanie_pdf_zapisane w dziennik_zdarzen")
    return 0


def _polecenie_podsumowanie_email(args: argparse.Namespace) -> int:
    """`podsumowanie email --okres RRRR-MM --do ADRES`: podsumowanie z PDF
    w załączniku przez SMTP (`uslugi.mail`). Połączenie z serwerem
    pocztowym powstaje TYLKO w tym poleceniu; strona wysyła to samo przez
    kolejkę (rodzaj `podsumowanie_email`), okno adapterem
    `klienci.polecenia.wyslij_podsumowanie_email`. Dowodem wysyłki jest
    wpis `podsumowanie_email_wyslane` w dziennik_zdarzen."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import podsumowanie as uslugi_podsumowanie

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_podsumowanie.wyslij_email(
            cfg,
            conn,
            args.okres,
            odbiorcy=tuple(args.do),
            kontekst=_kontekst(cfg, f"podsumowanie email {args.okres}"),
            tresc=args.tresc,
        )
    except BladProgramuError as blad:
        print(f"ODMOWA: {blad}")
        return 1
    finally:
        conn.close()
    print(uslugi_podsumowanie.opis_wysylki(wynik))
    return 0


#: Pola `ustawienia firma --zmien KLUCZ=WARTOŚĆ`: klucz `sekcja.pole`
#: z `config.toml` -> pole `uslugi.ustawienia.DaneFirmy`, z którego CLI
#: bierze wartość PRZED zmianą. Ten sam zestaw co `_POLA` ekranu
#: `gui/screens/centrum_ustawienia_firmy.py`; zgodność obu list pilnuje
#: `tests/test_parytet_cli.py`.
_POLA_USTAWIEN_FIRMY: dict[str, str] = {
    "firma.nazwa": "nazwa",
    "firma.nip": "nip",
    "firma.regon": "regon",
    "firma.adres": "adres",
    "dzialalnosc.status_vat": "status_vat",
    "jpk.kod_urzedu_skarbowego": "kod_urzedu_skarbowego",
    "podatnik.email": "email",
    "firma.pkd": "pkd",
}


def _polecenie_ustawienia_firma(args: argparse.Namespace) -> int:
    """`ustawienia firma` — żądanie zmiany danych firmy (ekran
    Ustawienia firmy, „Zapisz zmiany”).

    Tak jak w oknie, program NIE zapisuje `config.toml`: zmiana zostaje w
    `dziennik_zdarzen`, a polecenie wypisuje fragment do ręcznego
    wklejenia. Wartość „z” czyta `uslugi.ustawienia.dane_firmy`, ta sama
    funkcja, z której okno wypełnia formularz."""
    from eliczydlo.uslugi import ustawienia as uslugi_ustawienia

    nowe: dict[str, str] = {}
    for wpis in args.zmien:
        klucz, znak, wartosc = wpis.partition("=")
        if not znak or klucz not in _POLA_USTAWIEN_FIRMY:
            print(
                f"BŁĄD: {wpis!r} — oczekiwano KLUCZ=WARTOŚĆ, KLUCZ jeden z: "
                + ", ".join(_POLA_USTAWIEN_FIRMY)
            )
            return 1
        nowe[klucz] = wartosc.strip()

    cfg, conn = _otworz_baze(args)
    try:
        dane = uslugi_ustawienia.dane_firmy(cfg)
        zmiany = tuple(
            uslugi_ustawienia.ZmianaUstawienia(
                klucz=klucz,
                z_wartosci=getattr(dane, _POLA_USTAWIEN_FIRMY[klucz]),
                na_wartosc=wartosc,
                obowiazuje_od=args.od,
            )
            for klucz, wartosc in nowe.items()
            if wartosc != getattr(dane, _POLA_USTAWIEN_FIRMY[klucz])
        )
        if not zmiany:
            print("Brak zmian: podane wartości są takie same jak w config.toml.")
            return 0
        wynik = uslugi_ustawienia.zapisz_dane_firmy(
            cfg,
            conn,
            zmiany,
            kontekst=_kontekst(cfg, f"ustawienia firma od {args.od}"),
            obowiazuje_od_tekst=args.od,
        )
    except UstawieniaError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    for zmiana in wynik.zastosowane:
        print(f"  {zmiana.klucz}: {zmiana.z_wartosci!r} -> {zmiana.na_wartosc!r}")
    print(
        f"Zmiana zapisana w dzienniku zdarzeń. Program nie zmienia {wynik.sciezka_pliku} "
        "sam — wklej do niego ręcznie:"
    )
    print(wynik.do_recznego_wklejenia)
    return 0


def _polecenie_ustawienia_srodowisko_ksef(args: argparse.Namespace) -> int:
    """`ustawienia srodowisko-ksef` — ślad trwałego przełączenia
    środowiska KSeF (ekran Ustawienia, po potwierdzeniu w dialogu).

    Stare środowisko to `config.toml [ksef] srodowisko_domyslne`. Ostrzeżenie
    liczy `uslugi.ustawienia.ostrzezenie_zmiany_srodowiska`, to samo co dialog
    okna, a bez `--potwierdzam-srodowisko` polecenie odmawia. Tak jak
    `ustawienia firma`, polecenie nie zapisuje `config.toml`."""
    from eliczydlo.uslugi import ustawienia as uslugi_ustawienia

    cfg, conn = _otworz_baze(args)
    try:
        stare = cfg.ksef_srodowisko_domyslne
        ostrzezenie = uslugi_ustawienia.ostrzezenie_zmiany_srodowiska(stare, args.na)
        if ostrzezenie is None:
            print(f"Brak zmiany: config.toml ma już środowisko {stare}.")
            return 0
        print(f"OSTRZEŻENIE: {ostrzezenie}")
        if not args.potwierdzam_srodowisko:
            print(
                "ODMOWA: podaj --potwierdzam-srodowisko, żeby jawnie potwierdzić "
                f"przejście {stare} -> {args.na}."
            )
            return 1
        wpis_id = uslugi_ustawienia.zmien_srodowisko_ksef(
            conn,
            stare,
            args.na,
            kontekst=_kontekst(cfg, f"ustawienia srodowisko-ksef {stare} -> {args.na}"),
        )
    finally:
        conn.close()
    print(
        f"Zmiana środowiska {stare} -> {args.na} zapisana w dzienniku (wpis {wpis_id}). "
        f'Ustaw ręcznie w config.toml: [ksef] srodowisko_domyslne = "{args.na}".'
    )
    return 0


def _polecenie_dokumenty_duplikat(args: argparse.Namespace) -> int:
    """`dokumenty duplikat` — para dokumentów to jedno zdarzenie policzone
    dwa razy (ekran Dokumenty, „To duplikat”). Żaden wiersz `dokument`
    nie jest kasowany."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_dokumenty.oznacz_duplikat(
            conn,
            args.dokument,
            args.duplikat_z,
            kontekst=_kontekst(
                cfg, f"dokumenty duplikat {args.dokument} = {args.duplikat_z}"
            ),
        )
    except (DokumentyError, ValueError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Dokument {args.dokument} oznaczony jako duplikat dokumentu {args.duplikat_z}.")
    return 0


def _polecenie_dokumenty_nie_duplikat(args: argparse.Namespace) -> int:
    """`dokumenty nie-duplikat` — para dokumentów to dwa różne zdarzenia
    mimo zbieżnego numeru (ekran Dokumenty, „To różne dokumenty”).
    Rozstrzygnięcie dotyczy tylko tej jednej pary."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_dokumenty.oznacz_nie_duplikat(
            conn,
            args.dokument,
            args.porownany_z,
            kontekst=_kontekst(
                cfg, f"dokumenty nie-duplikat {args.dokument} != {args.porownany_z}"
            ),
        )
    except (DokumentyError, ValueError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Dokumenty {args.dokument} i {args.porownany_z} oznaczone jako różne.")
    return 0


def _polecenie_monitoring_stan(args: argparse.Namespace) -> int:
    """`monitoring stan` — kalendarz publikacji na dzień, czysty odczyt
    (`uslugi.monitoring.raport_kalendarza`)."""
    from datetime import date

    from eliczydlo.uslugi import monitoring as uslugi_monitoring

    dzisiaj = date.fromisoformat(args.na_dzien) if args.na_dzien else None
    cfg, conn = _otworz_baze(args)
    try:
        wiersze = uslugi_monitoring.raport_kalendarza(conn, cfg=cfg, dzisiaj=dzisiaj)
    finally:
        conn.close()
    for wiersz in wiersze:
        print(wiersz)
    return 0


def _polecenie_monitoring_potwierdz(args: argparse.Namespace) -> int:
    """`monitoring potwierdz --pozycja …` — człowiek przejrzał publikację
    (`uslugi.monitoring.potwierdz`): pozycja znika ze skrzynki, ślad zostaje
    w dzienniku zdarzeń."""
    from eliczydlo.uslugi import monitoring as uslugi_monitoring

    cfg, conn = _otworz_baze(args)
    try:
        wiersz_id = uslugi_monitoring.potwierdz(
            conn, args.pozycja, cfg=cfg, kontekst=_kontekst(cfg, "monitoring potwierdz")
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD (kalendarz publikacji): {e}")
        return 1
    finally:
        conn.close()
    print(f"Przegląd pozycji {args.pozycja} potwierdzony (wpis {wiersz_id}).")
    return 0


def _polecenie_zdarzenia(args: argparse.Namespace) -> int:
    """`zdarzenia dodaj` i `zdarzenia pkd-potwierdz`: człowiek wpisuje datę
    zdarzenia podmiotu albo potwierdza kod PKD. Woła te same adaptery co okno
    i strona (`klienci.polecenia`). Ślad zostaje w dzienniku zdarzeń, a terminy
    liczy skrzynka."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        if args.zdarzenia_polecenie == "pkd-potwierdz":
            potwierdzenie = polecenia.potwierdz_pkd(
                cfg, conn, kontekst=_kontekst(cfg, "zdarzenia pkd-potwierdz")
            )
            print(f"Kod PKD {potwierdzenie.pkd} potwierdzony (wpis w dzienniku zdarzeń).")
            return 0
        zdarzenie = polecenia.zapisz_zdarzenie_podmiotu(
            cfg,
            conn,
            rodzaj=args.rodzaj,
            data=date.fromisoformat(args.data),
            kontekst=_kontekst(cfg, "zdarzenia dodaj"),
            forma=args.forma,
            kapital=args.kapital,
            udzial=args.udzial,
            oplaty=args.oplaty,
            bilans_tekst=args.bilans,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD (zdarzenia podmiotu): {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano zdarzenie {zdarzenie.rodzaj} z dnia {zdarzenie.data.isoformat()}.")
    print("Dowód: wpis zdarzenie_podmiotu w dziennik_zdarzen.")
    return 0


def _polecenie_diagnostyka_stan(args: argparse.Namespace) -> int:
    """`diagnostyka stan` — to samo co ekran Diagnostyka
    (`uslugi.diagnostyka.stan_systemu`). Czysty odczyt; wartości sekretów
    nigdy nie są wypisywane, tylko ich obecność i format."""
    from datetime import UTC, datetime

    from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka

    cfg, conn = _otworz_baze(args)
    try:
        stan = uslugi_diagnostyka.stan_systemu(cfg, conn, teraz=datetime.now(UTC))
    finally:
        conn.close()
    for pozycja in stan.pozycje:
        print(f"[{pozycja.status:5}] {pozycja.obszar}: {pozycja.szczegoly}")
    print(f"Zdarzenia z ostatniej doby: {stan.zdarzenia_24h}")
    if stan.nieudane_operacje:
        print("Nieudane operacje: " + ", ".join(stan.nieudane_operacje))
    return 0


def _polecenie_kpir_eksportuj_ksiega(args: argparse.Namespace) -> int:
    """`kpir eksportuj ksiega` — CSV księgi za rok (ekran KPiR,
    „Eksportuj”), ta sama funkcja i ten sam plik `kpir-{rok}.csv` co
    adapter okna i eksport po zamknięciu miesiąca."""
    from eliczydlo.kpir import eksport as kpir_eksport

    cfg, conn = _otworz_baze(args)
    try:
        sciezka = kpir_eksport.eksportuj_kpir(
            conn, args.rok, cfg.sciezka("eksport") / f"kpir-{args.rok}.csv"
        )
    finally:
        conn.close()
    print(f"Eksport KPiR {args.rok}: {sciezka}")
    return 0


def _polecenie_backup_integralnosc(args: argparse.Namespace) -> int:
    """`backup integralnosc` — `PRAGMA integrity_check` na żywej bazie z
    wpisem w dzienniku (ekran Backup, „Sprawdź integralność”). Kod 1, gdy
    wynik nie jest `ok`."""
    from eliczydlo.uslugi import backup as uslugi_backup

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_backup.sprawdz_integralnosc(
            cfg, conn, kontekst=_kontekst(cfg, "backup integralnosc")
        )
    finally:
        conn.close()
    print(f"Integralność bazy: {wynik}")
    return 0 if wynik == "ok" else 1


def _polecenie_backup_pliki(args: argparse.Namespace) -> int:
    """`backup pliki` — kopia `20_BIEZACE` i `dane/eksport` do celów
    szyfrowanych z weryfikacją `rclone check`. Ślad w dzienniku zostaje
    także po niepowodzeniu."""
    from eliczydlo.core import backup
    from eliczydlo.uslugi import backup as uslugi_backup

    cfg, conn = _otworz_baze(args)
    try:
        wyslane = uslugi_backup.wyslij_pliki(
            cfg, conn, kontekst=_kontekst(cfg, "backup pliki")
        )
    except BackupError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    for zdalna in wyslane:
        print(f"Wysłano i zweryfikowano: {zdalna}")
    return 0


def _polecenie_serwis_przepisz_sciezki(args: argparse.Namespace) -> int:
    """`serwis przepisz-sciezki` — prefiks ścieżek plików w bazie po
    przeniesieniu na inną maszynę.

    Bez `--wykonaj` to próba: liczby w trzech kategoriach, baza nietknięta."""
    from eliczydlo.uslugi import przeniesienie

    cfg, conn = _otworz_baze(args)
    try:
        wynik = przeniesienie.przepisz_sciezki(
            cfg,
            conn,
            args.z_korzenia,
            args.na_korzen,
            kontekst=_kontekst(
                cfg, f"serwis przepisz-sciezki {args.z_korzenia} -> {args.na_korzen}"
            ),
            proba=not args.wykonaj,
        )
    except PrzeniesienieError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print("PRÓBA (baza bez zmian)" if wynik.proba else "WYKONANO")
    print("Kolumny: " + ", ".join(f"{t}.{k}" for t, k in wynik.kolumny))
    print(f"pod katalogiem bieżącym: {wynik.pod_biezacymi}")
    print(f"pod innym katalogiem projektu: {wynik.pod_repo}")
    print(f"poza projektem (bez zmian): {wynik.poza_repo}")
    print(f"już pod nowym korzeniem: {wynik.juz_pod_celem}")
    print(f"wiersze do przepisania: {wynik.zmienione_wiersze}")
    for przyklad in wynik.przyklady_poza_repo:
        print(f"  poza projektem: {przyklad}")
    return 0


def _polecenie_serwis_migruj(args: argparse.Namespace) -> int:
    """`serwis migruj` — jedyna droga migracji przy `[baza]
    migracja_przy_starcie = false`:
    zrzut przed migracją, migracja, wpis w dzienniku."""
    from eliczydlo.core import config as core_config
    from eliczydlo.klienci import sesja
    from eliczydlo.uslugi import przeniesienie

    cfg = core_config.wczytaj(sciezka_config=args.config)
    conn, zastosowane, zrzut = sesja.migruj_z_zrzutem(cfg, zrodlo="cli")
    try:
        przeniesienie.zapisz_migracje(
            conn,
            kontekst=_kontekst(cfg, "serwis migruj"),
            zastosowane=zastosowane,
            zrzut=zrzut,
        )
    finally:
        conn.close()
    if not zastosowane:
        print("Baza aktualna — brak migracji do zastosowania.")
        return 0
    print(f"Zastosowano migracji: {len(zastosowane)} ({', '.join(zastosowane)})")
    print(f"Zrzut sprzed migracji: {zrzut}" if zrzut else "Nowa baza — zrzutu nie było z czego zrobić.")
    return 0


def _polecenie_serwis_sprawdz_pliki(args: argparse.Namespace) -> int:
    """`serwis sprawdz-pliki` — ile ścieżek w bazie wskazuje istniejący
    plik. Kod 1, gdy choć jednego pliku brakuje."""
    from eliczydlo.uslugi import przeniesienie

    cfg, conn = _otworz_baze(args)
    try:
        stan = przeniesienie.sprawdz_pliki(cfg, conn)
    finally:
        conn.close()
    print(f"istnieje: {stan.istnieje}")
    print(f"nie istnieje: {stan.nie_istnieje}")
    for tabela, kolumna, rowid, wartosc in stan.brakujace[: args.limit]:
        print(f"  brak: {tabela}.{kolumna}#{rowid}: {wartosc}")
    return 0 if stan.nie_istnieje == 0 else 1

def _konta_web(args: argparse.Namespace):
    """Ustawienia `[web]` i połączenie `web.db` dla poleceń `eliczydlo web …`
    Zwraca (ustawienia kont, połączenie); wołający
    zamyka połączenie. Brak sekcji `[web]` to odmowa (reguła 5)."""
    from eliczydlo.core import config as core_config
    from eliczydlo.konta import magazyn
    from eliczydlo.web.ustawienia import ustawienia_kont

    cfg = core_config.wczytaj(sciezka_config=args.config)
    ust = ustawienia_kont(cfg)
    return ust, magazyn.otworz(ust.baza_kont)


def _polecenie_web_konto_zaloz(args: argparse.Namespace) -> int:
    """`web konto-zaloz` — konto strony z hasłem z terminala (`getpass`) i
    jednorazowy link (15 min) do rejestracji passkey/TOTP. Na serwerze
    przez wrapper `eliczydlo`, który przy terminalu używa `systemd-run
    --pty` (getpass potrzebuje terminala). Formularza rejestracji w sieci
    nie ma."""
    import getpass

    from eliczydlo.web.auth import konto
    from eliczydlo.web.ustawienia import teraz_utc

    try:
        konto.sprawdz_login(args.login)
        ust, conn = _konta_web(args)
    except (KontoError, KonfiguracjaError) as e:
        print(f"BŁĄD: {e}")
        return 1
    try:
        haslo = getpass.getpass(f"Hasło konta {args.login}: ")
        if getpass.getpass("Powtórz hasło: ") != haslo:
            print("BŁĄD: hasła się różnią — konta nie założono.")
            return 1
        link = konto.zaloz(conn, args.login, haslo, teraz=teraz_utc())
    except KontoError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Założono konto {args.login!r} (bez drugiego składnika — samo hasło nie loguje).")
    print(
        "Zarejestruj passkey albo aplikację TOTP jednorazowym linkiem, ważnym do "
        f"{link.wygasa.astimezone():%Y-%m-%d %H:%M}:"
    )
    print(konto.adres_linku(ust.origin, link.token))
    return 0


def _polecenie_web_konto_odblokuj(args: argparse.Namespace) -> int:
    """`web konto-odblokuj` — zdejmuje twardą blokadę konta strony (po 5
    złych drugich składnikach) przed upływem 15 min; wpis w dzienniku
    logowań."""
    from eliczydlo.web.auth import konto
    from eliczydlo.web.ustawienia import teraz_utc

    try:
        _ust, conn = _konta_web(args)
    except KonfiguracjaError as e:
        print(f"BŁĄD: {e}")
        return 1
    try:
        bylo_do = konto.odblokuj(conn, args.login, teraz=teraz_utc())
    except KontoError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    if bylo_do is None:
        print(f"Odblokowano konto {args.login!r} (nie było zablokowane; licznik błędów od zera).")
    else:
        print(f"Odblokowano konto {args.login!r} (blokada trwała do {bylo_do.astimezone():%Y-%m-%d %H:%M}).")
    return 0


def _polecenie_web_konto_resetuj_2fa(args: argparse.Namespace) -> int:
    """`web konto-resetuj-2fa` — utrata telefonu i kodów zapasowych:
    usuwa wszystkie drugie składniki, kody, sesje konta i wydaje nowy
    jednorazowy link rejestracji (15 min). Bez ścieżki przez e-mail."""
    from eliczydlo.web.auth import konto
    from eliczydlo.web.ustawienia import teraz_utc

    try:
        ust, conn = _konta_web(args)
    except KonfiguracjaError as e:
        print(f"BŁĄD: {e}")
        return 1
    try:
        wynik = konto.resetuj_2fa(conn, args.login, teraz=teraz_utc())
    except KontoError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Usunięto drugie składniki konta {args.login!r}: {wynik.usuniete_skladniki} "
        "(oraz kody zapasowe i sesje)."
    )
    print(
        "Nowy jednorazowy link rejestracji, ważny do "
        f"{wynik.link.wygasa.astimezone():%Y-%m-%d %H:%M}:"
    )
    print(konto.adres_linku(ust.origin, wynik.link.token))
    return 0


def _polecenie_web_konto_zmien_haslo(args: argparse.Namespace) -> int:
    """`web konto-zmien-haslo` — nowe hasło konta strony z terminala
    (`getpass`, dwa razy, min. 12 znaków jak przy `konto-zaloz`).
    Unieważnia wszystkie sesje konta i niezużyte linki rejestracji; drugie
    składniki zostają. Wpis w dzienniku logowań."""
    import getpass

    from eliczydlo.konta import magazyn
    from eliczydlo.web.auth import konto
    from eliczydlo.web.ustawienia import teraz_utc

    try:
        _ust, conn = _konta_web(args)
    except KonfiguracjaError as e:
        print(f"BŁĄD: {e}")
        return 1
    try:
        # O nieznany login pytamy przed hasłem, nie po dwóch wpisaniach.
        if magazyn.konto_po_loginie(conn, args.login) is None:
            print(f"BŁĄD: Nie ma konta {args.login!r}.")
            return 1
        haslo = getpass.getpass(f"Nowe hasło konta {args.login}: ")
        if getpass.getpass("Powtórz hasło: ") != haslo:
            print("BŁĄD: hasła się różnią — hasła nie zmieniono.")
            return 1
        usuniete = konto.zmien_haslo(conn, args.login, haslo, teraz=teraz_utc())
    except KontoError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Zmieniono hasło konta {args.login!r}. Wylogowano sesji: {usuniete}; "
        "niezużyte linki rejestracji przestały działać."
    )
    return 0


def _procent(tekst: str) -> Decimal:
    """Udział w procentach z wiersza polecenia: `100` albo `49,5`."""
    from decimal import Decimal, InvalidOperation

    try:
        return Decimal(tekst.replace(",", "."))
    except InvalidOperation as blad:
        raise argparse.ArgumentTypeError(f"{tekst!r} nie jest liczbą procentów") from blad


def _polecenie_estonski(args: argparse.Namespace) -> int:
    """`estonski`: estoński CIT (ryczałt od dochodów spółek). Każde polecenie woła `uslugi.estonski`,
    tę samą usługę co okno i strona. Grupa za bramą CIT: podmiot płacący PIT nie wchodzi."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import cit as uslugi_cit
    from eliczydlo.uslugi import estonski as uslugi_estonski

    cfg, conn = _otworz_baze(args)
    dzisiaj = date.today()
    try:
        uslugi_cit.wymagaj_cit(cfg)
        if args.estonski_polecenie == "oswiadczenia":
            wspolne = set(args.tak) & set(args.nie)
            if wspolne:
                print(f"BŁĄD: warunek podany i jako tak, i jako nie: {', '.join(sorted(wspolne))}.")
                return 1
            odpowiedzi = {kod: True for kod in args.tak}
            odpowiedzi.update({kod: False for kod in args.nie})
            uslugi_estonski.zapisz_oswiadczenia(
                conn, kontekst=_kontekst(cfg, "estonski: oświadczenia"), okres_od=args.od, odpowiedzi=odpowiedzi
            )
            for kod in sorted(odpowiedzi):
                print(f"{kod}: {'tak' if odpowiedzi[kod] else 'nie'}")
            print(f"Zapisano oświadczenia za okres od {args.od.isoformat()}.")
            return 0
        if args.estonski_polecenie == "zawiadomienie":
            zaw = uslugi_estonski.zloz_zawiadomienie(
                conn,
                kontekst=_kontekst(cfg, "estonski: ZAW-RD"),
                okres_od=args.od,
                data_zlozenia=args.data_zlozenia,
                status_stawki=args.stawka,
                data_rozpoczecia=cfg.data_rozpoczecia,
                dzisiaj=dzisiaj,
            )
            print(
                f"Zawiadomienie ZAW-RD zapisane (nr {zaw.id}): ryczałt od {zaw.okres_od.isoformat()}, "
                f"stawka za {zaw.okres_od.year} rok „{args.stawka}”, kartoteka CIT: ryczałt."
            )
            return 0
        if args.estonski_polecenie == "status":
            potwierdzony = polecenia.zapisz_status_roku_estonski(
                cfg,
                conn,
                kontekst=_kontekst(cfg, f"estonski: status stawki za {args.rok}"),
                rok=args.rok,
                status_stawki=args.stawka,
            )
            print(f"Status stawki za {potwierdzony.rok} rok zapisany: „{potwierdzony.status_stawki}”.")
            return 0
        if args.estonski_polecenie == "podstawa":
            if args.estonski_podstawa_polecenie == "dodaj":
                wynik = uslugi_estonski.dodaj_podstawe(
                    conn,
                    kontekst=_kontekst(cfg, "estonski: podstawa ryczałtu"),
                    rodzaj=args.rodzaj,
                    data=args.data,
                    kwota=parsuj_kwote(args.kwota),
                    rok_zysku=args.rok_zysku,
                    opis=args.opis,
                )
                pozycja = wynik.podstawa
                print(
                    f"Pozycja podstawy nr {pozycja.id} ({pozycja.rodzaj}, {pozycja.data.isoformat()}): "
                    f"kwota {pozycja.kwota_grosze / 100:.2f} zł, ryczałt {pozycja.ryczalt_grosze / 100:.2f} zł, "
                    f"wpłata do {pozycja.termin_wplaty.strftime('%d.%m.%Y')}."
                )
                for ostrzezenie in wynik.ostrzezenia:
                    print(f"UWAGA: {ostrzezenie}")
                return 0
            if args.estonski_podstawa_polecenie == "zaplac":
                pozycja = uslugi_estonski.zaplac(
                    conn,
                    kontekst=_kontekst(cfg, "estonski: wpłata ryczałtu"),
                    podstawa_id=args.id,
                    kwota_zl=args.kwota,
                )
                print(
                    f"Wpłata zapisana: pozycja nr {pozycja.id} ma zapłacone {pozycja.zaplacono_grosze / 100:.2f} zł "
                    f"z {pozycja.ryczalt_grosze / 100:.2f} zł ryczałtu."
                )
                return 0
            if args.estonski_podstawa_polecenie == "usun":
                pozycja = uslugi_estonski.usun_podstawe(
                    conn,
                    kontekst=_kontekst(cfg, "estonski: usunięcie pozycji podstawy"),
                    podstawa_id=args.id,
                )
                print(
                    f"Pozycja podstawy nr {pozycja.id} ({pozycja.rodzaj}, {pozycja.data.isoformat()}) usunięta; "
                    "została w dzienniku zdarzeń."
                )
                return 0
            return 1
        if args.estonski_polecenie == "zestawienie":
            zestawienie = uslugi_estonski.zestawienie(conn, rok=args.rok)
            for zaw in zestawienie.zawiadomienia:
                print(f"ZAW-RD od {zaw.okres_od.isoformat()}: złożone {zaw.data_zlozenia.isoformat()}.")
            if not zestawienie.zawiadomienia:
                print(f"Brak zawiadomienia ZAW-RD za {args.rok} rok.")
            if zestawienie.status_stawki is None:
                print(f"Brak statusu stawki za {args.rok} rok: potwierdź go (`estonski status`).")
            else:
                print(f"Status stawki za {args.rok} rok: „{zestawienie.status_stawki}”.")
            for poz in zestawienie.podstawy:
                rok_zysku = "" if poz.rok_zysku is None else f", rok zysku {poz.rok_zysku}"
                print(
                    f"{poz.id}: {poz.rodzaj}, {poz.data.isoformat()}{rok_zysku}, kwota {poz.kwota_grosze / 100:.2f} zł, "
                    f"ryczałt {poz.ryczalt_grosze / 100:.2f} zł, zapłacono {poz.zaplacono_grosze / 100:.2f} zł, "
                    f"wpłata do {poz.termin_wplaty.isoformat()}, {poz.opis}"
                )
            return 0
        if args.estonski_polecenie == "cit8e":
            wynik_cit8e = uslugi_estonski.cit8e(
                cfg,
                conn,
                kontekst=_kontekst(cfg, f"estonski: CIT-8E za {args.rok}"),
                rok=args.rok,
                imie=args.imie,
                nazwisko=args.nazwisko,
                data_wypelnienia=args.data_wypelnienia,
                nadpisz=args.nadpisz,
            )
            print(f"CIT-8E za {wynik_cit8e.rok} zapisany i zwalidowany schematem: {wynik_cit8e.sciezka}")
            return 0
        return 1
    except BladProgramuError as blad:
        print(f"ODMOWA: {blad}")
        return 1
    finally:
        conn.close()


def _polecenie_rr(args: argparse.Namespace) -> int:
    """`rr`: faktury VAT RR (art. 116 ustawy o VAT). Ta sama usługa co okno i strona
    (`uslugi.vat_rr`, adaptery `klienci.polecenia.*_rr`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.klienci import polecenia as adaptery
    from eliczydlo.uslugi import vat_rr as uslugi_vat_rr

    try:
        if args.rr_polecenie == "rolnik":
            return _polecenie_rr_rolnik(args)
        cfg, conn = _otworz_baze(args)
        try:
            if args.rr_polecenie == "wystaw":
                try:
                    data_nabycia = date.fromisoformat(args.data_nabycia)
                    data_wystawienia = (
                        data_nabycia if args.data_wystawienia is None else date.fromisoformat(args.data_wystawienia)
                    )
                except ValueError:
                    print("BŁĄD: data w zapisie RRRR-MM-DD nie jest poprawną datą.")
                    return 1
                wystawiona = uslugi_vat_rr.wystaw_fakture(
                    cfg,
                    conn,
                    rolnik_id=args.rolnik,
                    data_nabycia=data_nabycia,
                    data_wystawienia=data_wystawienia,
                    produkt=args.produkt,
                    klasa_jakosc=args.klasa_jakosc,
                    jednostka=args.jednostka,
                    ilosc=args.ilosc,
                    cena=args.cena,
                    zwiazane_z_dostawa=not args.nabycie_niezwiazane_z_dostawa,
                    kontekst=_kontekst(cfg, f"rr: wystawienie faktury, rolnik {args.rolnik}"),
                )
                print(
                    f"Wystawiono fakturę VAT RR {wystawiona.numer} (id {wystawiona.id}): netto {wystawiona.wartosc_netto} zł, "
                    f"zwrot {wystawiona.kwota_zwrotu} zł ({wystawiona.stawka * 100:f}%), razem {wystawiona.wartosc_brutto} zł. "
                    f"Koszt netto {wystawiona.koszt_kpir} zł wpisany do KPiR (dzień wystawienia). "
                    "Zapłata rozstrzyga zwrot i rejestr VAT: `rr zaplac`."
                )
                return 0
            if args.rr_polecenie == "zaplac":
                try:
                    data_zaplaty = date.fromisoformat(args.data)
                except ValueError:
                    print(f"BŁĄD: --data {args.data!r} nie jest datą w zapisie RRRR-MM-DD.")
                    return 1
                zaplata = uslugi_vat_rr.zaplac_fakture(
                    cfg,
                    conn,
                    faktura_rr_id=args.id,
                    data_zaplaty=data_zaplaty,
                    forma=args.forma,
                    rachunek=args.rachunek,
                    tytul_przelewu=args.tytul,
                    kontekst=_kontekst(cfg, f"rr: zapłata faktury {args.id}"),
                )
                prawo = (
                    f"odliczenie zwrotu w okresie {zaplata.okres_vat}"
                    if zaplata.ma_prawo_odliczenia
                    else "bez odliczenia zwrotu, zwrot w KPiR"
                )
                print(f"Zapłacono fakturę VAT RR {zaplata.numer}: {prawo}. Powód: {zaplata.powod}.")
                if zaplata.zwrot_w_kpir is not None:
                    print(f"Zwrot {zaplata.zwrot_w_kpir} zł wpisany do KPiR w miesiącu wystawienia (wpis {zaplata.zwrot_kpir_wpis_id}).")
                return 0
            if args.rr_polecenie == "lista":
                wiersze = adaptery.lista_faktur_rr(
                    cfg, conn, kontekst=_kontekst(cfg, "rr: lista faktur"), rok=args.rok
                )
                if not wiersze:
                    print("Brak faktur VAT RR.")
                    return 0
                for w in wiersze:
                    odliczenie = (
                        "niezapłacona" if w.ma_prawo_odliczenia is None
                        else ("odliczenie" if w.ma_prawo_odliczenia else "bez odliczenia")
                    )
                    podpowiedz = (
                        "" if w.tytul_przelewu_podpowiedz is None
                        else f"\ttytuł przelewu: {w.tytul_przelewu_podpowiedz}"
                    )
                    print(
                        f"{w.id}\t{w.numer}\t{w.data_wystawienia}\t{w.rolnik_nazwa}\t{w.wartosc_netto}\t"
                        f"{w.kwota_zwrotu}\t{w.wartosc_brutto}\t{odliczenie}{podpowiedz}"
                    )
                return 0
            if args.rr_polecenie == "pdf":
                sciezka = adaptery.pdf_faktury_rr(
                    cfg,
                    conn,
                    kontekst=_kontekst(cfg, f"rr: wydruk faktury {args.id}"),
                    faktura_rr_id=args.id,
                )
                print(f"Zapisano wydruk: {sciezka}")
                return 0
        finally:
            conn.close()
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    print("BŁĄD: podaj podpolecenie: rr rolnik, rr wystaw, rr zaplac, rr lista albo rr pdf.")
    return 1


def _polecenie_rr_rolnik(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import vat_rr as uslugi_vat_rr

    if args.rr_rolnik_polecenie == "lista":
        from eliczydlo.klienci import polecenia

        cfg, conn = _otworz_baze(args)
        try:
            rolnicy = polecenia.lista_rolnikow_rr(cfg, conn, kontekst=_kontekst(cfg, "rr: lista rolników"))
        finally:
            conn.close()
        if not rolnicy:
            print("Brak rolników ryczałtowych: dodaj ich przez `rr rolnik dodaj`.")
            return 0
        for rolnik in rolnicy:
            identyfikator = f"NIP {rolnik.nip}" if rolnik.nip else ("PESEL" if rolnik.pesel_podany else "bez NIP i PESEL")
            print(f"{rolnik.id}\t{rolnik.nazwa}\t{identyfikator}")
        return 0
    if args.rr_rolnik_polecenie != "dodaj":
        print("BŁĄD: podaj podpolecenie: rr rolnik dodaj albo rr rolnik lista.")
        return 1
    try:
        data_oswiadczenia = date.fromisoformat(args.data_oswiadczenia)
    except ValueError:
        print(f"BŁĄD: --data-oswiadczenia {args.data_oswiadczenia!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        rolnik_id = uslugi_vat_rr.dodaj_rolnika(
            conn,
            nazwa=args.nazwa,
            adres=args.adres,
            pesel=args.pesel,
            nip=args.nip,
            rachunek=args.rachunek,
            data_oswiadczenia=data_oswiadczenia,
            wskazany_w_ksef=args.wskazany_w_ksef,
            kontekst=_kontekst(cfg, "rr: rolnik ryczałtowy"),
        )
    finally:
        conn.close()
    print(f"Zapisano rolnika {rolnik_id}: {args.nazwa}.")
    return 0


def _polecenie_ryczalt_dodaj(args: argparse.Namespace) -> int:
    """`ryczalt przychod dodaj`: wpis przychodu do ewidencji ryczałtowca.
    Ta sama usługa co okno i strona (`uslugi.ryczalt.dodaj_przychod`, adapter
    `klienci.polecenia.dodaj_przychod_ryczalt`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    try:
        data_uzyskania = date.fromisoformat(args.data)
    except ValueError:
        print(f"BŁĄD: --data {args.data!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    dzisiaj = date.today()
    try:
        data_wpisu = dzisiaj if args.data_wpisu is None else date.fromisoformat(args.data_wpisu)
    except ValueError:
        print(f"BŁĄD: --data-wpisu {args.data_wpisu!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        wpis = uslugi_ryczalt.dodaj_przychod(
            conn,
            kontekst=_kontekst(cfg, f"ryczalt: wpis przychodu punkt {args.punkt}"),
            data_uzyskania=data_uzyskania,
            kwota=parsuj_kwote(args.kwota),
            punkt=args.punkt,
            numer_dowodu=args.dowod,
            data_wpisu=data_wpisu,
            dzisiaj=dzisiaj,
            podmiot_powiazany=args.podmiot_powiazany,
            najem_prywatny=None if args.najem_prywatny is None else args.najem_prywatny == "tak",
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(
        f"Zapisano wpis {wpis.id}: uzyskanie {wpis.data_uzyskania.isoformat()}, punkt {wpis.punkt}, "
        f"stawka {wpis.stawka_procent}%, kwota {wpis.kwota}, dowód {wpis.numer_dowodu}."
    )
    return 0


def _polecenie_ryczalt_najem_ustaw(args: argparse.Namespace) -> int:
    """`ryczalt przychod najem-ustaw --id --najem tak|nie`: cecha najmu prywatnego wpisu punktu 4,
    której program nie zna (wpis sprzed migracji 0252). Ta sama funkcja co okno i strona
    (adapter `klienci.polecenia.ustaw_najem_prywatny_ryczalt`)."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        polecenia.ustaw_najem_prywatny_ryczalt(
            cfg,
            conn,
            id_wpisu=args.id,
            najem_prywatny=args.najem == "tak",
            kontekst=_kontekst(cfg, f"ryczalt: cecha najmu wpisu {args.id}"),
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(f"Ustalono cechę najmu wpisu {args.id}: {args.najem}.")
    return 0


def _polecenie_ryczalt_skoryguj(args: argparse.Namespace) -> int:
    """`ryczalt przychod skoryguj --id`: korekta wpisu ewidencji. Wiersz z kwotą ujemną
    wskazuje wpis `--id`. Ta sama usługa co okno i strona (`uslugi.ryczalt.skoryguj_przychod`,
    adapter `klienci.polecenia.skoryguj_przychod_ryczalt`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    try:
        data_uzyskania = date.fromisoformat(args.data)
    except ValueError:
        print(f"BŁĄD: --data {args.data!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    dzisiaj = date.today()
    try:
        data_wpisu = dzisiaj if args.data_wpisu is None else date.fromisoformat(args.data_wpisu)
    except ValueError:
        print(f"BŁĄD: --data-wpisu {args.data_wpisu!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        korekta = uslugi_ryczalt.skoryguj_przychod(
            conn,
            kontekst=_kontekst(cfg, f"ryczalt: korekta wpisu {args.id}"),
            id_wpisu=args.id,
            kwota=parsuj_kwote(args.kwota),
            numer_dowodu=args.dowod,
            data_uzyskania=data_uzyskania,
            data_wpisu=data_wpisu,
            dzisiaj=dzisiaj,
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(
        f"Zapisano korektę {korekta.id} wpisu {korekta.korygowany_id}: uzyskanie "
        f"{korekta.data_uzyskania.isoformat()}, punkt {korekta.punkt}, kwota {korekta.kwota}, "
        f"dowód {korekta.numer_dowodu}."
    )
    return 0


def _polecenie_ryczalt_ewidencja(args: argparse.Namespace) -> int:
    """`ryczalt ewidencja --rok`: przychody roku, od najstarszego.
    Ta sama usługa co okno i strona (`uslugi.ryczalt.ewidencja`, adapter
    `klienci.polecenia.pobierz_ewidencje_ryczalt`)."""
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    if not 1 <= args.rok <= 9999:
        print(f"BŁĄD: --rok {args.rok} jest poza zakresem 1-9999.")
        return 1
    _cfg, conn = _otworz_baze(args)
    try:
        ewidencja = uslugi_ryczalt.ewidencja(conn, args.rok)
    finally:
        conn.close()
    if not ewidencja.wiersze:
        print(f"Brak przychodów w ewidencji ryczałtu za {args.rok} rok.")
        return 0
    for w in ewidencja.wiersze:
        print(
            f"{w.id}\t{w.data_uzyskania.isoformat()}\t{w.punkt}\t{w.stawka_procent}%\t"
            f"{w.kwota}\t{w.numer_dowodu}"
        )
    print(f"Suma przychodów: {ewidencja.suma}")
    return 0


def _polecenie_ryczalt_zaliczka(args: argparse.Namespace) -> int:
    """`ryczalt zaliczka --miesiac`: ryczałt za miesiąc z ewidencji po odliczeniu składki
    zdrowotnej (art. 21 ust. 1 i art. 11 ust. 1a). Ta sama usługa co okno i strona
    (`uslugi.ryczalt.zaliczka_miesiaca`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    _cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac=args.miesiac)
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(f"Przychód ewidencji za {wynik.miesiac}: {formatuj_kwote(wynik.przychod)} zł")
    print(f"Odliczenie 50 % składki zdrowotnej (art. 11 ust. 1a): {formatuj_kwote(wynik.odliczenie_zdrowotnej)} zł")
    print(f"Zaliczka ryczałtu (art. 21 ust. 1): {formatuj_kwote(wynik.zaliczka)} zł")
    return 0


def _polecenie_ryczalt_zaliczka_kwartalna(args: argparse.Namespace) -> int:
    """`ryczalt zaliczka-kwartalna --rok --kwartal [--kurs-euro]`: suma zaliczek trzech miesięcy
    kwartału (art. 21 ust. 1a) i prawo do wpłat kwartalnych (art. 21 ust. 1b). Ta sama usługa co okno
    i strona (`klienci.polecenia.zaliczka_kwartalna_ryczalt`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        wynik = polecenia.zaliczka_kwartalna_ryczalt(
            cfg,
            conn,
            rok=args.rok,
            kwartal=args.kwartal,
            kurs_euro=args.kurs_euro,
            kontekst=_kontekst(cfg, "ryczalt zaliczka-kwartalna"),
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(f"Zaliczka ryczałtu za {wynik.rok} r., kwartał {wynik.kwartal} (art. 21 ust. 1a): {formatuj_kwote(wynik.zaliczka)} zł")
    for miesiac in wynik.miesiace:
        print(f"  {miesiac.miesiac}: przychód {formatuj_kwote(miesiac.przychod)} zł, odliczenie {formatuj_kwote(miesiac.odliczenie_zdrowotnej)} zł, zaliczka {formatuj_kwote(miesiac.zaliczka)} zł")
    print(f"Podstawa wpłat kwartalnych (art. 21 ust. 1b): {wynik.podstawa}")
    print(f"Termin wpłaty: {wynik.termin.isoformat()}")
    print(f"Tytuł przelewu: {wynik.tytul_przelewu}")
    return 0


def _polecenie_ryczalt_zdrowotna(args: argparse.Namespace) -> int:
    """`ryczalt zdrowotna --miesiac`: składka zdrowotna ryczałtu należna za miesiąc, od
    przychodów narastająco (art. 81 ust. 2f). Ta sama usługa co okno i strona
    (`uslugi.ryczalt.skladka_zdrowotna_miesiaca`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    _cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac=args.miesiac)
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(f"Przychód ewidencji narastająco do {wynik.miesiac}: {formatuj_kwote(wynik.przychod_narastajaco)} zł")
    print(f"Składka zdrowotna za {wynik.miesiac}: {formatuj_kwote(wynik.skladka)} zł")
    return 0


def _polecenie_ryczalt_pit28(args: argparse.Namespace) -> int:
    """`ryczalt pit28 --rok [--xml]`: wydruk PIT-28 z ewidencji, a z `--xml` zeznanie PIT-28(28)
    w `dane/eksport`. Ta sama usługa co okno i strona (`uslugi.ryczalt.pit28_roczny`,
    `uslugi.ryczalt.zeznanie_pit28_xml`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    if not 1 <= args.rok <= 9999:
        print(f"BŁĄD: --rok {args.rok} jest poza zakresem 1-9999.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        if args.xml:
            zeznanie = uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=args.rok, dzis=date.today())
            print(uslugi_ryczalt.tekst_zeznania_pit28(zeznanie))
            return 0
        wynik = uslugi_ryczalt.pit28_roczny(conn, rok=args.rok)
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(uslugi_ryczalt.tekst_pit28(wynik))
    return 0


def _polecenie_ryczalt_zdrowotna_roczna(args: argparse.Namespace) -> int:
    """`ryczalt zdrowotna-roczna --rok --miesiace`: roczna składka zdrowotna ryczałtu i dopłata
    względem wpłat roku (art. 81 ust. 2e i 2g). Ta sama usługa co okno i strona
    (`uslugi.ryczalt.rozliczenie_zdrowotnej_roku`)."""
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    if not 1 <= args.rok <= 9999:
        print(f"BŁĄD: --rok {args.rok} jest poza zakresem 1-9999.")
        return 1
    if not 1 <= args.miesiace <= 12:
        print(f"BŁĄD: --miesiace {args.miesiace} jest poza zakresem 1-12.")
        return 1
    _cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_ryczalt.rozliczenie_zdrowotnej_roku(conn, rok=args.rok, miesiace=args.miesiace)
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(f"Przychód ewidencji za {wynik.rok}: {formatuj_kwote(wynik.przychod_roku)} zł")
    print(f"Składka zdrowotna roczna: {formatuj_kwote(wynik.skladka_roczna)} zł")
    print(f"Zapłacono w roku: {formatuj_kwote(wynik.zaplacona)} zł")
    print(f"Dopłata (ujemna oznacza nadpłatę): {formatuj_kwote(wynik.doplata)} zł")
    return 0


def _polecenie_ryczalt_jpk_ewp(args: argparse.Namespace) -> int:
    """`ryczalt jpk-ewp --od --do`: JPK_EWP(4) za okres, z walidacją XSD przed zapisem.
    Ta sama usługa co okno i strona (`uslugi.ryczalt.zapisz_jpk_ewp`, adapter
    `klienci.polecenia.zapisz_jpk_ewp`). Czas wytworzenia idzie w UTC, bo nagłówek ma literę Z."""
    from datetime import UTC, datetime

    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    try:
        od = date.fromisoformat(args.od)
        do = date.fromisoformat(args.do)
    except ValueError:
        print(f"BŁĄD: --od {args.od!r} albo --do {args.do!r} nie jest datą w zapisie RRRR-MM-DD.")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_ryczalt.zapisz_jpk_ewp(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "ryczalt: JPK_EWP(4)"),
            od=od,
            do=do,
            data_wytworzenia=datetime.now(UTC),
            dzisiaj=date.today(),
            pierwsze_zlozenie=args.pierwsze_zlozenie,
            korekta=args.korekta,
        )
    except BladProgramuError as blad:
        print(f"BŁĄD: {blad}")
        return 1
    finally:
        conn.close()
    print(f"JPK_EWP(4) zapisany: {wynik.sciezka}")
    print(f"Wierszy: {wynik.liczba_wierszy}, suma przychodów: {wynik.suma}, SHA-256: {wynik.sha256}")
    return 0


def _polecenie_import_historii_fa3(args: argparse.Namespace) -> int:
    """Podgląd partii plików FA(3), z --zatwierdz wstawienie do
    rejestru `faktura_import`. Bez --zatwierdz nic nie zapisuje."""
    from pathlib import Path

    from eliczydlo.uslugi import import_historii as uslugi_import

    sciezki = [Path(p) for p in args.pliki]
    for sciezka in sciezki:
        if not sciezka.is_file():
            print(f"Pliku nie ma: {sciezka}")
            return 2
    pliki = [(p.name, p.read_bytes()) for p in sciezki]

    cfg, conn = _otworz_baze(args)
    podglad = uslugi_import.podglad_faktur_fa3(cfg, conn, pliki)
    conn.close()

    _wypisz_podglad_importu(podglad)
    if not args.zatwierdz:
        print("Podgląd niczego nie zapisał. Zatwierdzenie: ten sam rozkaz z --zatwierdz.")
        return 0

    if podglad.liczba_odmow:
        print("Zatwierdzenie odmówione: partia ma pliki nieczytelne (patrz wyżej).")
        return 2

    cfg, conn = _otworz_baze(args)
    wynik = uslugi_import.zatwierdz_faktury_fa3(
        cfg, conn, pliki, kontekst=_kontekst(cfg, f"import historii FA(3): {len(pliki)} plików")
    )
    conn.close()
    for w in wynik.importowane:
        print(f"Zaimportowano: [{w.id}] {w.numer} — {w.nabywca_nazwa}, brutto {w.brutto} {w.waluta}")
    if wynik.pominiete_duplikaty:
        print("Pominięte duplikaty: " + ", ".join(wynik.pominiete_duplikaty))
    print(f"Wpisów w rejestrze importu: {len(wynik.importowane)}, pominiętych duplikatów: {len(wynik.pominiete_duplikaty)}.")
    return 0


def _wypisz_podglad_importu(podglad) -> None:
    """Tabela podglądu wspólna dla biegu z i bez --zatwierdz."""
    from eliczydlo.uslugi import import_historii as uslugi_import

    if not podglad.wiersze:
        print("Partia jest pusta.")
        return
    for w in podglad.wiersze:
        if w.stan == uslugi_import.STAN_ODMOWA:
            print(f"ODMOWA  {w.nazwa_pliku}: {w.powod}")
            continue
        stan = "nowa" if w.stan == uslugi_import.STAN_NOWA else "DUPLIKAT"
        uwaga = f" (uwaga: {w.powod})" if w.powod else ""
        nip = w.nabywca_nip or "(bez NIP)"
        print(
            f"{stan.upper():9} {w.nazwa_pliku}: {w.numer} z {w.data_wystawienia.isoformat()}, "
            f"{w.nabywca_nazwa} ({nip}), netto {w.netto} + VAT {w.vat} = {w.brutto} {w.waluta}, "
            f"pozycji {w.liczba_pozycji}{uwaga}"
        )
    print(
        f"Podgląd: {podglad.liczba_nowych} nowych, {podglad.liczba_duplikatow} duplikatów, "
        f"{podglad.liczba_odmow} odmów."
    )


def _polecenie_import_historii_lista(args: argparse.Namespace) -> int:
    """Rejestr zaimportowanej historii faktur."""
    from eliczydlo.uslugi import import_historii as uslugi_import

    cfg, conn = _otworz_baze(args)
    wiersze = uslugi_import.wiersze_importu(conn, args.rok)
    conn.close()
    if not wiersze:
        print("Rejestr importu jest pusty.")
        return 0
    for w in wiersze:
        nip = w.nabywca_nip or "(bez NIP)"
        print(
            f"[{w.id}] {w.numer} ({w.rok}) z {w.data_wystawienia.isoformat()} — "
            f"{w.nabywca_nazwa} ({nip}), netto {w.netto} + VAT {w.vat} = {w.brutto} {w.waluta}"
        )
    return 0


# ---------------------------------------------------------------------
# Kartoteka: pozycje faktur, kontrahent zapisany ręcznie, plan
# „wystaw podobną” i szablony faktur cyklicznych
# ---------------------------------------------------------------------


def _polecenie_pozycje_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        pozycja_id = klienci_polecenia.dodaj_pozycje_kartoteki(
            cfg,
            conn,
            nazwa=args.nazwa,
            jm=args.jm,
            cena_netto=args.cena,
            stawka_vat=args.stawka,
            zalacznik_15=args.zalacznik_15,
            kontekst=_kontekst(cfg, "pozycje dodaj"),
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano pozycję kartoteki nr {pozycja_id}: {args.nazwa.strip()}.")
    return 0


def _polecenie_pozycje_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka

    _cfg, conn = _otworz_baze(args)
    try:
        pozycje = uslugi_kartoteka.lista_pozycji(conn, tylko_aktywne=args.aktywne)
    finally:
        conn.close()
    if not pozycje:
        print("Kartoteka pozycji jest pusta.")
        return 0
    for p in pozycje:
        stan = "" if p.aktywna else "  [NIEAKTYWNA]"
        zalacznik = ", załącznik 15" if p.zalacznik_15 else ""
        print(
            f"{p.id:>4}  {p.nazwa} — {p.jm}, {p.cena_netto} netto, "
            f"VAT {p.stawka_vat}{zalacznik}{stan}"
        )
    return 0


def _polecenie_pozycje_cena(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        pozycja = klienci_polecenia.ustaw_cene_pozycji_kartoteki(
            cfg, conn, args.id, args.cena, kontekst=_kontekst(cfg, "pozycje cena")
        )
    except (FakturyError, NieprawidloweDaneError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Cena pozycji nr {pozycja.id} ({pozycja.nazwa}): {pozycja.cena_netto} netto.")
    return 0


def _polecenie_pozycje_stan(args: argparse.Namespace, *, aktywna: bool) -> int:
    from eliczydlo.bledy import FakturyError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        pozycja = klienci_polecenia.zmien_stan_pozycji_kartoteki(
            cfg, conn, args.id, aktywna=aktywna, kontekst=_kontekst(cfg, "pozycje stan")
        )
    except FakturyError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Pozycja nr {pozycja.id} ({pozycja.nazwa}) "
        f"{'aktywna' if pozycja.aktywna else 'nieaktywna'}."
    )
    return 0


def _polecenie_kontrahenci_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        kontrahent = klienci_polecenia.zapisz_kontrahenta(
            cfg,
            conn,
            nip=args.nip,
            nazwa=args.nazwa,
            adres=args.adres,
            kontekst=_kontekst(cfg, "kontrahenci dodaj"),
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano kontrahenta {kontrahent.nip}: {kontrahent.nazwa}.")
    print(f"  adres: {kontrahent.adres}")
    if kontrahent.status_vat:
        print(f"  status VAT (z ostatniego sprawdzenia białej listy): {kontrahent.status_vat}")
    else:
        print("  status VAT: nieznany (sprawdź `kontrahenci sprawdz`).")
    return 0


def _polecenie_kontrahenci_lista(args: argparse.Namespace) -> int:
    from eliczydlo.kontrahenci import cache as kontrahenci_cache

    _cfg, conn = _otworz_baze(args)
    try:
        kontrahenci = kontrahenci_cache.wszyscy(conn)
    finally:
        conn.close()
    if not kontrahenci:
        print("Kartoteka kontrahentów jest pusta.")
        return 0
    for k in kontrahenci:
        status = k.status_vat or "status VAT nieznany"
        print(f"{k.nip}  {k.nazwa or '(bez nazwy)'} — {k.adres} [{status}, {k.data_zapisu}]")
    return 0


def _data_z_argumentu(nazwa: str, tekst: str | None) -> date | None:
    """Data RRRR-MM-DD z argumentu `nazwa`; `None`, gdy argumentu nie podano.
    Zła data to `ValueError` z treścią dla użytkownika: wołający drukuje ją
    jako BŁĄD przed otwarciem bazy, zamiast śladów stosu z `date.fromisoformat`."""
    if tekst is None:
        return None
    try:
        return date.fromisoformat(tekst)
    except ValueError:
        raise ValueError(f"{nazwa} {tekst!r} nie jest datą w zapisie RRRR-MM-DD.") from None


def _polecenie_faktury_podobna(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
    from eliczydlo.klienci import polecenia as klienci_polecenia
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka

    # Domyślne daty jak w `faktury wystaw` („dziś”, sprzedaż =
    # wystawienie); reszta treści przechodzi ze źródła. Zatwierdzenie
    # planu z datą inną niż dzisiejsza będzie i tak wymagać jawnego
    # --data-wystawienia przy `wystaw-z-planu`.
    try:
        data_wystawienia = _data_z_argumentu("--data", args.data) or date.today()
        data_sprzedazy = (
            _data_z_argumentu("--data-sprzedazy", args.data_sprzedazy) or data_wystawienia
        )
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        plan_id = klienci_polecenia.zaplanuj_podobna(
            cfg,
            conn,
            numer_zrodlowy=args.faktura,
            data_wystawienia=data_wystawienia,
            data_sprzedazy=data_sprzedazy,
            gtu=args.gtu or "",
            tp=args.tp,
            kontekst=_kontekst(cfg, f"faktury podobna z {args.faktura}"),
        )
        plan = uslugi_kartoteka.plan_po_id(conn, plan_id)
        netto, vat, brutto = uslugi_kartoteka.suma_planu(
            plan.pozycje, date.fromisoformat(str(plan.pola["data_sprzedazy"]))
        )
    except (FakturyError, NieprawidloweDaneError) as e:
        print(f"ODMOWA: {e}")
        return 1
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Plan nr {plan_id} zapisany (stan: czeka).")
    print(
        f"  nabywca: {plan.pola['nabywca_nazwa']} (NIP {plan.nabywca_nip}), "
        f"data wystawienia: {plan.pola['data_wystawienia']}, pozycji: {len(plan.pozycje)}"
    )
    print(f"  netto: {netto}  VAT: {vat}  brutto: {brutto}")
    print("  Nic nie wysłano i numer nie został zarezerwowany.")
    print(f"  treść planu: faktury plan podgląd --id {plan_id}")
    print(
        f"  wysyłka po zatwierdzeniu: faktury wystaw-z-planu --plan {plan_id} "
        "[--tryb offline]"
    )
    print("  GTU i TP podaj przy zapisie planu (--gtu, --tp) albo szablonu cyklicznego — nie przechodzą ze źródła.")
    return 0


def _polecenie_faktury_wystaw_z_planu(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import (
        BladFormularzaFakturyError,
        FakturyError,
        KonfiguracjaError,
        KpirError,
        KsefError,
        PodatkiError,
    )
    from eliczydlo.faktury import wystaw as faktury_wystaw
    from eliczydlo.klienci import formularze_faktury
    from eliczydlo.klienci import polecenia as klienci_polecenia
    from eliczydlo.uslugi import faktury as uslugi_faktury

    try:
        data_nadpisana = _data_z_argumentu("--data-wystawienia", args.data_wystawienia)
        data_sprzedazy_nadpisana = _data_z_argumentu("--data-sprzedazy", args.data_sprzedazy)
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1
    cfg, conn = _otworz_baze(args)

    # Ta sama brama środowiska co `faktury wystaw`: plan ma być
    # zatwierdzony TREŚCIĄ, a skąd wyjechał, decyduje osobno właściciel.
    kod_odmowy = _wymus_potwierdzenie_srodowiska(cfg, args)
    if kod_odmowy is not None:
        conn.close()
        return kod_odmowy

    try:
        wynik = klienci_polecenia.wystaw_fakture_z_planu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"faktury wystaw-z-planu {args.plan}"),
            plan_id=args.plan,
            srodowisko=args.srodowisko,
            potwierdzono_9a=args.potwierdz_9a,
            tryb=args.tryb,
            data_wystawienia_nadpisana=data_nadpisana,
            data_sprzedazy_nadpisana=data_sprzedazy_nadpisana,
        )
    except PodatkiError as e:
        if e.kod != "podatki.ryzyko_utraty_liniowego":
            raise
        print(f"ZABLOKOWANE (art. 9a ust. 3 ustawy o PIT): {e}")
        print(
            "Jeśli zakres usług NIE pokrywa się z obowiązkami pracowniczymi, "
            "powtórz polecenie z --potwierdz-9a."
        )
        conn.close()
        return 1
    except faktury_wystaw.FakturaOdrzuconaError as e:
        print(f"KSeF ODRZUCIŁ fakturę {e.numer}.")
        print(f"  powód: {e.powod or 'nie podano'}")
        print("  Faktura NIE istnieje w KSeF i NIE została zaksięgowana.")
        print(
            f"  Plan nr {args.plan} jest oznaczony `odrzucona`; treść zostaje "
            "w bazie do poprawki — przygotuj nowy plan (`faktury podobna`, "
            f"`faktury cykliczne uruchom`) albo użyj `faktury wystaw "
            f"--zastepuje {e.numer}`. Numer {e.numer} jest zużyty i nie wraca "
            "do puli."
        )
        conn.close()
        return 1
    except (
        FakturyError,
        KonfiguracjaError,
        KpirError,
        KsefError,
        BladFormularzaFakturyError,
    ) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1

    wystawienie = wynik.wystawienie
    print(f"Wystawiono fakturę {wystawienie.numer} — status: {wystawienie.status}")
    if wystawienie.nr_ksef:
        print(f"  numer KSeF: {wystawienie.nr_ksef}")
    _wypisz_termin_dosylki(conn, wystawienie.faktura_id)
    if wystawienie.sciezka_upo:
        print(f"  UPO: {wystawienie.sciezka_upo}")
    for ostrzezenie in wystawienie.ostrzezenia_bialej_listy:
        print(f"  OSTRZEŻENIE: {ostrzezenie}")
    for ostrzezenie in wystawienie.ostrzezenia_bezpieczenstwa:
        print(f"  OSTRZEŻENIE (sekrety): {ostrzezenie}")
    # Faktura już istnieje: pól, których zapis nie wytworzył, nie drukuje się jako wyniku, a kod wyjścia to 1.
    zastrzezenie = uslugi_faktury.zastrzezenie_po_wysylce(wynik)
    if wynik.sciezka_pdf is not None or zastrzezenie is None:
        print(f"  PDF: {_tekst_pdf(wynik.sciezka_pdf)}")
    if isinstance(wynik, uslugi_faktury.WynikWystawieniaIZaksiegowania):
        if wynik.kpir_wpis_id is not None:
            print(
                f"  zaksięgowano w KPIR: kpir_wpis id={wynik.kpir_wpis_id} "
                f"(kol. 3 = {wystawienie.nr_ksef or '(puste — uzupełni ksef dosylka)'})"
            )
        if wynik.ostrzezenie_zapisu is not None:
            print(f"  OSTRZEŻENIE (termin zapisu KPiR): {wynik.ostrzezenie_zapisu}")
        if wynik.rejestr_vat_id is not None:
            print(f"  zasilono rejestr VAT (sprzedaż): rejestr_vat_sprzedaz id={wynik.rejestr_vat_id}")
        _wypisz_eksport(wynik.eksport)
    else:
        if wynik.dekret_id is not None:
            print(f"  dekret księgowań rachunkowych: id={wynik.dekret_id}")
        if wynik.rejestr_vat_id is not None:
            print(f"  zasilono rejestr VAT (sprzedaż): rejestr_vat_sprzedaz id={wynik.rejestr_vat_id}")
        if wynik.rozrachunek_id is not None:
            print(f"  rozrachunek: id={wynik.rozrachunek_id}")
    if zastrzezenie is not None:
        for linia in zastrzezenie.splitlines():
            print(f"  {linia}")
        print(
            f"  plan nr {args.plan} zostaje `wystawiana`: księgi nie są domknięte. Po karencji "
            f"(30 minut) `faktury plan wznow --id {args.plan}` dopisze brakujące wpisy bez ponownej wysyłki."
        )
    else:
        print(f"  plan nr {args.plan} oznaczony `wystawiona`.")

    _zapisz_slad_srodowiska_cli(
        cfg, args, opis="faktury wystaw-z-planu — jednorazowe środowisko", conn=conn
    )
    conn.close()
    return 1 if zastrzezenie is not None else 0


def _wiersze_pozycji_szablonu(conn: sqlite3.Connection, args: argparse.Namespace) -> list[dict]:
    """`--pozycja` i `--z-kartoteki` polecenia `faktury cykliczne dodaj`
    -> wiersze w kształcie formularza. Najpierw idą wszystkie pozycje
    podane wprost, potem migawki z kartoteki (cena z chwili zapisu
    szablonu); kolejność wewnątrz każdej grupy z wiersza poleceń."""
    from eliczydlo.faktury import kartoteka as fak_kartoteka

    wiersze: list[dict] = []
    uzycia = [(None, wpis) for wpis in args.pozycja] + [
        (wpis, None) for wpis in (args.z_kartoteki or [])
    ]
    if not uzycia:
        raise ValueError(
            "Podaj co najmniej jedną pozycję: --pozycja NAZWA:ILOSC:JM:CENA:STAWKA[:ZALACZNIK] "
            "albo --z-kartoteki ID:ILOSC."
        )
    for wpis_kartoteki, wpis_pozycji in uzycia:
        if wpis_pozycji is not None:
            for pozycja in _parsuj_pozycje([wpis_pozycji]):
                wiersze.append(
                    {
                        "nazwa": pozycja.nazwa,
                        "ilosc": str(pozycja.ilosc),
                        "jm": pozycja.jm,
                        "cena_netto": str(pozycja.cena_netto),
                        "stawka_vat": pozycja.stawka_vat,
                        "zalacznik_15": pozycja.zalacznik_15,
                    }
                )
            continue
        czesci = wpis_kartoteki.split(":", 1)
        if len(czesci) != 2:
            raise ValueError(
                f"--z-kartoteki {wpis_kartoteki!r}: oczekiwano ID:ILOSC, np. 3:1."
            )
        id_tekst, ilosc = czesci
        try:
            pozycja_id = int(id_tekst)
        except ValueError:
            raise ValueError(
                f"--z-kartoteki {wpis_kartoteki!r}: ID ma być liczbą całkowitą."
            ) from None
        wiersze.append(fak_kartoteka.wiersz_pozycji_z_kartoteki(conn, pozycja_id, ilosc))
    return wiersze


def _polecenie_faktury_cykliczne_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    try:
        od = date.fromisoformat(args.od)
    except ValueError:
        print(f"BŁĄD: --od {args.od!r} nie jest datą RRRR-MM-DD.")
        return 1

    cfg, conn = _otworz_baze(args)
    try:
        try:
            wiersze = _wiersze_pozycji_szablonu(conn, args)
        except (ValueError, FakturyError, NieprawidloweDaneError) as e:
            print(f"BŁĄD: {e}")
            return 1
        try:
            szablon_id = klienci_polecenia.dodaj_szablon_cykliczny(
                cfg,
                conn,
                nazwa=args.nazwa,
                nabywca_nip=args.nip,
                nabywca_nazwa=args.nazwa_nabywcy,
                nabywca_adres_l1=args.adres_l1,
                nabywca_adres_l2=args.adres_l2,
                tryb_vat=args.tryb_vat,
                miejsce_wystawienia=args.miejsce,
                sprzedawca_adres_l1=args.sprzedawca_adres_l1,
                sprzedawca_adres_l2=args.sprzedawca_adres_l2,
                termin_platnosci_dni=args.termin_dni,
                pozycje=wiersze,
                gtu=args.gtu or "",
                tp=args.tp,
                usluga_budowlana=args.usluga_budowlana,
                co_ile_miesiecy=args.co_ile_miesiecy,
                dzien_wystawienia=args.dzien,
                od=od,
                kontekst=_kontekst(cfg, "faktury cykliczne dodaj"),
            )
        except (FakturyError, NieprawidloweDaneError) as e:
            print(f"ODMOWA: {e}")
            return 1
    finally:
        conn.close()
    print(f"Zapisano szablon cykliczny nr {szablon_id}: {args.nazwa.strip()}.")
    print(
        f"  terminy co {args.co_ile_miesiecy} mies., dzień {args.dzien}, "
        f"od {od.isoformat()}."
    )
    print("  Faktury nie wystawiają się same: `faktury cykliczne uruchom` "
          "przygotowuje plany w bazie, wysyłka biegnie przez "
          "`faktury wystaw-z-planu --plan <nr>`.")
    return 0


def _polecenie_faktury_cykliczne_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka

    _cfg, conn = _otworz_baze(args)
    try:
        szablony = uslugi_kartoteka.lista_szablonow(conn, tylko_aktywne=args.aktywne)
    finally:
        conn.close()
    if not szablony:
        print("Brak szablonów faktur cyklicznych.")
        return 0
    for s in szablony:
        stan = "" if s.aktywny else "  [ZATRZYMANY]"
        print(
            f"{s.id:>4}  {s.nazwa} — {s.nabywca_nazwa} (NIP {s.nabywca_nip}), "
            f"co {s.co_ile_miesiecy} mies., dzień {s.dzien_wystawienia}, "
            f"od {s.od.isoformat()}, pozycji: {len(s.pozycje)}{stan}"
        )
    return 0


def _polecenie_faktury_cykliczne_stan(args: argparse.Namespace, *, zatrzymaj: bool) -> int:
    from eliczydlo.bledy import FakturyError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        if zatrzymaj:
            szablon = klienci_polecenia.zatrzymaj_szablon_cykliczny(
                cfg, conn, args.id, kontekst=_kontekst(cfg, "faktury cykliczne zatrzymaj")
            )
        else:
            szablon = klienci_polecenia.wznow_szablon_cykliczny(
                cfg, conn, args.id, kontekst=_kontekst(cfg, "faktury cykliczne wznow")
            )
    except FakturyError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Szablon nr {szablon.id} ({szablon.nazwa}) "
        f"{'zatrzymany' if not szablon.aktywny else 'aktywny'}."
    )
    return 0


def _polecenie_faktury_cykliczne_uruchom(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import FakturyError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    try:
        do_dnia = _data_z_argumentu("--do", args.do) or date.today()
    except ValueError as e:
        print(f"BŁĄD: {e}")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        zalegle_terminy = klienci_polecenia.pobierz_zalegle_terminy(
            cfg, conn, do_dnia=do_dnia, kontekst=_kontekst(cfg, "faktury cykliczne uruchom")
        )
        for zalegle in zalegle_terminy:
            print(
                f"UWAGA: szablon nr {zalegle.szablon_id} ({zalegle.szablon_nazwa}): "
                f"zaległe terminy bez planu: {zalegle.liczba} (sprzed "
                f"{zalegle.pierwszy_dzien_miesiaca.isoformat()}, najstarszy "
                f"{zalegle.najstarszy.isoformat()}). Program nie wie, czy te faktury "
                "wystawiono poza nim, więc przygotuje plan na każdy z nich. Zbędny "
                "plan odrzuć: `faktury plan odrzuc --id <nr>`; odrzucony termin nie wróci."
            )
        wyniki = klienci_polecenia.przygotuj_plany_cykliczne(
            cfg, conn, do_dnia=do_dnia, kontekst=_kontekst(cfg, "faktury cykliczne uruchom")
        )
    except FakturyError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    if not wyniki:
        print(
            f"Brak terminów do {do_dnia.isoformat()} — wszystkie terminy mają "
            "już plany albo szablony są zatrzymane."
        )
        return 0
    liczba_planow = 0
    for wynik in wyniki:
        print(f"Szablon nr {wynik.szablon_id} ({wynik.szablon_nazwa}):")
        for termin, plan_id in wynik.plany:
            print(f"  plan nr {plan_id} na {termin.isoformat()} (stan: czeka)")
        liczba_planow += len(wynik.plany)
    print(
        f"Przygotowano {liczba_planow} planów. Nic nie wysłano i numery nie "
        "zostały zarezerwowane — każdą fakturę wystawia i wysyła "
        "`faktury wystaw-z-planu --plan <nr>` po zatwierdzeniu treści "
        "(`faktury plan podgląd --id <nr>`)."
    )
    return 0


# --- Plan faktur: lista, podgląd, odrzucenie ------------------------


def _polecenie_faktury_plan_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka

    _cfg, conn = _otworz_baze(args)
    try:
        plany = uslugi_kartoteka.lista_planow(
            conn, tylko_czekajace=not args.wszystkie
        )
    finally:
        conn.close()
    if not plany:
        print("Brak planów czekających na zatwierdzenie." if not args.wszystkie
              else "Brak planów.")
        return 0
    for p in plany:
        if p.zrodlo == "cykliczna":
            skad = f"cykliczna (szablon {p.szablon_id}, termin {p.termin})"
        else:
            skad = f"podobna z {p.numer_zrodlowy}"
        numer = f", faktura {p.numer}" if p.numer else ""
        print(
            f"{p.id:>4}  [{p.status}] {skad} — {p.pola['nabywca_nazwa']} "
            f"(NIP {p.nabywca_nip}), data wystawienia {p.pola['data_wystawienia']}"
            f"{numer}"
        )
    return 0


def _polecenie_faktury_plan_podglad(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka

    cfg, conn = _otworz_baze(args)
    try:
        plan = uslugi_kartoteka.plan_po_id(conn, args.id)
        netto, vat, brutto = uslugi_kartoteka.suma_planu(
            plan.pozycje, date.fromisoformat(str(plan.pola["data_sprzedazy"]))
        )
        termin = uslugi_kartoteka.termin_z_planu(
            plan, date.fromisoformat(str(plan.pola["data_wystawienia"]))
        )
    finally:
        conn.close()
    if plan.zrodlo == "cykliczna":
        skad = f"cykliczna (szablon nr {plan.szablon_id}, termin {plan.termin})"
    else:
        skad = f"podobna z {plan.numer_zrodlowy}"
    print(f"Plan nr {plan.id} — stan: {plan.status} ({skad})")
    p = plan.pola
    print(f"  nabywca: {p['nabywca_nazwa']} (NIP {plan.nabywca_nip})")
    print(f"    adres: {p['nabywca_adres_l1']} / {p['nabywca_adres_l2']}")
    print(f"  data wystawienia: {p['data_wystawienia']}, data sprzedaży: {p['data_sprzedazy']}")
    if plan.termin_platnosci_dni is None:
        print("  termin płatności: faktura bez terminu")
    else:
        opis_terminu = (
            f"{plan.termin_platnosci_dni} dni od daty wystawienia -> "
            f"{termin.isoformat() if termin else '?'}"
        )
        print(f"  termin płatności: {opis_terminu}")
    print(
        f"  miejsce: {p['miejsce_wystawienia']}; tryb VAT: {p['tryb_vat']}; "
        f"GTU: {plan.gtu or 'brak'}; TP: {'tak' if plan.tp else 'nie'}; "
        f"usługa budowlana: {'tak' if plan.usluga_budowlana else 'nie'}"
    )
    print("  pozycje:")
    for numer, w in enumerate(plan.pozycje, start=1):
        print(
            f"   {numer}. {w['nazwa']} x {w['ilosc']} {w['jm']} @ "
            f"{w['cena_netto']} netto (VAT {w['stawka_vat']})"
            + (", załącznik 15" if w["zalacznik_15"] else "")
        )
    print(f"  netto: {netto}  VAT: {vat}  brutto: {brutto}")
    if plan.status == "czeka":
        print(f"  wystawienie: faktury wystaw-z-planu --plan {plan.id}")
        print(f"  odrzucenie:  faktury plan odrzuc --id {plan.id}")
    elif plan.status == "wystawiana":
        print(f"  wznowienie:  faktury plan wznow --id {plan.id} (pyta KSeF, nie wysyła ponownie)")
    return 0


def _polecenie_faktury_plan_wznow(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import FakturyError, KpirError, KsefError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        wynik = klienci_polecenia.wznow_plan_faktury(
            cfg, conn, args.id, kontekst=_kontekst(cfg, f"faktury plan wznow {args.id}")
        )
    except (FakturyError, KsefError, KpirError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Plan nr {wynik.plan_id} (stan: {wynik.stan}). {wynik.opis}")
    return 0


def _polecenie_faktury_plan_odrzuc(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import FakturyError
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka

    cfg, conn = _otworz_baze(args)
    try:
        plan = uslugi_kartoteka.porzuc_plan(
            conn, args.id, kontekst=_kontekst(cfg, "faktury plan odrzuc")
        )
    except FakturyError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Plan nr {plan.id} porzucony (stan: {plan.status}).")
    return 0


def _polecenie_umowy_dodaj(args: argparse.Namespace) -> int:
    """`umowy dodaj` — umowa albo polisa z datą wygaśnięcia (albo jawnie
    bezterminowa), opcjonalnie z plikiem: kopia idzie do `dane/zalaczniki/`
    przez rejestr dokumentów (`uslugi.umowy.dodaj_umowe`)."""
    from pathlib import Path

    from eliczydlo.klienci import polecenia as klienci_polecenia
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    cfg, conn = _otworz_baze(args)
    try:
        wynik = klienci_polecenia.dodaj_umowe(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "umowy dodaj"),
            rodzaj=args.rodzaj,
            nazwa=args.nazwa,
            data_wygasniecia_tekst=args.wygasa,
            bezterminowa=args.bezterminowa,
            kontrahent=args.kontrahent,
            numer=args.numer,
            plik=None if args.plik is None else Path(args.plik),
            uwagi=args.uwagi,
        )
    except DuplikatDokumentuError as e:
        print(f"ODMOWA: {e}")
        return 1
    except (
        NieprawidloweDaneError,
        FileNotFoundError,
        DokumentyError,
    ) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano {args.rodzaj} nr {wynik.umowa_id}: {args.nazwa.strip()}.")
    if wynik.dokument_id is not None:
        print(f"Plik w rejestrze dokumentów: #{wynik.dokument_id}.")
    for ostrzezenie in wynik.ostrzezenia:
        print(f"  {ostrzezenie}")
    return 0


def _polecenie_umowy_lista(args: argparse.Namespace) -> int:
    """`umowy lista` — rejestr umów i polis, od najbliższego wygaśnięcia."""
    from eliczydlo.uslugi import umowy as uslugi_umowy

    _cfg, conn = _otworz_baze(args)
    try:
        pozycje = uslugi_umowy.lista_umow(conn)
    finally:
        conn.close()
    if not pozycje:
        print("Rejestr umów i polis jest pusty.")
        return 0
    print(f"{'Nr':>4}  {'Rodzaj':<7}  {'Wygasa':<12}  Nazwa")
    for u in pozycje:
        wygasa = "bezterminowa" if u.data_wygasniecia is None else u.data_wygasniecia.isoformat()
        print(
            f"{u.id:>4}  {u.rodzaj:<7}  {wygasa:<12}  {u.nazwa}"
            + (f" — {u.kontrahent}" if u.kontrahent else "")
            + (f", nr {u.numer}" if u.numer else "")
            + (f"  [dokument #{u.dokument_id}]" if u.dokument_id is not None else "")
            + (
                f"  [zamknięta {u.zamknieta_dnia.isoformat()}]"
                if u.zamknieta_dnia is not None
                else ""
            )
        )
    return 0


def _polecenie_umowy_zamknij(args: argparse.Namespace) -> int:
    """`umowy zamknij --id N` — umowa odnowiona, wypowiedziana albo
    świadomie wygasła; Skrzynka przestaje o niej mówić
    (`uslugi.umowy.zamknij_umowe`)."""
    from datetime import date

    from eliczydlo.klienci import polecenia as klienci_polecenia

    cfg, conn = _otworz_baze(args)
    try:
        umowa = klienci_polecenia.zamknij_umowe(
            cfg,
            conn,
            args.id,
            dzisiaj=date.today(),
            kontekst=_kontekst(cfg, "umowy zamknij"),
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Zamknięto {umowa.rodzaj} nr {umowa.id}: {umowa.nazwa} "
        f"(dnia {umowa.zamknieta_dnia}). Skrzynka nie będzie o niej przypominać."
    )
    return 0


def _polecenie_place_umowa_dodaj(args: argparse.Namespace) -> int:
    """`place umowa dodaj` — osoba zgłaszana przez płatnika i jej umowa.
    PESEL czyta się z wejścia standardowego, nie z argumentu (jak w
    `podatki profil-ubezpieczonego`): argument zostaje w historii powłoki."""
    from eliczydlo.klienci import polecenia

    pesel = sys.stdin.readline().strip()
    if not pesel:
        print("BŁĄD: podaj PESEL na wejściu standardowym (jedna linia).")
        return 1
    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = polecenia.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place umowa dodaj"),
            imie=args.imie,
            nazwisko=args.nazwisko,
            pesel=pesel,
            rodzaj=args.rodzaj,
            obowiazuje_od_tekst=args.od,
            obowiazuje_do_tekst=args.do,
            wynagradzany=not args.bez_wynagrodzenia,
            kod_tytulu=args.kod,
            kup=args.kup,
            pit2=args.pit2 == "tak",
            pit2_platnikow=args.pit2_platnikow,
            wniosek_31c=args.wniosek_31c == "tak",
            ppk=args.ppk,
            ppk_rezygnacja_tekst=args.ppk_rezygnacja,
            zarzad_inny_platnik=None if args.zarzad_inny_platnik is None else args.zarzad_inny_platnik == "tak",
            dzielo_na_rzecz_pracodawcy=None
            if args.dzielo_na_rzecz_pracodawcy is None
            else args.dzielo_na_rzecz_pracodawcy == "tak",
            wymiar_etatu=args.wymiar_etatu,
            dobrowolne_chorobowe=args.chorobowe,
            oswiadczenie=args.oswiadczenie,
            oswiadczenie_data_tekst=args.oswiadczenie_data,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano umowę nr {nowy_id}: {args.rodzaj}, od {args.od}.")
    return 0


def _polecenie_place_umowa_lista(args: argparse.Namespace) -> int:
    """`place umowa lista` — kartoteka umów; PESEL wyłącznie zamaskowany."""
    from eliczydlo.uslugi import place as uslugi_place

    _cfg, conn = _otworz_baze(args)
    try:
        umowy = uslugi_place.lista_umow_placowych(conn)
    finally:
        conn.close()
    if not umowy:
        print("Kartoteka umów płacowych jest pusta.")
        return 0
    for u in umowy:
        do = "trwa" if u.obowiazuje_do is None else u.obowiazuje_do.isoformat()
        kod = u.kod_tytulu or "bez kodu"
        zakres = ", ".join(u.zakres) or "brak"
        print(
            f"#{u.id}  osoba nr {u.ubezpieczony_id}  {u.rodzaj}  {u.nazwisko} {u.imie}  PESEL {u.pesel_zamaskowany}  "
            f"od {u.obowiazuje_od.isoformat()} do {do}  kod {kod}  KUP {u.kup}  "
            f"PIT-2 {'tak' if u.pit2 else 'nie'}  PPK {u.ppk}  składki: {zakres}"
        )
    return 0


def _polecenie_place_umowa_zakoncz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.zakoncz_umowe_placowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place umowa zakoncz"),
            umowa_id=args.id,
            obowiazuje_do_tekst=args.do,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zakończono umowę nr {args.id} z dniem {args.do}.")
    return 0


def _polecenie_place_umowa_zwolnienie(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.ustaw_zwolnienie_art21(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place umowa zwolnienie"),
            umowa_id=args.id,
            rodzaj=args.rodzaj,
            data_tekst=args.data,
            rok_od_tekst=args.rok_od,
            dzieci_tekst=args.dzieci,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    if args.rodzaj is None:
        print(f"Skasowano zwolnienie z art. 21 ust. 1 pkt 152–154 w umowie nr {args.id}.")
    else:
        print(f"Zapisano zwolnienie {args.rodzaj} w umowie nr {args.id} (oświadczenie z {args.data}).")
    return 0


def _polecenie_place_iwa_potwierdz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place iwa potwierdz"),
            rok_tekst=args.rok,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Potwierdzono ciągłość zgłoszenia w ZUS za {args.rok} r. (art. 31 ust. 7).")
    return 0


def _polecenie_place_osoba_status(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.zapisz_status_osoby(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place osoba status"),
            pesel_tekst=args.pesel,
            prawo_emerytury_renty=args.prawo,
            stopien_tekst=args.stopien,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano status osoby: prawo {args.prawo}, stopień niepełnosprawności {args.stopien}.")
    return 0


def _polecenie_place_osoba_dane(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.zapisz_dane_zgloszenia_osoby(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place osoba dane"),
            pesel_tekst=args.pesel,
            nazwisko_rodowe=args.nazwisko_rodowe,
            obywatelstwo=args.obywatelstwo,
            kod_zawodu=args.kod_zawodu,
            kod_oddzialu_nfz=args.kod_oddzialu_nfz,
            zameldowanie_kod=args.zameldowanie_kod,
            zameldowanie_miejscowosc=args.zameldowanie_miejscowosc,
            zameldowanie_gmina=args.zameldowanie_gmina,
            zameldowanie_ulica=args.zameldowanie_ulica,
            zameldowanie_dom=args.zameldowanie_dom,
            zameldowanie_lokal=args.zameldowanie_lokal,
            zameldowanie_telefon=args.zameldowanie_telefon,
            zamieszkanie_kod=args.zamieszkanie_kod,
            zamieszkanie_miejscowosc=args.zamieszkanie_miejscowosc,
            zamieszkanie_gmina=args.zamieszkanie_gmina,
            zamieszkanie_ulica=args.zamieszkanie_ulica,
            zamieszkanie_dom=args.zamieszkanie_dom,
            zamieszkanie_lokal=args.zamieszkanie_lokal,
            zamieszkanie_telefon=args.zamieszkanie_telefon,
            korespondencja_kod=args.korespondencja_kod,
            korespondencja_miejscowosc=args.korespondencja_miejscowosc,
            korespondencja_ulica=args.korespondencja_ulica,
            korespondencja_dom=args.korespondencja_dom,
            korespondencja_lokal=args.korespondencja_lokal,
            korespondencja_telefon=args.korespondencja_telefon,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print("Zapisano dane do zgłoszenia ZUA i ZZA: nazwisko rodowe, obywatelstwo, kody i adresy.")
    return 0


def _polecenie_place_stopa_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_place.zapisz_stope_wypadkowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place stopa-wypadkowa dodaj"),
            obowiazuje_od_tekst=args.od,
            obowiazuje_do_tekst=args.do,
            stopa_tekst=args.stopa,
            podstawa=args.podstawa,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano stopę wypadkową nr {nowy_id}: {args.stopa} % od {args.od}.")
    return 0


def _polecenie_place_pit11_adres(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.ustaw_adres_podatnika(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place pit11-adres"),
            pesel=args.osoba,
            miejscowosc=args.miejscowosc,
            kod_pocztowy=args.kod_pocztowy,
            kod_urzedu=args.kod_urzedu,
            wojewodztwo=args.wojewodztwo,
            powiat=args.powiat,
            gmina=args.gmina,
            ulica=args.ulica,
            nr_domu=args.nr_domu,
            nr_lokalu=args.nr_lokalu,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print("Zapisano adres zamieszkania i kod urzędu skarbowego do PIT-11.")
    return 0


def _polecenie_place_pit11(args: argparse.Namespace) -> int:
    from pathlib import Path

    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        wyniki = uslugi_place.wystaw_pit11(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place pit11"),
            rok=args.rok,
            katalog=Path(args.katalog),
            pesel=args.osoba,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    for wynik in wyniki:
        print(f"PIT-11 za {args.rok}: {wynik.sciezka} (SHA-256 {wynik.sha256})")
    print("Informację wysyła płatnik do urzędu i podatnika; wysyłkę odnotuj ręcznie.")
    return 0


def _polecenie_place_pit11_wniosek(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        termin = uslugi_place.zapisz_wniosek_pit11(
            conn,
            kontekst=_kontekst(cfg, "place pit11-wniosek"),
            rok=args.rok,
            pesel=args.osoba,
            data_wniosku=args.data,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Wniosek o PIT-11 za {args.rok} r. zapisany. Informacja do {termin.strftime('%d.%m.%Y')} "
        "(urząd i podatnik)."
    )
    return 0


def _polecenie_place_dywidenda(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import dywidenda as uslugi_dywidenda

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_dywidenda.zapisz_dywidende(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place dywidenda"),
            rodzaj=args.rodzaj,
            wspolnik=args.wspolnik,
            rok_obrotowy=args.rok_obrotowy,
            uchwala=args.uchwala,
            dzien_dywidendy=args.dzien_dywidendy,
            kwota=args.kwota,
            data_wyplaty=args.wyplata,
            podstawa_zaliczki=args.podstawa_zaliczki,
            podzial_id=args.podzial,
            udzial=args.udzial,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    nazwa = "Dywidenda" if wynik.rodzaj == "dywidenda" else "Zaliczka na dywidendę"
    podatek = f"podatek 19 % {wynik.pit} zł"
    if wynik.pomniejszenie:
        przed = wynik.pit + wynik.pomniejszenie
        podatek = (
            f"podatek 19 % {przed} zł, pomniejszony o {wynik.pomniejszenie} zł "
            f"(art. 30a ust. 19 PIT) do {wynik.pit} zł"
        )
    print(
        f"{nazwa} zapisana (wpis {wynik.id}): wypłata {wynik.kwota:.2f} zł, "
        f"{podatek}, wpłata do {wynik.termin_wplaty.strftime('%d.%m.%Y')}, "
        f"PIT-8AR do {wynik.termin_pit8ar.strftime('%d.%m.%Y')}."
    )
    for ostrzezenie in wynik.ostrzezenia:
        print(f"UWAGA: {ostrzezenie}")
    return 0


def _polecenie_place_odsetki_wspolnika(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import dywidenda as uslugi_dywidenda

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_dywidenda.zapisz_odsetki_wspolnika(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place odsetki-wspolnika"),
            wspolnik=args.wspolnik,
            kwota=args.kwota,
            data_wyplaty=args.wyplata,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Odsetki od pożyczki wspólnika zapisane (wpis {wynik.id}): {wynik.kwota:.2f} zł, "
        f"podatek 19 % {wynik.pit} zł, wpłata do {wynik.termin_wplaty.strftime('%d.%m.%Y')}, "
        f"PIT-8AR do {wynik.termin_pit8ar.strftime('%d.%m.%Y')}."
    )
    for ostrzezenie in wynik.ostrzezenia:
        print(f"OSTRZEŻENIE: {ostrzezenie}")
    return 0


def _polecenie_place_pozyczka_wspolnika(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import pozyczka_wspolnika as uslugi_pozyczka

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_pozyczka.zapisz_pozyczke_wspolnika(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place pozyczka-wspolnika"),
            kierunek=args.kierunek,
            wspolnik=args.wspolnik,
            data=args.data,
            kwota=args.kwota,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Pożyczka między spółką a wspólnikiem zapisana (wpis {wynik.id}): {wynik.kwota:.2f} zł "
        f"z {wynik.data.strftime('%d.%m.%Y')}. {wynik.komunikat}"
    )
    return 0


def _polecenie_place_pit8(args: argparse.Namespace) -> int:
    from eliczydlo.podatki import pit8ar as podatki_pit8ar

    try:
        podatki_pit8ar.odmowa_wystawienia(f"PIT-{args.rodzaj}", args.rok)
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
    return 1


def _polecenie_place_stopa_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        stan = uslugi_place.stan_stop_wypadkowych(cfg, conn, dzisiaj=date.today())
    finally:
        conn.close()
    if stan.komunikat is not None:
        print(stan.komunikat)
    for s in stan.stopy:
        do = "trwa" if s.obowiazuje_do is None else s.obowiazuje_do.isoformat()
        print(f"#{s.id}  od {s.obowiazuje_od.isoformat()} do {do}  {s.stopa} %  źródło: {s.podstawa}")
    print(f"Zakres stopy wypadkowej z rejestru reguł: {stan.zakres}.")
    return 0


def _polecenie_place_pit4r_zbuduj(args: argparse.Namespace) -> int:
    """`place pit4r zbuduj --rok RRRR --plik PLIK` — XML PIT-4R. Plik zapisuje ta sama funkcja co
    „Zapisz PIT-4R” w oknie i na stronie (katalog programu, nazwa z SHA-256), a `--plik` dostaje
    jego kopię; ten sam XML i ten sam SHA-256. Odmowa przed zapisem pliku."""
    from pathlib import Path

    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        plik = polecenia.zapisz_pit4r(
            cfg, conn, kontekst=_kontekst(cfg, f"place pit4r zbuduj {args.rok}"), rok=args.rok
        )
    except (NieprawidloweDaneError, PodatkiError, KonfiguracjaError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    Path(args.plik).write_bytes(plik.sciezka.read_bytes())
    print(plik.wydruk)
    print(f"Zapisano {args.plik} (SHA-256 {plik.sha256}).")
    return 0


def _polecenie_place_pit4r_zapisz(args: argparse.Namespace) -> int:
    """`place pit4r zapisz --rok RRRR` — XML PIT-4R w katalogu programu (`biezace/<rok>/pit4r/`),
    tak jak przycisk „Zapisz PIT-4R” w oknie i na stronie."""
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        plik = uslugi_place.zapisz_pit4r(
            cfg, conn, kontekst=_kontekst(cfg, "place pit4r zapisz"), rok=args.rok, dzisiaj=date.today()
        )
    except (NieprawidloweDaneError, PodatkiError, KonfiguracjaError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(plik.wydruk)
    print(f"Zapisano {plik.sciezka} (SHA-256 {plik.sha256}).")
    return 0


def _polecenie_place_pit8ar_pokaz(args: argparse.Namespace) -> int:
    """`place pit8ar pokaz --rok RRRR` — wpisane kwoty PIT-8AR za rok, tak jak tabela w oknie i na stronie."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        wpisy = polecenia.przychody_pit8ar(cfg, conn, kontekst=_kontekst(cfg, "place pit8ar pokaz"), rok=args.rok)
    finally:
        conn.close()
    if not wpisy:
        print(f"Nie wpisano przychodów PIT-8AR za {args.rok} r.")
        return 0
    for (wiersz, miesiac), kwota in sorted(wpisy.items()):
        tekst_kwoty = f"{kwota:.2f}".replace(".", ",")
        print(f"wiersz {wiersz}, miesiąc {miesiac}: {tekst_kwoty} zł")
    return 0


def _polecenie_place_pit8ar_wpisz(args: argparse.Namespace) -> int:
    """`place pit8ar wpisz --rok RRRR --wiersz N --miesiac M --kwota ZŁ` — przychód płatnika za
    wiersz PIT-8AR i miesiąc wypłaty; ten sam wpis co przycisk w oknie i na stronie."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.core.kwoty import parsuj_kwote
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        polecenia.wpisz_przychod_pit8ar(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place pit8ar wpisz"),
            rok=args.rok,
            wiersz=args.wiersz,
            miesiac=args.miesiac,
            kwota=parsuj_kwote(args.kwota),
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Wpisano przychód PIT-8AR za {args.rok} r.: wiersz {args.wiersz}, miesiąc {args.miesiac}, {args.kwota} zł.")
    return 0


def _polecenie_place_pit8ar_zbuduj(args: argparse.Namespace) -> int:
    """`place pit8ar zbuduj --rok RRRR --plik PLIK` — XML PIT-8AR. Plik zapisuje ta sama funkcja co
    „Zapisz PIT-8AR” w oknie i na stronie (katalog programu, nazwa z SHA-256), a `--plik` dostaje
    jego kopię; ten sam XML i ten sam SHA-256. Odmowa przed zapisem pliku."""
    from pathlib import Path

    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        plik = polecenia.zapisz_pit8ar(
            cfg, conn, kontekst=_kontekst(cfg, f"place pit8ar zbuduj {args.rok}"), rok=args.rok
        )
    except (NieprawidloweDaneError, PodatkiError, KonfiguracjaError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    Path(args.plik).write_bytes(plik.sciezka.read_bytes())
    print(plik.wydruk)
    print(f"Zapisano {args.plik} (SHA-256 {plik.sha256}).")
    return 0


def _polecenie_place_pit8ar_usun(args: argparse.Namespace) -> int:
    """`place pit8ar usun --rok RRRR --wiersz N --miesiac M` — kasuje ręczny wpis przychodu, tak jak przycisk
    „Usuń wpis PIT-8AR” w oknie i na stronie. Odmowa, gdy wpisu nie ma."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        polecenia.usun_przychod_pit8ar(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place pit8ar usun"),
            rok=args.rok,
            wiersz=args.wiersz,
            miesiac=args.miesiac,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto ręczny wpis PIT-8AR za {args.rok} r.: wiersz {args.wiersz}, miesiąc {args.miesiac}.")
    return 0


def _polecenie_place_pit8ar_zapisz(args: argparse.Namespace) -> int:
    """`place pit8ar zapisz --rok RRRR` — XML PIT-8AR w katalogu programu (`biezace/<rok>/pit8ar/`),
    tak jak przycisk „Zapisz PIT-8AR” w oknie i na stronie."""
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        plik = polecenia.zapisz_pit8ar(cfg, conn, kontekst=_kontekst(cfg, "place pit8ar zapisz"), rok=args.rok)
    except (NieprawidloweDaneError, PodatkiError, KonfiguracjaError) as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(plik.wydruk)
    print(f"Zapisano {plik.sciezka} (SHA-256 {plik.sha256}).")
    return 0


def _polecenie_place_pit4r_odnotuj(args: argparse.Namespace) -> int:
    """`place pit4r odnotuj --rok RRRR --plik PLIK --zlozono ...` — wpis w rejestrze złożeń."""
    from pathlib import Path

    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        id_wpisu = uslugi_place.odnotuj_pit4r(
            conn,
            kontekst=_kontekst(cfg, "place pit4r odnotuj"),
            rok=args.rok,
            plik=Path(args.plik),
            zlozono=args.zlozono,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Odnotowano złożenie PIT-4R za {args.rok} r. (wpis rejestru nr {id_wpisu}).")
    return 0


def _polecenie_place_lista_spis(args: argparse.Namespace) -> int:
    """`place lista spis` — listy płac, od najnowszej; czysty odczyt."""
    from eliczydlo.uslugi import place as uslugi_place

    _cfg, conn = _otworz_baze(args)
    try:
        listy = uslugi_place.lista_list_plac(conn)
    finally:
        conn.close()
    if not listy:
        print("Brak list płac w kartotece.")
        return 0
    for l in listy:
        print(
            f"#{l.id}  {l.miesiac_naleznosci}  wypłata {l.data_wyplaty.isoformat()}"
            f"  {l.status}"
            + (f"  nr {l.numer}" if l.numer else "")
        )
    return 0


def _polecenie_place_lista_pozycje(args: argparse.Namespace) -> int:
    """`place lista pozycje` — kwoty pozycji jednej listy; czysty odczyt."""
    from eliczydlo.uslugi import place as uslugi_place

    _cfg, conn = _otworz_baze(args)
    try:
        pozycje = uslugi_place.pozycje_listy_plac(conn, args.lista)
    finally:
        conn.close()
    if not pozycje:
        print(f"Lista nr {args.lista} nie ma pozycji.")
        return 0
    for p in pozycje:
        print(
            f"#{p.id}  umowa {p.umowa_id}  brutto {p.brutto}"
            f"  netto {p.netto}  zaliczka {p.zaliczka}"
            f"  koszt pracodawcy {p.koszt_pracodawcy}"
        )
    return 0


def _polecenie_place_umowa_skoryguj(args: argparse.Namespace) -> int:
    """`place umowa skoryguj` — zmiana pól umowy. Odmowa, gdy zmiana dotyka okresu rozliczonego w DRA."""
    from eliczydlo.klienci import polecenia

    cfg, conn = _otworz_baze(args)
    try:
        polecenia.skoryguj_umowe_placowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place umowa skoryguj"),
            umowa_id=args.id,
            rodzaj=args.rodzaj,
            obowiazuje_od_tekst=args.od,
            obowiazuje_do_tekst=args.do,
            wynagradzany=not args.bez_wynagrodzenia,
            kod_tytulu=args.kod,
            kup=args.kup,
            pit2=args.pit2 == "tak",
            pit2_platnikow=args.pit2_platnikow,
            wniosek_31c=args.wniosek_31c == "tak",
            ppk=args.ppk,
            ppk_rezygnacja_tekst=args.ppk_rezygnacja,
            zarzad_inny_platnik=None if args.zarzad_inny_platnik is None else args.zarzad_inny_platnik == "tak",
            dzielo_na_rzecz_pracodawcy=None
            if args.dzielo_na_rzecz_pracodawcy is None
            else args.dzielo_na_rzecz_pracodawcy == "tak",
            wymiar_etatu=args.wymiar_etatu,
            dobrowolne_chorobowe=args.chorobowe,
            oswiadczenie=args.oswiadczenie,
            oswiadczenie_data_tekst=args.oswiadczenie_data,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Skorygowano umowę nr {args.id}.")
    return 0


def _polecenie_place_stopa_zakoncz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.zakoncz_stope_wypadkowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place stopa-wypadkowa zakoncz"),
            stopa_id=args.id,
            obowiazuje_do_tekst=args.do,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zakończono stopę nr {args.id} z dniem {args.do}.")
    return 0


def _polecenie_place_stopa_skoryguj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.skoryguj_stope_wypadkowa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place stopa-wypadkowa skoryguj"),
            stopa_id=args.id,
            obowiazuje_od_tekst=args.od,
            obowiazuje_do_tekst=args.do,
            stopa_tekst=args.stopa,
            podstawa=args.podstawa,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Skorygowano stopę nr {args.id}.")
    return 0


def _polecenie_place_lista_utworz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_place.utworz_liste_plac(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista utworz"),
            miesiac_tekst=args.miesiac,
            data_wyplaty_tekst=args.data_wyplaty,
            numer_tekst=args.numer or "",
            nieobecnosci=args.nieobecnosci,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Utworzono listę płac nr {nowy_id} za {args.miesiac} "
        f"(wypłata {args.data_wyplaty}). Dodaj pozycje: `place lista pozycja`."
    )
    return 0


def _polecenie_place_lista_nieobecnosc(args: argparse.Namespace) -> int:
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_place.dodaj_nieobecnosc_listy_plac(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista nieobecnosc"),
            lista_id=args.lista,
            umowa_id=args.umowa,
            rodzaj=args.rodzaj,
            okres_od_tekst=args.od,
            okres_do_tekst=args.do,
            przyczyna=args.przyczyna,
            czas_pracy_tekst=args.czas_pracy,
            podstawa_przejeta_tekst=args.podstawa_przejeta,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Dopisano nieobecność nr {wynik.id} do listy nr {args.lista}: {wynik.dni_platnika} dni płatnika "
        f"(do {wynik.okres_do_platnika.isoformat()}), wynagrodzenie {formatuj_kwote(wynik.kwota)} zł."
    )
    if wynik.dni_zasilku:
        print(
            f"Pozostałe {wynik.dni_zasilku} dni idą na zasiłek ZUS (art. 92 § 4 Kodeksu pracy): "
            "wpisz je przez `place zasilek-zus dodaj`."
        )
    return 0


def _polecenie_place_lista_ewidencja(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_place.zapisz_ewidencje_czasu_pracy_listy(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista ewidencja"),
            lista_id=args.lista,
            umowa_id=args.umowa,
            godziny_przepracowane_tekst=args.przepracowane,
            godziny_wymiaru_tekst=args.wymiar,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano ewidencję czasu pracy nr {nowy_id} na liście nr {args.lista}.")
    return 0


def _polecenie_place_lista_ekwiwalent(args: argparse.Namespace) -> int:
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_place.zapisz_ekwiwalent_urlopu_listy(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista ekwiwalent"),
            lista_id=args.lista,
            umowa_id=args.umowa,
            dni_tekst=args.dni,
            podstawa_miesieczna_tekst=args.podstawa_miesieczna,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Zapisano ekwiwalent nr {wynik.id} na liście nr {args.lista}: {wynik.dni} dni, "
        f"współczynnik {wynik.wspolczynnik}, kwota {formatuj_kwote(wynik.kwota)} zł."
    )
    return 0


def _polecenie_place_zasilek_zus(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place zasilek-zus dodaj"),
            umowa_id=args.umowa,
            miesiac_naleznosci=args.miesiac,
            kod_swiadczenia=args.kod,
            okres_od_tekst=args.od,
            okres_do_tekst=args.do,
            rodzaj_opieki=args.rodzaj_opieki,
            inni_czlonkowie_moga_opiekowac=None if args.inni_czlonkowie is None else args.inni_czlonkowie == "tak",
            wariant_wniosku=args.wariant,
            dziecko_do_2_lat=None if args.dziecko_do_2_lat is None else args.dziecko_do_2_lat == "tak",
            wniosek_30a_data_tekst=args.wniosek_30a_data,
            data_porodu_tekst=args.data_porodu,
            przypadek_art_31=args.przypadek_art_31,
            pobiera_zasilek_dla_bezrobotnych=None
            if args.pobiera_zasilek_bezrobotnych is None
            else args.pobiera_zasilek_bezrobotnych == "tak",
            kwota_zasilku_bezrobotnego_tekst=args.kwota_zasilku_bezrobotnego,
            przyczyna_100=args.przyczyna_100,
            czas_pracy_tekst=args.czas_pracy,
            podstawa_przejeta_tekst=args.podstawa_przejeta,
            dni_czesci_drugiego_rodzica_tekst=args.dni_czesci_drugiego_rodzica,
            wymiar_pracy_tekst=args.wymiar_pracy,
            nie_wykorzystano_urlopu_rodzicielskiego=_tak_nie(args.nie_wykorzystano_urlopu_rodzicielskiego),
            wyrownanie_do_100=_tak_nie(args.wyrownanie_do_100),
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Dopisano zasiłek nr {nowy_id} za należności {args.miesiac}.")
    return 0


def _tak_nie(wartosc: str | None) -> bool | None:
    """Odpowiedź „tak”/„nie” z wiersza poleceń; brak odpowiedzi zostaje `None`, a usługa go odmawia, gdy jest potrzebny."""
    return None if wartosc is None else wartosc == "tak"


def _polecenie_place_fep_ustaw(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.ustaw_znacznik_fep(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place fep ustaw"),
            umowa_id=args.umowa,
            od_dnia_tekst=args.od_dnia,
            podstawa=args.podstawa,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano znacznik FEP umowy nr {args.umowa} od {args.od_dnia}.")
    return 0


def _polecenie_place_fep_zakoncz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.zakoncz_znacznik_fep(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place fep zakoncz"),
            umowa_id=args.umowa,
            do_dnia_tekst=args.do_dnia,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zakończono znacznik FEP umowy nr {args.umowa} do {args.do_dnia}.")
    return 0


def _polecenie_place_lista_pozycja_usun(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.usun_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista pozycja-usun"),
            pozycja_id=args.id,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto pozycję nr {args.id}.")
    return 0


def _polecenie_place_lista_usun(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.usun_liste_plac(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista usun"),
            lista_id=args.lista,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto roboczą listę nr {args.lista}.")
    return 0


def _polecenie_place_lista_nieobecnosc_usun(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.usun_nieobecnosc_listy_plac(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista nieobecnosc-usun"),
            nieobecnosc_id=args.id,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto nieobecność nr {args.id} z listy płac.")
    return 0


def _polecenie_place_zasilek_zus_usun(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.usun_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place zasilek-zus usun"),
            nieobecnosc_id=args.id,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto zasiłek nr {args.id} z ZUSRSA.")
    return 0


def _polecenie_place_nieobecnosci(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        wpisy = uslugi_place.nieobecnosci_miesiaca_dra(conn, args.okres)
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    if not wpisy:
        print(f"Za {args.okres} DRA płatnika nie niesie nieobecności.")
        return 0
    for wpis in wpisy:
        stan = "do usunięcia" if wpis.usuwalny else f"nie do usunięcia: {wpis.powod}"
        print(
            f"{wpis.zrodlo} nr {wpis.id}: {wpis.osoba}, kod {wpis.kod}, "
            f"{wpis.okres_od.isoformat()}–{wpis.okres_do.isoformat()}, {wpis.opis}; {stan}"
        )
    return 0


def _polecenie_place_lista_pozycja(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        nowy_id = uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista pozycja"),
            lista_id=args.lista,
            umowa_id=args.umowa,
            brutto_tekst=args.brutto,
            data_rachunku_tekst=args.data_rachunku,
            godziny_tekst=args.godziny,
            dni_przepracowane_tekst=args.dni_przepracowane,
            natura_tekst=args.natura,
            samochod=args.samochod,
            samochod_dni_tekst=args.samochod_dni,
            samochod_odplatnosc_tekst=args.samochod_odplatnosc,
            autorskie_tekst=args.autorskie,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Dodano pozycję nr {nowy_id} do listy nr {args.lista}.")
    return 0


def _polecenie_place_znacznik_ustaw(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        znacznik_id = uslugi_place.zapisz_znacznik_niepelnosprawnosci(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place znacznik ustaw"),
            pesel_tekst=args.pesel,
            stopien_tekst=args.stopien,
            od_tekst=args.od,
            do_tekst=args.do,
            podstawa=args.podstawa,
        )
    except NieprawidloweDaneError as blad:
        print(f"Nie zapisano znacznika: {blad}", file=sys.stderr)
        return 2
    print(f"Zapisano znacznik niepełnosprawności (numer {znacznik_id}, stopień {args.stopien}).")
    return 0


def _polecenie_place_zfss_dobrowolny(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    wlaczony = bool(args.wlacz)
    uslugi_place.ustaw_zfss_dobrowolny(
        cfg, conn, kontekst=_kontekst(cfg, "place zfss dobrowolny"), wlaczony=wlaczony
    )
    print(
        "Fundusz na wniosek pracodawcy: włączony." if wlaczony else "Fundusz na wniosek pracodawcy: wyłączony."
    )
    return 0


def _polecenie_place_zfss_zestawienie(args: argparse.Namespace) -> int:
    from datetime import date

    from eliczydlo.uslugi import place as uslugi_place

    _cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_place.zestawienie_zfss(conn, args.rok, dzisiaj=date.today())
    except PodatkiError as blad:
        print(f"Brak odpisu na ZFŚS: {blad}", file=sys.stderr)
        return 2
    odpis = wynik.odpis
    print(f"Odpis na ZFŚS za {wynik.rok} rok")
    print(f"Etaty na 1 stycznia: {wynik.etaty_na_1_stycznia}")
    if wynik.etaty_przecietne is not None:
        print(f"Przeciętna liczba etatów: {wynik.etaty_przecietne}")
    if odpis.kwota == 0:
        print(f"Brak odpisu: {odpis.powod_braku}")
        return 0
    print(f"Podstawa (art. 5 ust. 2): {odpis.podstawa} zł miesięcznie")
    print(f"Odpis razem: {odpis.kwota} zł")
    print(f"Do 31 maja {args.rok}: {odpis.pierwsza_rata} zł (co najmniej 75 %, art. 6 ust. 2)")
    print(f"Do 30 września {args.rok}: {odpis.druga_rata} zł (reszta odpisu)")
    return 0


def _polecenie_place_pfron_zestawienie(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    _cfg, conn = _otworz_baze(args)
    try:
        wplata = uslugi_place.zestawienie_pfron(
            conn,
            args.okres,
            etaty_wylaczone=args.wylaczone_etaty,
            etaty_wylaczone_z_orzeczeniem=args.wylaczone_z_orzeczeniem,
        )
    except NieprawidloweDaneError as blad:
        print(f"ODMOWA: {blad}")
        return 1
    except PodatkiError as blad:
        print(f"Brak wpłaty na PFRON za {args.okres}: {blad}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(f"Wpłata na PFRON za {wplata.okres}")
    print(f"Etaty zatrudnienia (stan przed wyłączeniami): {wplata.etaty_zatrudnienia}")
    print(f"Etaty osób wyłączonych ze stanu (art. 21 ust. 5): {wplata.wylaczone_etaty}")
    print(f"  z tego osób z orzeczeniem na urlopie bezpłatnym: {wplata.wylaczone_z_orzeczeniem}")
    print(f"Etaty osób niepełnosprawnych: {wplata.etaty_niepelnosprawnych}")
    if not wplata.obowiazek:
        print(f"Brak obowiązku wpłaty: {wplata.powod_braku}")
        return 0
    print(f"Brakujące etaty do 6 %: {wplata.brakujace_etaty}")
    print(f"Przeciętne wynagrodzenie (kwartał, art. 2 pkt 4): {wplata.przecietne_wynagrodzenie} zł")
    print(f"Kwota wpłaty (DEK-I-0): {wplata.kwota} zł")
    return 0


def _polecenie_place_ift1r_zestawienie(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import ift as uslugi_ift

    cfg, conn = _otworz_baze(args)
    try:
        linie = uslugi_ift.linie_zestawienia(uslugi_ift.zestawienie(cfg, conn, args.rok))
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    for linia in linie:
        print(linia)
    return 0


def _polecenie_place_rezydencja_ustaw(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import rezydencja as uslugi_rezydencja

    cfg, conn = _otworz_baze(args)
    try:
        rezydencja = uslugi_rezydencja.ustaw(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place rezydencja ustaw"),
            odbiorca=args.odbiorca,
            osoba=args.osoba,
            kraj=args.kraj,
            cert_data=args.certyfikat_data,
            cert_wazny_do=args.certyfikat_wazny_do,
            ubezpieczony_id=args.ubezpieczony,
            odlacz=args.odlacz,
        )
        nazwa = None if rezydencja.ubezpieczony_id is None else uslugi_rezydencja.nazwa_powiazanej(
            conn, rezydencja.ubezpieczony_id
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    if rezydencja.ubezpieczony_id is None:
        powiazanie = ", bez powiązania z kartoteką płacową"
    else:
        powiazanie = f", powiązana z osobą nr {rezydencja.ubezpieczony_id} ({nazwa})"
    print(
        f"Rezydencja odbiorcy {rezydencja.odbiorca} zapisana: osoba {rezydencja.osoba}, kraj {rezydencja.kraj}, "
        f"{uslugi_rezydencja.opis_certyfikatu(rezydencja)}{powiazanie}."
    )
    return 0


def _polecenie_place_rezydencja_lista(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import rezydencja as uslugi_rezydencja

    cfg, conn = _otworz_baze(args)
    try:
        wiersze = uslugi_rezydencja.lista(cfg, conn)
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    if not wiersze:
        print("Nie ma wpisanej rezydencji żadnego odbiorcy wypłat.")
        return 0
    for r in wiersze:
        powiazanie = "" if r.ubezpieczony_id is None else f"  kartoteka nr {r.ubezpieczony_id}"
        print(f"{r.odbiorca}  osoba {r.osoba}  kraj {r.kraj}  {uslugi_rezydencja.opis_certyfikatu(r)}{powiazanie}")
    return 0


def _polecenie_place_wplata(args: argparse.Namespace) -> int:
    return _zaplac_skladki_platnika(args, "place wplata")


def _zaplac_skladki_platnika(args: argparse.Namespace, komenda: str) -> int:
    """Wpłata składek płatnika (DRA) przez `uslugi.place.zaplac_skladki_platnika`, tę
    samą funkcję, którą woła ekran DRA i strona. Idą tędy `place wplata` oraz
    `podatki wplata dodaj --rodzaj skladki_zus_platnika`."""
    from pathlib import Path

    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_place.zaplac_skladki_platnika(
            cfg,
            conn,
            kontekst=_kontekst(cfg, komenda),
            okres=args.okres,
            data_tekst=args.data,
            kwota_tekst=args.kwota,
            uwagi=args.uwagi,
            plik=None if args.plik is None else Path(args.plik),
        )
    except DuplikatDokumentuError as e:
        print(f"ODMOWA: {e}")
        return 1
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    except (FileNotFoundError, DokumentyError) as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(wynik.komunikat)
    if args.plik is not None:
        print("Potwierdzenie przelewu zapisane w dane/zalaczniki/ i w rejestrze dokumentów.")
    return 0


def _polecenie_place_nkup(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        roznica_id = uslugi_place.ujmij_nkup_skladek_spolki(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place nkup"),
            okres=args.okres,
            dzisiaj=date.today(),
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Ujęto nkup składek płatnika za DRA {args.okres} (różnica nr {roznica_id}).")
    return 0


def _polecenie_place_lista_zaksieguj(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.zaksieguj_liste_plac(
            cfg, conn, kontekst=_kontekst(cfg, "place lista zaksieguj"), lista_id=args.lista
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zaksięgowano listę płac nr {args.lista}.")
    return 0


def _polecenie_place_lista_przekazanie_ppk(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.ustaw_przekazanie_ppk_listy(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "place lista przekazanie-ppk"),
            lista_id=args.lista,
            data_tekst=args.data,
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano dzień przekazania PPK dla listy płac nr {args.lista}: {args.data}.")
    return 0


def _polecenie_place_lista_zatwierdz(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_place.zatwierdz_liste_plac(
            cfg, conn, kontekst=_kontekst(cfg, "place lista zatwierdz"), lista_id=args.lista
        )
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zatwierdzono listę płac nr {args.lista}.")
    return 0


def _polecenie_place_lista_wydruk(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import place as uslugi_place

    cfg, conn = _otworz_baze(args)
    try:
        wydruk = uslugi_place.wydruk_listy_plac(cfg, conn, args.lista)
    except NieprawidloweDaneError as e:
        print(f"ODMOWA: {e}")
        return 1
    finally:
        conn.close()
    print(wydruk)
    return 0


def _polecenie_pit37_informacja_dodaj(args: argparse.Namespace) -> int:
    """`pit37 informacja-dodaj` — kwoty przepisane z informacji od
    płatnika; program żadnej nie wylicza ani nie uzupełnia."""
    from eliczydlo.uslugi import pit37 as uslugi_pit37

    cfg, conn = _otworz_baze(args)
    try:
        id_informacji = uslugi_pit37.zapisz_informacje(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"pit37 informacja-dodaj {args.rok} {args.rodzaj}"),
            rok=args.rok,
            rodzaj_informacji=args.rodzaj,
            platnik_nazwa=args.platnik,
            platnik_nip=args.nip,
            zrodlo=args.zrodlo,
            przychod_tekst=args.przychod,
            koszty_tekst=args.koszty,
            dochod_tekst=args.dochod,
            zaliczka_tekst=args.zaliczka,
            skladki_tekst=args.skladki,
            uwagi=args.uwagi,
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(
        f"Zapisano informację nr {id_informacji}: {args.rodzaj} za {args.rok} "
        f"od {args.platnik} (NIP {args.nip})."
    )
    return 0


def _polecenie_pit37_informacja_usun(args: argparse.Namespace) -> int:
    from eliczydlo.uslugi import pit37 as uslugi_pit37

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_pit37.usun_informacje(
            cfg, conn, args.id, kontekst=_kontekst(cfg, "pit37 informacja-usun")
        )
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto informację nr {args.id}.")
    return 0


def _polecenie_pit37_lista(args: argparse.Namespace) -> int:
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import pit37 as uslugi_pit37

    cfg, conn = _otworz_baze(args)
    try:
        informacje = uslugi_pit37.lista_informacji(cfg, conn, rok=args.rok)
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()

    if not informacje:
        print("Ewidencja informacji od płatników jest pusta dla podanego filtru.")
        return 0
    for i in informacje:
        print(
            f"#{i.id}  {i.rok}  {i.rodzaj_informacji}  {i.platnik_nazwa} "
            f"(NIP {i.platnik_nip}) — {i.zrodlo_nazwa}"
        )
        print(
            f"    przychód {formatuj_kwote(i.przychod)}, koszty "
            f"{formatuj_kwote(i.koszty_uzyskania)}, dochód {formatuj_kwote(i.dochod)}, "
            f"zaliczka {formatuj_kwote(i.zaliczka)}, składki społeczne "
            f"{formatuj_kwote(i.skladki_spoleczne)}"
        )
        if i.uwagi:
            print(f"    uwagi: {i.uwagi}")
    return 0


def _polecenie_straty_lista(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import straty as uslugi_straty

    cfg, conn = _otworz_baze(args)
    try:
        stany = uslugi_straty.lista_strat(cfg, conn)
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    if not stany:
        print("Ewidencja strat z lat ubiegłych jest pusta.")
        return 0
    for stan in stany:
        s = stan.strata
        skad = "z ksiąg" if s.pochodzenie == "ksiegi" else "przepisana ręcznie"
        print(f"#{s.id}  strata z {s.rok_powstania}: {formatuj_kwote(s.kwota)} ({skad})")
        print(
            f"    odliczono przed programem {formatuj_kwote(s.odliczono_przed_programem)}, "
            f"w programie {formatuj_kwote(stan.odliczono_w_programie)}, "
            f"pozostało {formatuj_kwote(stan.pozostalo)}"
        )
        for o in stan.odliczenia:
            rodzaj = "jednorazowe, pkt 2" if o.jednorazowe else "do udziału, pkt 1"
            print(f"    odliczenie #{o.id}: za {o.rok} {formatuj_kwote(o.kwota)} ({rodzaj})")
    return 0


def _polecenie_straty_dodaj(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import straty as uslugi_straty

    cfg, conn = _otworz_baze(args)
    try:
        id_nowy = uslugi_straty.dodaj_strate(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"straty dodaj {args.rok_powstania}"),
            rok_powstania=args.rok_powstania,
            kwota_tekst=args.kwota,
            odliczono_przed_tekst=args.odliczono_przed,
            uwagi=args.uwagi,
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano stratę nr {id_nowy} z roku {args.rok_powstania}.")
    return 0


def _polecenie_straty_z_ksiag(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import straty as uslugi_straty

    cfg, conn = _otworz_baze(args)
    try:
        id_nowy = uslugi_straty.wylicz_z_ksiag(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"straty z-ksiag {args.rok_powstania}"),
            rok_powstania=args.rok_powstania,
            odliczono_przed_tekst=args.odliczono_przed,
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano stratę nr {id_nowy} z roku {args.rok_powstania}, wyliczoną z ksiąg.")
    return 0


def _polecenie_straty_odlicz(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import straty as uslugi_straty

    cfg, conn = _otworz_baze(args)
    try:
        id_nowy = uslugi_straty.odlicz(
            cfg,
            conn,
            kontekst=_kontekst(cfg, f"straty odlicz {args.strata} {args.rok}"),
            strata_id=args.strata,
            rok=args.rok,
            kwota_tekst=args.kwota,
            jednorazowe=args.jednorazowe,
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Zapisano odliczenie nr {id_nowy} za {args.rok} rok.")
    return 0


def _polecenie_straty_maks(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import straty as uslugi_straty

    cfg, conn = _otworz_baze(args)
    try:
        kwota = uslugi_straty.maks_dla_roku(
            cfg,
            conn,
            strata_id=args.strata,
            rok=args.rok,
            jednorazowe=args.jednorazowe,
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Najwyżej można odliczyć za {args.rok} rok: {formatuj_kwote(kwota)}.")
    return 0


def _polecenie_straty_usun_odliczenie(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import straty as uslugi_straty

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_straty.usun_odliczenie(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "straty usun-odliczenie"),
            odliczenie_id=args.id,
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto odliczenie nr {args.id}.")
    return 0


def _polecenie_straty_usun(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import BladProgramuError
    from eliczydlo.uslugi import straty as uslugi_straty

    cfg, conn = _otworz_baze(args)
    try:
        uslugi_straty.usun_strate(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "straty usun"),
            strata_id=args.id,
        )
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()
    print(f"Usunięto stratę nr {args.id}.")
    return 0


def _polecenie_pit37_zestawienie(args: argparse.Namespace) -> int:
    """`pit37 zestawienie` — sumy z informacji od płatników per źródło.
    Dochód z działalności (PIT-36L) tu nie wchodzi."""
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import pit37 as uslugi_pit37

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_pit37.zestawienie(cfg, conn, args.rok)
    except NieprawidloweDaneError as e:
        print(f"BŁĄD: {e}")
        return 1
    finally:
        conn.close()

    print(f"Zestawienie PIT-37 za {wynik.rok} — z informacji od płatników")
    if not wynik.pozycje:
        print("Brak informacji od płatników za ten rok.")
        return 0
    for p in wynik.pozycje:
        print(f"{p.zrodlo_nazwa} (informacji: {p.liczba_informacji})")
        print(
            f"    przychód {formatuj_kwote(p.przychod)}, koszty "
            f"{formatuj_kwote(p.koszty_uzyskania)}, dochód {formatuj_kwote(p.dochod)}, "
            f"zaliczka {formatuj_kwote(p.zaliczka)}, składki społeczne "
            f"{formatuj_kwote(p.skladki_spoleczne)}"
        )
    print(
        f"Razem: przychód {formatuj_kwote(wynik.razem_przychod)}, koszty "
        f"{formatuj_kwote(wynik.razem_koszty_uzyskania)}, zaliczka "
        f"{formatuj_kwote(wynik.razem_zaliczka)}, składki społeczne "
        f"{formatuj_kwote(wynik.razem_skladki_spoleczne)}"
    )
    print(
        f"Dochody (źródła z dochodem dodatnim): {formatuj_kwote(wynik.razem_dochody)}; "
        f"straty (źródła ze stratą): {formatuj_kwote(wynik.razem_straty)}. "
        "Dochodu jednego źródła nie pomniejsza się stratą innego."
    )
    print("Dochód z działalności (podatek liniowy) idzie do PIT-36L, nie do tego zestawienia.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Odmowa domenowa zamieniana na komunikat i kod wyjścia 1, zamiast śladu stosu.

    Każda odmowa programu dziedziczy po `BladProgramuError`. Polecenia, które łapią
    swoje odmowy same, kończą się przed tą klauzulą, a jedna tutaj obejmuje resztę
    bez dublowania `try` przy każdym poleceniu.
    Zwykły wyjątek (usterka programu) nie jest odmową i zostaje z tracebackiem."""

    try:
        return _uruchom(argv)
    except BladProgramuError as e:
        print(f"BŁĄD: {e}")
        return 1


def _uruchom(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eliczydlo")
    parser.add_argument(
        "--version", action="store_true", help="wypisz wersję i zakończ"
    )
    parser.add_argument(
        "--config",
        default=None,
        metavar="PATH",
        help=(
            "jawna ścieżka do config.toml. Pierwszeństwo przed zmienną "
            "środowiskową ELICZYDLO_CONFIG i przed szukaniem w górę od "
            "pakietu (musi wystąpić PRZED nazwą polecenia, np. "
            "`eliczydlo --config C:\\ścieżka\\config.toml kpir status`)"
        ),
    )
    subparsers = parser.add_subparsers(dest="polecenie")

    # --- ksef ---
    ksef_parser = subparsers.add_parser("ksef", help="odbiór i wysyłka faktur KSeF")
    ksef_sub = ksef_parser.add_subparsers(dest="ksef_polecenie")

    pull_parser = ksef_sub.add_parser(
        "pull", help="pobierz faktury zakupowe z KSeF"
    )
    pull_parser.add_argument(
        "--srodowisko",
        choices=["test", "prod"],
        default=None,
        help="środowisko KSeF (domyślnie z config.toml [ksef].srodowisko_domyslne)",
    )
    pull_parser.add_argument(
        "--raport",
        action="store_true",
        help="wypisz listę nowych faktur i kwarantanny (co nowego od ostatniego uruchomienia)",
    )
    pull_parser.add_argument(
        "--od-daty",
        default=None,
        metavar="YYYY-MM-DD",
        help="wymuś początek okna zamiast punktu ciągłości zapisanego w bazie",
    )
    pull_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne — jawne potwierdzenie, dokąd pójdzie "
            "następna faktura (P3, reguła 4)"
        ),
    )

    dosylka_parser = ksef_sub.add_parser(
        "dosylka", help="dosłanie do KSeF faktur sprzedaży wystawionych w trybie offline24"
    )
    dosylka_parser.add_argument(
        "--srodowisko",
        choices=["test", "prod"],
        default=None,
        help="środowisko KSeF (domyślnie z config.toml [ksef].srodowisko_domyslne)",
    )
    dosylka_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne — jawne potwierdzenie, dokąd pójdzie "
            "następna faktura (P3, reguła 4)"
        ),
    )

    identyfikator_parser = ksef_sub.add_parser(
        "identyfikator-zbiorczy",
        help=(
            "wygeneruj w KSeF identyfikator zbiorczy dla faktur zakupu jednego dostawcy "
            "(art. 108g ust. 1 ustawy o VAT); wysyłka jest nieodwracalna"
        ),
    )
    identyfikator_parser.add_argument(
        "--faktura",
        action="append",
        type=int,
        required=True,
        metavar="ID",
        help=(
            "id faktury zakupu z KSeF; powtórz co najmniej dwa razy, wszystkie od jednego "
            "dostawcy (lista: ekran Faktury zakupu albo eksport CSV)"
        ),
    )
    identyfikator_parser.add_argument(
        "--srodowisko",
        choices=["test", "prod"],
        default=None,
        help="środowisko KSeF (domyślnie z config.toml [ksef].srodowisko_domyslne)",
    )
    identyfikator_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne: jawne potwierdzenie, dokąd pójdzie "
            "identyfikator (P3, reguła 4)"
        ),
    )

    przypadek_parser = ksef_sub.add_parser(
        "przypadek",
        help=(
            "zadeklaruj albo zmień przypadek trybu offline wystawionej "
            "faktury i datę zakończenia przyczyny (art. 106nha ustawy o VAT)"
        ),
    )
    przypadek_parser.add_argument(
        "--faktura",
        type=int,
        required=True,
        help="id faktury sprzedaży w stanie offline (lista: skrzynka, kpir)",
    )
    przypadek_parser.add_argument(
        "--awaria",
        choices=["awaria", "niedostepnosc", "komunikat"],
        default=None,
        help=(
            "przypadek trybu offline; bez tej opcji zostaje obecny. "
            "awaria = ogłoszona w Biuletynie Informacji Publicznej "
            "(art. 106ne ust. 1 w zw. z art. 106nf), niedostepnosc = "
            "niedostępność KSeF (art. 106nh), komunikat = awaria "
            "ogłoszona w środkach społecznego przekazu, dosyłki brak "
            "(art. 106ne ust. 3, art. 106ng)"
        ),
    )
    przypadek_parser.add_argument(
        "--zakonczono",
        default=None,
        metavar="RRRR-MM-DD",
        help=(
            "data zakończenia awarii albo niedostępności z komunikatu MF "
            "(art. 106ne ust. 1 i 4 ustawy o VAT): od niej liczy się "
            "termin dosyłki — 7 dni roboczych dla awarii (art. 106nf "
            "ust. 4), następny dzień roboczy dla niedostępności "
            "(art. 106nh ust. 2). ksef dosylka tej daty nie wymaga, bo "
            "wysyłka przed terminem jest legalna"
        ),
    )
    ksef_sub.add_parser(
        "proby",
        help="wypisz przerwane wysyłki do KSeF, które blokują swoje faktury",
    )
    srodowisko_offline_parser = ksef_sub.add_parser(
        "srodowisko-offline",
        help=(
            "zapisz albo popraw środowisko KSeF faktury offline, dopóki nie została wysłana; "
            "dosyłka nie zgaduje środowiska"
        ),
    )
    srodowisko_offline_parser.add_argument(
        "--faktura-id",
        type=int,
        required=True,
        metavar="ID",
        help="id faktury offline bez zapisanego środowiska (podaje go `ksef dosylka` przy pominiętej fakturze)",
    )
    srodowisko_offline_parser.add_argument(
        "--srodowisko",
        required=True,
        choices=["test", "prod"],
        help="środowisko, w którym faktura została wystawiona offline (program nie zgaduje)",
    )

    rozstrzygnij_parser = ksef_sub.add_parser(
        "rozstrzygnij",
        help="zapytaj KSeF, czy faktura z przerwanej wysyłki u niego jest",
    )
    rozstrzygnij_parser.add_argument(
        "--proba",
        type=int,
        required=True,
        metavar="ID",
        help="id próby wysyłki (lista: `ksef proby`)",
    )

    recznie_parser = ksef_sub.add_parser(
        "rozstrzygnij-recznie",
        help=(
            "zapisz stan, który sam sprawdziłeś w aplikacji KSeF — droga "
            "awaryjna, gdy KSeF nie odpowiada"
        ),
    )
    recznie_parser.add_argument(
        "--proba",
        type=int,
        required=True,
        metavar="ID",
        help="id próby wysyłki (lista: `ksef proby`)",
    )
    stan = recznie_parser.add_mutually_exclusive_group(required=True)
    stan.add_argument(
        "--doszla",
        action="store_true",
        help="faktura JEST w KSeF (wymaga --nr-ksef)",
    )
    stan.add_argument(
        "--nie-doszla",
        dest="nie_doszla",
        action="store_true",
        help="faktury NIE MA w KSeF — odblokuj ją do ponownej wysyłki",
    )
    recznie_parser.add_argument(
        "--nr-ksef",
        dest="nr_ksef",
        default=None,
        help="numer KSeF odczytany z aplikacji KSeF (wymagany przy --doszla)",
    )
    recznie_parser.add_argument(
        "--potwierdzam",
        action="store_true",
        help=(
            "jawne potwierdzenie, że to Twoja decyzja na podstawie tego, co "
            "zobaczyłeś w KSeF, a nie ustalenie programu"
        ),
    )
    recznie_parser.add_argument(
        "--uzasadnienie",
        default="",
        help="co dokładnie sprawdziłeś i gdzie — trafia do dziennika zdarzeń",
    )

    pomin_parser = ksef_sub.add_parser(
        "pomin",
        help=(
            "zapisz decyzję „nie księguję tej faktury zakupu” — faktura "
            "zostaje w bazie, przestaje blokować zamknięcie i wysyłkę"
        ),
    )
    pomin_parser.add_argument(
        "--faktura-id",
        dest="faktura_id",
        type=int,
        required=True,
        metavar="ID",
        help="id faktury zakupu (lista: ekran Faktury zakupu albo eksport CSV)",
    )
    # `required=True`, nie wartość domyślna: reguła 5 (AGENTS.md) —
    # program nie zgaduje, a pominięcie bez powodu jest dokładnie tą
    # odpowiedzią, której przy kontroli krzyżowej zabraknie. Argparse
    # kończy wtedy kodem 2, jeszcze przed dotknięciem bazy.
    pomin_parser.add_argument(
        "--powod",
        required=True,
        help="dlaczego ta faktura NIE wchodzi do księgi — trafia do dziennika i eksportu",
    )

    cofnij_pominiecie_parser = ksef_sub.add_parser(
        "cofnij-pominiecie",
        help="odwróć `ksef pomin` — faktura znów czeka na zaksięgowanie",
    )
    cofnij_pominiecie_parser.add_argument(
        "--faktura-id",
        dest="faktura_id",
        type=int,
        required=True,
        metavar="ID",
        help="id faktury zakupu wcześniej pominiętej",
    )

    certyfikat_wniosek_parser = ksef_sub.add_parser(
        "certyfikat-wniosek",
        help=(
            "złóż wniosek o certyfikat KSeF (typ Authentication albo Offline) "
            "przez API i zapisz go do katalogu sekretów"
        ),
        description=(
            "Droga wejścia do KSeF bez pliku .p12 z aplikacji web: program "
            "uwierzytelnia się podpisem XAdES, składa wniosek o certyfikat "
            "typu Authentication (logowanie) albo Offline (KOD II przy "
            "fakturach offline24) i zapisuje certyfikat z kluczem do katalogu "
            "sekretów. Wniosek idzie na środowisko test albo demo; przez API "
            "nie ma logowania Profilem Zaufanym, więc PIERWSZY certyfikat "
            "podmiotu wymaga certyfikatu do podpisu z aplikacji web albo "
            "podpisu kwalifikowanego."
        ),
    )
    certyfikat_wniosek_parser.add_argument(
        "--typ",
        required=True,
        choices=["authentication", "offline"],
        help="Authentication = certyfikat do logowania, Offline = podpis KOD II",
    )
    certyfikat_wniosek_parser.add_argument(
        "--nazwa",
        default=None,
        metavar="NAZWA",
        help=(
            "nazwa własna certyfikatu (5-100 znaków: litery, cyfry, spacje, "
            "myślniki, podkreślenia); wymagana przy nowym wniosku"
        ),
    )
    certyfikat_wniosek_parser.add_argument(
        "--referencja",
        default=None,
        metavar="NR",
        help=(
            "dokończenie wniosku już złożonego w KSeF (po przerwaniu albo "
            "przekroczonym czekaniu): numer referencyjny z poprzedniego biegu"
        ),
    )
    certyfikat_wniosek_parser.add_argument(
        "--srodowisko",
        choices=["test", "demo"],
        default=None,
        help="środowisko KSeF (domyślnie z config.toml [ksef].srodowisko_domyslne)",
    )
    certyfikat_wniosek_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne"
        ),
    )

    # --- kpir ---
    kpir_parser = subparsers.add_parser("kpir", help="księga przychodów i rozchodów")
    kpir_sub = kpir_parser.add_subparsers(dest="kpir_polecenie")

    remanent_parser = kpir_sub.add_parser(
        "remanent", help="zapisz remanent początkowy jako pozycję 1 księgi"
    )
    remanent_parser.add_argument("--rok", type=int, required=True)
    remanent_parser.add_argument(
        "--data",
        required=True,
        metavar="YYYY-MM-DD",
        help="data spisu: w roku remanentu albo 31.12 roku poprzedniego (spis na koniec roku poprzedniego)",
    )
    remanent_parser.add_argument(
        "--wartosc",
        required=True,
        help="wartość spisu z natury w zł (liczba, np. 0 lub 1234.56) — 0 jest dopuszczalne",
    )
    remanent_parser.add_argument(
        "--sciezka-dokumentu",
        default=None,
        help="ścieżka do podpisanego dokumentu spisu z natury (opcjonalnie)",
    )
    remanent_parser.add_argument(
        "--pozycja",
        action="append",
        metavar="NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA",
        help=(
            "jedna pozycja spisu z natury, powtórz --pozycja dla każdej "
            "kolejnej. Podaj TO ALBO --spis-pusty, nigdy oba naraz — "
            "remanent bez żadnego z nich nie jest sporządzonym spisem "
            "(§ 21 ust. 2 rozporządzenia DU/2025/1299: spis wymienia towary, nie samą "
            "sumę), więc to polecenie odmawia zapisu bez wyboru między "
            "nimi. Format: 'Towar X:10:szt:12.50' (cena wg cen "
            "zakupu/nabycia — wartość pozycji liczy CLI jako ilość × cena "
            "i musi się zsumować do --wartosc)."
        ),
    )
    remanent_parser.add_argument(
        "--spis-pusty",
        action="store_true",
        help=(
            "spis został sporządzony i nie było czego wymienić — prawdziwy, "
            "częsty wynik dla usługodawcy bez towaru na stanie (np. "
            "doradcy), nie tylko brak danych. Wymaga --wartosc 0 (spis "
            "zgłoszony jako pusty przy niezerowej wartości jest "
            "sprzecznością). Podaj TO ALBO --pozycja, nigdy oba naraz."
        ),
    )

    zaksieguj_parser = kpir_sub.add_parser("zaksieguj", help="zaksięguj wpis do KPIR")
    zaksieguj_sub = zaksieguj_parser.add_subparsers(dest="zaksieguj_typ")

    zakup_parser = zaksieguj_sub.add_parser("zakup", help="zaksięguj fakturę zakupu z faktura_zakupu")
    zakup_parser.add_argument("--faktura-id", type=int, required=True)
    zakup_parser.add_argument("--miesiac", required=True, metavar="YYYY-MM")
    zakup_parser.add_argument(
        "--kolumna",
        default="15",
        choices=["12", "13", "14", "15"],
        help="kolumna kosztu KPIR (12/13/14/15) — decyzja księgowa, domyślnie 15 (pozostałe wydatki)",
    )
    zakup_parser.add_argument(
        "--odliczenie",
        default=None,
        choices=["pelne", "czesciowe", "brak"],
        help=(
            "prawo do odliczenia VAT dla rejestru VAT — decyzja księgowa; "
            "bez wyboru z przepisu według dnia wpływu: czynny pełne, zwolniony brak"
        ),
    )
    zakup_parser.add_argument(
        "--proporcja",
        default=None,
        help="prewspółczynnik/współczynnik (0<p<1) — wymagane tylko z --odliczenie czesciowe",
    )
    zakup_parser.add_argument(
        "--srodek-trwaly",
        action="store_true",
        help=(
            "zakup dotyczy środka trwałego (rejestr VAT: K_40/K_41 zamiast K_42/K_43); "
            f"powyżej {rejestr_regul.liczba_tekst(rejestr_regul.AMORT_JEDNORAZOWY_PROG_ZL, date.today())} zł wartości początkowej (z VAT nieodliczonym) koszt nie idzie "
            "do KPiR, tylko odpisami z ewidencji (art. 22d ust. 1 PIT)"
        ),
    )
    zakup_parser.add_argument(
        "--leasing-wartosc-samochodu",
        default=None,
        metavar="ZL",
        help=(
            "opłata leasingu, najmu albo dzierżawy samochodu osobowego (art. 23 ust. 1 pkt 47a): "
            "wartość samochodu w złotych; wymaga --leasing-kategoria i --leasing-czesc-objeta-limitem"
        ),
    )
    zakup_parser.add_argument(
        "--leasing-kategoria",
        choices=["a", "b", "c"],
        default=None,
        help=(
            f"kategoria samochodu jak w pkt 4: a ({rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_A, date.today())} zł, także pojazd elektryczny), "
            f"b ({rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_B, date.today())}), "
            f"c ({rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_C, date.today())})"
        ),
    )
    zakup_parser.add_argument(
        "--leasing-czesc-objeta-limitem",
        default=None,
        metavar="ZL",
        help=(
            "część opłaty z tej faktury, do której odnosi się limit: przy leasingu spłata wartości "
            "samochodu z harmonogramu (ust. 5c), przy najmie i dzierżawie cała opłata bez składek na ubezpieczenie"
        ),
    )

    korekta_vat_parser = kpir_sub.add_parser(
        "korekta-vat",
        help="korekta kosztu o VAT po utracie zwolnienia z VAT (art. 113 ust. 5 VAT): wpis w miesiącu po utracie",
    )
    korekta_vat_parser.add_argument("--rok", type=int, required=True, metavar="RRRR")

    reprezentacja_parser = kpir_sub.add_parser(
        "reprezentacja",
        help="oznacz zakup jako reprezentację (art. 23 ust. 1 pkt 23 PIT): koszt zerowany; tylko przed zaksięgowaniem",
    )
    reprezentacja_parser.add_argument("--faktura-id", type=int, required=True, metavar="ID")
    reprezentacja_parser.add_argument(
        "--cofnij", action="store_true", help="cofa oznaczenie reprezentacji"
    )

    reguly_zakupu_parser = kpir_sub.add_parser(
        "reguly-zakupu",
        help="reguły księgowania zakupu według NIP sprzedawcy (podpowiedzi, nie same księgowanie)",
    )
    reguly_zakupu_sub = reguly_zakupu_parser.add_subparsers(dest="reguly_zakupu_polecenie")

    reguly_zakupu_sub.add_parser(
        "lista",
        help="zapisane reguły i propozycje reguł po N jednakowych decyzjach",
    )
    reguly_podpowiedz = reguly_zakupu_sub.add_parser(
        "podpowiedz",
        help="co podpowiada reguła przy księgowaniu tej faktury (albo że nic)",
    )
    reguly_podpowiedz.add_argument("--faktura-id", type=int, required=True)

    reguly_zapisz = reguly_zakupu_sub.add_parser(
        "zapisz",
        help="zapisz regułę księgowania dla NIP sprzedawcy (z propozycji albo ręcznie)",
    )
    reguly_zapisz.add_argument("--nip", required=True, help="NIP sprzedawcy, 10 cyfr")
    reguly_zapisz.add_argument(
        "--kolumna",
        required=True,
        choices=["12", "13", "14", "15"],
        help="kolumna kosztu KPIR podpowiadana przy księgowaniu",
    )
    reguly_zapisz.add_argument(
        "--odliczenie",
        required=True,
        choices=["pelne", "czesciowe", "brak"],
        help="prawo do odliczenia VAT podpowiadane przy księgowaniu",
    )
    reguly_zapisz.add_argument(
        "--proporcja",
        default=None,
        help=(
            "proporcja odliczenia jako ułamek 0<p<1 (np. 0.5 dla pojazdu "
            "osobowego używanego częściowo do działalności, art. 86a ustawy "
            "o VAT) — tylko z --odliczenie czesciowe"
        ),
    )
    reguly_zapisz.add_argument(
        "--srodek-trwaly",
        action="store_true",
        help="reguła podpowiada środek trwały (rejestr VAT: K_40/K_41)",
    )

    reguly_usun = reguly_zakupu_sub.add_parser("usun", help="usuń regułę księgowania")
    reguly_usun.add_argument(
        "--id", type=int, required=True, help="id reguły z `kpir reguly-zakupu lista`"
    )

    reguly_odrzuc = reguly_zakupu_sub.add_parser(
        "odrzuc",
        help=(
            "odrzuć propozycję reguły dla NIP — nie wróci, dopóki decyzje "
            "księgowania wyglądają tak samo"
        ),
    )
    reguly_odrzuc.add_argument("--nip", required=True, help="NIP sprzedawcy, 10 cyfr")

    zagraniczny_parser = zaksieguj_sub.add_parser(
        "zakup-zagraniczny",
        help="dodaj i zaksięguj fakturę zagranicznego usługodawcy spoza KSeF (import usług, KPIR w zł)",
    )
    zagraniczny_parser.add_argument("--numer", required=True, help="numer faktury dostawcy")
    zagraniczny_parser.add_argument("--dostawca", required=True, help="nazwa usługodawcy")
    zagraniczny_parser.add_argument("--kraj", required=True, help="kod kraju usługodawcy (np. IE, US)")
    zagraniczny_parser.add_argument("--nr-vat", required=True, help="numer VAT usługodawcy (np. IE1234567T)")
    zagraniczny_parser.add_argument("--data-wystawienia", required=True, metavar="YYYY-MM-DD")
    zagraniczny_parser.add_argument(
        "--data-zaplaty",
        required=True,
        metavar="YYYY-MM-DD",
        help="data zapłaty; wcześniejsza z nią i datą wykonania to dzień obowiązku VAT",
    )
    zagraniczny_parser.add_argument(
        "--data-wykonania",
        required=True,
        metavar="YYYY-MM-DD",
        help="data wykonania usługi (bez niej odmowa)",
    )
    zagraniczny_parser.add_argument("--waluta", required=True, help="waluta faktury (EUR, USD, PLN, ...)")
    zagraniczny_parser.add_argument("--netto", required=True, help="kwota netto w walucie faktury")
    zagraniczny_parser.add_argument(
        "--vat", default=None, help="polski VAT wykazany przez sprzedawcę w walucie faktury (domyślnie 0)"
    )
    zagraniczny_parser.add_argument(
        "--kurs", default=None, help="kurs NBP koszt PIT, z dnia roboczego przed wystawieniem (wymagany poza PLN)"
    )
    zagraniczny_parser.add_argument("--tabela", default=None, help="numer tabeli NBP koszt PIT (np. 123/A/NBP/2026)")
    zagraniczny_parser.add_argument(
        "--kurs-vat", default=None,
        help="kurs NBP VAT, z dnia roboczego przed dniem obowiązku (wymagany poza PLN, gdy import jest)",
    )
    zagraniczny_parser.add_argument("--tabela-vat", default=None, help="numer tabeli NBP VAT (np. 123/A/NBP/2026)")
    zagraniczny_parser.add_argument(
        "--usluga-zwolniona", default=None, choices=["tak", "nie"],
        help="zwolnienie u usługodawcy (art. 43 ust. 1, 113a); wymagane od obowiązku z 1.01.2027 (art. 17 ust. 1k)",
    )
    zagraniczny_parser.add_argument(
        "--vat-do-kosztow",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="czy obcy VAT wliczyć do kosztów PIT (wymagane, gdy --vat > 0)",
    )
    zagraniczny_parser.add_argument("--opis", default=None)
    zagraniczny_parser.add_argument(
        "--odliczenie",
        default=None,
        choices=["pelne", "pojazd-50", "proporcja-art90", "brak"],
        help="prawo do odliczenia VAT z importu (art. 86, 86a, 88, 90): wymagane, gdy import ma VAT",
    )
    zagraniczny_parser.add_argument(
        "--kolumna", default="15", choices=["12", "13", "14", "15"], help="kolumna kosztu KPIR, domyślnie 15"
    )
    zagraniczny_parser.add_argument(
        "--srodek-trwaly",
        action="store_true",
        help=(
            "zakup dotyczy środka trwałego (rejestr VAT: K_40/K_41 zamiast K_42/K_43); "
            f"powyżej {rejestr_regul.liczba_tekst(rejestr_regul.AMORT_JEDNORAZOWY_PROG_ZL, date.today())} zł wartości początkowej koszt nie idzie do KPiR, tylko odpisami"
        ),
    )

    przychod_parser = zaksieguj_sub.add_parser("przychod", help="zaksięguj przychód (fakturę sprzedaży)")
    przychod_parser.add_argument("--rok", type=int, required=True)
    przychod_parser.add_argument("--miesiac", required=True, metavar="YYYY-MM")
    przychod_parser.add_argument("--data", required=True, metavar="YYYY-MM-DD")
    przychod_parser.add_argument("--nip", required=True, help="NIP kontrahenta")
    przychod_parser.add_argument("--nazwa", required=True, help="nazwa kontrahenta")
    przychod_parser.add_argument("--opis", required=True)
    przychod_parser.add_argument("--kwota", required=True, help="kwota netto w zł")
    przychod_parser.add_argument("--nr-ksef", default=None)
    przychod_parser.add_argument("--dowod", default=None, dest="nr_dowodu", help="numer dowodu sprzedaży (kolumna 4 KPiR)")
    przychod_parser.add_argument(
        "--faktura-id",
        type=int,
        default=None,
        dest="zrodlo_id",
        metavar="ID",
        help=(
            "id faktury sprzedaży (`faktura_sprzedazy.id`), której ten wpis dotyczy — "
            "bez tego wpis nie wiąże się z fakturą i bramka wysyłki nadal "
            "widzi fakturę jako niezaksięgowaną"
        ),
    )
    przychod_parser.add_argument(
        "--potwierdz-9a",
        action="store_true",
        help="potwierdź świadomie, że kontrahent-pracodawca NIE odpowiada zakresowi etatu (art. 9a ust. 3 ustawy o PIT)",
    )

    zamknij_parser = kpir_sub.add_parser("zamknij", help="zamknij miesiąc (blokada edycji poza kol. 3)")
    zamknij_parser.add_argument("--okres", required=True, metavar="YYYY-MM")
    zamknij_parser.add_argument(
        "--mimo-ostrzezen",
        dest="mimo_ostrzezen",
        action="store_true",
        help="omiń blokady OBCHODZALNE (np. możliwy duplikat dokumentu) — wymaga --uzasadnienie",
    )
    zamknij_parser.add_argument(
        "--uzasadnienie",
        default=None,
        help="co sprawdzono przed obejściem blokady — wymagane razem z --mimo-ostrzezen",
    )

    status_parser = kpir_sub.add_parser("status", help="pokaż stan księgi (remanent, miesiące, sumy)")
    status_parser.add_argument("--rok", type=int, default=None)

    natura_parser = kpir_sub.add_parser(
        "natura",
        help="wynagrodzenie w naturze wpisu: część kol. 14, której koszt jest też w innej kolumnie",
    )
    natura_parser.add_argument("--wpis", type=int, required=True, metavar="ID")
    natura_parser.add_argument(
        "--kwota", required=True, metavar="KWOTA", help="np. 4826,00; 0 zdejmuje wynagrodzenie w naturze z wpisu"
    )

    # Do środki trwałe dało się obsłużyć WYŁĄCZNIE z okna —
    # wiersz poleceń nie miał ich wcale. Rozjazd między dwiema drogami do
    # tych samych danych jest sam w sobie usterką: to, co widać w oknie,
    # musi dać się zrobić i sprawdzić bez okna.
    #
    # Od właściwą nazwą jest grupa `srodki-trwale` niżej; ta
    # zostaje aliasem bezterminowo, zbudowanym z tego
    # samego budowniczego, żeby obie drogi nie mogły się rozjechać.
    srodek_parser = kpir_sub.add_parser(
        "srodek-trwaly",
        help=(
            "alias grupy `srodki-trwale` (— zostaje "
            "bezterminowo): ewidencja środków trwałych i odpisy"
        ),
    )
    _dodaj_podpolecenia_srodkow_trwalych(
        srodek_parser.add_subparsers(dest="srodek_polecenie"), z_eksportem=False
    )

    remanent_koncowy_parser = kpir_sub.add_parser(
        "remanent-koncowy",
        help="zapisz remanent końcowy na 31.12 (spis z natury) — wymagany przed zamknięciem roku",
    )
    remanent_koncowy_parser.add_argument("--rok", type=int, required=True)
    remanent_koncowy_parser.add_argument(
        "--data",
        required=True,
        metavar="YYYY-MM-DD",
        help="data spisu; musi być 31.12 danego roku (§ 20 ust. 1 rozporządzenia DU/2025/1299)",
    )
    remanent_koncowy_parser.add_argument("--wartosc", required=True, help="wartość spisu w zł")
    remanent_koncowy_parser.add_argument(
        "--dokument", default=None, help="ścieżka do podpisanego dokumentu spisu z natury"
    )
    remanent_koncowy_parser.add_argument(
        "--pozycja",
        action="append",
        metavar="NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA",
        help=(
            "jedna pozycja spisu z natury na 31.12, powtórz --pozycja dla "
            "każdej kolejnej. Podaj TO ALBO --spis-pusty, nigdy oba naraz "
            "— spis nie da się sporządzić wstecz, więc bez wyboru między "
            "nimi na TĘ datę to polecenie odmawia zapisu (§ 21 ust. 2 "
            "rozporządzenia DU/2025/1299: spis wymienia towary, nie samą sumę). Format: "
            "'Towar X:10:szt:12.50' (cena wg cen zakupu/nabycia — wartość "
            "pozycji liczy CLI jako ilość × cena i musi się zsumować do "
            "--wartosc)."
        ),
    )
    remanent_koncowy_parser.add_argument(
        "--spis-pusty",
        action="store_true",
        help=(
            "spis na 31.12 został sporządzony i nie było czego wymienić — "
            "prawdziwy, częsty wynik dla usługodawcy bez towaru na stanie, "
            "nie tylko brak danych. Wymaga --wartosc 0 (spis zgłoszony jako "
            "pusty przy niezerowej wartości jest sprzecznością). Podaj TO "
            "ALBO --pozycja, nigdy oba naraz."
        ),
    )

    zamknij_rok_parser = kpir_sub.add_parser(
        "zamknij-rok",
        help="zamknij rok podatkowy (wymaga remanentu końcowego i wszystkich miesięcy zamkniętych)",
    )
    zamknij_rok_parser.add_argument("--rok", type=int, required=True)

    eksportuj_parser = kpir_sub.add_parser(
        "eksportuj", help="zregeneruj eksport audytowy na żądanie (bez czekania na kolejną mutację)"
    )
    eksportuj_sub = eksportuj_parser.add_subparsers(dest="kpir_eksportuj_co")

    eksportuj_sub.add_parser("srodki-trwale", help="zregeneruj dane/eksport/srodki-trwale.csv")
    eksportuj_sub.add_parser("remanenty", help="zregeneruj dane/eksport/remanenty.csv")
    eksportuj_sub.add_parser("zamkniecia", help="zregeneruj dane/eksport/zamkniecia.csv")

    wydruk_parser = kpir_sub.add_parser(
        "wydruk",
        help="wydruk PDF księgi za rok (te same wiersze i sumy co kpir-RRRR.csv)",
    )
    wydruk_parser.add_argument("--rok", type=int, required=True)
    wydruk_parser.add_argument(
        "--plik",
        help=(
            "ścieżka pliku PDF; bez niej 20_BIEZACE/RRRR/kpir/kpir-RRRR.pdf "
            "(poza gitem — skany i PDF-y nie wchodzą do repozytorium)"
        ),
    )

    # --- środki trwałe ---------------------------------------
    #
    # Grupa NAJWYŻSZEGO poziomu, bo ewidencja środków trwałych jest jedna
    # dla obu form prawnych: spółka wprowadza do niej majątek, żeby mieć
    # co amortyzować bilansowo, a nazwa `kpir srodek-trwaly` mówiła jej
    # nieprawdę o własnej księdze. Alias zostaje bezterminowo i woła
    # DOKŁADNIE ten sam dyspozytor, co ta grupa.
    srodki_trwale_parser = subparsers.add_parser(
        "srodki-trwale",
        help=(
            "ewidencja środków trwałych obu form prawnych: kartoteka, "
            "odpisy, zbycie, eksport"
        ),
    )
    _dodaj_podpolecenia_srodkow_trwalych(
        srodki_trwale_parser.add_subparsers(dest="srodek_polecenie"),
        z_eksportem=True,
    )

    # --- podatki ---
    # --- księgi handlowe ------------------------------------------
    #
    # Tor ROZŁĄCZNY z `kpir`: ta sama baza, inne tabele, zero wspólnych
    # poleceń. Rozgałęzienie po formie prawnej podmiotu nie mieszka tutaj
    # — subparser jest widoczny zawsze, tak jak migracja stosuje się do
    # każdej bazy. Ukrywanie ekranów przed niewłaściwym
    # podmiotem jest zadaniem nawigacji GUI, nie parsera argumentów.
    ksiegi_parser = subparsers.add_parser(
        "ksiegi", help="księgi rachunkowe: plan kont, dziennik księgowań, zapis dwustronny"
    )
    ksiegi_sub = ksiegi_parser.add_subparsers(dest="ksiegi_polecenie")

    ksiegi_okres_parser = ksiegi_sub.add_parser(
        "okres", help="okresy obrotowe (para dat, nie rok jako liczba)"
    )
    ksiegi_okres_sub = ksiegi_okres_parser.add_subparsers(dest="ksiegi_okres_polecenie")

    ksiegi_okres_otworz = ksiegi_okres_sub.add_parser(
        "otworz", help="otwórz okres obrotowy"
    )
    ksiegi_okres_otworz.add_argument(
        "--nazwa", required=True, help="etykieta dla człowieka, np. „2027”"
    )
    ksiegi_okres_otworz.add_argument("--od", required=True, metavar="YYYY-MM-DD")
    ksiegi_okres_otworz.add_argument(
        "--do",
        required=True,
        metavar="YYYY-MM-DD",
        help=(
            "ostatni dzień okresu, WŁĄCZNIE. Okres dłuższy niż dwanaście "
            "miesięcy jest dopuszczalny — pierwszy rok obrotowy spółki "
            "rozpoczętej w drugiej połowie roku kalendarzowego wolno połączyć "
            "z rokiem następnym."
        ),
    )

    ksiegi_okres_sub.add_parser("lista", help="pokaż okresy obrotowe")

    ksiegi_likwidacja_parser = ksiegi_sub.add_parser(
        "likwidacja", help="otwarcie likwidacji spółki: okres obrotowy kończy się dniem przed otwarciem"
    )
    ksiegi_likwidacja_sub = ksiegi_likwidacja_parser.add_subparsers(dest="ksiegi_likwidacja_polecenie")
    ksiegi_likwidacja_otworz = ksiegi_likwidacja_sub.add_parser(
        "otworz", help="wpisz otwarcie likwidacji z datą i podstawą (uchwała albo wpis do KRS)"
    )
    ksiegi_likwidacja_otworz.add_argument("--data", required=True, metavar="RRRR-MM-DD", help="dzień otwarcia likwidacji")
    ksiegi_likwidacja_otworz.add_argument(
        "--podstawa", required=True, help="numer uchwały wspólników albo wpis do KRS"
    )
    ksiegi_likwidacja_ogloszenie = ksiegi_likwidacja_sub.add_parser(
        "ogloszenie", help="wpisz datę ogłoszenia o otwarciu likwidacji i wezwaniu wierzycieli (KSH art. 279)"
    )
    ksiegi_likwidacja_ogloszenie.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD", help="dzień ogłoszenia w MSiG"
    )

    ksiegi_konto_parser = ksiegi_sub.add_parser("konto", help="plan kont")
    ksiegi_konto_sub = ksiegi_konto_parser.add_subparsers(dest="ksiegi_konto_polecenie")

    ksiegi_konto_zasiej = ksiegi_konto_sub.add_parser(
        "zasiej", help="załóż plan kont z pliku wzorcowego (raz, na pustej księdze)"
    )
    ksiegi_konto_zasiej.add_argument(
        "--od",
        required=True,
        metavar="YYYY-MM-DD",
        help="dzień, od którego konta obowiązują (zwykle pierwszy dzień pierwszego okresu)",
    )
    ksiegi_konto_zasiej.add_argument(
        "--plik",
        default=None,
        help=(
            "własny plik CSV planu kont; pominięty — bierze wzorzec "
            "dostarczony z programem (`eliczydlo/ksiegi/plan_kont_wzorcowy.csv`), "
            "który wolno poprawić przed zasianiem"
        ),
    )

    ksiegi_konto_lista = ksiegi_konto_sub.add_parser("lista", help="pokaż plan kont")
    ksiegi_konto_lista.add_argument(
        "--na-dzien",
        default=None,
        metavar="YYYY-MM-DD",
        help="pokaż wyłącznie konta czynne tego dnia (pominięty — cały plan, także zamknięte)",
    )

    ksiegi_konto_dodaj = ksiegi_konto_sub.add_parser(
        "dodaj", help="dodaj jedno konto (analityka: numer z kropką, np. 200.1122003017)"
    )
    ksiegi_konto_dodaj.add_argument("--numer", required=True)
    ksiegi_konto_dodaj.add_argument("--nazwa", required=True)
    ksiegi_konto_dodaj.add_argument(
        "--rodzaj", required=True, choices=["bilansowe", "wynikowe", "pozabilansowe"]
    )
    ksiegi_konto_dodaj.add_argument(
        "--typ-salda", required=True, choices=["Wn", "Ma", "dwustronne"]
    )
    ksiegi_konto_dodaj.add_argument("--od", required=True, metavar="YYYY-MM-DD")
    ksiegi_konto_dodaj.add_argument(
        "--znacznik-jpk-kr",
        default=None,
        help="znacznik ze słownika JPK_KR_PD; pominięty jest stanem dopuszczalnym",
    )

    ksiegi_konto_zamknij = ksiegi_konto_sub.add_parser(
        "zamknij", help="wycofaj konto z użycia datą (konto z zapisami nie znika)"
    )
    ksiegi_konto_zamknij.add_argument("--numer", required=True)
    ksiegi_konto_zamknij.add_argument("--do", required=True, metavar="YYYY-MM-DD")

    ksiegi_konto_znacznik = ksiegi_konto_sub.add_parser(
        "znacznik", help="przypisz kontu znacznik JPK_KR_PD"
    )
    ksiegi_konto_znacznik.add_argument("--numer", required=True)
    ksiegi_konto_znacznik.add_argument("--znacznik", required=True)

    ksiegi_dekret_parser = ksiegi_sub.add_parser(
        "dekret", help="dziennik księgowań: dekret i zapis dwustronny"
    )
    ksiegi_dekret_sub = ksiegi_dekret_parser.add_subparsers(dest="ksiegi_dekret_polecenie")

    ksiegi_dekret_ksieguj = ksiegi_dekret_sub.add_parser(
        "ksieguj", help="zaksięguj dekret (utworzenie i zatwierdzenie w jednej operacji)"
    )
    ksiegi_dekret_ksieguj.add_argument(
        "--data-operacji",
        required=True,
        metavar="YYYY-MM-DD",
        help="dzień operacji gospodarczej — to ON wyznacza okres obrotowy",
    )
    ksiegi_dekret_ksieguj.add_argument(
        "--data-ksiegowania", required=True, metavar="YYYY-MM-DD"
    )
    ksiegi_dekret_ksieguj.add_argument("--opis", required=True)
    ksiegi_dekret_ksieguj.add_argument(
        "--dokument-id",
        type=int,
        default=None,
        help="dowód źródłowy z kartoteki dokumentów; pominięty znaczy polecenie księgowania",
    )
    ksiegi_dekret_ksieguj.add_argument(
        "--pozycja",
        action="append",
        required=True,
        metavar="KONTO:STRONA:KWOTA[:OPIS]",
        help=(
            "jedna pozycja dekretu, powtórz --pozycja dla każdej kolejnej, np. "
            "„200:Wn:1230,00:FV 1/2027”. Suma Wn musi się równać sumie Ma — "
            "dekret niezbilansowany jest ODMÓWIONY i nie zostawia w bazie "
            "ani jednego wiersza. Kwota ujemna jest dopuszczalna (storno "
            "czerwone)."
        ),
    )

    from eliczydlo.ksiegi.model import TYPY_DOWODU

    ksiegi_dekret_ksieguj.add_argument(
        "--typ-dowodu",
        choices=TYPY_DOWODU,
        default=None,
        help=(
            "na jakim dowodzie stoi zapis (UoR art. 20). Pominięte znaczy: nie wskazano; "
            "zastępczy wymaga --uzasadnienie-dowodu, zbiorczy wymaga --wykaz-dowodow"
        ),
    )
    ksiegi_dekret_ksieguj.add_argument(
        "--uzasadnienie-dowodu",
        default=None,
        help="dlaczego dowód zastępczy: brak zewnętrznego obcego dowodu źródłowego (art. 20 ust. 4)",
    )
    ksiegi_dekret_ksieguj.add_argument(
        "--wykaz-dowodow",
        default=None,
        help="dowody źródłowe objęte dowodem zbiorczym, każdy wymieniony pojedynczo (art. 20 ust. 3 pkt 1)",
    )

    ksiegi_dekret_sprzedaz = ksiegi_dekret_sub.add_parser(
        "sprzedaz",
        help="zadekretuj fakturę sprzedaży",
    )
    ksiegi_dekret_sprzedaz.add_argument("--faktura-id", type=int, required=True)
    ksiegi_dekret_sprzedaz.add_argument(
        "--konto-przychodu", required=True, dest="konto_przychodu"
    )
    ksiegi_dekret_sprzedaz.add_argument(
        "--termin", required=True, metavar="YYYY-MM-DD"
    )

    ksiegi_dekret_zakup = ksiegi_dekret_sub.add_parser(
        "zakup",
        help="zadekretuj fakturę zakupu i zasil rejestr VAT zakupu jednym wywołaniem",
    )
    ksiegi_dekret_zakup.add_argument("--faktura-id", type=int, required=True)
    ksiegi_dekret_zakup.add_argument(
        "--konto-kosztu", required=True, dest="konto_kosztu"
    )
    ksiegi_dekret_zakup.add_argument(
        "--termin", required=True, metavar="YYYY-MM-DD"
    )
    ksiegi_dekret_zakup.add_argument(
        "--odliczenie",
        required=True,
        choices=["pelne", "czesciowe", "brak"],
        help=(
            "prawo do odliczenia VAT — BEZ wartości domyślnej: faktura "
            "nie mówi, czy prawo do odliczenia jest pełne"
        ),
    )
    ksiegi_dekret_zakup.add_argument(
        "--proporcja",
        default=None,
        help="prewspółczynnik/współczynnik (0<p<1) — wymagane tylko z --odliczenie czesciowe",
    )
    ksiegi_dekret_zakup.add_argument(
        "--srodek-trwaly",
        required=True,
        choices=["tak", "nie"],
        dest="srodek_trwaly",
        help=(
            "czy zakup dotyczy środka trwałego (rejestr VAT: K_40/K_41 "
            "zamiast K_42/K_43) — BEZ wartości domyślnej: numer konta "
            "kosztu tego nie rozstrzyga"
        ),
    )

    ksiegi_dekret_lista = ksiegi_dekret_sub.add_parser(
        "lista", help="pokaż dekrety okresu"
    )
    ksiegi_dekret_lista.add_argument("--okres", type=int, required=True)

    ksiegi_dekret_storno = ksiegi_dekret_sub.add_parser(
        "storno",
        help="storno CZERWONE zatwierdzonego dekretu (kwoty ujemne po tych samych stronach)",
    )
    ksiegi_dekret_storno.add_argument("--dekret", type=int, required=True)
    ksiegi_dekret_storno.add_argument(
        "--data-ksiegowania", required=True, metavar="YYYY-MM-DD"
    )
    ksiegi_dekret_storno.add_argument("--opis", required=True)

    ksiegi_rozrachunki_parser = ksiegi_sub.add_parser(
        "rozrachunki", help="rozrachunki ksiąg handlowych po dopasowaniu bankowym"
    )
    ksiegi_rozrachunki_sub = ksiegi_rozrachunki_parser.add_subparsers(
        dest="ksiegi_rozrachunki_polecenie"
    )
    ksiegi_rozrachunki_domknij = ksiegi_rozrachunki_sub.add_parser(
        "domknij",
        help=(
            "zamień dopasowania bankowe na dekrety wpłat i rozliczenia "
            "rozrachunków"
        ),
    )
    ksiegi_rozrachunki_domknij.add_argument(
        "--od", default=None, metavar="YYYY-MM-DD", help="dolna granica daty wyciągu (domyślnie bez granicy)"
    )
    ksiegi_rozrachunki_domknij.add_argument(
        "--do", default=None, metavar="YYYY-MM-DD", help="górna granica daty wyciągu (domyślnie bez granicy)"
    )

    ksiegi_bilans_otwarcia = ksiegi_sub.add_parser(
        "bilans-otwarcia",
        help=(
            "wprowadź bilans otwarcia jako pierwszy dekret spółki "
            "(kapitał zakładowy po stronie Ma konta 800)"
        ),
    )
    ksiegi_bilans_otwarcia.add_argument(
        "--okres",
        type=int,
        required=True,
        help="PIERWSZY okres obrotowy spółki (pokazuje go `ksiegi okres lista`)",
    )
    ksiegi_bilans_otwarcia.add_argument(
        "--opis", default="Bilans otwarcia", help="opis dekretu otwarcia"
    )
    ksiegi_bilans_otwarcia.add_argument(
        "--pozycja",
        action="append",
        required=True,
        metavar="KONTO:STRONA:KWOTA",
        help=(
            "jedna pozycja bilansu otwarcia, powtórz dla każdej kolejnej, np. "
            "„800:Ma:5000,00”. Aktywa po Wn, pasywa po Ma; suma musi się "
            "domykać, bo bilans otwarcia JEST bilansem. Data operacji nie "
            "jest argumentem — to pierwszy dzień okresu."
        ),
    )

    ksiegi_amortyzacja_parser = ksiegi_sub.add_parser(
        "amortyzacja",
        help="amortyzacja bilansowa: stawka, plan odpisów, miesięczny dekret",
    )
    ksiegi_amortyzacja_sub = ksiegi_amortyzacja_parser.add_subparsers(
        dest="ksiegi_amortyzacja_polecenie"
    )

    ksiegi_amortyzacja_stawka = ksiegi_amortyzacja_sub.add_parser(
        "stawka", help="ustal roczną stawkę amortyzacji BILANSOWEJ składnika"
    )
    ksiegi_amortyzacja_stawka.add_argument("--srodek", type=int, required=True)
    ksiegi_amortyzacja_stawka.add_argument(
        "--stawka",
        required=True,
        metavar="0.20",
        help=(
            "ułamek roczny: 0,20 znaczy 20%% rocznie. Program NIE podstawia tu "
            "stawki podatkowej, choćby miała być ta sama — równość obu stawek "
            "jest polityką rachunkowości spółki, a polityka "
            "wpisana przez program byłaby polityką, której nikt nie ustalił"
        ),
    )

    ksiegi_amortyzacja_samochod = ksiegi_amortyzacja_sub.add_parser(
        "samochod", help="rodzaj napędu i emisja CO2 samochodu osobowego (limit odpisu CIT)"
    )
    ksiegi_amortyzacja_samochod.add_argument("--srodek", type=int, required=True)
    ksiegi_amortyzacja_samochod.add_argument(
        "--naped", required=True, choices=["spalinowy", "elektryczny", "wodorowy"]
    )
    ksiegi_amortyzacja_samochod.add_argument(
        "--emisja-co2",
        type=int,
        default=None,
        metavar="G_NA_KM",
        help="tylko dla napędu spalinowego: emisja CO2 silnika w g/km",
    )

    ksiegi_amortyzacja_plan = ksiegi_amortyzacja_sub.add_parser(
        "plan",
        help="plan odpisów składnika: rata bilansowa i podatkowa obok siebie",
    )
    ksiegi_amortyzacja_plan.add_argument("--srodek", type=int, required=True)

    ksiegi_amortyzacja_ksieguj = ksiegi_amortyzacja_sub.add_parser(
        "ksieguj", help="zaksięguj miesięczną ratę amortyzacji bilansowej"
    )
    ksiegi_amortyzacja_ksieguj.add_argument("--srodek", type=int, required=True)
    ksiegi_amortyzacja_ksieguj.add_argument(
        "--miesiac", required=True, metavar="YYYY-MM"
    )

    ksiegi_polityka_parser = ksiegi_sub.add_parser(
        "polityka",
        help=(
            "polityka rachunkowości: pakiet uproszczeń jednostki z datą "
            "obowiązywania i uchwałą organu zatwierdzającego"
        ),
    )
    ksiegi_polityka_sub = ksiegi_polityka_parser.add_subparsers(
        dest="ksiegi_polityka_polecenie"
    )

    ksiegi_polityka_ustal = ksiegi_polityka_sub.add_parser(
        "ustal", help="zapisz politykę obowiązującą od wskazanego dnia"
    )
    ksiegi_polityka_ustal.add_argument(
        "--od", required=True, metavar="YYYY-MM-DD",
        help="pierwszy dzień roku obrotowego, od którego działa polityka (musi istnieć okres)",
    )
    ksiegi_polityka_ustal.add_argument(
        "--uchwala-data", required=True, metavar="YYYY-MM-DD",
        help=(
            "data uchwały organu zatwierdzającego; może być późniejsza niż --od, "
            "bo zmiana działa od pierwszego dnia roku obrotowego"
        ),
    )
    ksiegi_polityka_ustal.add_argument(
        "--uchwala", required=True, metavar="OZNACZENIE",
        help="oznaczenie uchwały, np. „Uchwała nr 1/2027 Zgromadzenia Wspólników”",
    )
    ksiegi_polityka_ustal.add_argument(
        "--zalacznik", required=True, choices=("1", "4", "5"),
        help="numer załącznika sprawozdania: 5 = jednostka mała, 4 = mikro, 1 = pełny",
    )
    ksiegi_polityka_ustal.add_argument(
        "--wariant", required=True, choices=("porownawczy", "kalkulacyjny"),
        help="wariant rachunku zysków i strat",
    )
    ksiegi_polityka_ustal.add_argument(
        "--odroczony-podatek", required=True, choices=("ustalany", "pominiety"),
        help="czy jednostka ustala aktywa i rezerwy z tytułu odroczonego podatku",
    )
    ksiegi_polityka_ustal.add_argument(
        "--amortyzacja-bilansowa", required=True,
        choices=("wlasna",),
        help=(
            "polityka stawek bilansowych; jedyna dopuszczalna wartość dla spółki "
            "kapitałowej (UoR art. 32 ust. 8 pkt 2)"
        ),
    )
    ksiegi_polityka_ustal.add_argument(
        "--prog-istotnosci", required=True, metavar="KWOTA",
        help="próg, poniżej którego nie tworzy się rozliczeń międzyokresowych",
    )
    ksiegi_polityka_ustal.add_argument(
        "--leasing", required=True, choices=("podatkowy", "bilansowy"),
        help="według których przepisów klasyfikowany jest leasing",
    )
    ksiegi_polityka_ustal.add_argument(
        "--przeplywy", required=True, choices=("sporzadzany", "pominiety"),
        help="rachunek przepływów pieniężnych i zestawienie zmian w kapitale",
    )
    ksiegi_polityka_ustal.add_argument(
        "--konto-emerytalne", metavar="405.KONTO", default=None,
        help=(
            "analityka konta 405, na której księguje się część emerytalną składki "
            "(wiersz „w tym: emerytalne” w sprawozdaniu); wymagana, gdy na koncie 405 są kwoty"
        ),
    )
    ksiegi_polityka_ustal.add_argument(
        "--metoda-wyceny", default=None, metavar="OPIS",
        help=(
            "metody wyceny aktywów i pasywów, opisem jednostki (UoR art. 10 ust. 1); "
            "pominięte znaczy, że wydruk dokumentacji pokaże brak wpisu"
        ),
    )

    ksiegi_polityka_dokumentacja = ksiegi_polityka_sub.add_parser(
        "dokumentacja",
        help="wydruk dokumentacji przyjętych zasad rachunkowości (UoR art. 10)",
    )
    ksiegi_polityka_dokumentacja.add_argument(
        "--na-dzien", required=True, metavar="YYYY-MM-DD",
        help="dzień, na który opisywana jest polityka i plan kont",
    )

    ksiegi_polityka_pokaz = ksiegi_polityka_sub.add_parser(
        "pokaz", help="polityka obowiązująca danego dnia i lista uproszczeń"
    )
    ksiegi_polityka_pokaz.add_argument(
        "--na-dzien", metavar="YYYY-MM-DD", help="domyślnie dzisiaj"
    )

    ksiegi_zamknij = ksiegi_sub.add_parser(
        "zamknij",
        help=(
            "zamknij okres obrotowy: przeksięguj wynik na konto 860, "
            "opieczętuj zestawieniem obrotów i sald, zablokuj księgowanie"
        ),
    )
    ksiegi_zamknij.add_argument(
        "--okres", type=int, required=True,
        help="identyfikator okresu obrotowego (pokazuje go `ksiegi okres lista`)",
    )

    ksiegi_wynik = ksiegi_sub.add_parser(
        "wynik-rozlicz",
        help=(
            "przenieś saldo konta 860 na 820 albo 801 pod datą uchwały o "
            "podziale wyniku — czynność roku NASTĘPNEGO"
        ),
    )
    ksiegi_wynik.add_argument("--data", required=True, metavar="YYYY-MM-DD")
    ksiegi_wynik.add_argument(
        "--konto", required=True, metavar="NUMER",
        help=(
            "820 „Rozliczenie wyniku finansowego”, gdy uchwały jeszcze nie ma, "
            "albo wprost 801 „Kapitał zapasowy”, gdy uchwała przeznaczyła zysk "
            "na kapitał. Bez wartości domyślnej — podział wyniku jest decyzją "
            "organu zatwierdzającego"
        ),
    )
    ksiegi_wynik.add_argument("--opis", required=True)

    ksiegi_sprawozdanie = ksiegi_sub.add_parser(
        "sprawozdanie",
        help="bilans i rachunek zysków i strat z kontrolą aktywa = pasywa",
    )
    ksiegi_sprawozdanie.add_argument(
        "--okres", type=int, required=False,
        help="ID okresu obrotowego do wydruku CSV (bez podkomendy xml i tekst)",
    )
    ksiegi_sprawozdanie.add_argument(
        "--na-dzien", metavar="YYYY-MM-DD",
        help="bilans próbny w środku okresu; domyślnie ostatni dzień okresu",
    )
    ksiegi_sprawozdanie.add_argument(
        "--wydruk", action="store_true",
        help="zapisz sprawozdanie do 20_BIEZACE/{rok}/sprawozdanie/",
    )
    ksiegi_sprawozdanie_sub = ksiegi_sprawozdanie.add_subparsers(dest="sprawozdanie_polecenie")
    sprawozdanie_xml_parser = ksiegi_sprawozdanie_sub.add_parser(
        "xml",
        help="e-Sprawozdanie roku w XML wzoru MF: SFJMAZ(2) dla zał. 5, SFJMIZ(2) dla zał. 4",
    )
    sprawozdanie_xml_parser.add_argument(
        "--rok", type=int, required=True, help="rok obrotowy kończący się 31.12",
    )
    sprawozdanie_xml_parser.add_argument(
        "--kurs-eur", metavar="KURS", default=None,
        help="kurs NBP z dnia bilansowego roku poprzedniego (obowiązek badania); program go nie pobiera",
    )
    sprawozdanie_tekst_parser = ksiegi_sprawozdanie_sub.add_parser(
        "tekst",
        help="teksty e-Sprawozdania na rok: uproszczenia, kontynuacja, zagrożenie, informacja dodatkowa",
    )
    sprawozdanie_tekst_parser.add_argument("--rok", type=int, required=True)
    sprawozdanie_tekst_parser.add_argument("--uproszczenia", required=True, help="P_4: zastosowane uproszczenia")
    sprawozdanie_tekst_parser.add_argument(
        "--kontynuacja", required=True, choices=["tak", "nie"],
        help="P_5A: sprawozdanie sporządzone przy założeniu kontynuacji działalności",
    )
    sprawozdanie_tekst_parser.add_argument(
        "--zagrozenie", required=True, choices=["tak", "nie"],
        help="P_5B: czy wystąpiły okoliczności zagrażające kontynuacji",
    )
    sprawozdanie_tekst_parser.add_argument(
        "--zagrozenie-opis", default=None, help="P_5C: opis okoliczności (tylko przy zagrożeniu tak)",
    )
    sprawozdanie_tekst_parser.add_argument(
        "--informacja-dodatkowa", required=True, help="informacja dodatkowa i objaśnienia",
    )

    ksiegi_progi = ksiegi_sub.add_parser(
        "progi",
        help="kategoria jednostki (mikro, mała, inna) i pozycje przed zatwierdzeniem",
    )
    ksiegi_progi.add_argument("--okres", type=int, required=True)
    ksiegi_progi.add_argument(
        "--kurs-eur", metavar="KURS",
        help="kurs NBP EUR z dnia bilansowego roku poprzedniego (np. 4.3100); bez niego badanie nie jest oceniane",
    )

    ksiegi_zatrudnienie = ksiegi_sub.add_parser(
        "zatrudnienie",
        help="oświadczenie o średniorocznym zatrudnieniu w etatach (gdy kartoteka płac nie ma umów o pracę)",
    )
    ksiegi_zatrudnienie.add_argument("--okres", type=int, required=True)
    ksiegi_zatrudnienie.add_argument("--etaty", metavar="ILOSC", required=True)
    ksiegi_zatrudnienie.add_argument("--oswiadczyl", required=True, help="osoba składająca oświadczenie")
    ksiegi_zatrudnienie.add_argument("--dzien", metavar="YYYY-MM-DD", required=True)

    ksiegi_podpis = ksiegi_sub.add_parser(
        "podpis",
        help="podpis sprawozdania, sprawozdanie z działalności i umowa o badanie",
    )
    ksiegi_podpis.add_argument("--okres", type=int, required=True)
    ksiegi_podpis.add_argument("--podpisal", required=True, help="osoba podpisująca sprawozdanie")
    ksiegi_podpis.add_argument("--dzien", metavar="YYYY-MM-DD", required=True, help="data podpisu")
    ksiegi_podpis.add_argument(
        "--dzialalnosc-dzien", metavar="YYYY-MM-DD",
        help="data sporządzenia sprawozdania z działalności",
    )
    ksiegi_podpis.add_argument("--badanie-firma", help="firma audytorska, z którą zawarto umowę o badanie")
    ksiegi_podpis.add_argument(
        "--badanie-umowa-dzien", metavar="YYYY-MM-DD", help="data umowy o badanie",
    )
    ksiegi_podpis.add_argument(
        "--czlonek", metavar="NAZWISKO:oswiadczenie|odmowa", action="append", default=[],
        help="pozostały członek zarządu wieloosobowego: oświadczenie o spełnieniu wymagań albo odmowa (powtarzaj)",
    )
    ksiegi_podpis.add_argument(
        "--zarzad-jednoosobowy", action="store_true",
        help="zarząd składa się z jednej osoby (wtedy nie podawaj --czlonek)",
    )

    ksiegi_obroty = ksiegi_sub.add_parser(
        "obroty",
        help=(
            "zestawienie obrotów i sald okresu; kontrola: obroty Wn = obroty Ma "
            "ORAZ salda Wn = salda Ma"
        ),
    )
    ksiegi_obroty.add_argument(
        "--okres",
        type=int,
        required=True,
        help="identyfikator okresu obrotowego (pokazuje go `ksiegi okres lista`)",
    )
    ksiegi_obroty.add_argument(
        "--na-dzien",
        default=None,
        metavar="YYYY-MM-DD",
        help=(
            "przytnij obroty do tego dnia włącznie; pominięty znaczy koniec "
            "okresu. Dzień spoza okresu jest odmawiany, nie przycinany"
        ),
    )
    ksiegi_obroty.add_argument(
        "--syntetycznie",
        action="store_true",
        help="dolicz analitykę do kont syntetycznych (sumy kolumn zostają te same)",
    )
    ksiegi_obroty.add_argument(
        "--csv",
        action="store_true",
        help="zapisz zestawienie do `dane/eksport/` jako plik CSV",
    )

    ksiegi_ksiega = ksiegi_sub.add_parser(
        "ksiega",
        help="księga główna jednego konta: zapisy chronologicznie z saldem narastającym",
    )
    ksiegi_ksiega.add_argument("--okres", type=int, required=True)
    ksiegi_ksiega.add_argument("--konto", required=True, metavar="NUMER")
    ksiegi_ksiega.add_argument(
        "--na-dzien", default=None, metavar="YYYY-MM-DD"
    )
    ksiegi_ksiega.add_argument(
        "--z-analityka",
        action="store_true",
        help="dolicz konta podrzędne (np. 200.1122003017 do 200)",
    )
    ksiegi_ksiega.add_argument(
        "--csv",
        action="store_true",
        help="zapisz księgę konta do `dane/eksport/` jako plik CSV",
    )

    ksiegi_osoba_parser = ksiegi_sub.add_parser(
        "osoba",
        help=(
            "osoba odpowiedzialna za treść zapisów (UoR art. 14 ust. 4): "
            "bez wskazanej osoby program odmawia nowych dekretów"
        ),
    )
    ksiegi_osoba_sub = ksiegi_osoba_parser.add_subparsers(dest="ksiegi_osoba_polecenie")
    ksiegi_osoba_ustal = ksiegi_osoba_sub.add_parser(
        "ustal", help="wskaż osobę odpowiedzialną od wskazanego dnia"
    )
    ksiegi_osoba_ustal.add_argument("--nazwa", required=True)
    ksiegi_osoba_ustal.add_argument(
        "--od",
        required=True,
        metavar="YYYY-MM-DD",
        help="pierwszy dzień obowiązywania; dekret zaksięgowany od tego dnia dostaje tę osobę",
    )
    ksiegi_osoba_sub.add_parser("pokaz", help="pokaż wszystkie wskazania osoby odpowiedzialnej")

    ksiegi_wydruk_dziennika = ksiegi_sub.add_parser(
        "wydruk-dziennika",
        help=(
            "wydruk dziennika okresu: strony numerowane, pierwsza i ostatnia "
            "oznaczone, sumy ciągłe zgodne z zestawieniem obrotów i sald"
        ),
    )
    ksiegi_wydruk_dziennika.add_argument("--okres", type=int, required=True)
    ksiegi_wydruk_dziennika.add_argument(
        "--data-sporzadzenia",
        default=None,
        metavar="YYYY-MM-DD",
        help="data sporządzenia wydruku (art. 13 ust. 4 pkt 2); pominięta znaczy dzisiaj",
    )

    # --- CIT ------------------------------------------------------
    #
    # Tor ROZŁĄCZNY z `podatki`: tamten liczy PIT osoby fizycznej i
    # składkę zdrowotną przedsiębiorcy, ten podatek dochodowy spółki.
    # Zero wspólnych poleceń i zero wspólnych argumentów. Subparser jest
    # widoczny zawsze — ukrywanie poleceń przed niewłaściwym podmiotem
    # jest zadaniem nawigacji GUI, nie parsera; odmowa
    # przychodzi z bramy `_brama_cit` przy wykonaniu.
    maly_parser = subparsers.add_parser(
        "maly-podatnik",
        help="status małego podatnika: kurs euro na rok (art. 5a pkt 20 PIT, art. 2 pkt 25 VAT)",
    )
    maly_sub = maly_parser.add_subparsers(dest="maly_podatnik_polecenie")
    maly_kurs_parser = maly_sub.add_parser("kurs", help="kurs euro potwierdzający limit na rok")
    maly_kurs_sub = maly_kurs_parser.add_subparsers(dest="maly_podatnik_kurs_polecenie")
    maly_kurs_zapisz = maly_kurs_sub.add_parser(
        "zapisz", help="pobierz kurs NBP z dnia wskazanego przepisem i zapisz go na rok"
    )
    maly_kurs_zapisz.add_argument("--rok", type=int, required=True, help="rok podatkowy")
    maly_kurs_pokaz = maly_kurs_sub.add_parser("pokaz", help="ostatni potwierdzony kurs roku")
    maly_kurs_pokaz.add_argument("--rok", type=int, required=True, help="rok podatkowy")

    cit_parser = subparsers.add_parser(
        "cit",
        help=(
            "podatek dochodowy od osób prawnych: ewidencja różnic, zaliczki, "
            "dane do CIT-8"
        ),
    )
    cit_sub = cit_parser.add_subparsers(dest="cit_polecenie")

    cit_profil_parser = cit_sub.add_parser(
        "profil", help="kartoteka podatkowa spółki (status podatnika, zaliczki)"
    )
    cit_profil_sub = cit_profil_parser.add_subparsers(dest="cit_profil_polecenie")

    cit_profil_ustal = cit_profil_sub.add_parser(
        "ustal", help="zapisz kartotekę obowiązującą od wskazanego dnia"
    )
    cit_profil_ustal.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    cit_profil_ustal.add_argument(
        "--status",
        required=True,
        choices=["maly", "rozpoczynajacy", "pozostaly", "ryczalt"],
        help=(
            f"„maly” i „rozpoczynajacy” dają stawkę {rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, date.today())}%% tylko po `cit stawka "
            f"potwierdz` (warunki i limit roku), „pozostaly” {rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_PODSTAWOWA, date.today())}%%. Dwa tytuły do "
            "stawki obniżonej są rozróżnione, bo kontrola pyta o PODSTAWĘ jej "
            "stosowania, nie o samą stawkę. „ryczalt” (estoński CIT) program "
            "odmawia: tej formy nie liczy"
        ),
    )
    cit_profil_ustal.add_argument(
        "--zaliczki", required=True, choices=["miesieczna", "kwartalna"]
    )
    cit_profil_ustal.add_argument(
        "--podstawa",
        required=True,
        help=(
            "skąd wiadomo, że spółka ma taki status — program limitu małego "
            "podatnika nie sprawdza (jest w euro, przeliczany kursem NBP od "
            "przychodu roku poprzedniego, którego ta baza nie zna)"
        ),
    )

    cit_profil_pokaz = cit_profil_sub.add_parser(
        "pokaz", help="kartoteka obowiązująca danego dnia razem ze stawką"
    )
    cit_profil_pokaz.add_argument(
        "--na-dzien", dest="na_dzien", default=None, metavar="RRRR-MM-DD"
    )

    cit_stawka_parser = cit_sub.add_parser(
        "stawka",
        help=f"warunki stawki {rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, date.today())}%% (art. 19 ust. 1 pkt 2 i 1a-1c ustawy o CIT)",
    )
    cit_stawka_sub = cit_stawka_parser.add_subparsers(dest="cit_stawka_polecenie")
    cit_stawka_potwierdz = cit_stawka_sub.add_parser(
        "potwierdz",
        help="zapisz odpowiedzi o wyłączeniach i kurs NBP z pierwszego dnia roboczego roku",
    )
    cit_stawka_potwierdz.add_argument("--okres", type=int, required=True)
    for flaga, opis in (
        (
            "wylaczenie-1a",
            "tak, gdy zachodzi wyłączenie z ust. 1a (utworzenie przez przekształcenie "
            "albo wniesienie składników powyżej 10 000 euro) w tym roku lub poprzednim",
        ),
        (
            "wylaczenie-1c",
            "tak, gdy zachodzi wyłączenie z ust. 1c (podział albo wkład) w tym roku "
            "lub poprzednim",
        ),
        ("zyski-kapitalowe", "tak, gdy w okresie są zyski kapitałowe"),
    ):
        cit_stawka_potwierdz.add_argument(
            f"--{flaga}", required=True, choices=["tak", "nie"], help=opis
        )
    cit_stawka_pokaz = cit_stawka_sub.add_parser(
        "pokaz", help="ostatnie potwierdzenie warunków stawki okresu"
    )
    cit_stawka_pokaz.add_argument("--okres", type=int, required=True)

    cit_art38ae_parser = cit_sub.add_parser(
        "art38ae",
        help="art. 38ae: odpowiedź o działalności paliwowo-energetycznej i kurs NBP roku poprzedniego",
    )
    cit_art38ae_sub = cit_art38ae_parser.add_subparsers(dest="cit_art38ae_polecenie")
    cit_art38ae_odpowiedz = cit_art38ae_sub.add_parser(
        "odpowiedz",
        help="odpowiedz tak albo nie o działalności z art. 38ae ust. 4 pkt 1 w kartotece CIT",
    )
    cit_art38ae_odpowiedz.add_argument("--profil", type=int, required=True)
    cit_art38ae_odpowiedz.add_argument("--odpowiedz", required=True, choices=["tak", "nie"])
    cit_art38ae_kurs = cit_art38ae_sub.add_parser(
        "kurs",
        help="pobierz z NBP kurs EUR z ostatniego dnia roboczego roku okresu i zapisz go w dzienniku",
    )
    cit_art38ae_kurs.add_argument("--okres", type=int, required=True)

    cit_roznica_parser = cit_sub.add_parser(
        "roznica",
        help="ewidencja różnic między wynikiem rachunkowym a podatkowym",
    )
    cit_roznica_sub = cit_roznica_parser.add_subparsers(dest="cit_roznica_polecenie")

    cit_roznica_dodaj = cit_roznica_sub.add_parser("dodaj", help="zapisz korektę dochodu")
    cit_roznica_dodaj.add_argument("--okres", type=int, required=True)
    cit_roznica_dodaj.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    cit_roznica_dodaj.add_argument(
        "--rodzaj",
        required=True,
        choices=[
            "nkup",
            "przychod_niepodatkowy",
            "koszt_podatkowy_spoza_ksiag",
            "przychod_podatkowy_spoza_ksiag",
        ],
        help="kierunek korekty wynika z rodzaju i nie jest osobnym argumentem",
    )
    cit_roznica_dodaj.add_argument(
        "--dra",
        metavar="RRRR-MM",
        default=None,
        help="okres DRA płatnika, gdy ujmujesz nkup składek płatnika; bez niego nkup jest zwykłą korektą z datą w okresie obrotowym",
    )
    cit_roznica_dodaj.add_argument("--kwota", required=True, help="zawsze DODATNIA")
    cit_roznica_dodaj.add_argument("--opis", required=True)
    cit_roznica_dodaj.add_argument(
        "--podstawa-prawna",
        dest="podstawa_prawna",
        required=True,
        help="przepis, z którego korekta wynika — pierwsze pytanie kontroli",
    )
    cit_roznica_dodaj.add_argument(
        "--dekret",
        type=int,
        default=None,
        help="dekret, którego korekta dotyczy (opcjonalny)",
    )

    cit_roznica_usun = cit_roznica_sub.add_parser("usun", help="usuń błędny wpis")
    cit_roznica_usun.add_argument("--id", type=int, required=True)

    cit_roznica_lista = cit_roznica_sub.add_parser("lista", help="ewidencja różnic okresu")
    cit_roznica_lista.add_argument("--okres", type=int, required=True)

    cit_zle_dlugi_parser = cit_sub.add_parser(
        "zle-dlugi", help="ulga na złe długi (art. 18f CIT): kandydaci i wpis korekty"
    )
    cit_zle_dlugi_sub = cit_zle_dlugi_parser.add_subparsers(dest="cit_zle_dlugi_polecenie")
    cit_zle_dlugi_kandydaci = cit_zle_dlugi_sub.add_parser(
        "kandydaci", help="rozrachunki, przy których ulga czeka na wpis człowieka"
    )
    cit_zle_dlugi_kandydaci.add_argument("--na-dzien", default=None, metavar="RRRR-MM-DD")
    cit_zle_dlugi_ujmij = cit_zle_dlugi_sub.add_parser(
        "ujmij", help="wpisz korektę z art. 18f dla rozrachunku (zwiększenie albo zmniejszenie)"
    )
    cit_zle_dlugi_ujmij.add_argument("--rozrachunek", type=int, required=True)
    cit_zle_dlugi_ujmij.add_argument("--na-dzien", default=None, metavar="RRRR-MM-DD")
    cit_zle_dlugi_ujmij.add_argument(
        "--potwierdzam", action="store_true", required=True,
        help="potwierdzam warunki art. 18f ust. 9, 10 i 18 (niewypłacalność, handlowość, brak powiązań)",
    )
    cit_zle_dlugi_ujmij.add_argument(
        "--koszt", default=None, metavar="KWOTA",
        help=(
            "zobowiązanie: kwota w złotych z faktury zakupu zaliczona do kosztów (od 0,01 do bazy kosztowej "
            "w złotych, czyli brutto minus VAT odliczony; faktura w walucie przelicza się kursem z dekretu); "
            "wymagana dla dłużnika, zakazana dla należności i etapu rozliczenia"
        ),
    )

    cit_samochod_parser = cit_sub.add_parser(
        "samochod", help="koszt samochodu osobowego: nkup z limitu CIT (pkt 49a i 51)"
    )
    cit_samochod_sub = cit_samochod_parser.add_subparsers(dest="cit_samochod_polecenie")
    cit_samochod_nkup = cit_samochod_sub.add_parser(
        "nkup", help="ujmij nkup z limitu: leasing (pkt 49a) albo używanie (pkt 51)"
    )
    cit_samochod_nkup.add_argument("--okres", type=int, required=True)
    cit_samochod_nkup.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    cit_samochod_nkup.add_argument("--rodzaj", required=True, choices=["leasing", "uzywanie"])
    cit_samochod_nkup.add_argument("--kwota", required=True, help="koszt netto w złotych, zawsze DODATNI")
    cit_samochod_nkup.add_argument("--opis", required=True)
    cit_samochod_nkup.add_argument(
        "--naped", choices=["spalinowy", "elektryczny", "wodorowy"], default=None,
        help="leasing: rodzaj napędu samochodu",
    )
    cit_samochod_nkup.add_argument(
        "--emisja-co2", type=int, default=None, metavar="G_NA_KM",
        help="leasing spalinowego: emisja CO2 silnika w g/km",
    )
    cit_samochod_nkup.add_argument(
        "--wartosc", default=None, help="leasing: wartość samochodu w złotych"
    )
    cit_samochod_nkup.add_argument(
        "--czesc", default=None,
        help="leasing: część opłaty objęta limitem (spłata wartości z harmonogramu, ust. 5c; przy najmie cała opłata)",
    )

    cit_zaliczka = cit_sub.add_parser(
        "zaliczka", help="zaliczka CIT narastająco do wskazanego miesiąca"
    )
    cit_zaliczka.add_argument("--okres", type=int, required=True)
    cit_zaliczka.add_argument("--miesiac", required=True, metavar="RRRR-MM")

    cit_roczne = cit_sub.add_parser(
        "roczne", help="zestawienie danych do CIT-8 za cały okres obrotowy"
    )
    cit_roczne.add_argument("--okres", type=int, required=True)
    cit_roczne.add_argument(
        "--wydruk",
        action="store_true",
        help="zapisz zestawienie do `20_BIEZACE/{rok}/cit/` jako plik CSV",
    )

    cit8_parser = cit_sub.add_parser(
        "cit8",
        help="zeznanie CIT-8 za rok: odpowiedzi człowieka, straty z lat ubiegłych, eksport XML",
    )
    cit8_sub = cit8_parser.add_subparsers(dest="cit8_polecenie")
    cit8_eksport = cit8_sub.add_parser(
        "eksport", help="zapisz XML zeznania CIT-8 (walidacja XSD przed zapisem)"
    )
    cit8_eksport.add_argument("--rok", type=int, required=True)
    from eliczydlo.podatki.cit8_odpowiedzi import POLA_WYMAGANE_DO_EKSPORTU

    cit8_odp = cit8_sub.add_parser(
        "odpowiedz", help="odpowiedź człowieka na pole CIT-8 bez źródła w programie (1 tak, 2 nie)"
    )
    cit8_odp.add_argument("--rok", type=int, required=True)
    cit8_odp.add_argument("--pole", required=True, choices=POLA_WYMAGANE_DO_EKSPORTU)
    cit8_odp.add_argument("--wartosc", required=True, choices=("1", "2"))
    cit8_odpowiedzi = cit8_sub.add_parser("odpowiedzi", help="odpowiedzi człowieka za rok")
    cit8_odpowiedzi.add_argument("--rok", type=int, required=True)
    cit8_strata = cit8_sub.add_parser("strata", help="straty z lat ubiegłych spółki (art. 7 ust. 5)")
    cit8_strata_sub = cit8_strata.add_subparsers(dest="cit8_strata_polecenie")
    cit8_strata_dodaj = cit8_strata_sub.add_parser("dodaj", help="wpis straty z roku powstania")
    cit8_strata_dodaj.add_argument("--rok-powstania", type=int, required=True)
    cit8_strata_dodaj.add_argument("--kwota", required=True)
    cit8_strata_odlicz = cit8_strata_sub.add_parser(
        "odlicz", help=f"odliczenie straty za rok (limit {rejestr_regul.procent_tekst(rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, date.today())}%% albo jednorazowo {rejestr_regul.liczba_tekst(rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, date.today())} zł)"
    )
    cit8_strata_odlicz.add_argument("--rok-powstania", type=int, required=True)
    cit8_strata_odlicz.add_argument("--rok", type=int, required=True)
    cit8_strata_odlicz.add_argument("--kwota", required=True)
    cit8_strata_odlicz.add_argument("--jednorazowe", action="store_true")
    cit8_strata_usun = cit8_strata_sub.add_parser(
        "usun-odliczenie", help="usuwa odliczenie straty CIT za rok (błędne albo po poprawce ksiąg)"
    )
    cit8_strata_usun.add_argument("--rok-powstania", type=int, required=True)
    cit8_strata_usun.add_argument("--rok", type=int, required=True)

    vat_spolki_parser = subparsers.add_parser(
        "vat-spolki",
        help="status VAT spółki z o.o. (VAT-R, zwolnienie z art. 113): kartoteka spółki",
    )
    vat_spolki_sub = vat_spolki_parser.add_subparsers(dest="vat_spolki_polecenie")

    vat_spolki_ustal = vat_spolki_sub.add_parser(
        "ustal", help="zapisz status VAT spółki obowiązujący od wskazanego dnia"
    )
    vat_spolki_ustal.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    vat_spolki_ustal.add_argument(
        "--status-vat",
        dest="status_vat",
        required=True,
        choices=list(podatki_status_vat.STATUSY_VAT_SPOLKI),
    )
    vat_spolki_ustal.add_argument(
        "--podstawa",
        required=True,
        help=(
            "skąd wiadomo, że spółka ma taki status (np. zgłoszenie VAT-R, zwolnienie "
            "z art. 113); program tego nie sprawdza"
        ),
    )

    vat_spolki_lista = vat_spolki_sub.add_parser(
        "lista", help="kartoteka statusu VAT spółki, od najstarszego okresu"
    )

    # --- korekty odliczenia VAT (art. 86a, 91 ust. 7a, 89a ustawy o VAT) ---
    korekty_vat_parser = subparsers.add_parser(
        "korekty-vat",
        help="korekty odliczenia VAT: pojazd (art. 86a), zmiana przeznaczenia środka, ulga na złe długi",
    )
    korekty_vat_sub = korekty_vat_parser.add_subparsers(dest="korekty_vat_polecenie")
    kv_pojazd = korekty_vat_sub.add_parser(
        "pojazd", help="wpisz pojazd z zakupu i udział VAT do odliczenia (art. 86a)"
    )
    kv_pojazd.add_argument("--faktura-zakup", type=int, required=True)
    kv_pojazd.add_argument("--udzial", type=int, choices=[50, 100], required=True, help="procent VAT")
    kv_pojazd.add_argument("--ewidencja-przebiegu", action="store_true")
    kv_pojazd.add_argument("--przewoz-10-osob", action="store_true")
    kv_pojazd.add_argument("--srodek-trwaly", action="store_true")
    kv_zmiana = korekty_vat_sub.add_parser(
        "zmiana-przeznaczenia", help="zmiana prawa do odliczenia środka trwałego (art. 91 ust. 7a i 7b)"
    )
    kv_zmiana.add_argument("--faktura-zakup", type=int, required=True)
    kv_zmiana.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    kv_zmiana.add_argument("--prawo", choices=["pelne", "czesciowe", "brak"], required=True)
    kv_zmiana.add_argument(
        "--proporcja",
        default=None,
        metavar="PROCENT",
        help="udział odliczenia w procentach, np. 50 albo 50%%; ułamek bez znaku %% (0,5) program odmawia",
    )
    kv_zmiana.add_argument(
        "--rok-oddania",
        default=None,
        metavar="RRRR",
        help="rok oddania do użytkowania; potrzebny, gdy środka nie ma w ewidencji",
    )
    kv_zmiana.add_argument(
        "--nieruchomosc",
        choices=["tak", "nie"],
        default=None,
        help=(
            "tak: nieruchomość albo prawo wieczystego użytkowania gruntu (10 lat), nie: 5 lat; "
            "tylko przy wartości powyżej 15 000 zł"
        ),
    )
    kv_zmiana.add_argument(
        "--miesiac-oddania",
        default=None,
        metavar="MM",
        help="miesiąc oddania do użytkowania (1-12); potrzebny przy wartości do 15 000 zł, gdy środka nie ma w ewidencji",
    )
    kv_ulga = korekty_vat_sub.add_parser(
        "ulga-zle-dlugi", help="zastosuj ulgę na złe długi do faktury sprzedaży (art. 89a)"
    )
    kv_ulga.add_argument("--faktura-sprzedaz", type=int, required=True)
    kv_proporcja = korekty_vat_sub.add_parser(
        "proporcja", help="proporcja art. 90 z obrotu roku poprzedniego (ust. 4, 8 i 10)"
    )
    kv_proporcja.add_argument("--rok", type=int, required=True)
    korekty_vat_sub.add_parser("vat26", help="terminy VAT-26 dla wpisanych pojazdów (art. 86a ust. 12)")

    monitoring_parser = subparsers.add_parser(
        "monitoring",
        help="kalendarz roczny publikacji przepisowych: stan i potwierdzenie przeglądu",
    )
    monitoring_sub = monitoring_parser.add_subparsers(dest="monitoring_polecenie")
    monitoring_stan_parser = monitoring_sub.add_parser(
        "stan",
        help="publikacje kalendarza na dzień: ok, brak albo potwierdzony przegląd",
    )
    monitoring_stan_parser.add_argument(
        "--na-dzien",
        default=None,
        dest="na_dzien",
        metavar="RRRR-MM-DD",
        help="dzień, na który liczymy kalendarz; domyślnie dzisiaj",
    )
    monitoring_stan_parser.set_defaults(monitoring_polecenie="stan")
    monitoring_potwierdz_parser = monitoring_sub.add_parser(
        "potwierdz",
        help="potwierdź przegląd jednej pozycji kalendarza (zostaje ślad w dzienniku)",
    )
    monitoring_potwierdz_parser.add_argument(
        "--pozycja",
        required=True,
        dest="pozycja",
        metavar="IDENTYFIKATOR",
        help="identyfikator pozycji z `monitoring stan`, kształt monitoring:<publikacja>:<rok>",
    )
    monitoring_potwierdz_parser.set_defaults(monitoring_polecenie="potwierdz")

    zdarzenia_parser = subparsers.add_parser(
        "zdarzenia",
        help="daty zdarzeń spółki (KRS, umowa, uchwała) i potwierdzenie kodu PKD",
    )
    zdarzenia_sub = zdarzenia_parser.add_subparsers(dest="zdarzenia_polecenie")
    zdarzenia_dodaj_parser = zdarzenia_sub.add_parser(
        "dodaj",
        help="wpisz datę zdarzenia podmiotu (zostaje ślad w dzienniku, terminy liczy skrzynka)",
    )
    zdarzenia_dodaj_parser.add_argument(
        "--rodzaj",
        required=True,
        choices=("wpis_krs", "zbycie_udzialow", "zmiana_krs", "umowa_spolki", "uchwala_zatwierdzenia", "wykreslenie"),
        help="wpis_krs, zbycie_udzialow, zmiana_krs, umowa_spolki, uchwala_zatwierdzenia albo wykreslenie",
    )
    zdarzenia_dodaj_parser.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD", help="data zdarzenia (wpisu, zawarcia, zbycia, uchwały)"
    )
    zdarzenia_dodaj_parser.add_argument(
        "--forma", choices=("s24", "notarialna"), default=None, help="umowa spółki: s24 albo notarialna"
    )
    zdarzenia_dodaj_parser.add_argument(
        "--kapital", default=None, metavar="ZŁ", help="umowa spółki: kapitał zakładowy w złotych"
    )
    zdarzenia_dodaj_parser.add_argument(
        "--udzial", default=None, metavar="ZŁ", help="umowa spółki: wartość najniższego udziału w złotych"
    )
    zdarzenia_dodaj_parser.add_argument(
        "--oplaty", default=None, metavar="ZŁ", help="umowa S24: opłaty sądowe i notarialne w złotych (0 też)"
    )
    zdarzenia_dodaj_parser.add_argument(
        "--bilans",
        default=None,
        metavar="RRRR-MM-DD",
        help="uchwała zatwierdzająca: dzień bilansowy okresu, którego dotyczy",
    )
    zdarzenia_dodaj_parser.set_defaults(zdarzenia_polecenie="dodaj")
    zdarzenia_pkd_parser = zdarzenia_sub.add_parser(
        "pkd-potwierdz",
        help="potwierdź, że firma ma kod PKD 2025 z konfiguracji (od 1.01.2027)",
    )
    zdarzenia_pkd_parser.set_defaults(zdarzenia_polecenie="pkd-potwierdz")

    spolka_parser = subparsers.add_parser(
        "spolka", help="spółka cywilna: wspólnicy, udziały i zaliczki PIT wspólników"
    )
    spolka_sub = spolka_parser.add_subparsers(dest="spolka_polecenie")
    spolka_wspolnik_parser = spolka_sub.add_parser("wspolnik", help="wspólnicy spółki i ich udziały")
    spolka_wspolnik_sub = spolka_wspolnik_parser.add_subparsers(dest="spolka_wspolnik_polecenie")
    spolka_wspolnik_dodaj_parser = spolka_wspolnik_sub.add_parser(
        "dodaj", help="dodaj wspólnika z udziałem jako ułamkiem, np. 1/2"
    )
    spolka_wspolnik_dodaj_parser.add_argument("--nazwa", required=True, help="imię i nazwisko albo firma wspólnika")
    spolka_wspolnik_dodaj_parser.add_argument(
        "--udzial", required=True, metavar="L/M", help="udział w dochodzie spółki jako ułamek, np. 1/2 albo 1/3"
    )
    spolka_wspolnik_dodaj_parser.add_argument(
        "--forma",
        required=True,
        choices=("liniowy", "skala"),
        help="forma opodatkowania wspólnika: liniowy (zaliczka liczona w programie) albo skala",
    )
    spolka_wspolnik_dodaj_parser.add_argument(
        "--od-dnia", required=True, metavar="RRRR-MM-DD", help="od kiedy udział obowiązuje (pierwszy dzień)"
    )
    spolka_wspolnik_popraw_parser = spolka_wspolnik_sub.add_parser(
        "popraw", help="popraw wpis wspólnika (udział, forma, początek okresu), np. po błędzie przy wpisie"
    )
    spolka_wspolnik_popraw_parser.add_argument("--id", type=int, required=True, help="numer wspólnika z `spolka wspolnik lista`")
    spolka_wspolnik_popraw_parser.add_argument("--udzial", required=True, metavar="L/M", help="poprawiony udział jako ułamek")
    spolka_wspolnik_popraw_parser.add_argument(
        "--forma", required=True, choices=("liniowy", "skala"), help="forma opodatkowania wspólnika"
    )
    spolka_wspolnik_popraw_parser.add_argument(
        "--od-dnia", required=True, metavar="RRRR-MM-DD", help="od kiedy udział obowiązuje (pierwszy dzień)"
    )
    spolka_wspolnik_zakoncz_parser = spolka_wspolnik_sub.add_parser(
        "zakoncz", help="zakończ udział wspólnika: ostatni dzień, w którym udział obowiązuje"
    )
    spolka_wspolnik_zakoncz_parser.add_argument("--id", type=int, required=True, help="numer wspólnika z `spolka wspolnik lista`")
    spolka_wspolnik_zakoncz_parser.add_argument(
        "--do-dnia", required=True, metavar="RRRR-MM-DD", help="ostatni dzień, w którym udział obowiązuje"
    )
    spolka_wspolnik_sub.add_parser("lista", help="pokaż wspólników i udziały")
    spolka_zaliczki_parser = spolka_sub.add_parser("zaliczki", help="zaliczki PIT wspólników")
    spolka_zaliczki_sub = spolka_zaliczki_parser.add_subparsers(dest="spolka_zaliczki_polecenie")
    spolka_zaliczki_policz_parser = spolka_zaliczki_sub.add_parser(
        "policz", help="policz i zapisz zaliczki wspólników za miesiąc z KPiR spółki"
    )
    spolka_zaliczki_policz_parser.add_argument("--miesiac", required=True, metavar="RRRR-MM", help="miesiąc zaliczki")
    spolka_zaliczki_lista_parser = spolka_zaliczki_sub.add_parser(
        "lista", help="pokaż zapisane zaliczki wspólników za miesiąc"
    )
    spolka_zaliczki_lista_parser.add_argument("--miesiac", required=True, metavar="RRRR-MM", help="miesiąc zaliczki")

    ordynacja_parser = subparsers.add_parser(
        "ordynacja",
        help="korespondencja z urzędem: pełnomocnictwa, interpretacje, pisma z terminami, MDR",
    )
    ordynacja_sub = ordynacja_parser.add_subparsers(dest="ordynacja_polecenie")
    ord_pel = ordynacja_sub.add_parser("pelnomocnictwo", help="rejestr pełnomocnictw (PPO-1, PPS-1, KSeF)")
    ord_pel_sub = ord_pel.add_subparsers(dest="pelnomocnictwo_polecenie")
    ord_pel_dodaj = ord_pel_sub.add_parser("dodaj", help="wpisz pełnomocnictwo")
    ord_pel_dodaj.add_argument("--rodzaj", required=True, choices=["ogolne", "szczegolne", "ksef"])
    ord_pel_dodaj.add_argument("--pelnomocnik", required=True, help="imię, nazwisko albo firma pełnomocnika")
    ord_pel_dodaj.add_argument("--zakres", required=True, help="sprawy objęte pełnomocnictwem")
    ord_pel_dodaj.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    ord_pel_dodaj.add_argument("--do", metavar="RRRR-MM-DD", help="koniec, gdy pełnomocnictwo jest czasowe")
    ord_pel_dodaj.add_argument(
        "--crpo", metavar="NUMER", help="numer z Centralnego Rejestru Pełnomocnictw Ogólnych, gdy już nadany"
    )
    ord_pel_odwolaj = ord_pel_sub.add_parser("odwolaj", help="wpisz odwołanie pełnomocnictwa")
    ord_pel_odwolaj.add_argument("--id", required=True, type=int)
    ord_pel_odwolaj.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_pel_uniewaznij = ord_pel_sub.add_parser(
        "uniewaznij", help="unieważnij pełnomocnictwo z powodem (zostaje w dzienniku i na liście)"
    )
    ord_pel_uniewaznij.add_argument("--id", required=True, type=int)
    ord_pel_uniewaznij.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_pel_uniewaznij.add_argument("--powod", required=True, help="dlaczego wpis jest błędny")
    ord_pel_sub.add_parser("lista", help="pokaż pełnomocnictwa")
    ord_int = ordynacja_sub.add_parser("interpretacja", help="rejestr interpretacji indywidualnych (art. 14b-14o)")
    ord_int_sub = ord_int.add_subparsers(dest="interpretacja_polecenie")
    ord_int_dodaj = ord_int_sub.add_parser("dodaj", help="wpisz złożony wniosek o interpretację")
    ord_int_dodaj.add_argument("--znak", required=True, help="znak sprawy nadany przez organ albo nasz")
    ord_int_dodaj.add_argument("--zakres", required=True, help="stan faktyczny albo zdarzenie przyszłe, w skrócie")
    ord_int_dodaj.add_argument("--zlozenie", required=True, metavar="RRRR-MM-DD", help="dzień otrzymania wniosku")
    ord_int_dodaj.add_argument(
        "--dni-wylaczone",
        type=int,
        default=0,
        metavar="N",
        help="dni z art. 139 § 4, które nie wliczają się do terminu; bez wpisu termin liczy się bez wyłączeń",
    )
    ord_int_doreczenie = ord_int_sub.add_parser("doreczenie", help="wpisz doręczenie interpretacji")
    ord_int_doreczenie.add_argument("--id", required=True, type=int)
    ord_int_doreczenie.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD",
        help="dzień doręczenia; przy e-doręczeniu dzień dowodu wysłania (art. 14d § 2)",
    )
    ord_int_wydanie = ord_int_sub.add_parser("wydanie", help="wpisz datę wydania interpretacji (art. 14d § 1)")
    ord_int_wydanie.add_argument("--id", required=True, type=int)
    ord_int_wydanie.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD",
        help="dzień wydania; przy e-doręczeniu dzień dowodu wysłania (art. 14d § 2). Od niego zależy milczenie",
    )
    ord_int_dni = ord_int_sub.add_parser("dni", help="wpisz albo popraw dni z art. 139 § 4 dla wniosku")
    ord_int_dni.add_argument("--id", required=True, type=int)
    ord_int_dni.add_argument("--dni", required=True, type=int, metavar="N", help="od 0 do 366")
    ord_int_zamknij = ord_int_sub.add_parser(
        "zamknij", help="zamknij wniosek bez doręczenia: bez rozpatrzenia, odmowa, wycofanie albo przyjęcie milczenia"
    )
    ord_int_zamknij.add_argument("--id", required=True, type=int)
    ord_int_zamknij.add_argument(
        "--zamkniecie", required=True,
        choices=["bez_rozpatrzenia", "odmowa_wszczecia", "wycofany", "przyjeta_milczaca"],
    )
    ord_int_zamknij.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_int_zmiana = ord_int_sub.add_parser("zmiana", help="wpisz zmianę, wygaśnięcie albo uchylenie interpretacji")
    ord_int_zmiana.add_argument("--id", required=True, type=int)
    ord_int_zmiana.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD",
        help="dzień doręczenia zmienionej interpretacji, stwierdzenia wygaśnięcia albo doręczenia organowi odpisu orzeczenia (art. 14m § 2)",
    )
    ord_int_zmiana.add_argument("--rozliczenie", required=True, choices=["roczne", "kwartalne", "miesieczne"])
    ord_int_uniewaznij = ord_int_sub.add_parser(
        "uniewaznij", help="unieważnij wniosek z powodem (np. błędna data złożenia; zostaje na liście)"
    )
    ord_int_uniewaznij.add_argument("--id", required=True, type=int)
    ord_int_uniewaznij.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_int_uniewaznij.add_argument("--powod", required=True, help="dlaczego wpis jest błędny")
    ord_int_sub.add_parser("lista", help="pokaż interpretacje i ich terminy")
    ord_pis = ordynacja_sub.add_parser("pismo", help="pisma od organu i do organu z terminem (art. 12, 150, 144a)")
    ord_pis_sub = ord_pis.add_subparsers(dest="pismo_polecenie")
    ord_pis_dodaj = ord_pis_sub.add_parser("dodaj", help="wpisz pismo od organu")
    ord_pis_dodaj.add_argument("--organ", required=True)
    ord_pis_dodaj.add_argument("--znak", required=True)
    ord_pis_dodaj.add_argument(
        "--sposob", required=True, choices=["bezposrednio", "awizo", "e_doreczenie", "e_us"],
        help="bezposrednio: data doręczenia; awizo: pierwsze zawiadomienie; e_doreczenie: wpłynięcie; e_us: umieszczenie",
    )
    ord_pis_dodaj.add_argument("--zdarzenie", required=True, metavar="RRRR-MM-DD")
    ord_pis_dodaj.add_argument("--odebranie", metavar="RRRR-MM-DD", help="dzień podjęcia pisma przed upływem okresu")
    termin = ord_pis_dodaj.add_mutually_exclusive_group()
    termin.add_argument("--termin-dni", type=int, metavar="N", help="termin do wykonania w dniach od doręczenia")
    termin.add_argument("--termin-miesiace", type=int, metavar="N", help="termin do wykonania w miesiącach od doręczenia")
    ord_pis_odpowiedz = ord_pis_sub.add_parser("odpowiedz", help="wpisz nasze pismo do organu na wezwanie z terminem")
    ord_pis_odpowiedz.add_argument("--na", required=True, type=int, metavar="ID", help="id wezwania z terminem")
    ord_pis_odpowiedz.add_argument("--organ", required=True)
    ord_pis_odpowiedz.add_argument("--znak", required=True, help="znak naszego pisma")
    ord_pis_odpowiedz.add_argument(
        "--sposob", required=True, choices=["placowka", "e_doreczenie", "e_us", "urzad"],
        help="placowka: nadanie; e_doreczenie: wysłanie z dowodem; e_us: konto w systemie organu; urzad: złożenie w urzędzie",
    )
    ord_pis_odpowiedz.add_argument("--nadanie", required=True, metavar="RRRR-MM-DD", help="dzień nadania albo wysłania")
    ord_pis_odpowiedz.add_argument(
        "--dowod", metavar="RRRR-MM-DD", help="dowód otrzymania przy wysłaniu elektronicznym (art. 12 § 6 pkt 1)"
    )
    ord_pis_odbior = ord_pis_sub.add_parser("odbior", help="wpisz podjęcie pisma przed upływem okresu")
    ord_pis_odbior.add_argument("--id", required=True, type=int)
    ord_pis_odbior.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_pis_dowod = ord_pis_sub.add_parser("dowod", help="dopisz dowód otrzymania do odpowiedzi wysłanej e-doręczeniem")
    ord_pis_dowod.add_argument("--id", required=True, type=int, help="id odpowiedzi do organu")
    ord_pis_dowod.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_pis_uniewaznij = ord_pis_sub.add_parser("uniewaznij", help="unieważnij wpis z powodem (zostaje w dzienniku)")
    ord_pis_uniewaznij.add_argument("--id", required=True, type=int)
    ord_pis_uniewaznij.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_pis_uniewaznij.add_argument("--powod", required=True, help="dlaczego wpis jest błędny")
    ord_pis_zalatw = ord_pis_sub.add_parser("zalatw", help="oznacz pismo załatwione bez odpowiedzi (korekta, anulowanie)")
    ord_pis_zalatw.add_argument("--id", required=True, type=int)
    ord_pis_zalatw.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_pis_zalatw.add_argument("--powod", required=True, help="jak sprawę załatwiono")
    ord_pis_sub.add_parser("lista", help="pokaż pisma, doręczenia i terminy")
    ord_mdr = ordynacja_sub.add_parser("mdr", help="informacje o schematach podatkowych (art. 86b-86j)")
    ord_mdr_sub = ord_mdr.add_subparsers(dest="mdr_polecenie")
    ord_mdr_schemat = ord_mdr_sub.add_parser("schemat", help="MDR-1: schemat do przekazania w 30 dni")
    ord_mdr_schemat.add_argument("--rola", required=True, choices=["promotor", "korzystajacy"])
    ord_mdr_schemat.add_argument("--zdarzenie", required=True, metavar="RRRR-MM-DD", help="najwcześniejsze zdarzenie")
    ord_mdr_schemat.add_argument(
        "--podstawa", choices=["promotor_nie_wystepuje", "nie_poinformowany", "poinformowany_o_obowiazku"],
        help="tylko dla korzystającego, art. 86c § 1 pkt 1-3",
    )
    ord_mdr_stosowanie = ord_mdr_sub.add_parser("stosowanie", help="MDR-3: korzystanie ze schematu za rok")
    ord_mdr_stosowanie.add_argument(
        "--koniec-okresu", required=True, metavar="RRRR-MM-DD",
        help="ostatni dzień roku podatkowego (PIT, CIT) albo kalendarzowego; od niego liczą się 4 miesiące",
    )
    ord_mdr_stosowanie.add_argument("--nsp", required=True, help="numer schematu podatkowego")
    ord_mdr_stosowanie.add_argument("--korzysc", metavar="KWOTA", help="korzyść w zł, gdy wystąpiła")
    ord_mdr_przekaz = ord_mdr_sub.add_parser("przekaz", help="wpisz datę przekazania informacji")
    ord_mdr_przekaz.add_argument("--id", required=True, type=int)
    ord_mdr_przekaz.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_mdr_uniewaznij = ord_mdr_sub.add_parser(
        "uniewaznij", help="unieważnij informację MDR z powodem (zostaje w dzienniku i na liście)"
    )
    ord_mdr_uniewaznij.add_argument("--id", required=True, type=int)
    ord_mdr_uniewaznij.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    ord_mdr_uniewaznij.add_argument("--powod", required=True, help="dlaczego wpis jest błędny")
    ord_mdr_sub.add_parser("lista", help="pokaż informacje MDR i ich terminy")
    podatki_parser = subparsers.add_parser("podatki", help="wyliczenia PIT-36L i dane do DRA")
    podatki_sub = podatki_parser.add_subparsers(dest="podatki_polecenie")

    reguly_parser = podatki_sub.add_parser(
        "reguly",
        help="kwoty przepisowe obowiązujące danego dnia, z podaniem źródeł",
    )
    reguly_parser.add_argument(
        "--na-dzien",
        default=None,
        dest="na_dzien",
        metavar="RRRR-MM-DD",
        help="dzień, na który pytamy o przepisy; domyślnie dzisiaj",
    )
    reguly_parser.set_defaults(podatki_polecenie="reguly")
    urzady_parser = podatki_sub.add_parser(
        "urzady",
        help=(
            "wykaz kodów urzędów skarbowych z pliku MF ([sciezki] xsd); "
            "--szukaj zawęża do kodu albo nazwy zawierającej napis"
        ),
    )
    urzady_parser.add_argument(
        "--szukaj",
        default="",
        dest="szukaj",
        metavar="NAPIS",
        help=(
            "tylko wpisy, których kod albo nazwa zawiera ten napis; "
            "bez tego cały wykaz"
        ),
    )
    urzady_parser.set_defaults(podatki_polecenie="urzady")

    gotowosc_parser = podatki_sub.add_parser(
        "gotowosc",
        help="czy program zna komplet przepisów na dany dzień i czego mu brakuje",
    )
    gotowosc_parser.add_argument(
        "--na-dzien",
        default=None,
        dest="na_dzien",
        metavar="RRRR-MM-DD",
        help="dzień, o którego gotowość pytamy; domyślnie dzisiaj",
    )
    gotowosc_parser.set_defaults(podatki_polecenie="gotowosc")
    ile_odlozyc_parser = podatki_sub.add_parser(
        "ile-odlozyc",
        help=(
            "rezerwa podatkowa przy wpłatach klientów i zestawienie "
            "należne a wpłacone w roku"
        ),
    )
    ile_odlozyc_parser.add_argument("--okres", required=True, metavar="YYYY-MM")
    ile_odlozyc_parser.add_argument(
        "--na-dzien",
        default=None,
        dest="na_dzien",
        metavar="YYYY-MM-DD",
        help="dzień szacunku w opisie; domyślnie dzisiaj",
    )

    zaliczka_parser = podatki_sub.add_parser(
        "zaliczka", help="wygeneruj wydruk zaliczki PIT-36L i danych do DRA za dany miesiąc"
    )
    zaliczka_parser.add_argument("--miesiac", required=True, metavar="YYYY-MM")

    zaliczka_uproszczona_parser = podatki_sub.add_parser(
        "zaliczka-uproszczona",
        help="podstawa zaliczek uproszczonych (art. 44 ust. 6b ustawy o PIT): dochody z zeznań",
    )
    zaliczka_uproszczona_sub = zaliczka_uproszczona_parser.add_subparsers(
        dest="zaliczka_uproszczona_polecenie"
    )
    zu_zapisz = zaliczka_uproszczona_sub.add_parser(
        "zapisz", help="zapisz dochód z zeznania złożonego w roku R-1 (za R-2) i/lub w roku R-2 (za R-3)"
    )
    zu_zapisz.add_argument("--rok", type=int, required=True, metavar="RRRR")
    zu_zapisz.add_argument(
        "--dochod-r1", default=None, metavar="KWOTA", help="dochód z zeznania złożonego w roku R-1 (za rok R-2)"
    )
    zu_zapisz.add_argument(
        "--dochod-r2", default=None, metavar="KWOTA",
        help="dochód z zeznania złożonego w roku R-2 (za rok R-3)",
    )
    zu_pokaz = zaliczka_uproszczona_sub.add_parser("pokaz", help="wpisana podstawa i próg")
    zu_pokaz.add_argument("--rok", type=int, required=True, metavar="RRRR")

    wplata_parser = podatki_sub.add_parser(
        "wplata",
        help="ewidencja FAKTYCZNYCH wpłat składki zdrowotnej, składek społecznych właściciela, zaliczek PIT i VAT",
    )
    wplata_sub = wplata_parser.add_subparsers(dest="wplata_polecenie")

    wplata_dodaj = wplata_sub.add_parser("dodaj", help="zapisz wpłatę")
    wplata_dodaj.add_argument(
        "--rodzaj",
        required=True,
        # Cały zbiór rejestru wpłat. `skladki_zus_platnika` idzie drogą ekranu DRA
        # (`place wplata`), nie zwykłym zapisem wiersza: patrz handler.
        choices=list(podatki_wplaty.RODZAJE),
    )
    wplata_dodaj.add_argument(
        "--data",
        required=True,
        metavar="RRRR-MM-DD",
        help="dzień OBCIĄŻENIA rachunku — rozstrzyga o roku odliczenia składki",
    )
    wplata_dodaj.add_argument(
        "--okres",
        required=True,
        metavar="RRRR-MM",
        help="miesiąc, ZA który zapłacono — rozstrzyga o zaległościach i o roku zaliczki",
    )
    wplata_dodaj.add_argument("--kwota", required=True)
    wplata_dodaj.add_argument("--uwagi", default=None)
    wplata_dodaj.add_argument(
        "--okres-obrotowy",
        type=int,
        default=None,
        metavar="N",
        help=(
            "numer okresu obrotowego zaliczki CIT; wymagany, gdy miesiąc dzieli granicę okresów "
            "(`ksiegi okres lista`)"
        ),
    )
    wplata_dodaj.add_argument(
        "--plik",
        default=None,
        help="potwierdzenie przelewu (PDF, skan): kopia trafia do dane/zalaczniki/, nie do gita",
    )

    wplata_uzupelnij = wplata_sub.add_parser(
        "uzupelnij-okres",
        help="wskaż okres obrotowy zaliczki CIT wpłaconej przed podziałem okresów",
    )
    wplata_uzupelnij.add_argument("--id", type=int, required=True)
    wplata_uzupelnij.add_argument("--okres-obrotowy", type=int, required=True, metavar="N")

    wplata_usun = wplata_sub.add_parser("usun", help="usuń błędnie wpisaną wpłatę")
    wplata_usun.add_argument("--id", type=int, required=True)

    wplata_przeklasyfikuj = wplata_sub.add_parser(
        "przeklasyfikuj",
        help="zmień zaliczkę PIT za miesiąc na ryczałcie na zaliczkę ryczałtu (wymaga --potwierdzam)",
    )
    wplata_przeklasyfikuj.add_argument("--id", type=int, required=True)
    wplata_przeklasyfikuj.add_argument(
        "--potwierdzam",
        action="store_true",
        help="potwierdzam, że wpłata była zaliczką ryczałtu za ten miesiąc (program nie zgaduje rodzaju)",
    )

    wplata_lista = wplata_sub.add_parser("lista", help="pokaż ewidencję wpłat")
    wplata_lista.add_argument(
        # Ten sam zbiór co `podatki.wplaty.RODZAJE` (przez stałą, nie przez
        # przepisaną listę): filtr nie odrzuca rodzaju, który rejestr już zawiera.
        "--rodzaj",
        default=None,
        choices=list(podatki_wplaty.RODZAJE),
    )
    wplata_lista.add_argument(
        "--rok", type=int, default=None, help="filtr po ROKU PRZELEWU, nie po roku okresu"
    )

    from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje_organu

    decyzja_parser = podatki_sub.add_parser(
        "decyzja",
        help=(
            "decyzje organu o ratach i odroczeniu (art. 67a OP) i umowy o ratach ze składek (art. 29 SUS): "
            "dodaj, lista, usuń, zapłać ratę"
        ),
    )
    decyzja_sub = decyzja_parser.add_subparsers(dest="decyzja_polecenie")
    decyzja_dodaj = decyzja_sub.add_parser("dodaj", help="zapisz decyzję albo umowę z ratami")
    decyzja_dodaj.add_argument(
        "--zobowiazanie",
        required=True,
        choices=list(uslugi_decyzje_organu.NAZWY_ZOBOWIAZAN),
    )
    decyzja_dodaj.add_argument("--okres", required=True, help="RRRR-MM, a dla dopłaty z zeznania RRRR")
    decyzja_dodaj.add_argument(
        "--rodzaj",
        required=True,
        choices=list(uslugi_decyzje_organu.PODSTAWY),
        help="podatek: art. 67a § 1 pkt 1 OP; zaleglosc: art. 67a § 1 pkt 2 OP; skladka: art. 29 ust. 1 SUS",
    )
    decyzja_dodaj.add_argument("--data-decyzji", required=True, help="RRRR-MM-DD")
    decyzja_dodaj.add_argument(
        "--doreczono", default=None, help="RRRR-MM-DD; bez niej termin z art. 47 § 1 OP jest nieznany"
    )
    decyzja_dodaj.add_argument("--kwota", required=True, help="kwota z dokumentu, w zł")
    decyzja_dodaj.add_argument(
        "--rata",
        action="append",
        required=True,
        metavar="TERMIN:KWOTA",
        help="rata z dokumentu, np. 2027-03-20:2000; powtórz dla każdej raty",
    )
    decyzja_dodaj.add_argument("--oplata-prolongacyjna", default=None, help="kwota z dokumentu, w zł")
    decyzja_dodaj.add_argument("--uwagi", default=None)
    decyzja_sub.add_parser("lista", help="pokaż decyzje i stan rat")
    decyzja_usun = decyzja_sub.add_parser("usun", help="usuń decyzję wpisaną błędnie")
    decyzja_usun.add_argument("--id", type=int, required=True)
    decyzja_zaplac = decyzja_sub.add_parser("zaplac", help="zapisz wpłatę jednej raty")
    decyzja_zaplac.add_argument("--id", type=int, required=True)
    decyzja_zaplac.add_argument("--rata", type=int, required=True, help="numer raty z dokumentu")
    decyzja_zaplac.add_argument("--data", required=True, help="RRRR-MM-DD, dzień obciążenia rachunku")
    decyzja_zaplac.add_argument("--kwota", required=True, help="kwota wpłaty w zł")

    rachunek_parser = podatki_sub.add_parser(
        "rachunek-vat",
        help=(
            "rachunek VAT: wnioski o przekazanie środków z rachunku VAT (art. 108b ustawy o VAT) "
            "i zapłaty z rachunku VAT przed terminem z obniżeniem (art. 108d)"
        ),
    )
    rachunek_sub = rachunek_parser.add_subparsers(dest="rachunek_polecenie")
    rachunek_wniosek_dodaj = rachunek_sub.add_parser("wniosek-dodaj", help="zapisz wniosek o przekazanie środków")
    rachunek_wniosek_dodaj.add_argument("--rachunek-vat", required=True)
    rachunek_wniosek_dodaj.add_argument(
        "--na-rachunek", required=True, help="rachunek rozliczeniowy albo SKOK, na który mają wrócić środki"
    )
    rachunek_wniosek_dodaj.add_argument("--kwota", required=True, help="kwota wnoszona do przekazania, w zł")
    rachunek_wniosek_dodaj.add_argument("--data-zlozenia", required=True, help="RRRR-MM-DD")
    rachunek_postanowienie = rachunek_sub.add_parser(
        "wniosek-postanowienie", help="zapisz postanowienie (zgoda) albo decyzję odmowną z dokumentu"
    )
    rachunek_postanowienie.add_argument("--id", type=int, required=True)
    rachunek_postanowienie.add_argument("--data", required=True, help="RRRR-MM-DD, data postanowienia")
    rachunek_postanowienie.add_argument("--wynik", required=True, choices=("zgoda", "odmowa"))
    rachunek_postanowienie.add_argument("--kwota", default=None, help="kwota z postanowienia, tylko przy zgodzie")
    rachunek_sub.add_parser("wniosek-lista", help="pokaż wnioski i terminy postanowienia")
    rachunek_obnizenie_dodaj = rachunek_sub.add_parser(
        "obnizenie-dodaj", help="zapisz zapłatę podatku z rachunku VAT przed terminem i policz obniżenie"
    )
    rachunek_obnizenie_dodaj.add_argument("--okres", required=True, help="RRRR-MM")
    rachunek_obnizenie_dodaj.add_argument("--zobowiazanie", required=True, help="Z z deklaracji przed obniżeniem, w zł")
    rachunek_obnizenie_dodaj.add_argument("--data-zaplaty", required=True, help="RRRR-MM-DD, dzień obciążenia rachunku")
    rachunek_obnizenie_dodaj.add_argument(
        "--stopa-procent", required=True, help="stopa referencyjna NBP w procentach, np. 5,75"
    )
    rachunek_obnizenie_dodaj.add_argument(
        "--zrodlo-stopy", required=True, help="skąd stopa, np. komunikat NBP z datą"
    )
    rachunek_obnizenie_usun = rachunek_sub.add_parser(
        "obnizenie-usun", help="usuń wpis obniżenia (pomyłka w okresie, stopie albo kwocie); zapis idzie do dziennika"
    )
    rachunek_obnizenie_usun.add_argument("--id", required=True, type=int, help="numer wpisu z obnizenie-lista")
    rachunek_sub.add_parser("obnizenie-lista", help="pokaż zapłaty z rachunku VAT i obniżenia")

    postepowanie_parser = podatki_sub.add_parser(
        "postepowanie",
        help="kontrole i postępowania podatkowe wpisane przez człowieka (art. 81b Ordynacji)",
    )
    postepowanie_sub = postepowanie_parser.add_subparsers(dest="postepowanie_polecenie")
    postepowanie_dodaj = postepowanie_sub.add_parser(
        "dodaj", help="wpisz kontrolę albo postępowanie (zawiesza korektę za objęty okres)"
    )
    postepowanie_dodaj.add_argument(
        "--rodzaj",
        required=True,
        choices=["kontrola", "postepowanie", "postepowanie_119g"],
        help="postepowanie_119g: postępowanie z art. 119g (unikanie opodatkowania), datę doręczenia wpisuje `doreczenie`",
    )
    postepowanie_dodaj.add_argument("--organ", required=True, help="organ prowadzący, np. nazwa urzędu")
    postepowanie_dodaj.add_argument("--podatek", required=True, choices=["VAT", "PIT", "CIT"])
    postepowanie_dodaj.add_argument("--okres-od", required=True, metavar="RRRR-MM")
    postepowanie_dodaj.add_argument("--okres-do", required=True, metavar="RRRR-MM")
    postepowanie_dodaj.add_argument("--data-wszczecia", required=True, metavar="RRRR-MM-DD")
    postepowanie_zakoncz = postepowanie_sub.add_parser(
        "zakoncz", help="wpisz datę zakończenia; decyzja określająca zobowiązanie tylko przy postępowaniu"
    )
    postepowanie_zakoncz.add_argument("--id", required=True, type=int)
    postepowanie_zakoncz.add_argument("--data-zakonczenia", required=True, metavar="RRRR-MM-DD")
    postepowanie_zakoncz.add_argument(
        "--decyzja",
        required=True,
        choices=["tak", "nie"],
        help="tak: postępowanie zakończyła decyzja określająca zobowiązanie (art. 81b § 1 pkt 2 lit. b)",
    )
    postepowanie_doreczenie = postepowanie_sub.add_parser(
        "doreczenie",
        help="wpisz datę doręczenia zawiadomienia z art. 200 § 3 dla postępowania z art. 119g (termin korekty 14 dni)",
    )
    postepowanie_doreczenie.add_argument("--id", required=True, type=int)
    postepowanie_doreczenie.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    postepowanie_sub.add_parser("lista", help="pokaż wpisane kontrole i postępowania")
    zawieszenie_parser = podatki_sub.add_parser(
        "zawieszenie",
        help=(
            "zawieszenie działalności wpisane do CEIDG albo KRS (JPK, składki, zaliczki, faktury, odpis)"
        ),
    )
    zawieszenie_sub = zawieszenie_parser.add_subparsers(dest="zawieszenie_polecenie")
    zawieszenie_dodaj = zawieszenie_sub.add_parser(
        "dodaj", help=f"wpisz okres zawieszenia (co najmniej {rejestr_regul.liczba_tekst(rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI, date.today())} dni, albo cały luty)"
    )
    zawieszenie_dodaj.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    zawieszenie_dodaj.add_argument(
        "--do",
        default=None,
        metavar="RRRR-MM-DD",
        help="ostatni dzień zawieszenia; brak znaczy zawieszenie bezterminowe",
    )
    zawieszenie_dodaj.add_argument(
        "--podstawa", required=True, help="skąd wiadomo o zawieszeniu, np. numer wniosku CEIDG"
    )
    zawieszenie_sub.add_parser("lista", help="pokaż wpisane okresy zawieszenia")
    zawieszenie_usun = zawieszenie_sub.add_parser("usun", help="usuń błędnie wpisany okres")
    zawieszenie_usun.add_argument("--id", required=True, type=int)
    zawieszenie_kasowe = zawieszenie_sub.add_parser(
        "ustaw-kasowe",
        help="odpowiedz, czy przychody i koszty okresu są z metody kasowej (art. 14c PIT)",
    )
    zawieszenie_kasowe.add_argument("--id", required=True, type=int)
    zawieszenie_kasowe.add_argument(
        "--przychody-kasowe",
        required=True,
        choices=["tak", "nie"],
        help=(
            "tak: rozliczane metodą kasową, zostają w podstawie składki; nie: wyłączone "
            "z podstawy (art. 81 ust. 2zd pkt 1 ustawy o świadczeniach opieki zdrowotnej)"
        ),
    )

    zawieszenie_kontrahent = zawieszenie_sub.add_parser(
        "kontrahent-powiazany",
        help="odpowiedz, czy kontrahent jest podmiotem powiązanym (art. 23m ust. 1 pkt 4 PIT)",
    )
    zawieszenie_kontrahent.add_argument(
        "--identyfikator",
        required=True,
        metavar="KRAJ+NIP",
        help="kod kraju i numer tak jak w KPiR, np. PL1234567890",
    )
    zawieszenie_kontrahent.add_argument(
        "--podmiot-powiazany",
        required=True,
        choices=["tak", "nie"],
        help=(
            "tak: kontrahent jest podmiotem powiązanym, więc jego przychody nie są z metody "
            "kasowej (art. 14c ust. 5 pkt 1 PIT); nie: nie jest"
        ),
    )

    profil_parser = podatki_sub.add_parser(
        "profil",
        help=(
            "kartoteka profilu podatkowego (forma opodatkowania, VAT, urząd, JPK)"
        ),
    )
    profil_sub = profil_parser.add_subparsers(dest="profil_polecenie")

    profil_zapisz = profil_sub.add_parser(
        "zapisz",
        help="załóż profil OTWARTY — odmówi, jeżeli już jest otwarty (użyj zaplanuj-zmiane)",
    )
    profil_zapisz.add_argument("--od", required=True, metavar="RRRR-MM-DD", help="obowiązuje od")
    profil_zapisz.add_argument(
        "--forma-opodatkowania", required=True, choices=["liniowy", "skala", "ryczalt"]
    )
    profil_zapisz.add_argument(
        "--status-vat", required=True, choices=["czynny", "zwolniony", "niezarejestrowany"]
    )
    profil_zapisz.add_argument(
        "--czestotliwosc-jpk", required=True, choices=["miesieczna", "kwartalna"]
    )
    profil_zapisz.add_argument("--kod-urzedu-skarbowego", required=True, metavar="KOD")
    profil_zapisz.add_argument("--nazwa-urzedu", required=True)
    profil_zapisz.add_argument("--adres-urzedu", required=True)
    profil_zapisz.add_argument(
        "--nip-urzedu", default=None, metavar="NIP", help="NIP urzędu — opcjonalny"
    )
    profil_zapisz.add_argument(
        "--wylaczenia-art113",
        default=None,
        metavar="KODY|brak",
        help=(
            "wymagane przy statusie zwolniony: \"brak\" albo rodzaje działalności wyłączone "
            "z art. 113 ust. 13, po przecinku; dopuszczalne: " + ", ".join(WYLACZENIA_ART113_UST13)
        ),
    )
    profil_zapisz.add_argument(
        "--wplaty-ryczaltu", default="miesieczna", choices=["miesieczna", "kwartalna"],
        help="sposób wpłat ryczałtu (art. 21 ust. 1 i 1a): miesięcznie (domyślnie, reguła ustawy) albo kwartalnie (art. 21 ust. 1b)",
    )
    profil_zapisz.add_argument(
        "--metoda-kasowa", default=None, choices=["tak", "nie"],
        help="metoda kasowa (art. 21 ust. 1 ustawy o VAT): tak albo nie; wymagana tylko przy kwartalnym JPK",
    )
    profil_zapisz.add_argument(
        "--zaliczki", default=None, choices=["miesieczne", "kwartalne", "uproszczone"],
        help="sposób wpłacania zaliczek PIT (art. 44 ustawy o PIT); brak wyboru to zaliczki miesięczne",
    )
    profil_zapisz.add_argument(
        "--posrednik", default=None, choices=["tak", "nie"],
        help="pośrednik, agent albo zleceniobiorca z art. 2 pkt 25 lit. b ustawy o VAT (limit 45 000 euro)",
    )

    profil_zaplanuj = profil_sub.add_parser(
        "zaplanuj-zmiane",
        help=(
            "domknij bieżący otwarty profil i otwórz nowy od wskazanej daty "
            "(zmiana formy/VAT/urzędu)"
        ),
    )
    profil_zaplanuj.add_argument(
        "--od", required=True, metavar="RRRR-MM-DD", help="nowy profil obowiązuje od"
    )
    profil_zaplanuj.add_argument(
        "--forma-opodatkowania", required=True, choices=["liniowy", "skala", "ryczalt"]
    )
    profil_zaplanuj.add_argument(
        "--status-vat", required=True, choices=["czynny", "zwolniony", "niezarejestrowany"]
    )
    profil_zaplanuj.add_argument(
        "--czestotliwosc-jpk", required=True, choices=["miesieczna", "kwartalna"]
    )
    profil_zaplanuj.add_argument("--kod-urzedu-skarbowego", required=True, metavar="KOD")
    profil_zaplanuj.add_argument("--nazwa-urzedu", required=True)
    profil_zaplanuj.add_argument("--adres-urzedu", required=True)
    profil_zaplanuj.add_argument(
        "--nip-urzedu", default=None, metavar="NIP", help="NIP urzędu — opcjonalny"
    )
    profil_zaplanuj.add_argument(
        "--wylaczenia-art113",
        default=None,
        metavar="KODY|brak",
        help=(
            "wymagane przy statusie zwolniony: \"brak\" albo rodzaje działalności wyłączone "
            "z art. 113 ust. 13, po przecinku; dopuszczalne: " + ", ".join(WYLACZENIA_ART113_UST13)
        ),
    )
    profil_zaplanuj.add_argument(
        "--wplaty-ryczaltu", default="miesieczna", choices=["miesieczna", "kwartalna"],
        help="sposób wpłat ryczałtu (art. 21 ust. 1 i 1a): miesięcznie (domyślnie, reguła ustawy) albo kwartalnie (art. 21 ust. 1b)",
    )
    profil_zaplanuj.add_argument(
        "--metoda-kasowa", default=None, choices=["tak", "nie"],
        help="metoda kasowa (art. 21 ust. 1 ustawy o VAT): tak albo nie; wymagana tylko przy kwartalnym JPK",
    )
    profil_zaplanuj.add_argument(
        "--zaliczki", default=None, choices=["miesieczne", "kwartalne", "uproszczone"],
        help="sposób wpłacania zaliczek PIT (art. 44 ustawy o PIT); brak wyboru to zaliczki miesięczne",
    )
    profil_zaplanuj.add_argument(
        "--posrednik", default=None, choices=["tak", "nie"],
        help="pośrednik, agent albo zleceniobiorca z art. 2 pkt 25 lit. b ustawy o VAT (limit 45 000 euro)",
    )

    profil_pokaz = profil_sub.add_parser(
        "pokaz", help="pokaż profile i wskaż, który obejmuje wskazany dzień"
    )
    profil_pokaz.add_argument(
        "--na-dzien", default=None, dest="na_dzien", metavar="RRRR-MM-DD", help="domyślnie dzisiaj"
    )

    profil_ustaw = profil_sub.add_parser(
        "ustaw-metode-kasowa",
        help="wpisz odpowiedź o metodzie kasowej (art. 21 ust. 1 ustawy o VAT) w profilu",
    )
    profil_ustaw.add_argument("--id", type=int, required=True, help="nr profilu z `podatki profil pokaz`")
    profil_ustaw.add_argument("--metoda-kasowa", required=True, choices=["tak", "nie"])

    vat_kasowy_parser = podatki_sub.add_parser(
        "vat-kasowy",
        help="metoda kasowa VAT: zapłaty sprzedaży spoza wyciągu (art. 21 ust. 1 ustawy o VAT)",
    )
    vat_kasowy_sub = vat_kasowy_parser.add_subparsers(dest="vat_kasowy_polecenie")
    vat_kasowy_zaplata = vat_kasowy_sub.add_parser(
        "zaplata",
        help="wpisz zapłatę brutto za fakturę sprzedaży na metodzie kasowej (dzień otrzymania zapłaty)",
    )
    vat_kasowy_zaplata.add_argument("--faktura", type=int, required=True, help="id faktury sprzedaży")
    vat_kasowy_zaplata.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD", help="dzień otrzymania zapłaty"
    )
    vat_kasowy_zaplata.add_argument(
        "--kwota", required=True, help="kwota brutto zapłaty, np. 4000,00 (część albo całość faktury)"
    )
    vat_kasowy_zaplata_zakup = vat_kasowy_sub.add_parser(
        "zaplata-zakup",
        help="wpisz zapłatę brutto za zakup na metodzie kasowej nabywcy spoza wyciągu (art. 86 ust. 10e)",
    )
    vat_kasowy_zaplata_zakup.add_argument("--faktura", type=int, required=True, help="id faktury zakupu")
    vat_kasowy_zaplata_zakup.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD", help="dzień zapłaty"
    )
    vat_kasowy_zaplata_zakup.add_argument(
        "--kwota", required=True, help="kwota brutto zapłaty, np. 1150,00 (część albo całość faktury)"
    )

    profil_historia = profil_sub.add_parser("historia", help="dziennik zdarzeń jednego profilu")
    profil_historia.add_argument("--id", type=int, required=True)

    profil_status = profil_sub.add_parser(
        "status",
        help="status VAT na dzień: zwolniony, czynny, niezarejestrowany, utrata, nieustalony",
    )
    profil_status.add_argument(
        "--na-dzien", default=None, dest="na_dzien", metavar="RRRR-MM-DD", help="domyślnie dzisiaj"
    )

    zwiazek_parser = podatki_sub.add_parser(
        "zwiazek-zakupu",
        help=(
            "zakupy sprzed utraty zwolnienia z VAT: lista i decyzja „związany ze sprzedażą "
            "opodatkowaną” (art. 91 ust. 7d)"
        ),
    )
    zwiazek_sub = zwiazek_parser.add_subparsers(dest="zwiazek_polecenie")
    zwiazek_lista = zwiazek_sub.add_parser(
        "lista", help="zakupy z VAT naliczonym przed utratą zwolnienia i ich decyzje"
    )
    zwiazek_lista.add_argument(
        "--rok", type=int, default=None, help="rok zakupów, domyślnie bieżący"
    )
    zwiazek_ustaw = zwiazek_sub.add_parser(
        "ustaw",
        help="oznacz zakup jako związany ze sprzedażą opodatkowaną: VAT wejdzie do P_48 miesiąca utraty",
    )
    zwiazek_ustaw.add_argument(
        "--faktura-zakupu", type=int, required=True, metavar="ID",
        help="id zakupu z `podatki zwiazek-zakupu lista`",
    )
    zwiazek_cofnij = zwiazek_sub.add_parser("cofnij", help="cofnij decyzję o zakupie")
    zwiazek_cofnij.add_argument(
        "--faktura-zakupu", type=int, required=True, metavar="ID",
        help="id zakupu z `podatki zwiazek-zakupu lista`",
    )

    pit36l_parser = podatki_sub.add_parser(
        "pit36l",
        help="dane roczne do PIT-36L i PIT/B — do ręcznego przepisania w e-US",
    )
    pit36l_parser.add_argument("--rok", type=int, required=True)

    # --- zeznanie PIT-36L w XML (handler: _polecenie_podatki_pit36l_xml) ---
    pit36l_xml_parser = podatki_sub.add_parser(
        "pit36l-xml",
        help=(
            "zeznanie PIT-36L z PIT/B jako plik XML wzoru z CRD, zwalidowany "
            "XSD, z wydrukiem kontrolnym — program pliku nie wysyła"
        ),
    )
    pit36l_xml_parser.add_argument("--rok", type=int, required=True)
    pit36l_xml_parser.add_argument(
        "--korekta",
        action="store_true",
        help="korekta zeznania, które za ten rok jest już złożone (CelZlozenia 2); plik idzie obok złożonego",
    )
    pit36l_xml_parser.add_argument(
        "--uzasadnienie",
        default=None,
        help="pisemne uzasadnienie przyczyn korekty; wymagane przy nadpłacie ponad próg z art. 81 § 2b OP",
    )

    # --- zeznanie PIT-36(32) w XML (handler: _polecenie_podatki_pit36_xml) ---
    pit36_xml_parser = podatki_sub.add_parser(
        "pit36-xml",
        help=(
            "zeznanie PIT-36(32) w XML wzoru 3-1E (skala, PIT/B, PIT/D, wspólne rozliczenie), "
            "zwalidowany XSD, program pliku nie wysyła"
        ),
    )
    pit36_xml_parser.add_argument("--rok", type=int, required=True)

    pit36_dane_parser = podatki_sub.add_parser(
        "pit36-dane",
        help=(
            "dane zeznania PIT-36 za rok, których program nie zna: adres zamieszkania i małżonek "
            "przy wspólnym rozliczeniu (`ustaw` zastępuje wpis za rok, `pokaz` wypisuje go)"
        ),
    )
    pit36_dane_parser.add_argument("akcja", choices=["ustaw", "pokaz"])
    pit36_dane_parser.add_argument("--rok", type=int, required=True)
    pit36_dane_parser.add_argument("--wojewodztwo", default=None)
    pit36_dane_parser.add_argument("--powiat", default=None)
    pit36_dane_parser.add_argument("--gmina", default=None)
    pit36_dane_parser.add_argument("--miejscowosc", default=None)
    pit36_dane_parser.add_argument("--kod-pocztowy", default=None)
    pit36_dane_parser.add_argument("--ulica", default=None)
    pit36_dane_parser.add_argument("--nr-domu", default=None)
    pit36_dane_parser.add_argument("--nr-lokalu", default=None)
    pit36_dane_parser.add_argument(
        "--malzonek-nip", default=None, help="NIP albo PESEL małżonka (10 albo 11 cyfr z poprawną sumą kontrolną)"
    )
    pit36_dane_parser.add_argument("--malzonek-imie", default=None)
    pit36_dane_parser.add_argument("--malzonek-nazwisko", default=None)
    pit36_dane_parser.add_argument("--malzonek-data-urodzenia", default=None, help="RRRR-MM-DD")
    pit36_dane_parser.add_argument("--malzonek-przychod", default=None, help="przychód ze stosunku pracy, zł")
    pit36_dane_parser.add_argument("--malzonek-koszty", default=None, help="koszty uzyskania, zł (0 gdy brak)")
    pit36_dane_parser.add_argument("--malzonek-zaliczka", default=None, help="zaliczka pobrana przez płatnika, pełne zł, (PIT-11)")
    pit36_dane_parser.add_argument(
        "--malzonek-skladki-spoleczne", default=None,
        help="składki na ubezpieczenia społeczne małżonka za rok, zł z groszami (poz. 209)",
    )

    # --- ulgi zeznania PIT-36 za rok (handler: _polecenie_podatki_pit36_ulgi, migracja 0218) ---
    pit36_ulgi_parser = podatki_sub.add_parser(
        "pit36-ulgi",
        help="ulgi PIT-36 za rok: dzieci do ulgi na dzieci, wpłaty IKZE, darowizny, internet",
    )
    pit36_ulgi_parser.add_argument("akcja", choices=["dodaj", "usun", "pokaz"])
    pit36_ulgi_parser.add_argument("--rok", type=int, required=True)
    pit36_ulgi_parser.add_argument("--rodzaj", choices=["dziecko", "ikze", "darowizna", "internet"], default=None)
    pit36_ulgi_parser.add_argument("--id", type=int, default=None, help="numer wpisu z `pokaz`")
    pit36_ulgi_parser.add_argument("--imie", default=None)
    pit36_ulgi_parser.add_argument("--nazwisko", default=None)
    pit36_ulgi_parser.add_argument("--data-urodzenia", default=None, help="RRRR-MM-DD")
    pit36_ulgi_parser.add_argument("--pesel", default=None, help="gdy dziecko ma PESEL")
    pit36_ulgi_parser.add_argument("--miesiace", type=int, default=None, help="miesiące ulgi w roku, 1-12")
    pit36_ulgi_parser.add_argument("--odlicza", choices=["podatnik", "malzonek"], default="podatnik")
    pit36_ulgi_parser.add_argument(
        "--samotnie-wychowuje", choices=["tak", "nie"], default=None,
        help="dziecko: podatnik samotnie wychowuje dziecko (art. 6 ust. 4c); bez wpisu program nie zgaduje",
    )
    pit36_ulgi_parser.add_argument(
        "--ma-orzeczenie", choices=["tak", "nie"], default=None,
        help="dziecko: orzeczenie z art. 26 ust. 7d (art. 27f ust. 2e); bez wpisu program nie zgaduje",
    )
    pit36_ulgi_parser.add_argument("--data", default=None, help="wpłaty na IKZE, RRRR-MM-DD")
    pit36_ulgi_parser.add_argument("--kwota", default=None, help="kwota w zł z groszami")
    pit36_ulgi_parser.add_argument("--rodzaj-darowizny", choices=["pozytku", "kultu", "krwiodawstwa", "ksztalcenia", "odbudowy", "odrebna"], default=None)
    pit36_ulgi_parser.add_argument("--nazwa", default=None, help="nazwa obdarowanego")
    pit36_ulgi_parser.add_argument("--identyfikator", default=None, help="KRS albo NIP obdarowanego")
    pit36_ulgi_parser.add_argument("--kraj", default="PL", help="kod kraju obdarowanego")
    pit36_ulgi_parser.add_argument("--wydatki", default=None, help="wydatki na internet za rok, zł")
    pit36_ulgi_parser.add_argument("--rok-pierwszego", type=int, default=None, help="rok pierwszego odliczenia ulgi internetowej")

    pit36_parser = podatki_sub.add_parser(
        "pit36",
        help=(
            "rozliczenie roczne PIT-36 (skala) i PIT/B — do ręcznego "
            "przepisania w e-US"
        ),
    )
    pit36_parser.add_argument("--rok", type=int, required=True)

    danina_parser = podatki_sub.add_parser(
        "danina-solidarnosciowa",
        help=(
            "danina solidarnościowa (art. 30h ustawy o PIT), za rok o "
            "jednolitej formie skala/liniowy — do ręcznego przepisania w "
            "e-US"
        ),
    )
    danina_parser.add_argument("--rok", type=int, required=True)

    skladka_roczna_parser = podatki_sub.add_parser(
        "skladka-roczna",
        help=(
            "roczne rozliczenie składki zdrowotnej do ZUS DRA za kwiecień "
            ""
        ),
    )
    skladka_roczna_parser.add_argument(
        "--rok-skladkowy",
        type=int,
        required=True,
        metavar="RRRR",
        help=(
            "rok, w którym rok składkowy się ZACZYNA: 2026 znaczy okres "
            "01.02.2026 – 31.01.2027"
        ),
    )
    skladka_roczna_parser.add_argument(
        "--na-dzien",
        default=None,
        metavar="YYYY-MM-DD",
        help=(
            "policz tak, jak wyglądało to danego dnia (domyślnie dziś) — "
            "dzień rozstrzyga, czy rok składkowy już się skończył"
        ),
    )
    skladka_roczna_parser.add_argument(
        "--wlicz-zbycie-majatku",
        action="store_true",
        help=(
            "dolicz przychód ze zbycia składników majątku do podstawy ROCZNEJ "
            "(art. 81 ust. 2ze). Domyślnie wyłączony z mocy art. 81 ust. 2zd "
            "pkt 3. Doliczenie wymaga oświadczenia w bloku XII ZUS DRA"
        ),
    )

    os_progi_parser = podatki_sub.add_parser(
        "os-progi",
        help=(
            "oś podatków i progów do końca roku: próg skali, limit odliczenia "
            "składki zdrowotnej (liniowy), danina solidarnościowa, limit "
            "zwolnienia z VAT i terminy z terminarza — czysty odczyt"
        ),
    )
    os_progi_parser.add_argument("--rok", type=int, required=True, metavar="RRRR")
    os_progi_parser.add_argument(
        "--na-dzien",
        dest="na_dzien",
        default=None,
        metavar="YYYY-MM-DD",
        help="dzień odczytu progów i terminów — domyślnie dzisiejszy",
    )

    # --- rozliczenie ---
    rozliczenie_parser = subparsers.add_parser(
        "rozliczenie", help="stan procesu rozliczenia miesiąca (7 kroków, uslugi.rozliczenie)"
    )
    rozliczenie_sub = rozliczenie_parser.add_subparsers(dest="rozliczenie_polecenie")

    rozliczenie_status_parser = rozliczenie_sub.add_parser(
        "status",
        help="czysty odczyt: stan miesiąca i problemy blokujące zamknięcie/wysyłkę, bez wpisu w dzienniku",
    )
    rozliczenie_status_parser.add_argument("--okres", required=True, metavar="YYYY-MM")

    rozliczenie_skrzynka_parser = rozliczenie_sub.add_parser(
        "skrzynka",
        help=(
            "czysty odczyt: wszystko, co czeka na decyzję właściciela "
            "(`uslugi.skrzynka.skrzynka_pracy` — ta sama funkcja, co ekran "
            "Skrzynki pracy), bez wpisu w dzienniku"
        ),
    )
    rozliczenie_skrzynka_parser.add_argument(
        "--na-dzien",
        dest="na_dzien",
        default=None,
        metavar="YYYY-MM-DD",
        help=(
            "dzień, względem którego liczone są terminy i okres — domyślnie "
            "dzisiejszy. Okres i rok skrzynki biorą się z tego dnia"
        ),
    )

    rozliczenie_zaleglosci_parser = rozliczenie_sub.add_parser(
        "zaleglosci",
        help=(
            "czysty odczyt: obowiązki po terminie od daty rozpoczęcia "
            "działalności (DRA, składka zdrowotna, zaliczka PIT-36L, "
            "JPK_V7M, VAT) — `uslugi.zaleglosci.zaleglosci`"
        ),
    )
    rozliczenie_zaleglosci_parser.add_argument(
        "--na-dzien",
        dest="na_dzien",
        default=None,
        metavar="YYYY-MM-DD",
        help="dzień, względem którego liczone są zaległości — domyślnie dzisiejszy",
    )

    rozliczenie_pulpit_parser = rozliczenie_sub.add_parser(
        "pulpit",
        help=(
            "czysty odczyt: karty Pulpitu — terminy, miesiące bez wpisów, "
            "pola config.toml do uzupełnienia (`uslugi.pulpit.dane_pulpitu`, "
            "ta sama funkcja, co ekran Pulpitu)"
        ),
    )
    rozliczenie_pulpit_parser.add_argument(
        "--rok", type=int, required=True, metavar="RRRR"
    )

    rozliczenie_kalendarz_parser = rozliczenie_sub.add_parser(
        "kalendarz",
        help=(
            "eksport terminów podmiotu za okres do pliku iCalendar (.ics), "
            "który importuje się do kalendarza (`uslugi.kalendarz.zapisz_kalendarz` "
            "— ta sama funkcja, co okno i strona); program niczego nie wysyła"
        ),
    )
    rozliczenie_kalendarz_parser.add_argument(
        "--od", required=True, metavar="RRRR-MM-DD", help="pierwszy dzień okresu"
    )
    rozliczenie_kalendarz_parser.add_argument(
        "--do", required=True, metavar="RRRR-MM-DD", help="ostatni dzień okresu"
    )

    rozliczenie_domknij_parser = rozliczenie_sub.add_parser(
        "domknij",
        help=(
            "miękkie domknięcie miesiąca ksiąg rachunkowych: "
            "sprawdza warunki i zapisuje ślad `rozliczenie_miesiac_domkniety` "
            "w dzienniku zdarzeń, NIE stawia pieczęci"
        ),
    )
    rozliczenie_domknij_parser.add_argument(
        "--okres", required=True, metavar="YYYY-MM"
    )
    rozliczenie_domknij_parser.add_argument(
        "--mimo-ostrzezen",
        dest="mimo_ostrzezen",
        action="store_true",
        help="omiń blokady OBCHODZALNE (np. możliwy duplikat dokumentu) — wymaga --uzasadnienie",
    )
    rozliczenie_domknij_parser.add_argument(
        "--uzasadnienie",
        default=None,
        help="co sprawdzono przed obejściem blokady — wymagane razem z --mimo-ostrzezen",
    )

    # --- podsumowanie miesiąca ---
    podsumowanie_parser = subparsers.add_parser(
        "podsumowanie",
        help="tekst miesiąca dla właściciela: księga, podatki i składki, zmiany, skrzynka pracy",
    )
    podsumowanie_sub = podsumowanie_parser.add_subparsers(dest="podsumowanie_polecenie")

    podsumowanie_miesiac_parser = podsumowanie_sub.add_parser(
        "miesiac", help="wypisz tekst podsumowania miesiąca"
    )
    podsumowanie_miesiac_parser.add_argument("--okres", required=True, metavar="RRRR-MM")

    podsumowanie_pdf_parser = podsumowanie_sub.add_parser(
        "pdf", help="zapisz podsumowanie miesiąca jako PDF"
    )
    podsumowanie_pdf_parser.add_argument("--okres", required=True, metavar="RRRR-MM")

    podsumowanie_email_parser = podsumowanie_sub.add_parser(
        "email", help="wyślij podsumowanie miesiąca mailem (PDF w załączniku)"
    )
    podsumowanie_email_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    podsumowanie_email_parser.add_argument(
        "--do",
        action="append",
        required=True,
        metavar="ADRES",
        help="adres odbiorcy; argument powtarzalne",
    )
    podsumowanie_email_parser.add_argument(
        "--tresc",
        default=None,
        help="dopisek na początku treści listu",
    )

    # --- faktury ---
    sme_parser = subparsers.add_parser(
        "sme",
        help=(
            "zwolnienie w innym państwie UE (procedura SME, art. 113b ustawy o VAT): numer EX, "
            "kurs euro, informacja kwartalna"
        ),
    )
    sme_sub = sme_parser.add_subparsers(dest="sme_polecenie")
    sme_ustaw_parser = sme_sub.add_parser(
        "ustaw", help="zapisz numer EX, państwa i dzień, od którego numer obowiązuje"
    )
    sme_ustaw_parser.add_argument("--ex", required=True, metavar="PLxxxEX", help="numer EX z decyzji US")
    sme_ustaw_parser.add_argument(
        "--panstwa", required=True, metavar="DE,CZ", help="kody państw UE bez Polski, po przecinku"
    )
    sme_ustaw_parser.add_argument(
        "--od", required=True, metavar="RRRR-MM-DD", help="dzień, od którego numer EX obowiązuje"
    )
    sme_pokaz_parser = sme_sub.add_parser(
        "pokaz", help="wypisz numer EX i państwa; z --rok także kurs, obrót i limit roku"
    )
    sme_pokaz_parser.add_argument("--rok", type=int, default=None, help="rok, dla którego pokazać kurs i obrót")
    sme_kurs_parser = sme_sub.add_parser(
        "kurs",
        help="zapisz kurs euro EBC roku (z pierwszego dnia roku), którym przelicza się limit SME",
    )
    sme_kurs_parser.add_argument("--rok", required=True, type=int)
    sme_kurs_parser.add_argument(
        "--kurs", required=True, metavar="KURS", help="kurs EUR/PLN EBC, np. 4,2500"
    )
    sme_kurs_parser.add_argument(
        "--dzien", required=True, metavar="RRRR-MM-DD",
        help="dzień ogłoszenia kursu: pierwszy dzień roku albo najbliższy, w którym EBC go opublikował",
    )
    sme_kurs_parser.add_argument(
        "--zrodlo", required=True, metavar="OPIS", help="skąd kurs, np. „kurs EBC EUR/PLN z 4.01.2027”"
    )
    sme_kurs_waluty_parser = sme_sub.add_parser(
        "kurs-waluty",
        help="kurs EBC waluty innej niż PLN i EUR do limitu SME, dla faktur w tej walucie (art. 113a ust. 8)",
    )
    sme_kurs_waluty_parser.add_argument("--rok", required=True, type=int)
    sme_kurs_waluty_parser.add_argument(
        "--waluta", required=True, metavar="KOD", help="kod ISO waluty, np. SEK (nie PLN ani EUR)"
    )
    sme_kurs_waluty_parser.add_argument(
        "--kurs", required=True, metavar="KURS", help="kurs EBC: jednostek waluty za 1 euro, np. 11,2345"
    )
    sme_kurs_waluty_parser.add_argument(
        "--dzien", required=True, metavar="RRRR-MM-DD",
        help="dzień ogłoszenia kursu: pierwszy dzień roku albo najbliższy, w którym EBC go opublikował",
    )
    sme_kurs_waluty_parser.add_argument(
        "--zrodlo", required=True, metavar="OPIS", help="skąd kurs, np. „kurs EBC SEK z 2.01.2027”"
    )
    sme_informacja_parser = sme_sub.add_parser(
        "informacja", help="przygotuj informację kwartalną (art. 113b ust. 15) do pliku w eksporcie"
    )
    sme_informacja_parser.add_argument("--rok", required=True, type=int)
    sme_informacja_parser.add_argument("--kwartal", required=True, type=int, choices=[1, 2, 3, 4])
    sme_zlozenie_parser = sme_sub.add_parser(
        "zlozenie", help="odnotuj złożenie informacji kwartalnej w e-Urzędzie Skarbowym (rok, kwartał, dzień)"
    )
    sme_zlozenie_parser.add_argument("--rok", required=True, type=int)
    sme_zlozenie_parser.add_argument("--kwartal", required=True, type=int, choices=[1, 2, 3, 4])
    sme_zlozenie_parser.add_argument("--data", required=True, help="dzień złożenia, RRRR-MM-DD")

    faktury_parser = subparsers.add_parser("faktury", help="faktury sprzedaży, FA(3), wysyłka KSeF")
    faktury_sub = faktury_parser.add_subparsers(dest="faktury_polecenie")

    wystaw_parser = faktury_sub.add_parser(
        "wystaw", help="wystaw fakturę sprzedaży (jedna lub więcej pozycji) i wyślij do KSeF (albo offline24)"
    )
    wystaw_parser.add_argument("--rok", type=int, required=True)
    wystaw_parser.add_argument("--data", default=None, metavar="YYYY-MM-DD", help="data wystawienia, domyślnie dziś")
    wystaw_parser.add_argument("--data-sprzedazy", default=None, metavar="YYYY-MM-DD", help="domyślnie = data wystawienia")
    wystaw_parser.add_argument("--miejsce", required=True, help="miejsce wystawienia (P_1M)")
    wystaw_parser.add_argument("--sprzedawca-adres-l1", required=True)
    wystaw_parser.add_argument("--sprzedawca-adres-l2", required=True)
    wystaw_parser.add_argument(
        "--nip",
        default="",
        help="NIP nabywcy; przy --nabywca-rodzaj-id brak_id pomiń (pusty)",
    )
    wystaw_parser.add_argument("--nazwa", required=True, help="nazwa nabywcy")
    wystaw_parser.add_argument("--adres-l1", required=True, help="adres nabywcy, linia 1")
    wystaw_parser.add_argument("--adres-l2", required=True, help="adres nabywcy, linia 2")
    wystaw_parser.add_argument(
        "--pozycja",
        action="append",
        required=True,
        metavar="NAZWA:ILOSC:JM:CENA_NETTO:STAWKA_VAT[:ZALACZNIK_15]",
        help=(
            "jedna pozycja faktury, powtórz --pozycja dla każdej kolejnej "
            "(np. usługa, licencja i szkolenie to zwykle "
            "trzy osobne pozycje, nie jedna). Format: "
            "'Laptop:1:szt:2000.00:23:tak' — ostatni, opcjonalny "
            "człon (domyślnie 'nie') oznacza przynależność do załącznika "
            "nr 15 ustawy o VAT (obowiązkowy MPP powyżej 15 000 zł brutto "
            "faktury, art. 106e ust. 1 pkt 18a ustawy o VAT)."
        ),
    )
    wystaw_parser.add_argument(
        "--tryb-vat", required=True, choices=["vat", "zwolniony_113"]
    )
    wystaw_parser.add_argument(
        "--zwolnienie-sme",
        default=None,
        metavar="KRAJ",
        help=(
            "faktura zwolniona w państwie nabywcy w procedurze SME (art. 113b ust. 1 ustawy o VAT), "
            "np. DE; wymaga numeru EX z `sme ustaw` i tego państwa na jego liście"
        ),
    )
    wystaw_parser.add_argument(
        "--tryb",
        choices=["online", "offline"],
        default="online",
        help=(
            "offline = wystaw bez wysyłki i dosyłaj potem przez ksef "
            "dosylka. Bez --awaria to offline24 (art. 106nda ust. 1-2 "
            "ustawy o VAT): legalne w każdym roku, pod warunkiem dosyłki "
            "do KSeF niepóźniej niż w następnym dniu roboczym po dniu "
            "wystawienia. Okresowy wyjątek pozwalający NIE dosyłać "
            "(sprzedaż do 10 000 zł w miesiącu, art. 145m ustawy o VAT, "
            "Dz.U. 2025 poz. 1203) obowiązuje do 31.12.2026. Zadeklarowaną "
            "awarię podaje --awaria"
        ),
    )
    wystaw_parser.add_argument(
        "--awaria",
        dest="awaria",
        choices=["awaria", "niedostepnosc", "komunikat"],
        default=None,
        help=(
            "deklaruje DLACZEGO faktura idzie poza KSeF; każdy przypadek "
            "ma inne skutki dosyłki, więc program pyta, nie zgaduje: "
            "awaria = ogłoszona w Biuletynie Informacji Publicznej "
            "(art. 106ne ust. 1 w zw. z art. 106nf ustawy o VAT), dosyłka "
            "w 7 dni roboczych od dnia zakończenia awarii wskazanego "
            "w komunikacie (ust. 4); niedostepnosc = niedostępność KSeF "
            "(art. 106ne ust. 4, art. 106nh), dosyłka niepóźniej niż "
            "w następnym dniu roboczym po zakończeniu (ust. 2); "
            "komunikat = awaria ogłoszona w środkach społecznego "
            "przekazu (art. 106ne ust. 3, art. 106ng), dosyłki nie ma "
            "wcale (art. 106nf ust. 7, art. 106nha pkt 2) i ksef dosylka "
            "jej nie weźmie. Bez tej opcji tryb offline to offline24. "
            "Deklaracja trafia do kolumny offline_przypadek i do "
            "dziennika zdarzeń"
        ),
    )
    wystaw_parser.add_argument("--srodowisko", choices=["test", "prod"], default=None)
    wystaw_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne — jawne potwierdzenie, dokąd pójdzie "
            "następna faktura (P3, reguła 4)"
        ),
    )
    wystaw_parser.add_argument(
        "--termin",
        default=None,
        metavar="YYYY-MM-DD",
        help=(
            "termin płatności — OBOWIĄZKOWY dla podmiotu na księgach "
            "rachunkowych (wyznacza wymagalność rozrachunku z odbiorcą; "
            "programowi nie wolno go zgadywać, reguła twarda 5). Tor KPiR "
            "rozrachunku nie zakłada i ten argument ignoruje"
        ),
    )
    wystaw_parser.add_argument(
        "--potwierdz-9a",
        action="store_true",
        help="potwierdź świadomie, że kontrahent-pracodawca NIE odpowiada zakresowi etatu (art. 9a ust. 3 ustawy o PIT)",
    )
    wystaw_parser.add_argument(
        "--gtu",
        default=None,
        metavar="01,02,...",
        help=(
            "kody GTU dotyczące tej faktury, oddzielone przecinkami "
            "— decyzja księgowa, domyślnie brak (większość usług "
            "nie ma żadnego GTU, patrz rejestr_vat/README.md)"
        ),
    )
    wystaw_parser.add_argument(
        "--zastepuje",
        default=None,
        metavar="NUMER",
        help=(
            "numer faktury ODRZUCONEJ przez KSeF, w miejsce której powstaje ta. "
            "Numer odrzuconej nie wraca do puli — zastępcza dostaje kolejny"
        ),
    )
    wystaw_parser.add_argument(
        "--potwierdzam-zmiane-daty-sprzedazy",
        action="store_true",
        help=(
            "zastępcza z inną datą sprzedaży niż odrzucona, gdy odrzucona jest ujęta w księgach: "
            "sprzedaż przechodzi do innego okresu, a program sprawdza zamknięte okresy i wysłany JPK dla obu miesięcy"
        ),
    )
    wystaw_parser.add_argument(
        "--waluta",
        default="PLN",
        metavar="KOD_ISO",
        help="waluta faktury (domyślnie PLN); inna waluta wymaga kursów NBP i stawek 0 WDT, 0 EX, np I, np II",
    )
    wystaw_parser.add_argument(
        "--nabywca-kraj",
        default="PL",
        metavar="KOD_KRAJU",
        help="dwuliterowy kod kraju nabywcy (domyślnie PL)",
    )
    wystaw_parser.add_argument(
        "--nabywca-rodzaj-id",
        default="nip",
        choices=["nip", "vat_ue", "nr_id", "brak_id"],
        help="nip: krajowy NIP; vat_ue: numer VAT UE nabywcy z UE; nr_id: identyfikator spoza UE; brak_id: krajowy nabywca bez NIP (BrakID)",
    )
    wystaw_parser.add_argument(
        "--nabywca-rozlicza-podatek",
        default=None,
        choices=["tak", "nie"],
        help="wymagane przy np I: tak, gdy nabywca rozlicza podatek (odwrotne obciążenie, art. 106e ust. 1 pkt 18)",
    )
    wystaw_parser.add_argument(
        "--fp",
        action="store_true",
        help="faktura do paragonu (FP): sprzedaż jest już w raporcie kasy RO, więc nie wchodzi do sum deklaracji; wymaga NIP nabywcy",
    )
    wystaw_parser.add_argument(
        "--vat-ue-posrednik",
        default=None,
        choices=["tak", "nie"],
        help="wymagane przy WDT: tak, gdy wystawiający jest pośrednikiem w uproszczonej procedurze trójstronnej",
    )
    wystaw_parser.add_argument(
        "--vat-ue-ostatni",
        default=None,
        metavar="NR_VAT_UE",
        help="przy pośrednikiem: numer VAT UE ostatniego w kolejności podatnika, np. DE123456789",
    )
    wystaw_parser.add_argument(
        "--kurs-vat", default=None, metavar="KURS",
        help="kurs NBP do VAT (art. 31a), zatwierdzony przez wystawiającego",
    )
    wystaw_parser.add_argument(
        "--tabela-vat", default=None, metavar="NR/A/NBP/RRRR",
        help="numer tabeli NBP dla kursu VAT",
    )
    wystaw_parser.add_argument(
        "--data-kursu-vat", default=None, metavar="YYYY-MM-DD",
        help="data publikacji tabeli dla kursu VAT",
    )
    wystaw_parser.add_argument(
        "--kurs-pit", default=None, metavar="KURS",
        help="kurs NBP do KPiR (art. 11a PIT), zatwierdzony przez wystawiającego",
    )
    wystaw_parser.add_argument(
        "--tabela-pit", default=None, metavar="NR/A/NBP/RRRR",
        help="numer tabeli NBP dla kursu KPiR",
    )
    wystaw_parser.add_argument(
        "--data-kursu-pit", default=None, metavar="YYYY-MM-DD",
        help="data publikacji tabeli dla kursu KPiR",
    )
    wystaw_parser.add_argument(
        "--usluga-budowlana",
        action="store_true",
        help=(
            "faktura dokumentuje usługę budowlaną lub budowlano-montażową "
            " — obowiązek podatkowy w VAT powstaje wtedy z chwilą "
            "WYSTAWIENIA faktury (art. 19a ust. 5 pkt 3 lit. a ustawy o VAT), "
            "a nie z chwilą wykonania. Bez tej flagi obowiązuje zasada ogólna. "
            "To NIE jest to samo co człon ZALACZNIK_15 w --pozycja, który "
            "dotyczy podzielonej płatności."
        ),
    )
    wystaw_parser.add_argument(
        "--tp",
        action="store_true",
        help="nabywca jest podmiotem powiązanym (art. 32 ust. 2 pkt 1 ustawy o VAT) — oznaczenie TP w rejestrze VAT",
    )

    podobna_parser = faktury_sub.add_parser(
        "podobna",
        help=(
            "przygotuj plan faktury „podobnej” do istniejącej (nabywca, pozycje, "
            "termin z XML źródła) — plan do zatwierdzenia, bez rezerwacji numeru "
            "i bez wysyłki"
        ),
    )
    podobna_parser.add_argument("--faktura", required=True, metavar="NUMER", help="numer faktury źródłowej, np. FV/2026/5")
    podobna_parser.add_argument("--data", default=None, metavar="YYYY-MM-DD", help="data wystawienia planu (domyślnie dziś)")
    podobna_parser.add_argument(
        "--data-sprzedazy", default=None, metavar="YYYY-MM-DD", help="domyślnie = data wystawienia"
    )
    podobna_parser.add_argument(
        "--gtu",
        default=None,
        metavar="01,02,...",
        help="kody GTU tej faktury, oddzielone przecinkami — decyzja księgowa, nie przechodzą ze źródła",
    )
    podobna_parser.add_argument(
        "--tp",
        action="store_true",
        help="nabywca jest podmiotem powiązanym (art. 32 ust. 2 pkt 1 ustawy o VAT) — oznaczenie TP w rejestrze VAT",
    )

    wystaw_z_planu_parser = faktury_sub.add_parser(
        "wystaw-z-planu",
        help=(
            "wystaw i wyślij fakturę z ZATWIERDZONEGO planu (wiersz `plan_faktury`) "
            "(`faktury podobna` albo `faktury cykliczne uruchom`) — ta sama "
            "ścieżka wystawienia co `faktury wystaw`"
        ),
    )
    wystaw_z_planu_parser.add_argument(
        "--plan", type=int, required=True, metavar="NR",
        help="numer planu z `faktury plan lista` (wiersz `plan_faktury` w stanie czeka)"
    )
    wystaw_z_planu_parser.add_argument(
        "--data-wystawienia",
        dest="data_wystawienia",
        default=None,
        metavar="YYYY-MM-DD",
        help=(
            "zatwierdź plan z datą wystawienia inną niż dziś — bez tej flagi "
            "plan z datą wsteczną jest ODMAWIANY przed numerem. Data sprzedaży zostaje "
            "z planu; zmienia ją dopiero --data-sprzedazy"
        ),
    )
    wystaw_z_planu_parser.add_argument(
        "--data-sprzedazy",
        dest="data_sprzedazy",
        default=None,
        metavar="YYYY-MM-DD",
        help="data sprzedaży inna niż w planu (np. termin przy spóźnionym wystawieniu)",
    )
    wystaw_z_planu_parser.add_argument("--tryb", choices=["online", "offline"], default="online")
    wystaw_z_planu_parser.add_argument("--srodowisko", choices=["test", "prod"], default=None)
    wystaw_z_planu_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne — jawnie potwierdzasz, dokąd pójdzie faktura"
        ),
    )
    wystaw_z_planu_parser.add_argument(
        "--potwierdz-9a",
        action="store_true",
        help="potwierdź świadomie, że kontrahent-pracodawca NIE odpowiada zakresowi etatu (art. 9a ust. 3 ustawy o PIT)",
    )

    cykliczne_parser = faktury_sub.add_parser(
        "cykliczne",
        help="szablony faktur powtarzanych co stały rytm miesięczny; przygotowanie planów, nigdy samo wysyłanie",
    )
    cykliczne_sub = cykliczne_parser.add_subparsers(dest="cykliczne_polecenie")

    cykliczne_dodaj_parser = cykliczne_sub.add_parser(
        "dodaj",
        help="zapisz szablon faktury cyklicznej (nabywca, pozycje, rytm miesięczny)",
    )
    cykliczne_dodaj_parser.add_argument("--nazwa", required=True, help="własna nazwa szablonu")
    cykliczne_dodaj_parser.add_argument("--nip", required=True, help="NIP nabywcy")
    cykliczne_dodaj_parser.add_argument("--nazwa-nabywcy", required=True, help="nazwa nabywcy")
    cykliczne_dodaj_parser.add_argument("--adres-l1", required=True, help="adres nabywcy, linia 1")
    cykliczne_dodaj_parser.add_argument("--adres-l2", required=True, help="adres nabywcy, linia 2")
    cykliczne_dodaj_parser.add_argument(
        "--tryb-vat", required=True, choices=["vat", "zwolniony_113"]
    )
    cykliczne_dodaj_parser.add_argument("--miejsce", required=True, help="miejsce wystawienia (P_1M)")
    cykliczne_dodaj_parser.add_argument(
        "--sprzedawca-adres-l1", required=True, help="adres sprzedawcy na fakturze, linia 1"
    )
    cykliczne_dodaj_parser.add_argument(
        "--sprzedawca-adres-l2", required=True, help="adres sprzedawcy na fakturze, linia 2"
    )
    cykliczne_dodaj_parser.add_argument(
        "--termin-dni",
        type=int,
        default=None,
        metavar="DNI",
        help="termin płatności w dniach od wystawienia; pomiń dla faktury bez terminu",
    )
    cykliczne_dodaj_parser.add_argument(
        "--pozycja",
        action="append",
        default=[],
        metavar="NAZWA:ILOSC:JM:CENA_NETTO:STAWKA_VAT[:ZALACZNIK_15]",
        help="pozycja szablonu, ten sam format co `faktury wystaw --pozycja`; powtarzaj",
    )
    cykliczne_dodaj_parser.add_argument(
        "--z-kartoteki",
        action="append",
        default=[],
        metavar="ID:ILOSC",
        help="pozycja szablonu z kartoteki pozycji (migawka ceny z chwili zapisu szablonu); powtarzaj",
    )
    cykliczne_dodaj_parser.add_argument(
        "--gtu",
        default=None,
        metavar="01,02,...",
        help="kody GTU tych pozycji (oddzielone przecinkami) — idą do planu i do rejestru VAT",
    )
    cykliczne_dodaj_parser.add_argument(
        "--tp",
        action="store_true",
        help="nabywca jest podmiotem powiązanym (art. 32 ust. 2 pkt 1 ustawy o VAT) — oznaczenie TP",
    )
    cykliczne_dodaj_parser.add_argument(
        "--usluga-budowlana",
        dest="usluga_budowlana",
        action="store_true",
        help="pozycje są usługą budowlaną lub budowlano-montażową (obowiązek podatkowy z chwilą wystawienia faktury, art. 19a ust. 5 pkt 3 lit. a ustawy o VAT)",
    )
    cykliczne_dodaj_parser.add_argument(
        "--co-ile-miesiecy", type=int, required=True, metavar="N", help="cykl w miesiącach, co najmniej 1"
    )
    cykliczne_dodaj_parser.add_argument(
        "--dzien",
        type=int,
        required=True,
        metavar="DZIEN",
        help="dzień miesiąca wystawienia, 1-28 (dzień 29-31 nie istnieje w każdym miesiącu, więc jest odmawiany)",
    )
    cykliczne_dodaj_parser.add_argument(
        "--od", required=True, metavar="YYYY-MM-DD", help="data PIERWSZEGO terminu wystawienia"
    )

    cykliczne_lista_parser = cykliczne_sub.add_parser(
        "lista", help="szablony cykliczne, od najnowszych"
    )
    cykliczne_lista_parser.add_argument("--aktywne", action="store_true", help="tylko aktywne")

    cykliczne_zatrzymaj_parser = cykliczne_sub.add_parser(
        "zatrzymaj", help="zatrzymaj szablon: `uruchom` go pomija, wiersz zostaje"
    )
    cykliczne_zatrzymaj_parser.add_argument("--id", type=int, required=True, metavar="NR")

    cykliczne_wznow_parser = cykliczne_sub.add_parser(
        "wznow", help="wróć zatrzymany szablon do użytku"
    )
    cykliczne_wznow_parser.add_argument("--id", type=int, required=True, metavar="NR")

    cykliczne_uruchom_parser = cykliczne_sub.add_parser(
        "uruchom",
        help=(
            "przygotuj plany w bazie dla wszystkich terminów, których jeszcze "
            "nie przygotowano; wysyłka każdej to osobne `faktury wystaw-z-planu`"
        ),
    )
    cykliczne_uruchom_parser.add_argument(
        "--do",
        default=None,
        metavar="YYYY-MM-DD",
        help="końcowa data terminów (domyślnie dziś)",
    )

    plan_parser = faktury_sub.add_parser(
        "plan",
        help="plany faktur przygotowane do zatwierdzenia: lista, podgląd treści, odrzucenie, wznowienie",
    )
    plan_sub = plan_parser.add_subparsers(dest="plan_polecenie")

    plan_lista_parser = plan_sub.add_parser(
        "lista", help="plany czekające na zatwierdzenie (--wszystkie także wystawione i odrzucone)"
    )
    plan_lista_parser.add_argument(
        "--wszystkie", action="store_true", help="pokaż także plany wystawione, odrzucone i porzucone"
    )

    plan_podglad_parser = plan_sub.add_parser(
        "podgląd", help="cała treść planu: nagłówek, pozycje, sumy — przed wystawieniem"
    )
    plan_podglad_parser.add_argument("--id", type=int, required=True, metavar="NR")

    plan_odrzuc_parser = plan_sub.add_parser(
        "odrzuc",
        help=(
            "porzuć plan czekający albo zablokowany `wystawiana` bez faktury; plan "
            "z fakturą w toku wznów, a wystawiony albo odrzucony przez KSeF porzucić się nie da"
        ),
    )
    plan_odrzuc_parser.add_argument("--id", type=int, required=True, metavar="NR")

    plan_wznow_parser = plan_sub.add_parser(
        "wznow",
        help=(
            "wznowić plan `wystawiana` po przerwanym wystawieniu: pyta KSeF po numerze "
            "i domyka księgi albo cofa plan do `czeka`; faktury nigdy nie wysyła ponownie"
        ),
    )
    plan_wznow_parser.add_argument("--id", type=int, required=True, metavar="NR")

    koryguj_parser = faktury_sub.add_parser(
        "koryguj",
        help=(
            "wystaw fakturę korygującą (FA(3) KOR, seria FK/{rok}/{nr}) do faktury "
            "przyjętej w KSeF, wyślij do KSeF i zaksięguj (KPiR albo księgi spółki, rejestr VAT)"
        ),
    )
    koryguj_parser.add_argument(
        "--faktura", required=True, metavar="NUMER", help="numer faktury korygowanej, np. FV/2026/2"
    )
    koryguj_parser.add_argument(
        "--pozycja",
        action="append",
        metavar="LP:NETTO",
        help=(
            "nowa wartość netto pozycji LP faktury korygowanej, np. 1:900.00; "
            "powtórz dla każdej korygowanej pozycji. Ilość, jednostka, nazwa i "
            "stawka zostają, cena jednostkowa wynika z nowej wartości"
        ),
    )
    koryguj_parser.add_argument(
        "--kwota-zaplaty",
        default=None,
        metavar="BRUTTO",
        help=(
            "korekta faktury ZAL: nowa kwota otrzymanej zapłaty brutto, np. 615.00; "
            "zamiast --pozycja (FV i ROZ), nie razem z nim"
        ),
    )
    koryguj_parser.add_argument(
        "--przyczyna", required=True, help="przyczyna korekty (PrzyczynaKorekty w FA(3))"
    )
    koryguj_parser.add_argument(
        "--typ-korekty",
        dest="typ_korekty",
        type=int,
        choices=[1, 2],
        required=True,
        help=(
            "TypKorekty FA(3): 1 — skutek w dacie ujęcia faktury pierwotnej "
            "(KPiR i rejestr VAT w okresie faktury korygowanej), 2 — w dacie "
            "wystawienia korekty"
        ),
    )
    koryguj_parser.add_argument(
        "--data",
        type=date.fromisoformat,
        default=None,
        metavar="YYYY-MM-DD",
        help="data wystawienia korekty, domyślnie dziś",
    )
    koryguj_parser.add_argument(
        "--termin",
        type=date.fromisoformat,
        default=None,
        metavar="YYYY-MM-DD",
        help="nowy termin płatności (Platnosc/TerminPlatnosci w korekcie); bez flagi korekta go nie podaje",
    )
    koryguj_parser.add_argument("--srodowisko", choices=["test", "prod"], default=None)
    koryguj_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[ksef].srodowisko_domyslne (ta sama brama co `faktury wystaw`)"
        ),
    )

    zaliczka_parser = faktury_sub.add_parser(
        "zaliczka", help="wystaw fakturę zaliczkową ZAL (zapłata przed wykonaniem; KPiR, JDG i spółka)"
    )
    _dodaj_argumenty_zaliczkowe(zaliczka_parser)
    zaliczka_parser.add_argument(
        "--kwota-zaplaty", required=True, metavar="BRUTTO", help="otrzymana zapłata brutto, np. 1230.00"
    )
    zaliczka_parser.add_argument("--stawka", required=True, help="stawka VAT zaliczki, np. 23")
    zaliczka_parser.add_argument(
        "--data-otrzymania",
        required=True,
        metavar="YYYY-MM-DD",
        help="data otrzymania zapłaty (moment powstania obowiązku i data sprzedaży zaliczki, P_6); wymagana",
    )

    rozliczenie_parser = faktury_sub.add_parser(
        "rozliczenie", help="wystaw fakturę rozliczeniową ROZ z odliczeniem zaliczek (KPiR, JDG i spółka)"
    )
    _dodaj_argumenty_zaliczkowe(rozliczenie_parser)
    rozliczenie_parser.add_argument(
        "--zaliczka",
        action="append",
        required=True,
        metavar="NUMER",
        help="numer wystawionej faktury zaliczkowej, np. ZAL/2026/1; powtórz dla każdej",
    )

    odrzucone_parser = faktury_sub.add_parser(
        "odrzucone",
        help="faktury, których KSeF nie przyjął, i stan ich zastąpienia",
    )
    odrzucone_parser.set_defaults(faktury_polecenie="odrzucone")

    niezaksiegowane_parser = faktury_sub.add_parser(
        "niezaksiegowane",
        help="faktury wysłane do KSeF (lub offline24) bez kompletu wpisów w księgach",
    )
    niezaksiegowane_parser.set_defaults(faktury_polecenie="niezaksiegowane")

    wykonanie_zaliczki_parser = faktury_sub.add_parser(
        "wykonanie-zaliczki",
        help="przychód z zaliczki, która pokryła całe zamówienie: netto wpada do KPiR w dniu wykonania",
    )
    wykonanie_zaliczki_parser.add_argument(
        "--zaliczka", type=int, required=True, metavar="ID", help="id zaliczki ZAL z listy `faktury niezaksiegowane`"
    )
    wykonanie_zaliczki_parser.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD", help="dzień wykonania usługi (dzień przychodu w KPiR)"
    )
    wykonanie_zaliczki_parser.set_defaults(faktury_polecenie="wykonanie-zaliczki")

    dokoncz_parser = faktury_sub.add_parser(
        "dokoncz-ksiegowanie",
        help="dopisz brakujące wpisy do ksiąg dla wysłanej faktury (bez ponownej wysyłki)",
    )
    dokoncz_parser.add_argument(
        "--faktura",
        type=int,
        required=True,
        metavar="ID",
        help="id faktury z listy `faktury niezaksiegowane`",
    )
    dokoncz_parser.add_argument(
        "--gtu",
        default=None,
        metavar="01,02,...",
        help="kody GTU dla wiersza rejestru VAT, jeśli ma powstać (domyślnie brak)",
    )
    dokoncz_parser.add_argument(
        "--tp",
        action="store_true",
        help="nabywca jest podmiotem powiązanym (oznaczenie TP w rejestrze VAT)",
    )
    dokoncz_parser.add_argument(
        "--termin",
        default=None,
        metavar="RRRR-MM-DD",
        help=(
            "termin płatności dla rozrachunku — WYMAGANY, gdy podmiot prowadzi "
            "księgi rachunkowe (dekret go potrzebuje, a program go nie zgaduje); "
            "bez znaczenia dla podmiotu na KPiR"
        ),
    )

    email_parser = faktury_sub.add_parser(
        "email",
        help="wyślij fakturę (PDF + XML) e-mailem przez SMTP; hasło konta w sekretach",
    )
    email_parser.add_argument(
        "--faktura", required=True, metavar="NUMER", help="numer faktury, np. FV/2026/2"
    )
    email_parser.add_argument(
        "--do",
        action="append",
        required=True,
        metavar="ADRES",
        help="adres odbiorcy; powtórz --do dla kolejnych odbiorców",
    )
    email_parser.add_argument(
        "--tresc",
        default=None,
        help=(
            "własny tekst listu; bez niego list ma tylko zdanie o "
            "załączniku i numer KSeF"
        ),
    )

    teka_parser = faktury_sub.add_parser(
        "teka",
        help="teka dla księgowej: ZIP miesiąca (faktury, rejestry VAT, JPK_V7M)",
    )
    teka_parser.add_argument("--rok", type=int, required=True)
    teka_parser.add_argument(
        "--miesiac", type=int, required=True, metavar="1-12", help="miesiąc okresu, 1-12"
    )

    wezwanie_parser = faktury_sub.add_parser(
        "wezwanie",
        help=(
            "wylicz wezwanie do zapłaty dla nieopłaconej faktury sprzedaży "
            "(odsetki handlowe i rekompensata); niczego nie zapisuje"
        ),
    )
    wezwanie_parser.add_argument(
        "--faktura", required=True, metavar="NUMER", help="numer faktury, np. FV/2026/2"
    )
    wezwanie_parser.add_argument(
        "--na-dzien",
        default=None,
        metavar="RRRR-MM-DD",
        help="dzień naliczenia odsetek (bez niego dziś)",
    )
    wezwanie_wystaw_parser = faktury_sub.add_parser(
        "wezwanie-wystaw",
        help="zapisz wezwanie do zapłaty (PDF) z wpisem w dzienniku zdarzeń",
    )
    wezwanie_wystaw_parser.add_argument(
        "--faktura", required=True, metavar="NUMER", help="numer faktury, np. FV/2026/2"
    )
    wezwanie_wystaw_parser.add_argument(
        "--na-dzien",
        default=None,
        metavar="RRRR-MM-DD",
        help=(
            "dzień naliczenia odsetek (bez niego dziś); datą wezwania i "
            "początkiem terminu jest dzień wystawienia"
        ),
    )
    wezwanie_wystaw_parser.add_argument(
        "--rekompensata",
        action="store_true",
        help=(
            "dolicz rekompensatę za koszty odzyskiwania należności "
            "(40/70/100 euro wg progu z art. 10); wymaga --kurs, --tabela "
            "i --data-kursu"
        ),
    )
    wezwanie_wystaw_parser.add_argument(
        "--kurs", default=None, help="zatwierdzony kurs euro NBP, np. 4,3200"
    )
    wezwanie_wystaw_parser.add_argument(
        "--tabela", default=None, help="numer tabeli NBP, np. 041/A/NBP/2026"
    )
    wezwanie_wystaw_parser.add_argument(
        "--data-kursu",
        default=None,
        metavar="RRRR-MM-DD",
        help="dzień publikacji tabeli NBP",
    )
    wezwanie_wystaw_parser.add_argument(
        "--termin-dni",
        type=int,
        default=7,
        metavar="DNI",
        help="termin zapłaty z wezwania, w dniach od wystawienia (domyślnie 7)",
    )
    wezwanie_wystaw_parser.add_argument(
        "--potwierdzam-zalozenia",
        action="store_true",
        help=(
            "potwierdzam założenia wezwania: dłużnik jest przedsiębiorcą, nie "
            "jest podmiotem publicznym ani leczniczym, a wierzyciel spełnił "
            "świadczenie (wymagane przy każdym wystawieniu)"
        ),
    )

    # --- dokumenty ---
    dokumenty_parser = subparsers.add_parser(
        "dokumenty", help="rejestr dokumentów: rejestracja, duplikaty, wersje"
    )
    dokumenty_sub = dokumenty_parser.add_subparsers(dest="dokumenty_polecenie")

    dokumenty_dodaj_parser = dokumenty_sub.add_parser(
        "dodaj", help="wciągnij plik do rejestru dokumentów"
    )
    dokumenty_dodaj_parser.add_argument("plik", help="ścieżka do pliku")
    dokumenty_dodaj_parser.add_argument(
        "--rodzaj",
        default="inny",
        choices=["faktura_sprzedazy", "faktura_zakupu", "wyciag_bankowy", "upo", "inny"],
        help="co to za dokument",
    )
    dokumenty_dodaj_parser.add_argument(
        "--numer", default=None, help="numer nadany przez wystawcę"
    )
    dokumenty_dodaj_parser.add_argument("--nr-ksef", default=None, dest="nr_ksef")
    dokumenty_dodaj_parser.add_argument(
        "--nip", default=None, help="NIP kontrahenta — bez niego nie ma jak ostrzec o duplikacie"
    )
    dokumenty_dodaj_parser.add_argument("--data", default=None, help="data dokumentu RRRR-MM-DD")
    dokumenty_dodaj_parser.add_argument("--brutto", default=None, help="kwota brutto")

    dokumenty_sub.add_parser(
        "lezace", help="dokumenty zarejestrowane, ale niezaksięgowane"
    )

    dokumenty_wersje_parser = dokumenty_sub.add_parser(
        "wersje", help="łańcuch wersji jednego dokumentu"
    )
    dokumenty_wersje_parser.add_argument("id", type=int, help="numer dokumentu w rejestrze")

    dokumenty_ustaw_date_parser = dokumenty_sub.add_parser(
        "ustaw-date", help="popraw/uzupełnij datę dokumentu leżącego bez księgowania"
    )
    dokumenty_ustaw_date_parser.add_argument(
        "--id", type=int, required=True, help="numer dokumentu w rejestrze"
    )
    dokumenty_ustaw_date_parser.add_argument(
        "--data", required=True, metavar="YYYY-MM-DD", help="nowa data dokumentu"
    )

    dokumenty_powiaz_parser = dokumenty_sub.add_parser(
        "powiaz",
        help="odnotuj, na co dokument leżący bez księgowania został zaksięgowany",
    )
    dokumenty_powiaz_parser.add_argument(
        "--id", type=int, required=True, help="numer dokumentu w rejestrze"
    )
    dokumenty_powiaz_parser.add_argument(
        "--encja-typ",
        required=True,
        dest="encja_typ",
        choices=["faktura_sprzedazy", "faktura_zakupu", "wyciag_bankowy", "srodek_trwaly"],
        help="czym ten dokument jest w księdze",
    )
    dokumenty_powiaz_parser.add_argument(
        "--encja-id",
        type=int,
        required=True,
        dest="encja_id",
        help="id tej encji w jej własnej tabeli",
    )

    # --- harmonogram ---
    harmonogram_parser = subparsers.add_parser(
        "harmonogram",
        help="automatyczne pobieranie faktur: polecenie do zarejestrowania i stan automatu",
    )
    harmonogram_sub = harmonogram_parser.add_subparsers(dest="harmonogram_polecenie")

    harmonogram_pokaz_parser = harmonogram_sub.add_parser(
        "pokaz",
        help="pokaż gotowe polecenie rejestrujące zadanie w Harmonogramie Windows",
    )
    harmonogram_pokaz_parser.add_argument(
        "--godzina",
        default="07:00",
        help="pora codziennego uruchomienia, domyślnie 07:00",
    )
    harmonogram_pokaz_parser.add_argument(
        "--srodowisko",
        default=None,
        choices=["test", "prod"],
        help="środowisko KSeF wpisane w zadanie; domyślnie to z config.toml",
    )
    harmonogram_pokaz_parser.add_argument(
        "--godzina-backup",
        dest="godzina_backup",
        default=None,
        help="pora nocnej kopii zapasowej, domyślnie 03:00 (dwie godziny przed pullem)",
    )
    harmonogram_pokaz_parser.add_argument(
        "--backup-bez-wysylki",
        dest="backup_bez_wysylki",
        action="store_true",
        help=(
            "zadanie backupu bez --wyslij; użyj, dopóki `rclone listremotes` "
            "nie pokazuje remote'u crypt — inaczej zadanie kończy się błędem co noc"
        ),
    )

    harmonogram_sub.add_parser(
        "sprawdz",
        help="sprawdź, czy zadanie istnieje I czy pobranie naprawdę się udaje",
    )

    # --- backup ---
    backup_parser = subparsers.add_parser(
        "backup", help="kopia bazy i eksportów, próbne odtworzenie"
    )
    backup_sub = backup_parser.add_subparsers(dest="backup_polecenie")

    backup_zrzut_parser = backup_sub.add_parser(
        "zrzut", help="zrób bezpieczną kopię bazy (VACUUM INTO)"
    )
    backup_zrzut_parser.add_argument(
        "--wyslij",
        action="store_true",
        help="po zrobieniu kopii wyślij ją i eksporty do celów z config.toml przez rclone",
    )

    backup_sprawdz_parser = backup_sub.add_parser(
        "sprawdz",
        help="odtwórz zrzut na czystym katalogu i sprawdź, czy da się z niego czytać księgę",
    )
    backup_sprawdz_parser.add_argument(
        "--zrzut",
        default=None,
        metavar="PLIK",
        help="zrzut do sprawdzenia; domyślnie robiony jest świeży",
    )
    backup_sprawdz_parser.add_argument(
        "--katalog",
        default=None,
        metavar="KATALOG",
        help="pusty katalog na odtworzenie; domyślnie katalog tymczasowy",
    )

    # --- aktualizacja ---
    aktualizacja_parser = subparsers.add_parser(
        "aktualizacja", help="sprawdzenie nowej wersji i kopia bazy przed aktualizacją"
    )
    aktualizacja_sub = aktualizacja_parser.add_subparsers(dest="aktualizacja_polecenie")

    aktualizacja_sub.add_parser(
        "sprawdz",
        help="sprawdź GitHub Releases, czy jest wydanie nowsze niż ten program",
    )

    aktualizacja_kopia_parser = aktualizacja_sub.add_parser(
        "kopia", help="zrób kopię bazy przed instalacją nowej wersji"
    )
    aktualizacja_kopia_parser.add_argument(
        "--wersja",
        required=True,
        metavar="WER",
        help="wersja docelowa z wyniku `aktualizacja sprawdz` (na przykład v0.2.0); trafia do dziennika",
    )

    # --- jpk ---
    jpk_parser = subparsers.add_parser("jpk", help="JPK_V7M: generator, wysyłka, uzgodnienie")
    jpk_sub = jpk_parser.add_subparsers(dest="jpk_polecenie")

    jpk_v7m_parser = jpk_sub.add_parser("v7m", help="wygeneruj JPK_V7M za okres z rejestrów VAT")
    jpk_v7m_parser.add_argument("--okres", required=True, metavar="YYYY-MM")
    jpk_v7m_parser.add_argument(
        "--zwrot",
        choices=["rozliczeniowy-40", "rozliczeniowy-25", "vat-25", "rozliczeniowy-180"],
        default=None,
        help=(
            "zwrot nadwyżki z P_53 zamiast przeniesienia: rozliczeniowy-40 (P_560), rozliczeniowy-25 (P_56), "
            "vat-25 (P_55), rozliczeniowy-180 (P_58); bez opcji nadwyżka idzie do przeniesienia (P_62)"
        ),
    )
    jpk_v7m_parser.add_argument(
        "--uzasadnienie",
        default=None,
        help="pisemne uzasadnienie korekty (tylko gdy JPK za okres jest już złożony); wymagane przy nadpłacie ponad próg z art. 81 § 2b OP",
    )

    jpk_wyslij_parser = jpk_sub.add_parser("wyslij", help="wyślij wygenerowany JPK_V7M do e-bramki JPK_VAT")
    jpk_wyslij_parser.add_argument("--okres", required=True, metavar="YYYY-MM")
    jpk_wyslij_parser.add_argument("--srodowisko", choices=["test", "prod"], default=None)
    jpk_wyslij_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[jpk].srodowisko_domyslne — jawne potwierdzenie, dokąd pójdzie "
            "następna wysyłka JPK (P3, reguła 4)"
        ),
    )
    jpk_wyslij_parser.add_argument(
        "--tryb-autoryzacji",
        dest="tryb_autoryzacji",
        choices=["dane_autoryzujace"],
        default="dane_autoryzujace",
        help=(
            "dane autoryzujące osoby fizycznej (NIP + imię, nazwisko, data "
            "urodzenia + kwota przychodu z zeznania za rok N-2) — jedyny "
            "tryb bramki e-Dokumenty; spółka dostaje odmowę, bo autoryzuje "
            "się podpisem kwalifikowanym poza programem"
        ),
    )

    jpk_v7k_parser = jpk_sub.add_parser(
        "v7k",
        help=(
            "wygeneruj JPK_V7K za okres z rejestrów VAT: ewidencja za ten "
            "miesiąc, deklaracja kwartalna tylko w pliku za ostatni miesiąc "
            "kwartału (mały podatnik, art. 99 ust. 2 i 3 ustawy o VAT)"
        ),
    )
    jpk_v7k_parser.add_argument("--okres", required=True, metavar="YYYY-MM")
    jpk_v7k_parser.add_argument(
        "--zwrot",
        choices=["rozliczeniowy-25", "vat-25", "rozliczeniowy-180"],
        default=None,
        help=(
            "zwrot nadwyżki z P_53 zamiast przeniesienia (P_62), tylko dla miesiąca będącego ostatnim "
            "miesiącem kwartału: rozliczeniowy-25 (P_56), vat-25 (P_55), rozliczeniowy-180 (P_58)"
        ),
    )
    jpk_v7k_parser.add_argument(
        "--uzasadnienie",
        default=None,
        help="pisemne uzasadnienie korekty (tylko gdy JPK za okres jest już złożony); wymagane przy nadpłacie ponad próg z art. 81 § 2b OP",
    )

    jpk_wyslij_v7k_parser = jpk_sub.add_parser(
        "wyslij-v7k", help="wyślij wygenerowany plik JPK_V7K do e-bramki JPK_VAT"
    )
    jpk_wyslij_v7k_parser.add_argument("--okres", required=True, metavar="YYYY-MM")
    jpk_wyslij_v7k_parser.add_argument("--srodowisko", choices=["test", "prod"], default=None)
    jpk_wyslij_v7k_parser.add_argument(
        "--potwierdzam-srodowisko",
        dest="potwierdzam_srodowisko",
        action="store_true",
        help=(
            "wymagane, gdy jawny --srodowisko odbiega od config.toml "
            "[jpk].srodowisko_domyslne — jawne potwierdzenie, dokąd pójdzie "
            "następna wysyłka JPK (P3, reguła 4)"
        ),
    )
    jpk_wyslij_v7k_parser.add_argument(
        "--tryb-autoryzacji",
        dest="tryb_autoryzacji",
        choices=["dane_autoryzujace"],
        default="dane_autoryzujace",
        help=(
            "dane autoryzujące osoby fizycznej (NIP + imię, nazwisko, data "
            "urodzenia + kwota przychodu z zeznania za rok N-2) — jedyny "
            "tryb bramki e-Dokumenty; spółka dostaje odmowę, bo autoryzuje "
            "się podpisem kwalifikowanym poza programem"
        ),
    )

    jpk_uzgodnij_parser = jpk_sub.add_parser(
        "uzgodnij", help="uzgodnij sumę netto sprzedaży JPK_V7M z kolumną 9 KPIR za okres"
    )
    jpk_uzgodnij_parser.add_argument("--okres", required=True, metavar="YYYY-MM")


    jpk_podglad_parser = jpk_sub.add_parser(
        "podglad",
        help="podgląd JPK_V7M z pliku: nagłówek, deklaracja, ewidencja, kontrola P_ wobec K_",
    )
    jpk_podglad_parser.add_argument("--okres", metavar="YYYY-MM")
    jpk_podglad_parser.add_argument(
        "--plik",
        metavar="SCIEZKA",
        help="plik XML wskazany przez użytkownika, zamiast wygenerowanego za okres",
    )

    jpk_podglad_upo_parser = jpk_sub.add_parser(
        "podglad-upo",
        help="podgląd UPO e-Deklaracji: z wysyłki za okres albo z pliku",
    )
    jpk_podglad_upo_parser.add_argument("--okres", metavar="YYYY-MM")
    jpk_podglad_upo_parser.add_argument(
        "--plik", metavar="SCIEZKA", help="plik UPO wskazany przez użytkownika"
    )
    jpk_podglad_upo_parser.add_argument(
        "--srodowisko",
        choices=["prod", "test"],
        default="prod",
        help="bramka, z której pochodzi UPO: prod (złożenie, domyślnie) albo test "
        "(bez mocy złożenia, z napisem o środowisku)",
    )

    jpk_przenies_upo_parser = jpk_sub.add_parser(
        "przenies-upo",
        help="serwis: przenieś UPO z wysyłki testowej na nazwę z -TEST- (bezpieczne do ponowienia)",
    )

    jpk_zamknij_probe_parser = jpk_sub.add_parser(
        "zamknij-probe",
        help="zamknij nierozstrzygniętą próbę wysyłki jako odrzuconą (po sprawdzeniu w e-Urzędzie)",
    )
    jpk_zamknij_probe_parser.add_argument("--okres", required=True, metavar="YYYY-MM")
    jpk_zamknij_probe_parser.add_argument("--srodowisko", choices=["test", "prod"], required=True)
    jpk_zamknij_probe_parser.add_argument(
        "--potwierdzam-odrzucenie",
        dest="potwierdzam_odrzucenie",
        action="store_true",
        help="wymagane: sprawdziłeś w e-Urzędzie Skarbowym, że deklaracja nie jest zarejestrowana",
    )

    jpk_pkpir_parser = jpk_sub.add_parser(
        "pkpir", help="wygeneruj JPK_PKPiR(3) za rok podatkowy z tabeli kpir_wpis"
    )
    jpk_pkpir_parser.add_argument("--rok", type=int, required=True)
    jpk_pkpir_parser.add_argument(
        "--podglad",
        action="store_true",
        help="tylko wypisz P_1–P_4 na stdout, bez zapisu pliku i bez walidacji XSD",
    )

    jpk_kr_pd_parser = jpk_sub.add_parser(
        "kr-pd",
        help="JPK_KR_PD(1) spółki z o.o. na księgach handlowych: generuj, podglad, potwierdz-zera",
    )
    kr_pd_sub = jpk_kr_pd_parser.add_subparsers(dest="jpk_kr_pd_polecenie", required=True)
    kr_pd_generuj = kr_pd_sub.add_parser("generuj", help="wygeneruj plik za zamknięty okres obrotowy")
    kr_pd_generuj.add_argument("--okres-id", type=int, required=True)
    kr_pd_generuj.add_argument(
        "--nadpisz",
        action="store_true",
        help="nadpisz istniejący plik za okres (zapisywane w dzienniku zdarzeń)",
    )
    kr_pd_podglad = kr_pd_sub.add_parser("podglad", help="podgląd pliku za okres: sumy z pliku wobec zapisów")
    kr_pd_podglad.add_argument("--okres-id", type=int, required=True)
    kr_pd_zera = kr_pd_sub.add_parser(
        "potwierdz-zera", help="potwierdź zero w polach RPD za zamknięty okres (wpis w dzienniku)"
    )
    kr_pd_zera.add_argument("--okres-id", type=int, required=True)
    kr_pd_zera.add_argument("--pola", required=True, metavar="K_1,K_3", help="pola RPD z zerem, po przecinku")
    kr_pd_zakres = kr_pd_sub.add_parser(
        "potwierdz-zakres",
        help="potwierdź zakres spółki, którego program nie wykrywa (załącznik nr 3)",
    )
    kr_pd_zakres.add_argument("--okres-id", type=int, required=True)
    kr_pd_zakres.add_argument(
        "--zakresy", required=True, metavar="zalacznik_3", help="zakresy do potwierdzenia, po przecinku"
    )

    pomoc_jpk_st = (
        "wygeneruj JPK_ST(1): ewidencję środków trwałych i WNiP za rok podatkowy. "
        "Za 2026–2028 obowiązku nie ma (art. 24a ust. 1e ustawy o PIT, DU/2026/1695 § 1 pkt 2); "
        "plik można wygenerować dobrowolnie"
    )
    jpk_st_parser = jpk_sub.add_parser("st", help=pomoc_jpk_st, description=pomoc_jpk_st)
    jpk_st_parser.add_argument("--rok", type=int, required=True)
    jpk_st_parser.add_argument(
        "--podglad",
        action="store_true",
        help="tylko wypisz pozycje ewidencji na stdout, bez zapisu pliku i bez walidacji XSD",
    )

    # --- podatki lokalne (decyzje i deklaracje z ratami, wpisuje człowiek) ---
    podatki_lokalne_parser = subparsers.add_parser(
        "podatki-lokalne",
        help="decyzje i deklaracje podatku od nieruchomości i od środków transportowych z ratami",
    )
    podatki_lokalne_sub = podatki_lokalne_parser.add_subparsers(
        dest="podatki_lokalne_polecenie", required=True
    )
    pl_zapisz = podatki_lokalne_sub.add_parser(
        "zapisz", help="wpisz decyzję albo deklarację za rok; korekta zastępuje poprzedni wpis"
    )
    pl_zapisz.add_argument("--rok", type=int, required=True)
    pl_zapisz.add_argument(
        "--podatek", required=True, help="nieruchomosci albo srodki_transportowe"
    )
    pl_zapisz.add_argument("--dokument", required=True, help="decyzja albo deklaracja")
    pl_zapisz.add_argument(
        "--rata",
        action="append",
        required=True,
        metavar="RRRR-MM-DD;KWOTA",
        help="rata: termin i kwota po średniku, np. 15.05.2027;1234,56; powtórz dla każdej raty",
    )
    pl_stan = podatki_lokalne_sub.add_parser("stan", help="pokaż decyzje i raty za rok")
    pl_stan.add_argument("--rok", type=int, required=True)

    # --- czynności cywilnoprawne JDG i spółki cywilnej (PCC z zakupu i pożyczki, wpisuje człowiek) ---
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci

    czynnosci_parser = subparsers.add_parser(
        "czynnosci-cywilnoprawne",
        help="zakup rzeczy ruchomych od osoby prywatnej i pożyczka przez JDG albo spółkę cywilną: PCC i termin 14 dni",
    )
    czynnosci_sub = czynnosci_parser.add_subparsers(dest="czynnosci_polecenie", required=True)
    cz_zapisz = czynnosci_sub.add_parser(
        "zapisz", help="wpisz czynność; program liczy PCC z reguł na dzień czynności"
    )
    cz_zapisz.add_argument(
        "--rodzaj",
        required=True,
        help="zakup_od_osoby_prywatnej, pozyczka_zaciagnieta albo pozyczka_udzielona",
    )
    cz_zapisz.add_argument("--data", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD")
    cz_zapisz.add_argument(
        "--wartosc", required=True, metavar="KWOTA", help="wartość czynności w złotych, np. 3500,00"
    )
    cz_zapisz.add_argument(
        "--pozyczkodawca",
        choices=tuple(uslugi_czynnosci.POZYCZKODAWCY),
        default=None,
        help="tylko pożyczka zaciągnięta: inny albo i_grupa (osoba niebędąca wspólnikiem; i_grupa program odmawia), wspolnik (tylko spółka cywilna: zmiana umowy spółki, 0,5 %% od całej kwoty; w JDG program odmawia)",
    )
    czynnosci_sub.add_parser("lista", help="pokaż wpisane czynności z podatkiem")

    # --- plik (wynikowe pliki czekające na zapis po wpisie w dzienniku) ---
    plik_parser = subparsers.add_parser(
        "plik",
        help="pliki wynikowe, których zapis na dysk nie wyszedł po wpisie w dzienniku",
    )
    plik_sub = plik_parser.add_subparsers(dest="plik_polecenie")
    plik_sub.add_parser(
        "ponow", help="ponów zapis plików czekających w bazie (wpis w dzienniku już jest)"
    )

    # --- bank ---
    bank_parser = subparsers.add_parser(
        "bank", help="import wyciągów bankowych i rozrachunki"
    )
    bank_sub = bank_parser.add_subparsers(dest="bank_polecenie")

    bank_mt940_parser = bank_sub.add_parser(
        "import-mt940", help="zaimportuj wyciąg w formacie MT940 (idempotentnie)"
    )
    bank_mt940_parser.add_argument("plik", help="ścieżka do pliku wyciągu (.sta/.mt940)")

    bank_csv_parser = bank_sub.add_parser(
        "import-csv", help="zaimportuj wyciąg w formacie CSV (idempotentnie)"
    )
    bank_csv_parser.add_argument("plik", help="ścieżka do pliku wyciągu (.csv)")
    bank_csv_parser.add_argument(
        "--rachunek",
        default=None,
        metavar="IBAN",
        help=(
            "rachunek własny — wymagany, gdy eksport z bankowości nie ma kolumny "
            "z numerem rachunku (MT940 bierze go z pola :25: i tej opcji nie potrzebuje)"
        ),
    )

    bank_sub.add_parser(
        "dopasuj",
        help="zaproponuj dopasowanie płatności do faktur; niepewne zostają do ręcznego przejrzenia",
    )

    bank_rozstrzygnij_parser = bank_sub.add_parser(
        "rozstrzygnij",
        help="rozstrzygnij JEDNĄ niepewną pozycję z „bank dopasuj” — dopasowanie ręczne albo brak dopasowania",
    )
    bank_rozstrzygnij_parser.add_argument(
        "--pozycja", type=int, required=True, metavar="ID", help="id pozycji wyciągu (z „bank dopasuj”)"
    )
    bank_rozstrzygnij_grupa = bank_rozstrzygnij_parser.add_mutually_exclusive_group(required=True)
    bank_rozstrzygnij_grupa.add_argument(
        "--faktura-sprzedaz", dest="faktura_sprzedaz", type=int, default=None, metavar="ID"
    )
    bank_rozstrzygnij_grupa.add_argument(
        "--faktura-zakup", dest="faktura_zakup", type=int, default=None, metavar="ID"
    )
    bank_rozstrzygnij_grupa.add_argument(
        "--brak-dopasowania",
        dest="brak_dopasowania",
        action="store_true",
        help="żaden kandydat nie pasuje — zapisz rozstrzygnięcie, żeby pozycja nie wracała do przejrzenia",
    )
    bank_rozstrzygnij_parser.add_argument(
        "--kurs",
        default=None,
        metavar="KURS",
        help=(
            "kurs NBP z ostatniego dnia roboczego przed zapłatą; tylko przy rachunku w walucie faktury "
            "(art. 24c ust. 4 ustawy o PIT), przy zapłacie w złotych kurs wynika z kwoty"
        ),
    )
    bank_rozstrzygnij_parser.add_argument(
        "--kwota-waluty",
        default=None,
        metavar="KWOTA",
        help=(
            "przy rachunku w złotych za fakturę w walucie obcej: ile w walucie faktury pokrywa przelew "
            "(cała kwota faktury, gdy przelew ją zamyka); bez wartości domyślnej"
        ),
    )
    bank_rozstrzygnij_parser.add_argument(
        "--mpp",
        default=None,
        choices=("tak", "nie"),
        help=(
            "czy zapłacono w mechanizmie podzielonej płatności; wymagane przy fakturze zakupu z P_18A = 1 "
            "i kwotą powyżej progu, chyba że opis wyciągu niesie podpole /VAT/; bez wartości domyślnej"
        ),
    )

    bank_sub.add_parser("eksportuj", help="zregeneruj dane/eksport/wyciagi-{rok}.csv")

    bank_rozrachunki_parser = bank_sub.add_parser(
        "rozrachunki", help="raport: faktury nieopłacone po terminie i wpłaty bez faktury"
    )
    bank_rozrachunki_parser.add_argument(
        "--dzien", default=None, metavar="YYYY-MM-DD", help="dzień kontrolny, domyślnie dziś"
    )

    bank_rachunek_parser = bank_sub.add_parser(
        "rachunek", help="kartoteka rachunków bankowych własnych/kontrahentów (ekran 20)"
    )
    bank_rachunek_sub = bank_rachunek_parser.add_subparsers(dest="rachunek_polecenie")

    bank_rachunek_dodaj_parser = bank_rachunek_sub.add_parser(
        "dodaj", help="dopisz własny rachunek bankowy do kartoteki"
    )
    bank_rachunek_dodaj_parser.add_argument("--nazwa", required=True, help="nazwa właściciela")
    bank_rachunek_dodaj_parser.add_argument("--iban", required=True)
    bank_rachunek_dodaj_parser.add_argument(
        "--bank", default=None, dest="bank", help="nazwa banku (opcjonalnie)"
    )
    bank_rachunek_dodaj_parser.add_argument("--waluta", default="PLN")
    bank_rachunek_dodaj_parser.add_argument(
        "--domyslny", action="store_true", help="ustaw od razu jako rachunek domyślny"
    )

    bank_rachunek_ustaw_domyslny_parser = bank_rachunek_sub.add_parser(
        "ustaw-domyslny", help="przełącz rachunek domyślny (wśród własnych, aktywnych)"
    )
    bank_rachunek_ustaw_domyslny_parser.add_argument(
        "--id", type=int, required=True, help="numer rachunku w kartotece"
    )

    bank_rachunek_ustaw_walute_parser = bank_rachunek_sub.add_parser(
        "ustaw-walute",
        help="ustaw walutę rachunku, który jej nie ma (wyciąg jej nie podaje); znanej nie zmienia",
    )
    bank_rachunek_ustaw_walute_parser.add_argument(
        "--id", type=int, required=True, help="numer rachunku w kartotece"
    )
    bank_rachunek_ustaw_walute_parser.add_argument(
        "--waluta", required=True, help="kod ISO 4217 wielkimi literami, np. PLN albo EUR"
    )

    bank_rachunek_lista_parser = bank_rachunek_sub.add_parser(
        "lista", help="wypisz kartotekę rachunków bankowych"
    )
    bank_rachunek_lista_parser.add_argument(
        "--wlasciciel-typ",
        dest="wlasciciel_typ",
        choices=["wlasny", "kontrahent"],
        default=None,
        help="ogranicz do rachunków własnych albo kontrahentów (domyślnie wszystkie)",
    )

    bank_rachunek_dezaktywuj_parser = bank_rachunek_sub.add_parser(
        "dezaktywuj", help="wycofaj rachunek z użycia (bez usuwania z kartoteki)"
    )
    bank_rachunek_dezaktywuj_parser.add_argument(
        "--id", type=int, required=True, help="numer rachunku w kartotece"
    )
    bank_rachunek_dezaktywuj_parser.add_argument(
        "--powod", required=True, help="powód wycofania rachunku z użycia"
    )

    bank_propozycje_parser = bank_sub.add_parser(
        "propozycje",
        help="propozycje wpisów dla pozycji wyciągu bez faktury (mikrorachunek, rachunek ZUS, reguły tytułów)",
    )
    bank_propozycje_sub = bank_propozycje_parser.add_subparsers(dest="propozycje_polecenie")

    bank_propozycje_lista_parser = bank_propozycje_sub.add_parser(
        "lista", help="wypisz aktualne propozycje wpisów"
    )
    bank_propozycje_lista_parser.add_argument(
        "--okres", default=None, metavar="RRRR-MM", help="tylko pozycje z miesiąca daty waluty"
    )

    bank_propozycje_zatwierdz_parser = bank_propozycje_sub.add_parser(
        "zatwierdz",
        help="zatwierdź propozycję: wpłata (podatek albo składka zdrowotna) albo klasyfikacja prowizji",
    )
    bank_propozycje_zatwierdz_parser.add_argument(
        "--pozycja", type=int, required=True, help="id pozycji wyciągu"
    )
    bank_propozycje_zatwierdz_parser.add_argument(
        "--okres",
        default=None,
        metavar="RRRR-MM",
        help="korekta okresu wpłaty, gdy tytuł go nie podaje",
    )
    bank_propozycje_zatwierdz_parser.add_argument(
        "--rodzaj",
        default=None,
        choices=["zaliczka_pit", "vat", "zaliczka_cit", "zaliczka_ryczaltu", "skladka_zdrowotna"],
        help="korekta rodzaju wpłaty, gdy tytuł go nie podaje jednoznacznie",
    )
    bank_propozycje_zatwierdz_parser.add_argument(
        "--data",
        default=None,
        metavar="YYYY-MM-DD",
        help="korekta daty wpłaty (domyślnie data waluty pozycji)",
    )

    bank_propozycje_zatwierdz_parser.add_argument(
        "--kwota-zdrowotnej",
        default=None,
        metavar="KWOTA",
        help="wymagana przy przelewie na rachunek składkowy ZUS: składka zdrowotna z tego przelewu (bez wartości domyślnej)",
    )

    bank_propozycje_odrzuc_parser = bank_propozycje_sub.add_parser(
        "odrzuc", help="odrzuć propozycję — pozycja znika z listy, a cofnąć można ją przez „propozycje cofnij”"
    )
    bank_propozycje_odrzuc_parser.add_argument(
        "--pozycja", type=int, required=True, help="id pozycji wyciągu"
    )

    bank_propozycje_cofnij_parser = bank_propozycje_sub.add_parser(
        "cofnij",
        help=(
            "cofnij rozstrzygniętą propozycję: wpłata utworzona przez zatwierdzenie znika, "
            "dowiązana zostaje odpięta; pozycja wraca do nierozliczonych"
        ),
    )
    bank_propozycje_cofnij_parser.add_argument(
        "--pozycja", type=int, required=True, help="id pozycji wyciągu"
    )

    bank_propozycje_decyzje_parser = bank_propozycje_sub.add_parser(
        "decyzje", help="wypisz rozstrzygnięte propozycje (numer pozycji do „propozycje cofnij”)"
    )
    bank_propozycje_decyzje_parser.add_argument(
        "--okres", default=None, metavar="RRRR-MM", help="tylko pozycje z miesiąca daty waluty"
    )

    bank_regula_parser = bank_sub.add_parser(
        "regula", help="reguły tytułów dla pozycji wyciągu bez faktury"
    )
    bank_regula_sub = bank_regula_parser.add_subparsers(dest="regula_polecenie")

    bank_regula_sub.add_parser("lista", help="wypisz reguły tytułów")

    bank_regula_dodaj_parser = bank_regula_sub.add_parser(
        "dodaj", help="dodaj regułę tytułu (znormalizowany fragment tytułu → rodzaj propozycji)"
    )
    bank_regula_dodaj_parser.add_argument(
        "--wzorzec", required=True, help="fragment tytułu przelewu (bez rozróżniania wielkości liter)"
    )
    bank_regula_dodaj_parser.add_argument(
        "--rodzaj",
        required=True,
        choices=["podatek", "zus", "prowizja"],
        help="rodzaj propozycji, jaki z tytułu wynika",
    )
    bank_regula_dodaj_parser.add_argument(
        "--etykieta", default="", help="nazwa reguły dla właściciela (domyślnie sam wzorzec)"
    )

    bank_regula_usun_parser = bank_regula_sub.add_parser("usun", help="usuń regułę tytułu")
    bank_regula_usun_parser.add_argument("--id", type=int, required=True, help="numer reguły")

    bank_salda_parser = bank_sub.add_parser(
        "salda",
        help="wyciągi z saldami i rozjazdy łańcucha: otwarcie wyciągu = zamknięcie poprzednika tego rachunku",
    )
    bank_salda_sub = bank_salda_parser.add_subparsers(dest="salda_polecenie")
    bank_salda_rozstrzygnij_parser = bank_salda_sub.add_parser(
        "rozstrzygnij",
        help="rozstrzygnij rozjazd sald wyciągu (np. po poprawce banku): decyzja użytkownika, pozycje nie są przepinane",
    )
    bank_salda_rozstrzygnij_parser.add_argument(
        "--wyciag", type=int, required=True, metavar="ID", help="id wyciągu z rozjazdem (z „bank salda”)"
    )
    bank_salda_rozstrzygnij_parser.add_argument(
        "--uzasadnienie",
        required=True,
        help="dlaczego salda się różnią i co z tym zrobiono — trafia do dziennika zdarzeń",
    )

    # --- prognoza ---
    prognoza_parser = subparsers.add_parser(
        "prognoza", help="prognoza gotówki na 30 i 90 dni"
    )
    prognoza_sub = prognoza_parser.add_subparsers(dest="prognoza_polecenie")

    prognoza_gotowki_parser = prognoza_sub.add_parser(
        "gotowki",
        help=(
            "saldo z wyciągów, wpływy z nieopłaconych faktur sprzedaży, "
            "wydatki z faktur zakupu i z wpłat podatków oraz ZUS z terminarza"
        ),
    )
    prognoza_gotowki_parser.add_argument(
        "--na-dzien",
        default=None,
        dest="na_dzien",
        metavar="YYYY-MM-DD",
        help="dzień prognozy; domyślnie dzisiaj",
    )

    # --- rejestr VAT ---
    rejestr_vat_parser = subparsers.add_parser(
        "rejestr-vat", help="eksport audytowy rejestru VAT sprzedaży i zakupu"
    )
    rejestr_vat_sub = rejestr_vat_parser.add_subparsers(dest="rejestr_vat_polecenie")

    rejestr_vat_sub.add_parser(
        "eksportuj-sprzedaz", help="zregeneruj dane/eksport/rejestr-vat-sprzedaz-{rok}.csv"
    )
    rejestr_vat_sub.add_parser(
        "eksportuj-zakup", help="zregeneruj dane/eksport/rejestr-vat-zakup-{rok}.csv"
    )
    raport_kasy_parser = rejestr_vat_sub.add_parser(
        "raport-kasy",
        help="raport dobowy z kasy rejestrującej (RO): wpisujesz sumę brutto z raportu i stawkę VAT",
    )
    raport_kasy_parser.add_argument(
        "--data", required=True, metavar="YYYY-MM-DD", help="dzień, którego dotyczy raport kasy"
    )
    raport_kasy_parser.add_argument(
        "--brutto", required=True, metavar="KWOTA", help="suma brutto z raportu kasy dla tej stawki (z VAT)"
    )
    raport_kasy_parser.add_argument(
        "--stawka", required=True, choices=["23", "8", "5"], help="stawka VAT sprzedaży w raporcie"
    )
    raport_kasy_parser.add_argument(
        "--potwierdzam-druga-kase",
        action="store_true",
        help="to druga kasa z tą samą datą, stawką i kwotą; bez tej flagi taki raport to odmowa jako powtórka",
    )
    raport_kasy_usun_parser = rejestr_vat_sub.add_parser(
        "raport-kasy-usun",
        help="usuwa błędny raport kasy (RO) po numerze; ślad w dzienniku, zamknięty miesiąc odmawia",
    )
    raport_kasy_usun_parser.add_argument(
        "numer", metavar="RO/RRRR/NNNN", help="numer raportu z rejestru VAT, np. RO/2026/0003"
    )
    wewnetrzny_parser = rejestr_vat_sub.add_parser(
        "dokument-wewnetrzny",
        help="dowód WEW dla nieodpłatnego przekazania, użycia albo świadczenia (VAT należny bez faktury)",
    )
    wewnetrzny_parser.add_argument(
        "--rodzaj",
        required=True,
        choices=["przekazanie", "prezent", "uzycie", "usluga"],
        help="przekazanie: towar na cele osobiste (art. 7 ust. 2); prezent: towar na cele działalności "
        "(art. 7 ust. 3-4); uzycie: towar z firmy na cele inne niż działalność (art. 8 ust. 2 pkt 1); "
        "usluga: nieodpłatna usługa (art. 8 ust. 2 pkt 2)",
    )
    wewnetrzny_parser.add_argument(
        "--data", required=True, metavar="YYYY-MM-DD", help="dzień przekazania, użycia albo świadczenia"
    )
    wewnetrzny_parser.add_argument(
        "--odbiorca", required=True, help="kto dostał nieodpłatnie (imię i nazwisko albo nazwa)"
    )
    wewnetrzny_parser.add_argument(
        "--wartosc",
        required=True,
        metavar="KWOTA",
        help="cena nabycia towaru albo koszt świadczenia, bez VAT, za całą pozycję w złotych",
    )
    wewnetrzny_parser.add_argument(
        "--stawka", required=True, choices=["23", "8", "5"], help="stawka VAT towaru albo usługi"
    )
    wewnetrzny_parser.add_argument(
        "--ilosc", default=None, metavar="N", help="tylko prezent: liczba sztuk w pozycji"
    )
    wewnetrzny_parser.add_argument(
        "--odliczenie",
        choices=["tak", "nie", "czesciowe"],
        default=None,
        help="czy przysługiwało pełne prawo do odliczenia VAT z nabycia (czesciowe odmawia); wymagane poza usługą",
    )
    wewnetrzny_parser.add_argument(
        "--ewidencja",
        choices=["tak", "nie"],
        default=None,
        help="tylko prezent: tak, gdy prowadzisz ewidencję pozwalającą ustalić, komu go dano",
    )

    anuluj_wewnetrzny_parser = rejestr_vat_sub.add_parser(
        "dokument-wewnetrzny-anuluj",
        help="anuluje dokument WEW: zostaje z numerem, ale nie wchodzi do JPK ani do sumy prezentów",
    )
    anuluj_wewnetrzny_parser.add_argument(
        "--numer", dest="dowod", required=True, metavar="WEW/RRRR/NNNN",
        help="numer dokumentu z komunikatu dokument-wewnetrzny, np. WEW/2026/0001",
    )
    anuluj_wewnetrzny_parser.add_argument("--powod", required=True, help="dlaczego dokument jest błędny")

    nabycie_wnt_parser = rejestr_vat_sub.add_parser(
        "nabycie-wnt",
        help="WNT: faktura dostawcy z UE (K_23/K_24, K_42/K_43, VAT-UE grupa 2)",
    )
    nabycie_wnt_parser.add_argument("--dowod", required=True, help="numer faktury dostawcy")
    nabycie_wnt_parser.add_argument("--dostawca", required=True, help="nazwa dostawcy")
    nabycie_wnt_parser.add_argument("--kraj", required=True, help="kod ISO kraju dostawcy, np. DE")
    nabycie_wnt_parser.add_argument(
        "--nr-vat", required=True, help="numer VAT UE dostawcy z prefiksem, np. DE123456789"
    )
    nabycie_wnt_parser.add_argument("--data-dostawy", required=True, metavar="RRRR-MM-DD")
    nabycie_wnt_parser.add_argument("--data-wystawienia", required=True, metavar="RRRR-MM-DD")
    nabycie_wnt_parser.add_argument("--waluta", required=True, help="kod ISO waluty faktury, np. EUR")
    nabycie_wnt_parser.add_argument("--kwota", required=True, help="netto w walucie faktury")
    nabycie_wnt_parser.add_argument("--stawka", required=True, choices=["23", "8", "5"])
    nabycie_wnt_parser.add_argument(
        "--odliczenie",
        required=True,
        choices=["pelne", "pojazd-50", "proporcja-art90", "brak"],
        help="prawo do odliczenia VAT: pelne; pojazd-50 (połowa VAT, art. 86a); "
        "proporcja-art90 (współczynnik z obrotu roku poprzedniego, art. 90); brak (art. 88)",
    )
    nabycie_wnt_parser.add_argument(
        "--kurs", default=None, help="kurs średni NBP z dnia poprzedzającego obowiązek (poza PLN)"
    )
    nabycie_wnt_parser.add_argument("--tabela", default=None, help="numer tabeli A, np. 173/A/NBP/2026")
    nabycie_import_parser = rejestr_vat_sub.add_parser(
        "nabycie-import",
        help="import towarów rozliczany w deklaracji (art. 33a): K_25/K_26, K_42/K_43",
    )
    nabycie_import_parser.add_argument("--dowod", required=True, help="numer zgłoszenia celnego")
    nabycie_import_parser.add_argument("--dostawca", required=True, help="nazwa dostawcy spoza UE")
    nabycie_import_parser.add_argument("--data-dopuszczenia", required=True, metavar="RRRR-MM-DD")
    nabycie_import_parser.add_argument("--waluta", required=True, help="kod ISO waluty, np. PLN albo USD")
    nabycie_import_parser.add_argument("--kwota", required=True, help="podstawa z dokumentu celnego")
    nabycie_import_parser.add_argument("--stawka", required=True, choices=["23", "8", "5"])
    nabycie_import_parser.add_argument(
        "--odliczenie",
        required=True,
        choices=["pelne", "pojazd-50", "proporcja-art90", "brak"],
        help="prawo do odliczenia VAT: pelne; pojazd-50 (połowa VAT, art. 86a); "
        "proporcja-art90 (współczynnik z obrotu roku poprzedniego, art. 90); brak (art. 88)",
    )
    nabycie_import_parser.add_argument("--kurs", default=None, help="kurs NBP (poza PLN)")
    nabycie_import_parser.add_argument("--tabela", default=None, help="numer tabeli A, np. 173/A/NBP/2026")
    nabycie_odliczenie_parser = rejestr_vat_sub.add_parser(
        "nabycie-odliczenie",
        help="prawo do odliczenia dla nabycia z UE zapisanego bez niego: bez tego JPK za jego okres odmawia",
    )
    nabycie_odliczenie_parser.add_argument(
        "--id", required=True, type=int, metavar="ID", help="id nabycia z komunikatu odmowy"
    )
    nabycie_odliczenie_parser.add_argument(
        "--odliczenie",
        required=True,
        choices=["pelne", "pojazd-50", "proporcja-art90", "brak"],
        help="prawo do odliczenia VAT (jak przy nabycie-wnt)",
    )
    import_uslug_odliczenie_parser = rejestr_vat_sub.add_parser(
        "import-uslug-odliczenie",
        help="prawo do odliczenia importu usług z faktury spoza KSeF zapisanej bez niego: bez tego JPK za jej okres odmawia",
    )
    import_uslug_odliczenie_parser.add_argument(
        "--faktura", required=True, type=int, metavar="ID", help="id faktury zakupu z komunikatu odmowy"
    )
    import_uslug_odliczenie_parser.add_argument(
        "--odliczenie",
        required=True,
        choices=["pelne", "pojazd-50", "proporcja-art90", "brak"],
        help="prawo do odliczenia VAT (jak przy zakup-zagraniczny)",
    )
    import_uslug_odliczenie_parser.add_argument(
        "--rodzaj",
        choices=["poprawa-bledu", "zmiana-przeznaczenia"],
        default=None,
        help="tylko gdy zmiana jest w innym miesiącu niż import: poprawa błędu (rejestr i KPiR w miesiącu "
        "importu) albo zmiana przeznaczenia (art. 91, program jej nie obsługuje i odmawia)",
    )
    import_uslug_odliczenie_parser.add_argument(
        "--vat-zaksiegowany",
        default=None,
        metavar="KWOTA",
        help="VAT nieodliczony, który przy księgowaniu wszedł do kosztu KPiR (0 albo kwota do VAT importu); "
        "podaj tylko wtedy, gdy polecenie o to poprosi",
    )
    dowod_wdt_parser = rejestr_vat_sub.add_parser(
        "dowod-wdt",
        help="dowód wywozu dla faktury WDT albo eksportu: stawka 0 %% w deklaracji tylko z dowodem do terminu",
    )
    dowod_wdt_parser.add_argument(
        "--faktura", required=True, type=int, metavar="ID", help="id faktury sprzedaży"
    )
    dowod_wdt_parser.add_argument("--rodzaj", required=True, choices=["WDT", "EKS"])
    dowod_wdt_parser.add_argument("--data-otrzymania", required=True, metavar="RRRR-MM-DD")
    dowod_wdt_parser.add_argument("--dokument", required=True, help="np. numer CMR, MRN, potwierdzenie")
    stawka_krajowa_parser = rejestr_vat_sub.add_parser(
        "stawka-krajowa",
        help="stawka krajowa dla dostawy WDT albo eksportu wykazanej ze stawką krajową",
    )
    stawka_krajowa_parser.add_argument(
        "--faktura", required=True, type=int, metavar="ID", help="id faktury sprzedaży"
    )
    # Bez obu opcji polecenie tylko pokazuje pozycje faktury (id, nazwa, netto), zapisu nie ma.
    stawka_grupa = stawka_krajowa_parser.add_mutually_exclusive_group(required=False)
    stawka_grupa.add_argument(
        "--stawka", choices=["23", "8", "5"], help="ta sama stawka dla każdej pozycji 0 WDT albo 0 EX faktury"
    )
    stawka_grupa.add_argument(
        "--pozycja",
        action="append",
        metavar="ID=STAWKA",
        help="stawka jednej pozycji 0 WDT albo 0 EX, np. 12=23; powtórz dla każdej pozycji faktury",
    )

    # --- kontrahenci ---
    kontrahenci_parser = subparsers.add_parser("kontrahenci", help="weryfikacja kontrahentów")
    kontrahenci_sub = kontrahenci_parser.add_subparsers(dest="kontrahenci_polecenie")

    sprawdz_parser = kontrahenci_sub.add_parser("sprawdz", help="sprawdź NIP na białej liście VAT (wykazpodatnikowvat.mf.gov.pl)")
    sprawdz_parser.add_argument("nip")
    sprawdz_parser.add_argument("--data", default=None, metavar="YYYY-MM-DD", help="domyślnie dziś")

    rachunek_parser = kontrahenci_sub.add_parser(
        "sprawdz-rachunek",
        help="sprawdź rachunek dostawcy w wykazie MF (wymagane przy zapłacie powyżej 15 000 zł)",
    )
    rachunek_parser.add_argument("--nip", required=True, help="NIP dostawcy z faktury")
    rachunek_parser.add_argument("--rachunek", required=True, metavar="NRB", help="numer rachunku z faktury")
    rachunek_parser.add_argument(
        "--data",
        default=None,
        metavar="YYYY-MM-DD",
        help="dzień zlecenia przelewu — wykaz jest wiążący na TEN dzień (domyślnie dziś)",
    )
    rachunek_parser.add_argument(
        "--faktura", type=int, default=None, metavar="ID", help="id faktury zakupu, której dotyczy zapłata"
    )
    rachunek_parser.add_argument(
        "--kwota", default=None, help="kwota zapłaty — zapisywana razem z dowodem sprawdzenia"
    )

    kontrahenci_dodaj_parser = kontrahenci_sub.add_parser(
        "dodaj",
        help=(
            "zapisz kontrahenta ręcznie (dla podmiotów bez adresu na białej "
            "liście); dane trafiają tam samo, gdzie wynik `kontrahenci sprawdz`"
        ),
    )
    kontrahenci_dodaj_parser.add_argument("--nip", required=True, help="NIP kontrahenta")
    kontrahenci_dodaj_parser.add_argument(
        "--nazwa", required=True, help="nazwa (idzie do K_5B JPK_PKPiR)"
    )
    kontrahenci_dodaj_parser.add_argument(
        "--adres", required=True, help="adres, jedna linia albo dwie po znaku nowej linii"
    )

    kontrahenci_sub.add_parser("lista", help="kontrahenci w kartotece, po NIP-ie")

    kontrahenci_do_zaplaty_parser = kontrahenci_sub.add_parser(
        "do-zaplaty",
        help="faktury zakupu powyżej 15 000 zł bez potwierdzonego rachunku w wykazie MF",
    )
    kontrahenci_do_zaplaty_parser.add_argument(
        "--data",
        default=None,
        metavar="RRRR-MM-DD",
        help="dzień planowanej zapłaty (domyślnie dziś); od 1.01.2027 r. komunikat MPP podaje numer KSeF",
    )

    zaw_nr_parser = kontrahenci_sub.add_parser(
        "zaw-nr",
        help="zapisz złożenie zawiadomienia ZAW-NR (art. 117ba § 3 pkt 2 Ordynacji) dla rachunku",
    )
    zaw_nr_parser.add_argument("--nip", required=True, help="NIP dostawcy, do którego zapłacono")
    zaw_nr_parser.add_argument("--rachunek", required=True, metavar="NRB", help="rachunek, na który zapłacono")
    zaw_nr_parser.add_argument(
        "--data",
        default=None,
        metavar="YYYY-MM-DD",
        help="dzień złożenia zawiadomienia (domyślnie dziś)",
    )

    zaplata_parser = kontrahenci_sub.add_parser(
        "zaplata-bez-rachunku",
        help="zapisz zapłatę faktury zakupu bez rachunku płatniczego (gotówką), wyklucza koszt",
    )
    zaplata_parser.add_argument("--faktura", type=int, required=True, metavar="ID", help="id faktury zakupu")
    zaplata_parser.add_argument("--kwota", required=True, help="kwota zapłaty, dodatnia")
    zaplata_parser.add_argument(
        "--data",
        default=None,
        metavar="YYYY-MM-DD",
        help="dzień zapłaty (domyślnie dziś)",
    )

    # --- kursy NBP (api.nbp.pl, wyłącznie na polecenie) ---
    kurs_parser = subparsers.add_parser(
        "kurs", help="kursy średnie NBP do przepisania do faktur walutowych"
    )
    kurs_sub = kurs_parser.add_subparsers(dest="kurs_polecenie")
    uzupelnij_parser = kurs_sub.add_parser(
        "uzupelnij",
        help="uzupełnij kurs NBP faktury zakupu, którego odbiór z KSeF nie pobrał (NBP nie odpowiedział)",
    )
    uzupelnij_parser.add_argument("--faktura", type=int, required=True, metavar="ID", help="id faktury zakupu")
    uzupelnij_parser.add_argument(
        "--z-nbp",
        action="store_true",
        help="pobierz kurs z NBP z ostatniego dnia roboczego przed wystawieniem faktury",
    )
    uzupelnij_parser.add_argument("--kurs", default=None, metavar="KURS", help="kurs wpisany z tab NBP, np. 4,3100")
    uzupelnij_parser.add_argument(
        "--tabela", default=None, metavar="TABELA", help="numer tabeli NBP, np. 173/A/NBP/2026"
    )
    nbp_parser = kurs_sub.add_parser(
        "nbp",
        help="kurs tabeli A z ostatniego dnia roboczego poprzedzającego podany dzień "
        "(art. 31a ust. 1 ustawy o VAT; ten sam kurs dla kosztu w KPiR — "
        "art. 11a ust. 2 ustawy o PIT); propozycja do zatwierdzenia, niczego nie wpisuje",
    )
    nbp_parser.add_argument("waluta", help="kod waluty ISO, np. EUR")
    nbp_parser.add_argument(
        "--data",
        default=None,
        metavar="YYYY-MM-DD",
        help="dzień powstania obowiązku podatkowego (import usług: dzień zapłaty = "
        "dzień wystawienia faktury, art. 31a ust. 1 ustawy o VAT; faktura wystawiona "
        "przed obowiązkiem: dzień wystawienia, art. 31a ust. 2); domyślnie dziś — "
        "tylko dla bieżącego kursu",
    )

    gus_parser = kontrahenci_sub.add_parser(
        "sprawdz-gus",
        help="sprawdź NIP w REGON (GUS BIR1): nazwa, adres, REGON; domyślnie środowisko testowe",
    )
    gus_parser.add_argument("nip")
    gus_parser.add_argument(
        "--srodowisko",
        default="test",
        choices=["test", "prod"],
        help="test: dane testowe, tylko wyświetlane, bez zapisu do cache; prod: klucz użytkownika z sekretów, zapis do cache (domyślnie test)",
    )

    vies_parser = kontrahenci_sub.add_parser(
        "sprawdz-vies",
        help="sprawdź numer VAT UE w VIES (potwierdzenie dla art. 42 ust. 1 pkt 1 ustawy o VAT)",
    )
    vies_parser.add_argument("kod_vat", help="np. PL1234567890 albo DE123456789; same cyfry = PL")

    # --- pozycje (kartoteka pozycji faktur sprzedaży) ---
    pozycje_parser = subparsers.add_parser(
        "pozycje",
        help="kartoteka pozycji faktur sprzedaży: nazwa, jednostka, cena netto, stawka VAT",
    )
    pozycje_sub = pozycje_parser.add_subparsers(dest="pozycje_polecenie")

    pozycje_dodaj_parser = pozycje_sub.add_parser(
        "dodaj",
        help="dopisz definicję pozycji do kartoteki; przy użyciu na fakturze cena bierze się z tej definicji",
    )
    pozycje_dodaj_parser.add_argument("--nazwa", required=True, help="nazwa pozycji (P_7)")
    pozycje_dodaj_parser.add_argument("--jm", required=True, help="jednostka miary (P_8A), np. szt, godz")
    pozycje_dodaj_parser.add_argument("--cena", required=True, metavar="KWOTA", help="cena netto jednostki")
    pozycje_dodaj_parser.add_argument(
        "--stawka", required=True, metavar="STAWKA", help="kod stawki VAT: 23, 8, 5, 0 albo zw"
    )
    pozycje_dodaj_parser.add_argument(
        "--zalacznik-15",
        action="store_true",
        help=(
            "towar/usługa należy do załącznika nr 15 ustawy o VAT "
            "(obowiązkowy MPP powyżej 15 000 zł brutto faktury)"
        ),
    )

    pozycje_lista_parser = pozycje_sub.add_parser("lista", help="definicje pozycji, od najnowszych")
    pozycje_lista_parser.add_argument("--aktywne", action="store_true", help="tylko aktywne")

    pozycje_cena_parser = pozycje_sub.add_parser(
        "cena", help="zmień cenę netto definicji; zmiana nie dotyka faktur już wystawionych"
    )
    pozycje_cena_parser.add_argument("--id", type=int, required=True, metavar="NR")
    pozycje_cena_parser.add_argument("--cena", required=True, metavar="KWOTA")

    pozycje_dezaktywuj_parser = pozycje_sub.add_parser(
        "dezaktywuj", help="wycofaj definicję z użycia (na nowych fakturach odmowa użycia)"
    )
    pozycje_dezaktywuj_parser.add_argument("--id", type=int, required=True, metavar="NR")

    pozycje_aktywuj_parser = pozycje_sub.add_parser("aktywuj", help="wróć definicją do użycia")
    pozycje_aktywuj_parser.add_argument("--id", type=int, required=True, metavar="NR")

    # --- VAT-UE i VAT-UEK (handler: _polecenie_vat_ue) ---
    vat_ue_parser = subparsers.add_parser(
        "vat-ue",
        help="informacja VAT-UE (WDT, usługi art. 28b na rzecz podatnika UE) i korekta VAT-UEK; "
        "program nie wysyła",
    )
    vat_ue_sub = vat_ue_parser.add_subparsers(dest="vat_ue_polecenie")
    vat_ue_generuj_parser = vat_ue_sub.add_parser(
        "generuj", help="zapisz plik VAT-UE albo VAT-UEK za okres (walidacja XSD przed zapisem)"
    )
    vat_ue_generuj_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    vat_ue_generuj_parser.add_argument("--rodzaj", required=True, choices=["VAT-UE", "VAT-UEK"])
    vat_ue_zloz_parser = vat_ue_sub.add_parser(
        "zloz", help="odnotuj złożenie wygenerowanej informacji po jej skrócie SHA-256 z wydruku"
    )
    vat_ue_zloz_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    vat_ue_zloz_parser.add_argument("--sha256", required=True, help="skrót z wydruku `vat-ue generuj`")
    vat_ue_zloz_parser.add_argument("--zlozono", required=True, metavar="RRRR-MM-DD")
    vat_ue_zloz_parser.add_argument("--identyfikator", default=None, help="numer z potwierdzenia, jeśli jest")
    vat_ue_lista_parser = vat_ue_sub.add_parser("lista", help="informacje za okres i czy złożone")
    vat_ue_lista_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    vat_ue_posrednik_parser = vat_ue_sub.add_parser(
        "posrednik",
        help="oznacz WDT jako dostawę pośrednika w uproszczonej procedurze trójstronnej (P_Dd=2)",
    )
    vat_ue_posrednik_parser.add_argument("--faktura", required=True, type=int, metavar="ID")
    vat_ue_posrednik_parser.add_argument("--stan", required=True, choices=["tak", "nie"])

    # --- OSS: sprzedaż na odległość do konsumentów w UE (handler: _polecenie_oss) ---
    oss_parser = subparsers.add_parser(
        "oss",
        help="procedura OSS: rejestracja, próg sprzedaży na odległość i deklaracja VIU-DO; "
        "program nie wysyła",
    )
    oss_sub = oss_parser.add_subparsers(dest="oss_polecenie")
    oss_stan_parser = oss_sub.add_parser(
        "stan", help="rejestracja, próg i sumy WSTO/TBE na dzień"
    )
    oss_stan_parser.add_argument("--na-dzien", default=None, metavar="RRRR-MM-DD", help="domyślnie dziś")
    oss_zarejestruj_parser = oss_sub.add_parser(
        "zarejestruj", help="rejestracja w OSS od dnia (art. 130b ustawy o VAT)"
    )
    oss_zarejestruj_parser.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    oss_kurs_parser = oss_sub.add_parser(
        "kurs-ebc", help="kurs EUR z EBC z ostatniego dnia kwartału albo IOSS z ostatniego dnia miesiąca; gdy EBC wtedy nie publikował, z pierwszego dnia publikacji po nim (art. 130c ust. 7, art. 138g ust. 7)"
    )
    oss_kurs_parser.add_argument("--dzien", required=True, metavar="RRRR-MM-DD")
    oss_kurs_parser.add_argument("--kurs", required=True, metavar="K", help="złote za jedno euro")
    oss_kurs_parser.add_argument("--zrodlo", required=True, help="skąd kurs, np. adres publikacji EBC")
    oss_deklaracja_parser = oss_sub.add_parser(
        "deklaracja", help="kwoty VIU-DO za kwartał do przepisania do e-formularza"
    )
    oss_deklaracja_parser.add_argument("--rok", type=int, required=True)
    oss_deklaracja_parser.add_argument("--kwartal", type=int, required=True, choices=[1, 2, 3, 4])
    oss_zloz_parser = oss_sub.add_parser(
        "zloz", help="odnotuj złożenie VIU-DO za kwartał (wpis w rejestrze złożeń)"
    )
    oss_zloz_parser.add_argument("--rok", type=int, required=True)
    oss_zloz_parser.add_argument("--kwartal", type=int, required=True, choices=[1, 2, 3, 4])
    oss_zloz_parser.add_argument("--zlozono", required=True, metavar="RRRR-MM-DD")
    oss_zloz_parser.add_argument("--identyfikator", default=None, help="numer z potwierdzenia, jeśli jest")
    oss_ioss_stan_parser = oss_sub.add_parser(
        "ioss-stan", help="zgłoszenie IOSS i próg przesyłki 150 euro na rok dnia"
    )
    oss_ioss_stan_parser.add_argument("--na-dzien", default=None, metavar="RRRR-MM-DD", help="domyślnie dziś")
    oss_ioss_zgloszenie_parser = oss_sub.add_parser(
        "ioss-zgloszenie", help="zgłoszenie IOSS: numer IM i dzień (art. 138e ustawy o VAT)"
    )
    oss_ioss_zgloszenie_parser.add_argument("--numer-im", required=True, metavar="IMxxxyyyyyyz")
    oss_ioss_zgloszenie_parser.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    oss_ioss_zgloszenie_parser.add_argument(
        "--posrednik", default=None, metavar="NUMER", help="pośrednik nieobsługiwany: podanie numeru odmawia (art. 138g ust. 1 ustawy o VAT)"
    )
    oss_ioss_deklaracja_parser = oss_sub.add_parser(
        "ioss-deklaracja", help="kwoty IOSS za miesiąc do przepisania do VIOSS-DO (art. 138g)"
    )
    oss_ioss_deklaracja_parser.add_argument("--rok", type=int, required=True)
    oss_ioss_deklaracja_parser.add_argument("--miesiac", type=int, required=True, choices=list(range(1, 13)))
    oss_ioss_zloz_parser = oss_sub.add_parser(
        "ioss-zloz", help="odnotuj złożenie VIOSS-DO za miesiąc (wpis w rejestrze złożeń)"
    )
    oss_ioss_zloz_parser.add_argument("--rok", type=int, required=True)
    oss_ioss_zloz_parser.add_argument("--miesiac", type=int, required=True, choices=list(range(1, 13)))
    oss_ioss_zloz_parser.add_argument("--zlozono", required=True, metavar="RRRR-MM-DD")
    oss_ioss_zloz_parser.add_argument("--identyfikator", default=None, help="numer z potwierdzenia, jeśli jest")
    oss_ioss_ewidencja_parser = oss_sub.add_parser(
        "ioss-ewidencja", help="zestawienie transakcji IOSS w roku z numerem faktury (nie ewidencja z art. 138h: brakuje pól)"
    )
    oss_ioss_ewidencja_parser.add_argument("--rok", type=int, required=True)
    oss_ioss_zestawienie_dodaj_parser = oss_sub.add_parser(
        "ioss-zestawienie-dodaj",
        help="sprzedaż IOSS w zestawieniu miesięcznym: państwo, stawka, netto w walucie, kurs (dla PLN); tylko przesyłki do 150 euro każda, bez wyrobów akcyzowych",
    )
    oss_ioss_zestawienie_dodaj_parser.add_argument("--rok", type=int, required=True)
    oss_ioss_zestawienie_dodaj_parser.add_argument("--miesiac", type=int, required=True, choices=list(range(1, 13)))
    oss_ioss_zestawienie_dodaj_parser.add_argument(
        "--kraj", required=True, metavar="KOD",
        help="państwo konsumpcji UE, np. DE; PL przy sprzedaży importowanej do konsumenta w Polsce"
    )
    oss_ioss_zestawienie_dodaj_parser.add_argument(
        "--stawka", required=True, metavar="PROCENT", help="stawka VAT tego państwa, np. 19"
    )
    oss_ioss_zestawienie_dodaj_parser.add_argument(
        "--netto", required=True, metavar="KWOTA", help="netto w walucie wpisu, np. 120,50"
    )
    oss_ioss_zestawienie_dodaj_parser.add_argument("--waluta", required=True, choices=["EUR", "PLN"])
    oss_ioss_zestawienie_dodaj_parser.add_argument(
        "--kurs", default=None, metavar="ZL_ZA_EURO",
        help="tylko dla PLN: kurs EBC z ostatniego dnia miesiąca, zł za euro (art. 138g ust. 7 ustawy o VAT)",
    )
    oss_ioss_zestawienie_lista_parser = oss_sub.add_parser(
        "ioss-zestawienie-lista", help="wpisy zestawienia IOSS za miesiąc, z numerami do usunięcia"
    )
    oss_ioss_zestawienie_lista_parser.add_argument("--rok", type=int, required=True)
    oss_ioss_zestawienie_lista_parser.add_argument("--miesiac", type=int, required=True, choices=list(range(1, 13)))
    oss_ioss_zestawienie_usun_parser = oss_sub.add_parser(
        "ioss-zestawienie-usun", help="usuwa wpis zestawienia IOSS (numer z ioss-zestawienie-lista)"
    )
    oss_ioss_zestawienie_usun_parser.add_argument("--id", type=int, required=True)
    oss_ioss_brak_sprzedazy_parser = oss_sub.add_parser(
        "ioss-brak-sprzedazy",
        help="potwierdza, że w miesiącu nie było sprzedaży IOSS (dopiero po jego końcu i bez wpisów)",
    )
    oss_ioss_brak_sprzedazy_parser.add_argument("--rok", type=int, required=True)
    oss_ioss_brak_sprzedazy_parser.add_argument("--miesiac", type=int, required=True, choices=list(range(1, 13)))
    oss_ioss_brak_sprzedazy_parser.add_argument("--potwierdzono", required=True, metavar="RRRR-MM-DD")
    oss_ioss_brak_cofnij_parser = oss_sub.add_parser(
        "ioss-brak-sprzedazy-cofnij",
        help="cofa potwierdzenie braku sprzedaży IOSS za miesiąc, dopóki VIOSS-DO za ten miesiąc nie jest odnotowana",
    )
    oss_ioss_brak_cofnij_parser.add_argument("--rok", type=int, required=True)
    oss_ioss_brak_cofnij_parser.add_argument("--miesiac", type=int, required=True, choices=list(range(1, 13)))

    zlozenia_parser = subparsers.add_parser(
        "zlozenia",
        help="rejestr złożeń dokumentów do urzędów (ZUS, e-Deklaracje, CEIDG)",
    )
    zlozenia_sub = zlozenia_parser.add_subparsers(dest="zlozenia_polecenie")

    zlozenia_dodaj_parser = zlozenia_sub.add_parser(
        "dodaj",
        help="odnotuj dokument złożony poza programem (ZUS DRA, PIT, CEIDG-1)",
    )
    zlozenia_dodaj_parser.add_argument(
        "--kanal", required=True, choices=list(ZLOZENIA_KANALY), help="kanał złożenia"
    )
    zlozenia_dodaj_parser.add_argument(
        "--rodzaj", required=True, help="nazwa dokumentu, np. 'ZUS DRA', 'PIT-36L'"
    )
    zlozenia_dodaj_parser.add_argument(
        "--zlozono",
        required=True,
        metavar="YYYY-MM-DD[ HH:MM]",
        help="data z potwierdzenia urzędu; godzina zostaje, jeśli jest",
    )
    zlozenia_dodaj_parser.add_argument(
        "--okres",
        default=None,
        metavar="YYYY-MM|YYYY",
        help="okres dokumentu; pomiń dla dokumentu bezokresowego",
    )
    zlozenia_dodaj_parser.add_argument(
        "--status", default="wyslane", choices=list(ZLOZENIA_STATUSY)
    )
    zlozenia_dodaj_parser.add_argument(
        "--zrodlo",
        default="recznie",
        choices=list(ZLOZENIA_ZRODLA),
        help="kto złożył: 'recznie' (człowiek w portalu) czy 'program'",
    )
    zlozenia_dodaj_parser.add_argument(
        "--identyfikator", default=None, help="numer nadany przez urząd albo portal"
    )
    zlozenia_dodaj_parser.add_argument("--kwota", default=None)
    zlozenia_dodaj_parser.add_argument(
        "--potwierdzenie",
        default=None,
        metavar="SCIEZKA",
        help="ścieżka do pobranego UPO/poświadczenia",
    )
    zlozenia_dodaj_parser.add_argument("--uwagi", default=None)
    zlozenia_dodaj_parser.add_argument(
        "--plik-zlozony",
        default=None,
        metavar="SCIEZKA",
        help="plik, który złożono (np. KEDU z `zus dra-kedu`); program sam liczy jego SHA-256",
    )

    # --- DRA w KEDU 5.7 (handler: _polecenie_zus_dra_kedu) ---
    zus_parser = subparsers.add_parser(
        "zus",
        help="plik KEDU 5.7 z deklaracją ZUS DRA do importu w ePłatniku",
    )
    zus_sub = zus_parser.add_subparsers(dest="zus_polecenie")
    zus_dra_kedu_parser = zus_sub.add_parser(
        "dra-kedu",
        help="DRA miesięczna (tylko składka zdrowotna, kod 05 10) jako plik KEDU 5.7; "
        "program nie wysyła",
    )
    zus_dra_kedu_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    zus_dra_kedu_parser.add_argument(
        "--korekta",
        action="store_true",
        help="korekta złożonej DRA: plik z numerem o jeden wyższym (02, 03, ...); bez złożonej deklaracji odmowa",
    )
    zus_zgloszenie_parser = zus_sub.add_parser(
        "zgloszenie",
        help="zgłoszenie do ubezpieczeń ZUA albo ZZA z kartoteki jako plik KEDU 5.7; program nie wysyła",
    )
    zus_zgloszenie_parser.add_argument("--rodzaj", required=True, choices=["ZUA", "ZZA"])
    zus_zgloszenie_parser.add_argument(
        "--umowa",
        type=int,
        default=None,
        metavar="ID",
        help="numer umowy z `place umowa lista` (pracownik albo zleceniobiorca); bez tego właściciel",
    )
    zus_wyrejestrowanie_parser = zus_sub.add_parser(
        "wyrejestrowanie",
        help="wyrejestrowanie ZWUA z ostatniego dnia tytułu z kartoteki jako plik KEDU 5.7; program nie wysyła",
    )
    zus_wyrejestrowanie_parser.add_argument(
        "--przyczyna",
        required=True,
        metavar="KOD",
        help="kod przyczyny z załącznika nr 24 (100 ustanie tytułu, 500 zgon, 600, 700, 750, 800)",
    )
    zus_wyrejestrowanie_parser.add_argument(
        "--umowa",
        type=int,
        default=None,
        metavar="ID",
        help="numer umowy z `place umowa lista`; bez tego właściciel",
    )
    zus_platnik_parser = zus_sub.add_parser(
        "zgloszenie-platnika",
        help="zgłoszenie płatnika ZPA spółki wpisanej do KRS jako plik KEDU 5.7; program nie wysyła",
    )
    zus_platnik_parser.add_argument("--data-wpisu", required=True, metavar="RRRR-MM-DD", help="data wpisu do KRS")
    zus_platnik_parser.add_argument("--organ", required=True, help="sąd rejestrowy z postanowienia o wpisie")
    zus_platnik_parser.add_argument(
        "--data-skladek", required=True, metavar="RRRR-MM-DD", help="data powstania obowiązku opłacania składek"
    )
    zus_wspolnik_parser = zus_sub.add_parser(
        "zgloszenie-wspolnika",
        help="zgłoszenie wspólnika jednoosobowej spółki z o.o. z kartoteki okresów wspólnika (ZUA od wpisu do KRS, "
        "ZWUA po wykreśleniu, kod 05 43 00) jako plik KEDU 5.7; program nie wysyła",
    )
    zus_wspolnik_parser.add_argument("--rodzaj", required=True, choices=["ZUA", "ZWUA"])
    zus_wspolnik_parser.add_argument(
        "--przyczyna",
        default="",
        metavar="KOD",
        help="kod przyczyny wyrejestrowania (ZWUA) z załącznika nr 24 do DU/2026/518; bez niego ZWUA odmawia",
    )
    zus_dra_rca_kedu_parser = zus_sub.add_parser(
        "dra-rca-kedu",
        help="DRA płatnika z osobami zgłoszonymi (ZUSDRA, ZUSRCA i ZUSRSA, gdy są) z zatwierdzonych "
        "list płac jako plik KEDU 5.7; program nie wysyła",
    )
    zus_dra_rca_kedu_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    zus_dra_rca_kedu_parser.add_argument(
        "--stanowiska-fep",
        metavar="N",
        help="VIII.02: liczba stanowisk w szczególnych warunkach; wymagana, gdy są pracownicy z FEP",
    )
    zus_dra_rca_zlozenie_parser = zus_sub.add_parser(
        "dra-rca-kedu-zlozenie",
        help="odnotowanie złożenia DRA płatnika z osobami zgłoszonymi i ujęcie wynagrodzenia "
        "płatnika (V.02) w księgach; SHA-256 bierze się z wydruku `zus dra-rca-kedu`",
    )
    zus_dra_rca_zlozenie_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    zus_dra_rca_zlozenie_parser.add_argument("--zlozono", required=True, metavar="RRRR-MM-DD")
    zus_dra_rca_zlozenie_parser.add_argument("--identyfikator", default=None)
    zus_dra_rca_zlozenie_parser.add_argument(
        "--sha256",
        required=True,
        metavar="SHA-256",
        help="skrót pliku z wydruku `zus dra-rca-kedu`; inny plik na dysku to odmowa",
    )

    zlozenia_lista_parser = zlozenia_sub.add_parser(
        "lista", help="wpisy rejestru ręcznego"
    )
    zlozenia_lista_parser.add_argument(
        "--kanal", default=None, choices=list(ZLOZENIA_KANALY)
    )
    zlozenia_lista_parser.add_argument("--okres", default=None, metavar="YYYY-MM|YYYY")

    zlozenia_zestawienie_parser = zlozenia_sub.add_parser(
        "zestawienie",
        help="wszystko, co poszło do urzędu: rejestr ręczny plus JPK i KSeF",
    )
    zlozenia_zestawienie_parser.add_argument(
        "--okres", default=None, metavar="YYYY-MM|YYYY"
    )
    zlozenia_status_parser = zlozenia_sub.add_parser(
        "status",
        help="zmień stan odnotowanego złożenia, np. odrzucone po decyzji urzędu",
    )
    zlozenia_status_parser.add_argument("--id", type=int, required=True)
    zlozenia_status_parser.add_argument(
        "--status", required=True, choices=["wyslane", "przyjete", "odrzucone"]
    )

    wyposazenie_parser = subparsers.add_parser(
        "wyposazenie",
        help="JDG: ewidencja wyposażenia (rzeczy niezaliczone do środków trwałych)",
    )
    wyposazenie_sub = wyposazenie_parser.add_subparsers(dest="wyposazenie_polecenie")

    wyposazenie_dodaj_parser = wyposazenie_sub.add_parser(
        "dodaj",
        help="dopisz pozycję do ewidencji wyposażenia; wszystkie pola poza uwagami obowiązkowe",
    )
    wyposazenie_dodaj_parser.add_argument(
        "--data-nabycia",
        default=None,
        metavar="RRRR-MM-DD",
        help="data nabycia z dowodu zakupu (albo wytworzenia)",
    )
    wyposazenie_dodaj_parser.add_argument(
        "--data-przyjecia",
        default=None,
        metavar="RRRR-MM-DD",
        help="data przyjęcia do używania; bez wartości domyślnej",
    )
    wyposazenie_dodaj_parser.add_argument(
        "--dowod", default=None, help="numer faktury albo innego dowodu zakupu"
    )
    wyposazenie_dodaj_parser.add_argument(
        "--nazwa", default=None, help="nazwa wyposażenia"
    )
    wyposazenie_dodaj_parser.add_argument(
        "--cena",
        default=None,
        metavar="KWOTA",
        help="cena nabycia albo koszt wytworzenia, np. 1299,00",
    )
    wyposazenie_dodaj_parser.add_argument("--uwagi", default=None)

    wyposazenie_sub.add_parser(
        "lista", help="ewidencja wyposażenia wg liczby porządkowej"
    )

    podmiot_parser = subparsers.add_parser(
        "podmiot",
        help="rejestr podmiotów i procedura startu nowego podmiotu",
    )
    podmiot_sub = podmiot_parser.add_subparsers(dest="podmiot_polecenie")

    podmiot_zaloz_parser = podmiot_sub.add_parser(
        "zaloz",
        help=(
            "załóż nowy podmiot: katalog, config.toml z szablonu, świeża "
            "zmigrowana baza, wpis w rejestrze"
        ),
    )
    podmiot_zaloz_parser.add_argument(
        "--katalog",
        required=True,
        help=(
            "PUSTY katalog, w którym zamieszka nowy podmiot — poza drzewem "
            "jakiegokolwiek innego config.toml"
        ),
    )
    podmiot_zaloz_parser.add_argument(
        "--nip", required=True, help="NIP podmiotu (dziesięć cyfr)"
    )
    podmiot_zaloz_parser.add_argument(
        "--nazwa", required=True, help="nazwa podmiotu, widoczna w komunikatach odmowy"
    )
    podmiot_zaloz_parser.add_argument(
        "--data-rozpoczecia",
        required=True,
        dest="data_rozpoczecia",
        metavar="RRRR-MM-DD",
        help="data rozpoczęcia działalności — wyznacza remanent początkowy",
    )
    podmiot_zaloz_parser.add_argument(
        "--forma",
        default=None,
        help=(
            "forma prawna podmiotu: 'jdg' (jednoosobowa działalność, KPiR) "
            "albo 'sp_zoo' (spółka z o.o., pełne księgi rachunkowe), 'sp_cywilna' (spółka cywilna, KPiR, PIT płacą wspólnicy). BEZ "
            "wartości domyślnej — od formy zależy cała treść config.toml i "
            "to, jaką księgę podmiot prowadzi, a zmienić jej później nie "
            "można"
        ),
    )
    podmiot_zaloz_parser.add_argument(
        "--sekrety",
        default="sekrety",
        help=(
            "katalog sekretów: względny (domyślnie 'sekrety' w katalogu "
            "podmiotu) albo bezwzględny wspólny — wtedy podmiot dostaje w nim "
            "podkatalog swojego NIP-u"
        ),
    )

    podmiot_sub.add_parser("lista", help="wypisz podmioty znane programowi")
    podmiot_zmiana = podmiot_sub.add_parser(
        "zmiana-danych", help="wpisz dzień zmiany danych JDG (termin wniosku w CEIDG, wpis w dzienniku zdarzeń)"
    )
    podmiot_zmiana.add_argument("--data", required=True, metavar="RRRR-MM-DD", help="dzień zmiany danych")
    podmiot_sub.add_parser(
        "zarejestruj",
        help=(
            "dopisz do rejestru podmiot, który już istnieje (wskazany globalnym "
            "--config albo zmienną ELICZYDLO_CONFIG)"
        ),
    )

    sekrety_parser = subparsers.add_parser(
        "sekrety", help="obsługa sekretów poza repo (certyfikat KSeF, hasła)"
    )
    sekrety_sub = sekrety_parser.add_subparsers(dest="sekrety_polecenie")
    zaszyfruj_parser = sekrety_sub.add_parser(
        "zaszyfruj-haslo-p12",
        help="zaszyfruj hasło do ksef-{srodowisko}.p12 przez DPAPI (hasło z stdin)",
    )
    zaszyfruj_parser.add_argument("--srodowisko", default="prod", choices=["test", "prod"])
    sekrety_sub.add_parser(
        "zaszyfruj-haslo-smtp",
        help="zaszyfruj hasło konta SMTP przez DPAPI (hasło z stdin)",
    )

    # --- parytet z oknem ---
    # Podpolecenia dopisane do istniejących grup są tu, w jednym bloku,
    # a nie przy swoich grupach: jeden zwarty dopisek łatwiej scalić z
    # równoległymi zmianami innych torów niż dziesięć rozproszonych.
    kontrola_parser = rozliczenie_sub.add_parser(
        "kontrola-zakoncz",
        help="oznacz kontrolę miesiąca (krok 3 procesu) jako zakończoną",
    )
    kontrola_parser.add_argument("--okres", required=True, metavar="RRRR-MM")

    ubezpieczony_parser = podatki_sub.add_parser(
        "profil-ubezpieczonego",
        help="dodaj osobę do kartoteki ubezpieczeń (PESEL ze stdin)",
    )
    ubezpieczony_parser.add_argument("--imie", required=True)
    ubezpieczony_parser.add_argument("--nazwisko", required=True)
    ubezpieczony_parser.add_argument("--rola", required=True)

    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.podatki import skladki_spoleczne

    dolna_2026 = formatuj_kwote(skladki_spoleczne.dolna_granica_pelnego_zus(date(2026, 1, 1)))
    dolna_2027 = formatuj_kwote(skladki_spoleczne.dolna_granica_pelnego_zus(date(2027, 1, 1)))
    okres_ubezp_parser = podatki_sub.add_parser(
        "okres-ubezpieczenia", help="dodaj okres ubezpieczenia istniejącej osoby"
    )
    okres_ubezp_parser.add_argument("--ubezpieczony", type=int, required=True, metavar="ID")
    okres_ubezp_parser.add_argument("--kod-tytulu", required=True)
    okres_ubezp_parser.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    okres_ubezp_parser.add_argument("--do", default=None, metavar="RRRR-MM-DD")
    okres_ubezp_parser.add_argument(
        "--zakres", nargs="+", required=True, metavar="SKLADKA",
        help="zakres składek okresu (jedna lub więcej nazw)",
    )
    okres_ubezp_parser.add_argument("--podstawa-zdrowotnej", required=True)
    okres_ubezp_parser.add_argument(
        "--podstawa-deklarowana", default=None, metavar="KWOTA",
        help="zadeklarowana podstawa wymiaru składek społecznych "
        f"(05 10/05 12 — nie niższa niż 60%% prognozy: {dolna_2026} zł w 2026 r., "
        f"{dolna_2027} zł w 2027 r.; 05 70/05 72 "
        "— nie niższa niż 30%% minimalnego; 05 90/05 92 — nie niższa niż "
        "wyliczenie wzoru art. 18c); pusta = brak deklaracji i odmowa trybu",
    )

    okres_zamknij_parser = podatki_sub.add_parser(
        "okres-zamknij", help="zamknij okres ubezpieczenia, który trwa (ustanie obowiązku od dnia po ostatnim dniu)"
    )
    okres_zamknij_parser.add_argument("--okres", type=int, required=True, metavar="ID")
    okres_zamknij_parser.add_argument("--do", required=True, metavar="RRRR-MM-DD", help="ostatni dzień okresu, włącznie")
    okres_zamknij_parser.add_argument(
        "--potwierdzam-korekte-dra", action="store_true",
        help="potwierdzam korektę DRA za rozliczone miesiące, które zmiana przelicza; bez flagi taka zmiana odmawia",
    )
    okres_podstawa_parser = podatki_sub.add_parser(
        "okres-podstawa", help="popraw zadeklarowaną podstawę okresu (nie Małego ZUS Plus, tam jest mzp-zapisz)"
    )
    okres_podstawa_parser.add_argument("--okres", type=int, required=True, metavar="ID")
    okres_podstawa_parser.add_argument(
        "--kwota", default=None, metavar="KWOTA", help="podstawa w zł; pominięta = brak deklaracji"
    )
    okres_podstawa_parser.add_argument(
        "--potwierdzam-korekte-dra", action="store_true",
        help="potwierdzam korektę DRA za rozliczone miesiące, które zmiana przelicza; bez flagi taka zmiana odmawia",
    )
    mzp_zapisz_parser = podatki_sub.add_parser(
        "mzp-zapisz", help="zapisz podstawę Małego ZUS Plus na rok kalendarzowy (art. 18c ust. 3 u.s.u.s.)"
    )
    mzp_zapisz_parser.add_argument("--ubezpieczony", type=int, required=True, metavar="ID")
    mzp_zapisz_parser.add_argument("--rok", type=int, required=True, metavar="RRRR")
    mzp_zapisz_parser.add_argument("--kwota", required=True, metavar="KWOTA", help="podstawa na rok w zł, np. 4000.00")
    mzp_zapisz_parser.add_argument(
        "--potwierdzam-korekte-dra", action="store_true",
        help="potwierdzam korektę DRA za rozliczone miesiące roku, które zmiana przelicza; bez flagi taka zmiana odmawia",
    )

    wspolnik_okres_parser = podatki_sub.add_parser(
        "wspolnik-okres",
        help="wpis spółki do KRS jedynego wspólnika w kartotece właściciela (okres z kodem 05 43 00)",
    )
    wspolnik_okres_parser.add_argument(
        "--od", default=None, metavar="RRRR-MM-DD",
        help="dzień wpisu do KRS; bez niego --tytul-skladek ustawia tytuł w najnowszym okresie wspólnika",
    )
    wspolnik_okres_parser.add_argument(
        "--tytul-skladek", default=None, choices=("jdg", "wspolnik"),
        help="tytuł składek przy zbiegu z JDG: jdg (składki z działalności) albo wspolnik (składki wspólnika, 05 43 00)",
    )
    wspolnik_okres_parser.add_argument(
        "--do", default=None, metavar="RRRR-MM-DD",
        help="dzień wykreślenia z KRS, włącznie; pusta, gdy spółka istnieje (wykreślenie wpisuje `wspolnik-zamknij`)",
    )
    wspolnik_zamknij_parser = podatki_sub.add_parser(
        "wspolnik-zamknij", help="wykreślenie z KRS w okresie wspólnika, który trwa"
    )
    wspolnik_zamknij_parser.add_argument("--do", required=True, metavar="RRRR-MM-DD", help="dzień wykreślenia z KRS, włącznie")
    wspolnik_skladka_parser = podatki_sub.add_parser(
        "wspolnik-skladka",
        help="składka zdrowotna wspólnika za miesiąc (art. 81 ust. 2za), odrębna od składki JDG",
    )
    wspolnik_skladka_parser.add_argument("--miesiac", required=True, metavar="RRRR-MM")

    ulga_parser = podatki_sub.add_parser(
        "ulga-skladkowa", help="dodaj ulgę składkową do okresu ubezpieczenia"
    )
    ulga_parser.add_argument("--okres-ubezpieczenia", type=int, required=True, metavar="ID")
    ulga_parser.add_argument(
        "--rodzaj", required=True,
        help=(
            "ulga_na_start, preferencyjne_skladki, maly_zus_plus albo "
            "wakacje_skladkowe (zwolnienie z art. 17a na jeden pełny miesiąc: "
            "--od pierwszy dzień, --do ostatni dzień tego miesiąca)"
        ),
    )
    ulga_parser.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    ulga_parser.add_argument("--do", default=None, metavar="RRRR-MM-DD")
    ulga_parser.add_argument("--podstawa-prawna", required=True)
    ulga_parser.add_argument(
        "--byly-pracodawca",
        choices=("tak", "nie"),
        default=None,
        help="czy działalność jest wykonywana na rzecz byłego pracodawcy (wymagane przy ulga_na_start "
        "i preferencyjne_skladki, przy maly_zus_plus pomiń)",
    )

    skladka_reczna_parser = podatki_sub.add_parser(
        "skladka-reczna",
        help=(
            "wpisz sumę składek społecznych za pierwszy niepełny miesiąc "
            "(odblokowuje zaliczkę PIT i kartę składki zdrowotnej; DRA poza programem)"
        ),
    )
    skladka_reczna_parser.add_argument("--miesiac", required=True, metavar="RRRR-MM")
    skladka_reczna_parser.add_argument(
        "--kwota", required=True, metavar="ZŁ", help="suma czterech składników, np. 1234.56"
    )

    podstawa_etatu_parser = podatki_sub.add_parser(
        "podstawa-etatu",
        help=(
            "podstawa emerytalna i rentowa z etatu w czasie (zbieg tytułów, art. 9 ust. 1a): "
            "dodanie okna z --od i --kwota, wypisanie okien z --lista"
        ),
    )
    podstawa_etatu_parser.add_argument("--ubezpieczony", type=int, required=True, metavar="ID")
    podstawa_etatu_parser.add_argument(
        "--lista", action="store_true", help="wypisz okna podstawy tej osoby zamiast dodawać"
    )
    podstawa_etatu_parser.add_argument(
        "--od", default=None, metavar="RRRR-MM", help="pierwszy miesiąc okna"
    )
    podstawa_etatu_parser.add_argument(
        "--do", default=None, metavar="RRRR-MM",
        help="ostatni miesiąc okna włącznie; pominieęty = okno trwa",
    )
    podstawa_etatu_parser.add_argument(
        "--kwota", default=None, metavar="KWOTA",
        help="emerytalna i rentowa podstawa z etatu za miesiąc, np. 4950,00; nie niższa "
        "niż minimalne wynagrodzenie miesiąca (art. 9 ust. 1a u.s.u.s.)",
    )

    wydruk_skladki_parser = podatki_sub.add_parser(
        "wydruk-skladki",
        help="zapisz podsumowanie składki zdrowotnej roku składkowego do pliku",
    )
    wydruk_skladki_parser.add_argument("--miesiac", required=True, metavar="RRRR-MM")
    qr_przelew_parser = podatki_sub.add_parser(
        "qr-przelew",
        help=(
            "zapisz kod QR przelewu (PNG, standard ZBP 2D) dla zobowiązania "
            "kroku 6: kwota do zapłaty, mikrorachunek podatkowy albo rachunek "
            "składkowy ZUS, tytuł z symbolem formularza"
        ),
    )
    qr_przelew_parser.add_argument("--okres", required=True, metavar="RRRR-MM")
    qr_przelew_parser.add_argument(
        "--rodzaj",
        required=True,
        # Ten sam zbiór, co w `podatki wplata dodaj --rodzaj` wyżej
        # (i w `podatki.wplaty.RODZAJE`): kod QR powstaje tylko dla
        # zobowiązań, które krok 6 umie policzyć.
        choices=list(podatki_wplaty.RODZAJE),
    )
    mzp_parser = podatki_sub.add_parser(
        "mzp-podstawa",
        help="wylicz podstawę Małego ZUS Plus na dany rok (art. 18c ust. 3–4)",
    )
    mzp_parser.add_argument(
        "--rok", type=int, required=True, metavar="RRRR",
        help="rok, na który ustala się podstawę (dane z roku poprzedniego)",
    )
    mzp_parser.add_argument(
        "--forma", default=None,
        help="forma opodatkowania w roku poprzednim: skala, liniowy, "
        "ryczalt, karta; bez tego z profilu podatnika",
    )
    mzp_parser.add_argument(
        "--dochod", default=None, metavar="KWOTA",
        help="roczny dochód z działalności za rok poprzedni przed powiększeniem "
        "o składki zaliczone w KUP (art. 18c ust. 4a); bez tego "
        "z zamknięcia roku KPiR",
    )
    mzp_parser.add_argument(
        "--skladki-w-kup", default=None, metavar="KWOTA",
        help="składki na ubezpieczenia społeczne zaliczone w KUP za rok poprzedni, "
        "dodawane do dochodu (art. 18c ust. 4a); bez tego 0 zł",
    )
    mzp_parser.add_argument(
        "--przychod", default=None, metavar="KWOTA",
        help="roczny przychód z działalności za rok poprzedni (limit "
        f"{rejestr_regul.liczba_tekst(rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY, date.today())} zł, art. 18c ust. 1); przy ryczałcie i karcie podatkowej "
        "wymagany wprost",
    )
    mzp_parser.add_argument(
        "--dni", type=int, default=None, metavar="LICZBA",
        help="dni prowadzenia działalności w roku poprzednim; bez tego "
        "z kartoteki okresów ubezpieczenia",
    )

    duplikat_parser = dokumenty_sub.add_parser(
        "duplikat", help="oznacz dokument jako duplikat innego (nic nie kasuje)"
    )
    duplikat_parser.add_argument("--dokument", type=int, required=True, metavar="ID")
    duplikat_parser.add_argument("--duplikat-z", type=int, required=True, metavar="ID")

    nie_duplikat_parser = dokumenty_sub.add_parser(
        "nie-duplikat", help="oznacz parę dokumentów jako dwa różne dokumenty"
    )
    nie_duplikat_parser.add_argument("--dokument", type=int, required=True, metavar="ID")
    nie_duplikat_parser.add_argument("--porownany-z", type=int, required=True, metavar="ID")

    ksiega_eksport_parser = eksportuj_sub.add_parser(
        "ksiega", help="dane/eksport/kpir-RRRR.csv — księga za rok"
    )
    ksiega_eksport_parser.add_argument("--rok", type=int, required=True)

    backup_sub.add_parser(
        "integralnosc", help="PRAGMA integrity_check na żywej bazie (wpis w dzienniku)"
    )
    backup_sub.add_parser(
        "pliki",
        help="kopia 20_BIEZACE i dane/eksport do celów crypt, weryfikacja rclone check",
    )

    # --- ustawienia ---
    ustawienia_parser = subparsers.add_parser(
        "ustawienia", help="zmiany ustawień firmy i środowiska KSeF (ślad w dzienniku)"
    )
    ustawienia_sub = ustawienia_parser.add_subparsers(dest="ustawienia_polecenie")
    ustawienia_firma_parser = ustawienia_sub.add_parser(
        "firma", help="zapisz żądanie zmiany danych firmy (config.toml wklejasz ręcznie)"
    )
    ustawienia_firma_parser.add_argument(
        "--zmien", action="append", required=True, metavar="KLUCZ=WARTOŚĆ",
        help="np. firma.nazwa=\"Nowa nazwa\"; można powtórzyć",
    )
    ustawienia_firma_parser.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    ustawienia_srodowisko_parser = ustawienia_sub.add_parser(
        "srodowisko-ksef", help="zapisz trwałe przełączenie środowiska KSeF"
    )
    ustawienia_srodowisko_parser.add_argument("--na", required=True, choices=["test", "prod"])
    ustawienia_srodowisko_parser.add_argument("--potwierdzam-srodowisko", action="store_true")

    # --- diagnostyka ---
    diagnostyka_parser = subparsers.add_parser(
        "diagnostyka", help="stan programu: migracje, automat, certyfikat, reguły, dysk"
    )
    diagnostyka_sub = diagnostyka_parser.add_subparsers(dest="diagnostyka_polecenie")
    diagnostyka_sub.add_parser("stan", help="to samo co ekran Diagnostyka")

    # --- serwis ---
    serwis_parser = subparsers.add_parser(
        "serwis", help="czynności serwisowe przy przeniesieniu bazy na inną maszynę"
    )
    serwis_sub = serwis_parser.add_subparsers(dest="serwis_polecenie")
    przepisz_parser = serwis_sub.add_parser(
        "przepisz-sciezki",
        help="przepisz prefiks ścieżek plików w bazie (domyślnie tylko próba)",
    )
    przepisz_parser.add_argument("--z", dest="z_korzenia", required=True, metavar="KORZEŃ")
    przepisz_parser.add_argument("--na", dest="na_korzen", required=True, metavar="KORZEŃ")
    przepisz_parser.add_argument(
        "--wykonaj", action="store_true",
        help="naprawdę przepisz (jedna transakcja, wpis w dzienniku na wiersz)",
    )
    serwis_sub.add_parser(
        "migruj",
        help="zrzut bazy i migracja (jedyna droga przy [baza] migracja_przy_starcie = false)",
    )
    sprawdz_pliki_parser = serwis_sub.add_parser(
        "sprawdz-pliki", help="policz ścieżki w bazie wskazujące istniejący plik"
    )
    sprawdz_pliki_parser.add_argument(
        "--limit", type=int, default=20, help="ile brakujących plików wypisać"
    )

    # --- zdalnie ---
    subparsers.add_parser(
        "zdalnie",
        help=(
            "wykonawca żądań okna z laptopa: jedno żądanie JSON ze stdin, odpowiedź na stdout "
            "(bez argumentów; uruchamia go tylko klucz ssh z command=)"
        ),
    )

    # --- mcp ---
    subparsers.add_parser(
        "mcp",
        help=(
            "lokalny serwer MCP na stdio, wyłącznie do odczytu (KPiR, rejestry "
            "VAT, podatki, terminy, skrzynka, kontrahenci) dla klientów MCP; "
            "podłączenie opisuje docs/MCP-ODCZYT.md, "
            "pakiet `mcp` instaluje się z katalogu src: pip install -e \".[mcp]\""
        ),
    )

    # --- web ---
    web_parser = subparsers.add_parser(
        "web", help="konto strony eliczydlo.kowalski.example (na serwerze, przez wrapper `eliczydlo`)"
    )
    web_sub = web_parser.add_subparsers(dest="web_polecenie")
    web_zaloz_parser = web_sub.add_parser(
        "konto-zaloz",
        help="załóż konto (hasło z terminala) i wypisz link rejestracji drugiego składnika",
    )
    web_zaloz_parser.add_argument("--login", required=True)
    web_odblokuj_parser = web_sub.add_parser(
        "konto-odblokuj", help="zdejmij blokadę konta po błędnych drugich składnikach"
    )
    web_odblokuj_parser.add_argument("--login", required=True)
    web_reset_parser = web_sub.add_parser(
        "konto-resetuj-2fa", help="usuń drugie składniki konta i wypisz nowy link rejestracji"
    )
    web_reset_parser.add_argument("--login", required=True)
    web_haslo_parser = web_sub.add_parser(
        "konto-zmien-haslo",
        help="zmień hasło konta (z terminala); wylogowuje wszystkie sesje konta",
    )
    web_haslo_parser.add_argument("--login", required=True)

    umowy_parser = subparsers.add_parser(
        "umowy", help="rejestr umów i polis z terminem wygaśnięcia"
    )
    umowy_sub = umowy_parser.add_subparsers(dest="umowy_polecenie")
    umowy_dodaj = umowy_sub.add_parser("dodaj", help="zapisz umowę albo polisę")
    umowy_dodaj.add_argument("--rodzaj", required=True, choices=["umowa", "polisa"])
    umowy_dodaj.add_argument("--nazwa", required=True, help="czego dotyczy, np. „OC działalności”")
    umowy_koniec = umowy_dodaj.add_mutually_exclusive_group(required=True)
    umowy_koniec.add_argument(
        "--wygasa", default=None, metavar="RRRR-MM-DD", help="ostatni dzień obowiązywania"
    )
    umowy_koniec.add_argument(
        "--bezterminowa", action="store_true", help="umowa bez daty końca"
    )
    umowy_dodaj.add_argument("--kontrahent", default=None)
    umowy_dodaj.add_argument("--numer", default=None, help="numer umowy albo polisy")
    umowy_dodaj.add_argument(
        "--plik", default=None, help="skan albo PDF — kopia trafia do dane/zalaczniki/"
    )
    umowy_dodaj.add_argument("--uwagi", default=None)
    umowy_sub.add_parser("lista", help="pokaż rejestr umów i polis")
    umowy_zamknij = umowy_sub.add_parser(
        "zamknij", help="zamknij umowę albo polisę (odnowiona, wypowiedziana, wygasła)"
    )
    umowy_zamknij.add_argument("--id", type=int, required=True, help="numer z `umowy lista`")
    # --- place: kartoteka płacowa (osoby zgłaszane przez płatnika) ---
    place_parser = subparsers.add_parser(
        "place",
        help="kartoteka płacowa: osoby zgłaszane przez płatnika, ich umowy i stopa wypadkowa",
    )
    place_sub = place_parser.add_subparsers(dest="place_polecenie")
    place_umowa_parser = place_sub.add_parser(
        "umowa", help="umowy osób zgłaszanych przez płatnika (umowa o pracę, zlecenie, powołanie)"
    )
    place_umowa_sub = place_umowa_parser.add_subparsers(dest="place_umowa_polecenie")
    place_umowa_dodaj = place_umowa_sub.add_parser(
        "dodaj",
        help="dopisz osobę do kartoteki i jej umowę; PESEL czyta się z wejścia standardowego",
    )
    place_umowa_dodaj.add_argument("--imie", required=True)
    place_umowa_dodaj.add_argument("--nazwisko", required=True)
    place_umowa_dodaj.add_argument(
        "--rodzaj",
        required=True,
        choices=["umowa_o_prace", "umowa_zlecenia", "powolanie", "umowa_o_dzielo"],
    )
    place_umowa_dodaj.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    place_umowa_dodaj.add_argument("--do", default=None, metavar="RRRR-MM-DD", help="brak = trwa")
    place_umowa_dodaj.add_argument(
        "--kod", default=None, metavar="RRRRRR", help="kod tytułu: 011000, 041100 albo 225000"
    )
    place_umowa_dodaj.add_argument(
        "--kup",
        required=True,
        choices=["podstawowe", "podwyzszone", "procent20", "tworca", "brak"],
        help=f"tworca: KUP {rejestr_regul.procent_tekst(rejestr_regul.KUP_PROCENT_TWORCA, date.today())}%% z praw autorskich; udział wpisuje się przy pozycji listy (--autorskie)",
    )
    place_umowa_dodaj.add_argument("--pit2", required=True, choices=["tak", "nie"])
    place_umowa_dodaj.add_argument(
        "--pit2-platnikow", type=int, default=1, choices=[1, 2, 3],
        help="ilu płatników obejmuje oświadczenie PIT-2 (1/12, 1/24 albo 1/36); bez PIT-2 zostaw 1",
    )
    place_umowa_dodaj.add_argument(
        "--wniosek-31c", default="nie", choices=["tak", "nie"],
        help="wniosek o niepobieranie zaliczek (art. 31c ustawy o PIT) w tym roku",
    )
    place_umowa_dodaj.add_argument(
        "--zarzad-inny-platnik", default=None, choices=["tak", "nie"],
        help="tylko powołanie, wymagane: członek zarządu także u innego płatnika",
    )
    place_umowa_dodaj.add_argument(
        "--dzielo-na-rzecz-pracodawcy", default=None, choices=["tak", "nie"],
        help="tylko umowa o dzieło, wymagane: czy dzieło wykonujesz na rzecz własnego pracodawcy (art. 8 ust. 2a)",
    )
    place_umowa_dodaj.add_argument(
        "--wymiar-etatu", default=None, metavar="L/M",
        help="tylko umowa o pracę, wymagane: wymiar etatu jako ułamek, np. 1/1 albo 1/2",
    )
    place_umowa_dodaj.add_argument(
        "--ppk", required=True, choices=["nie_uczestniczy", "uczestniczy"],
    )
    place_umowa_dodaj.add_argument(
        "--ppk-rezygnacja", default=None, metavar="RRRR-MM-DD",
        help="data deklaracji rezygnacji z PPK (art. 23 ust. 2 ustawy o PPK), tylko przy nie_uczestniczy",
    )
    place_umowa_dodaj.add_argument(
        "--bez-wynagrodzenia",
        action="store_true",
        help="tylko powołanie bez wynagrodzenia (bez kodu i bez składek)",
    )
    place_umowa_dodaj.add_argument(
        "--chorobowe",
        action="store_true",
        help="dobrowolne chorobowe (tylko umowa zlecenia)",
    )
    place_umowa_dodaj.add_argument(
        "--oswiadczenie",
        default=None,
        choices=["student_do_26", "zbieg_z_etatem"],
        help="oświadczenie o innym tytule (tylko umowa zlecenia); bez niego pełny zakres",
    )
    place_umowa_dodaj.add_argument(
        "--oswiadczenie-data", default=None, metavar="RRRR-MM-DD",
        help="data oświadczenia (wymagana razem z --oswiadczenie)",
    )
    place_umowa_sub.add_parser("lista", help="umowy w kartotece, PESEL zamaskowany")
    place_umowa_zakoncz = place_umowa_sub.add_parser(
        "zakoncz", help="zamknij otwartą umowę datą końca"
    )
    place_umowa_zakoncz.add_argument("--id", type=int, required=True, help="numer z `place umowa lista`")
    place_umowa_zakoncz.add_argument("--do", required=True, metavar="RRRR-MM-DD")
    place_umowa_zwolnienie = place_umowa_sub.add_parser(
        "zwolnienie",
        help="zwolnienie z art. 21 ust. 1 pkt 152–154 z oświadczenia pracownika; bez --rodzaj kasuje je",
    )
    place_umowa_zwolnienie.add_argument("--id", type=int, required=True, help="numer z `place umowa lista`")
    place_umowa_zwolnienie.add_argument(
        "--rodzaj", default=None, choices=["powrot_152", "rodzina_153", "emeryt_154"],
        help="pkt 152 powrót z zagranicy, pkt 153 rodzina 4+, pkt 154 praca po wieku emerytalnym",
    )
    place_umowa_zwolnienie.add_argument(
        "--data", default=None, metavar="RRRR-MM-DD", help="data oświadczenia pracownika",
    )
    place_umowa_zwolnienie.add_argument(
        "--rok-od", default=None, metavar="RRRR",
        help="pkt 152: pierwszy rok z czterech lat (rok przeniesienia miejsca zamieszkania albo rok następny)",
    )
    place_umowa_zwolnienie.add_argument(
        "--dzieci", default=None, metavar="LICZBA", help="pkt 153: liczba dzieci w roku, co najmniej 4",
    )
    place_umowa_skoryguj = place_umowa_sub.add_parser(
        "skoryguj",
        help="zmień pola umowy (daty, kod, KUP, oświadczenie); odmowa, gdy dotyka okresu w DRA",
    )
    place_umowa_skoryguj.add_argument("--id", type=int, required=True, help="numer z `place umowa lista`")
    place_umowa_skoryguj.add_argument(
        "--rodzaj", required=True, choices=["umowa_o_prace", "umowa_zlecenia", "powolanie", "umowa_o_dzielo"]
    )
    place_umowa_skoryguj.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    place_umowa_skoryguj.add_argument("--do", default=None, metavar="RRRR-MM-DD", help="brak = trwa")
    place_umowa_skoryguj.add_argument("--kod", default=None, metavar="RRRRRR")
    place_umowa_skoryguj.add_argument(
        "--kup", required=True, choices=["podstawowe", "podwyzszone", "procent20", "tworca", "brak"]
    )
    place_umowa_skoryguj.add_argument("--pit2", required=True, choices=["tak", "nie"])
    place_umowa_skoryguj.add_argument(
        "--pit2-platnikow", type=int, default=1, choices=[1, 2, 3],
        help="ilu płatników obejmuje oświadczenie PIT-2 (1/12, 1/24 albo 1/36); bez PIT-2 zostaw 1",
    )
    place_umowa_skoryguj.add_argument(
        "--wniosek-31c", default="nie", choices=["tak", "nie"],
        help="wniosek o niepobieranie zaliczek (art. 31c ustawy o PIT) w tym roku",
    )
    place_umowa_skoryguj.add_argument(
        "--zarzad-inny-platnik", default=None, choices=["tak", "nie"],
        help="tylko powołanie, wymagane: członek zarządu także u innego płatnika",
    )
    place_umowa_skoryguj.add_argument(
        "--dzielo-na-rzecz-pracodawcy", default=None, choices=["tak", "nie"],
        help="tylko umowa o dzieło, wymagane: czy dzieło wykonujesz na rzecz własnego pracodawcy (art. 8 ust. 2a)",
    )
    place_umowa_skoryguj.add_argument(
        "--wymiar-etatu", default=None, metavar="L/M",
        help="tylko umowa o pracę, wymagane: wymiar etatu jako ułamek, np. 1/1 albo 1/2",
    )
    place_umowa_skoryguj.add_argument("--ppk", required=True, choices=["nie_uczestniczy", "uczestniczy"])
    place_umowa_skoryguj.add_argument("--ppk-rezygnacja", default=None, metavar="RRRR-MM-DD")
    place_umowa_skoryguj.add_argument("--bez-wynagrodzenia", action="store_true")
    place_umowa_skoryguj.add_argument("--chorobowe", action="store_true")
    place_umowa_skoryguj.add_argument(
        "--oswiadczenie", default=None, choices=["student_do_26", "zbieg_z_etatem"]
    )
    place_umowa_skoryguj.add_argument("--oswiadczenie-data", default=None, metavar="RRRR-MM-DD")
    place_stopa_parser = place_sub.add_parser(
        "stopa-wypadkowa", help="stopa wypadkowa płatnika z okresem i źródłem"
    )
    place_stopa_sub = place_stopa_parser.add_subparsers(dest="place_stopa_polecenie")
    place_stopa_dodaj = place_stopa_sub.add_parser(
        "dodaj", help="dopisz stopę; okresy nie mogą się nakładać"
    )
    place_stopa_dodaj.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    place_stopa_dodaj.add_argument("--do", default=None, metavar="RRRR-MM-DD", help="brak = trwa")
    place_stopa_dodaj.add_argument("--stopa", required=True, metavar="PROCENT", help="np. 1,67")
    place_stopa_dodaj.add_argument(
        "--podstawa", required=True,
        help="źródło stopy: art. 28 ust. 1 ustawy wypadkowej (do 9 ubezpieczonych) albo informacja ZUS (od 10)",
    )
    place_stopa_zakoncz = place_stopa_sub.add_parser("zakoncz", help="zamknij otwartą stopę datą końca")
    place_stopa_zakoncz.add_argument("--id", type=int, required=True, help="numer z `place stopa-wypadkowa lista`")
    place_stopa_zakoncz.add_argument("--do", required=True, metavar="RRRR-MM-DD")
    place_stopa_skoryguj = place_stopa_sub.add_parser(
        "skoryguj", help="popraw okres, stopę albo źródło; odmowa, gdy dotyka okresu w DRA"
    )
    place_stopa_skoryguj.add_argument("--id", type=int, required=True, help="numer z `place stopa-wypadkowa lista`")
    place_stopa_skoryguj.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    place_stopa_skoryguj.add_argument("--do", default=None, metavar="RRRR-MM-DD", help="brak = trwa")
    place_stopa_skoryguj.add_argument("--stopa", required=True, metavar="PROCENT")
    place_stopa_skoryguj.add_argument("--podstawa", required=True)
    place_stopa_sub.add_parser("lista", help="stopy płatnika, od najnowszej")
    place_iwa_parser = place_sub.add_parser(
        "iwa", help="informacja ZUS-IWA: potwierdzenie ciągłości zgłoszenia w ZUS"
    )
    place_iwa_sub = place_iwa_parser.add_subparsers(dest="place_iwa_polecenie")
    place_iwa_potwierdz = place_iwa_sub.add_parser(
        "potwierdz", help="potwierdź, że płatnik był zgłoszony w ZUS cały rok (art. 31 ust. 7)"
    )
    place_iwa_potwierdz.add_argument("--rok", required=True, metavar="RRRR")
    place_osoba_parser = place_sub.add_parser(
        "osoba", help="karta osoby: prawo do emerytury lub renty i stopień niepełnosprawności"
    )
    place_osoba_sub = place_osoba_parser.add_subparsers(dest="place_osoba_polecenie")
    place_osoba_status = place_osoba_sub.add_parser(
        "status", help="ustaw status osoby z kartoteki (idzie do kodu tytułu w DRA i RCA)"
    )
    place_osoba_status.add_argument("--pesel", required=True, metavar="PESEL")
    place_osoba_status.add_argument(
        "--prawo",
        required=True,
        choices=("nie", "emerytura", "renta"),
        help="ustalone prawo do emerytury lub renty: nie, emerytura albo renta",
    )
    place_osoba_status.add_argument(
        "--stopien",
        required=True,
        choices=("0", "1", "2", "3", "4"),
        help="stopień niepełnosprawności z orzeczenia: 0 brak, 1 lekki, 2 umiarkowany, 3 znaczny, 4 do 16. roku życia",
    )
    place_osoba_dane = place_osoba_sub.add_parser(
        "dane",
        help="dane do zgłoszenia ZUA i ZZA z karty osoby: nazwisko rodowe, obywatelstwo, kody i adresy (blok IV)",
    )
    place_osoba_dane.add_argument("--pesel", required=True, metavar="PESEL")
    place_osoba_dane.add_argument("--nazwisko-rodowe", required=True, metavar="NAZWISKO")
    place_osoba_dane.add_argument(
        "--obywatelstwo", required=True, metavar="OBYWATELSTWO", help="tekst do 22 znaków, np. POLSKIE"
    )
    place_osoba_dane.add_argument(
        "--kod-zawodu", default="", metavar="KOD", help="6 cyfr, kod wykonywanego zawodu"
    )
    place_osoba_dane.add_argument(
        "--kod-oddzialu-nfz", default="", metavar="KOD", help="3 cyfry, kod oddziału NFZ"
    )
    place_osoba_dane.add_argument("--zameldowanie-kod", default="", metavar="TEKST", help="kod pocztowy, 5 cyfr albo 00-001")
    place_osoba_dane.add_argument("--zameldowanie-miejscowosc", default="", metavar="TEKST", help="do 26 znaków")
    place_osoba_dane.add_argument("--zameldowanie-gmina", default="", metavar="TEKST", help="do 26 znaków")
    place_osoba_dane.add_argument("--zameldowanie-ulica", default="", metavar="TEKST", help="do 30 znaków, pusta, gdy miejscowość nie ma ulic")
    place_osoba_dane.add_argument("--zameldowanie-dom", default="", metavar="TEKST", help="do 7 znaków")
    place_osoba_dane.add_argument("--zameldowanie-lokal", default="", metavar="TEKST", help="do 7 znaków")
    place_osoba_dane.add_argument("--zameldowanie-telefon", default="", metavar="TEKST", help="do 12 znaków: cyfry, spacje, + i -")
    place_osoba_dane.add_argument("--zamieszkanie-kod", default="", metavar="TEKST", help="kod pocztowy, 5 cyfr albo 00-001")
    place_osoba_dane.add_argument("--zamieszkanie-miejscowosc", default="", metavar="TEKST", help="do 26 znaków")
    place_osoba_dane.add_argument("--zamieszkanie-gmina", default="", metavar="TEKST", help="do 26 znaków")
    place_osoba_dane.add_argument("--zamieszkanie-ulica", default="", metavar="TEKST", help="do 30 znaków")
    place_osoba_dane.add_argument("--zamieszkanie-dom", default="", metavar="TEKST", help="do 7 znaków")
    place_osoba_dane.add_argument("--zamieszkanie-lokal", default="", metavar="TEKST", help="do 7 znaków")
    place_osoba_dane.add_argument("--zamieszkanie-telefon", default="", metavar="TEKST", help="do 12 znaków: cyfry, spacje, + i -")
    place_osoba_dane.add_argument("--korespondencja-kod", default="", metavar="TEKST", help="kod pocztowy, 5 cyfr albo 00-001")
    place_osoba_dane.add_argument("--korespondencja-miejscowosc", default="", metavar="TEKST", help="do 26 znaków")
    place_osoba_dane.add_argument("--korespondencja-ulica", default="", metavar="TEKST", help="do 30 znaków")
    place_osoba_dane.add_argument("--korespondencja-dom", default="", metavar="TEKST", help="do 7 znaków")
    place_osoba_dane.add_argument("--korespondencja-lokal", default="", metavar="TEKST", help="do 7 znaków")
    place_osoba_dane.add_argument("--korespondencja-telefon", default="", metavar="TEKST", help="do 12 znaków: cyfry, spacje, + i -")
    place_znacznik_parser = place_sub.add_parser(
        "znacznik",
        help="znacznik niepełnosprawności pracownika z orzeczenia: wchodzi do wskaźnika zatrudnienia (art. 21 ust. 1 ustawy o rehabilitacji)",
    )
    place_znacznik_sub = place_znacznik_parser.add_subparsers(dest="place_znacznik_polecenie")
    place_znacznik_ustaw = place_znacznik_sub.add_parser("ustaw", help="wpisz znacznik z oknem dat i podstawą")
    place_znacznik_ustaw.add_argument("--pesel", required=True, metavar="PESEL")
    place_znacznik_ustaw.add_argument(
        "--stopien", required=True, choices=["lekki", "umiarkowany", "znaczny"], help="stopień z orzeczenia"
    )
    place_znacznik_ustaw.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    place_znacznik_ustaw.add_argument("--do", default=None, metavar="RRRR-MM-DD", help="brak = orzeczenie bez terminu")
    place_znacznik_ustaw.add_argument("--podstawa", required=True, help="numer orzeczenia albo decyzji")
    place_zfss_parser = place_sub.add_parser(
        "zfss",
        help="Zakładowy Fundusz Świadczeń Socjalnych: wybór na wniosek i odpis za rok (ustawa o ZFŚS)",
    )
    place_zfss_sub = place_zfss_parser.add_subparsers(dest="place_zfss_polecenie")
    place_zfss_dobrowolny = place_zfss_sub.add_parser(
        "dobrowolny", help="fundusz na wniosek pracodawcy poniżej progu 50 etatów (art. 3 ust. 1)"
    )
    place_zfss_dobrowolny_grupa = place_zfss_dobrowolny.add_mutually_exclusive_group(required=True)
    place_zfss_dobrowolny_grupa.add_argument("--wlacz", action="store_true")
    place_zfss_dobrowolny_grupa.add_argument("--wylacz", action="store_true")
    place_zfss_zestawienie = place_zfss_sub.add_parser(
        "zestawienie", help="odpis za rok: obowiązek, przeciętna liczba etatów, raty do 31 maja i 30 września"
    )
    place_zfss_zestawienie.add_argument("--rok", type=int, required=True)
    place_pfron_parser = place_sub.add_parser(
        "pfron", help="wpłata na PFRON za miesiąc: zestawienie kwot do przepisania do DEK-I-0"
    )
    place_pfron_sub = place_pfron_parser.add_subparsers(dest="place_pfron_polecenie")
    place_pfron_zestawienie = place_pfron_sub.add_parser("zestawienie", help="wpłata za miesiąc z etatów kartoteki")
    place_pfron_zestawienie.add_argument("--okres", required=True, metavar="RRRR-MM")
    place_pfron_zestawienie.add_argument(
        "--wylaczone-etaty",
        metavar="ETATY",
        help=(
            "etaty osób wyłączonych ze stanu za miesiąc (art. 21 ust. 5 ustawy o rehabilitacji), np. 0 albo 1,5; "
            "przy stanie od progu wymagane"
        ),
    )
    place_pfron_zestawienie.add_argument(
        "--wylaczone-z-orzeczeniem",
        metavar="ETATY",
        help=(
            "z wyłączonych etatów te osoby z orzeczeniem na urlopie bezpłatnym (art. 21 ust. 5); ich też nie ma "
            "w liczniku niepełnosprawnych; przy wyłączeniach od progu wymagane (0, gdy takich nie było)"
        ),
    )
    place_ift1r_parser = place_sub.add_parser(
        "ift1r", help="IFT-1R: wypłaty dywidend i odsetek wspólników w roku, kwoty do przepisania (art. 42 ust. 2 pkt 2 PIT)"
    )
    place_ift1r_sub = place_ift1r_parser.add_subparsers(dest="place_ift1r_polecenie")
    place_ift1r_zestawienie = place_ift1r_sub.add_parser("zestawienie", help="wypłaty wspólników z roku")
    place_ift1r_zestawienie.add_argument("--rok", required=True, type=int, metavar="RRRR")
    place_rezydencja_parser = place_sub.add_parser(
        "rezydencja", help="rezydencja podatkowa odbiorcy wypłat: kraj ISO i certyfikat (IFT-1R, IFT-2R)"
    )
    place_rezydencja_sub = place_rezydencja_parser.add_subparsers(dest="place_rezydencja_polecenie")
    place_rezydencja_ustaw = place_rezydencja_sub.add_parser("ustaw", help="zapisz albo zmień rezydencję odbiorcy")
    place_rezydencja_ustaw.add_argument("--odbiorca", required=True, metavar="NAZWA", help="nazwa tak, jak przy wypłacie")
    place_rezydencja_ustaw.add_argument("--osoba", required=True, choices=("fizyczna", "prawna"))
    place_rezydencja_ustaw.add_argument("--kraj", required=True, metavar="ISO", help="kod ISO, np. PL albo DE")
    place_rezydencja_ustaw.add_argument("--certyfikat-data", type=date.fromisoformat, metavar="RRRR-MM-DD")
    place_rezydencja_ustaw.add_argument("--certyfikat-wazny-do", type=date.fromisoformat, metavar="RRRR-MM-DD")
    place_rezydencja_ustaw.add_argument(
        "--ubezpieczony",
        type=int,
        metavar="NR",
        help=(
            "numer osoby z kartoteki płacowej („osoba nr N” w `place umowa lista`, a nie numer umowy); "
            "nazwa odbiorcy musi być nazwiskiem tej osoby"
        ),
    )
    place_rezydencja_ustaw.add_argument(
        "--odlacz",
        action="store_true",
        help="zdejmij powiązanie z osobą z kartoteki płacowej",
    )
    place_rezydencja_sub.add_parser("lista", help="rezydencje wpisane dla odbiorców wypłat")
    place_pit4r_parser = place_sub.add_parser(
        "pit4r",
        help="płatnik: roczna deklaracja PIT-4R z zatwierdzonych list płac (art. 38 ust. 1a i art. 42 ust. 1a u.p.d.o.f.)",
    )
    place_pit4r_sub = place_pit4r_parser.add_subparsers(dest="place_pit4r_polecenie", required=True)
    place_pit4r_zbuduj = place_pit4r_sub.add_parser(
        "zbuduj", help="zapisuje XML PIT-4R za rok (walidowany XSD) i wypisuje wydruk kontrolny"
    )
    place_pit4r_zbuduj.add_argument("--rok", type=int, required=True)
    place_pit4r_zbuduj.add_argument("--plik", required=True, help="plik wynikowy XML")
    place_pit4r_zapisz = place_pit4r_sub.add_parser(
        "zapisz", help="zapisuje XML PIT-4R za rok w katalogu programu i wypisuje wydruk kontrolny"
    )
    place_pit4r_zapisz.add_argument("--rok", type=int, required=True)
    place_pit4r_odnotuj = place_pit4r_sub.add_parser(
        "odnotuj", help="odnotowuje złożenie pliku PIT-4R w rejestrze złożeń (SHA-256 z pliku)"
    )
    place_pit4r_odnotuj.add_argument("--rok", type=int, required=True)
    place_pit4r_odnotuj.add_argument("--plik", required=True, help="złożony plik XML")
    place_pit4r_odnotuj.add_argument(
        "--zlozono", required=True, help='kiedy złożono, RRRR-MM-DD GG:MM'
    )
    place_pit8ar_parser = place_sub.add_parser(
        "pit8ar",
        help="płatnik: roczna deklaracja PIT-8AR z przychodu zleceń z list płac (wiersz 6) i wpisanych wierszy 14-17 (art. 30 ust. 1 pkt 5a i art. 30a ust. 1 pkt 1-4 u.p.d.o.f.)",
    )
    place_pit8ar_sub = place_pit8ar_parser.add_subparsers(dest="place_pit8ar_polecenie", required=True)
    place_pit8ar_wpisz = place_pit8ar_sub.add_parser(
        "wpisz", help="wpisuje kwotę przychodu za wiersz i miesiąc wypłaty"
    )
    place_pit8ar_wpisz.add_argument("--rok", type=int, required=True)
    place_pit8ar_wpisz.add_argument("--wiersz", type=int, required=True, help="wiersz wzoru: 6, 14, 15, 16 albo 17 (6 tylko bez zatwierdzonej listy z ryczałtem)")
    place_pit8ar_wpisz.add_argument("--miesiac", type=int, required=True, help="miesiąc wypłaty, 1-12")
    place_pit8ar_wpisz.add_argument("--kwota", required=True, metavar="ZŁ", help="kwota przychodu, np. 126,32")
    place_pit8ar_zbuduj = place_pit8ar_sub.add_parser(
        "zbuduj", help="zapisuje XML PIT-8AR za rok (walidowany XSD) i wypisuje wydruk kontrolny"
    )
    place_pit8ar_zbuduj.add_argument("--rok", type=int, required=True)
    place_pit8ar_zbuduj.add_argument("--plik", required=True, help="plik wynikowy XML")
    place_pit8ar_zapisz = place_pit8ar_sub.add_parser(
        "zapisz", help="zapisuje XML PIT-8AR za rok w katalogu programu i wypisuje wydruk kontrolny"
    )
    place_pit8ar_zapisz.add_argument("--rok", type=int, required=True)
    place_pit8ar_pokaz = place_pit8ar_sub.add_parser(
        "pokaz", help="pokazuje wpisane przychody PIT-8AR za rok (wiersz, miesiąc, kwota)"
    )
    place_pit8ar_pokaz.add_argument("--rok", type=int, required=True)
    place_pit8ar_usun = place_pit8ar_sub.add_parser(
        "usun", help="kasuje ręczny wpis przychodu za wiersz i miesiąc (zapis odsetek albo dywidendy zostaje)"
    )
    place_pit8ar_usun.add_argument("--rok", type=int, required=True)
    place_pit8ar_usun.add_argument("--wiersz", type=int, required=True, help="wiersz wzoru, jak przy `wpisz`")
    place_pit8ar_usun.add_argument("--miesiac", type=int, required=True, help="miesiąc wypłaty, 1-12")
    place_wplata_parser = place_sub.add_parser(
        "wplata", help="wpłata składek płatnika na rachunek składkowy ZUS za DRA"
    )
    place_wplata_parser.add_argument("--okres", required=True, metavar="RRRR-MM", help="DRA za miesiąc wypłat list")
    place_wplata_parser.add_argument("--data", required=True, metavar="RRRR-MM-DD", help="data wpłaty")
    place_wplata_parser.add_argument("--kwota", required=True, metavar="ZŁ", help="kwota wpłaty, np. 3815,67")
    place_wplata_parser.add_argument("--uwagi", default=None)
    place_wplata_parser.add_argument(
        "--plik",
        default=None,
        help="potwierdzenie przelewu (PDF, skan): kopia trafia do dane/zalaczniki/, nie do gita",
    )
    place_zasilek_parser = place_sub.add_parser(
        "zasilek-zus", help="zasiłek ZUS (chorobowy, wypadkowy, macierzyński, opiekuńczy) w ZUSRSA; wypłacany przez ZUS albo przez płatnika (art. 61 ust. 1 i 2 ustawy zasiłkowej)"
    )
    place_zasilek_sub = place_zasilek_parser.add_subparsers(dest="place_zasilek_polecenie", required=True)
    place_zasilek_dodaj = place_zasilek_sub.add_parser("dodaj", help="wpisz zasiłek umowy za miesiąc pliku RSA")
    place_zasilek_dodaj.add_argument("--umowa", type=int, required=True)
    place_zasilek_dodaj.add_argument(
        "--miesiac", required=True, metavar="RRRR-MM", help="miesiąc należności, jak w liście płac"
    )
    from eliczydlo.place import zasilki as place_zasilki_modul
    from eliczydlo.uslugi import place as uslugi_place

    place_zasilek_dodaj.add_argument(
        "--kod",
        required=True,
        choices=uslugi_place.KODY_ZASILKU_ZUS + tuple(place_zasilki_modul.KODY_POZA_ZAKRESEM),
        help="kod świadczenia RSA: 311, 319, 327 macierzyński; 312 opiekuńczy; 313 chorobowy; 314 wypadkowy; 329 odmawia (osobna wypłata podwyższenia, art. 31 ust. 3a-3c)",
    )
    place_zasilek_dodaj.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    place_zasilek_dodaj.add_argument("--do", required=True, metavar="RRRR-MM-DD")
    place_zasilek_dodaj.add_argument(
        "--rodzaj-opieki",
        choices=tuple(place_zasilki_modul.RODZAJE_OPIEKI),
        help="tylko 312: rodzaj opieki z art. 32 ust. 1 ustawy zasiłkowej",
    )
    place_zasilek_dodaj.add_argument(
        "--inni-czlonkowie",
        choices=("tak", "nie"),
        help="tylko 312: czy poza ubezpieczonym są w gospodarstwie inni członkowie mogący zapewnić opiekę (art. 34 zdanie pierwsze)",
    )
    place_zasilek_dodaj.add_argument(
        "--wariant",
        choices=place_zasilki_modul.WARIANTY_MACIERZYNSKIE,
        help="tylko 311 i 319: standard (art. 31 ust. 1-2) albo art_30a (wniosek, 81,5 %%, art. 31 ust. 3)",
    )
    place_zasilek_dodaj.add_argument(
        "--dziecko-do-2-lat",
        choices=("tak", "nie"),
        help="tylko 312 przy innych członkach (art. 34 zdanie drugie) i rodzaju chore_dziecko_do_14 albo dziecko_niepelnosprawne_2a: czy dziecko ma do 2 lat",
    )
    place_zasilek_dodaj.add_argument(
        "--data-porodu",
        metavar="RRRR-MM-DD",
        help="tylko wariant art_30a: data porodu; od niej liczy się termin wniosku (21 dni, art. 30a ust. 1)",
    )
    place_zasilek_dodaj.add_argument(
        "--wniosek-30a-data",
        metavar="RRRR-MM-DD",
        help="tylko wariant art_30a: data złożenia wniosku, oświadczenie „wniosek z art. 30a złożony w terminie”",
    )
    place_zasilek_dodaj.add_argument(
        "--przypadek-art-31",
        choices=tuple(place_zasilki_modul.PRZYPADKI_ART_31),
        help="przypadek art. 31 ustawy zasiłkowej, którego program nie liczy: zgłoszenie daje odmowę z przepisem",
    )
    place_zasilek_dodaj.add_argument(
        "--pobiera-zasilek-bezrobotnych",
        choices=("tak", "nie"),
        help=(
            "tylko 311, 319, 327 przy podwyższeniu (art. 31 ust. 3a): czy matka pobiera zasiłek dla bezrobotnych "
            "(art. 17c ust. 6); tak i brak odpowiedzi odmawiają"
        ),
    )
    place_zasilek_dodaj.add_argument(
        "--kwota-zasilku-bezrobotnego",
        metavar="KWOTA",
        help=(
            "tylko z `--pobiera-zasilek-bezrobotnych tak`: kwota zasiłku dla bezrobotnych pomniejszona o zaliczkę "
            "na PIT (art. 17c ust. 6); program liczy z niej różnic do świadczenia rodzicielskiego, bez kwoty odmawia"
        ),
    )
    place_zasilek_dodaj.add_argument(
        "--przyczyna-100",
        choices=tuple(place_zasilki_modul.PRZYCZYNY_ART_11_2),
        help="tylko 313: przyczyna z art. 11 ust. 2 (brak = 80 %%, ciaza, dawca, wypadek_w_drodze = 100 %%); bez niej odmowa",
    )
    place_zasilek_dodaj.add_argument(
        "--czas-pracy",
        metavar="TEKST",
        help=(
            "zasiłek z podstawy płatnika (ponad 20 ubezpieczonych): za każdy z 12 miesięcy przed miesiącem "
            "RRRR-MM:tak:KWOTA albo RRRR-MM:nie[:KWOTA], rozdzielone średnikami; KWOTA to uzupełnienie z art. 37 ust. 2"
        ),
    )
    place_zasilek_dodaj.add_argument(
        "--podstawa-przejeta",
        metavar="KWOTA",
        help=(
            "przy kontynuacji niezdolności, której poprzedni wpis nie ma zapisanej podstawy (sprzed 0267 albo ZUS): "
            "podstawa wymiaru od płatnika, art. 43; bez niej odmowa"
        ),
    )
    place_zasilek_dodaj.add_argument(
        "--dni-czesci-drugiego-rodzica",
        metavar="N",
        help=(
            "319: dni zasiłku przypadające na część urlopu rodzicielskiego drugiego "
            "rodzica (art. 31 ust. 3f), 0, gdy żaden; bez liczby odmowa"
        ),
    )
    place_zasilek_dodaj.add_argument(
        "--wymiar-pracy",
        metavar="ULAMEK",
        help="319: wymiar czasu pracy przy urlopie rodzicielskim jako ułamek etatu, np. 0,5; 0, gdy nie pracuje (art. 31 ust. 4a)",
    )
    place_zasilek_dodaj.add_argument(
        "--nie-wykorzystano-urlopu-rodzicielskiego",
        choices=("tak", "nie"),
        help=(
            "319: tak, gdy w pierwszym roku życia dziecka nie wykorzystano ani jednego dnia zasiłku za urlop "
            "rodzicielski (art. 31 ust. 3g); bez odpowiedzi odmowa"
        ),
    )
    place_zasilek_dodaj.add_argument(
        "--wyrownanie-do-100",
        choices=("tak", "nie"),
        help="311 z wariantem art_30a: wniosek o jednorazowe wyrównanie do 100 %% za urlop macierzyński (art. 31 ust. 4); bez wniosku zasiłek 81,5 %%",
    )
    place_fep_parser = place_sub.add_parser(
        "fep", help="znacznik pracownika w szczególnych warunkach albo o szczególnym charakterze (składka FEP)"
    )
    place_fep_sub = place_fep_parser.add_subparsers(dest="place_fep_polecenie", required=True)
    place_fep_ustaw = place_fep_sub.add_parser(
        "ustaw", help="zapisz znacznik FEP w kartotece osoby z umowy od wskazanego dnia (art. 36 ust. 1 ustawy o emeryturach pomostowych)"
    )
    place_fep_ustaw.add_argument("--umowa", type=int, required=True, help="numer umowy o pracę z `place umowy`")
    place_fep_ustaw.add_argument("--od-dnia", required=True, metavar="RRRR-MM-DD", help="od którego dnia składka FEP się liczy")
    place_fep_ustaw.add_argument("--podstawa", required=True, metavar="TEKST", help="podstawa, na której praca jest szczególna")
    place_fep_zakoncz = place_fep_sub.add_parser(
        "zakoncz", help="ostatni dzień obowiązku FEP z kartoteki osoby (art. 35 ust. 2 ustawy o emeryturach pomostowych)"
    )
    place_fep_zakoncz.add_argument("--umowa", type=int, required=True, help="numer umowy o pracę z `place umowy`")
    place_fep_zakoncz.add_argument("--do-dnia", required=True, metavar="RRRR-MM-DD", help="ostatni dzień pracy w szczególnych warunkach")
    place_zasilek_usun = place_zasilek_sub.add_parser(
        "usun", help="usuń zasiłek z ZUSRSA, dopóki DRA za jego miesiąc nie jest złożona"
    )
    place_zasilek_usun.add_argument("--id", type=int, required=True, help="numer z `place nieobecnosci`")
    place_nieobecnosci_parser = place_sub.add_parser(
        "nieobecnosci", help="nieobecności, które DRA płatnika za miesiąc wypłaty niesie (331 i zasiłki ZUS)"
    )
    place_nieobecnosci_parser.add_argument("--okres", required=True, metavar="RRRR-MM", help="DRA za miesiąc wypłat list")
    place_nkup_parser = place_sub.add_parser(
        "nkup", help="spółka: składki płatnika nieopłacone w terminie DRA jako nkup (CIT)"
    )
    place_nkup_parser.add_argument("--okres", required=True, metavar="RRRR-MM", help="DRA za miesiąc wypłat list")
    place_lista_parser = place_sub.add_parser(
        "lista", help="lista płac: utworzenie, pozycje, zatwierdzenie i wydruk"
    )
    place_lista_sub = place_lista_parser.add_subparsers(dest="place_lista_polecenie")
    place_lista_utworz = place_lista_sub.add_parser(
        "utworz", help="otwórz roboczą listę za miesiąc należności z datą wypłaty"
    )
    place_lista_utworz.add_argument("--miesiac", required=True, metavar="RRRR-MM")
    place_lista_utworz.add_argument(
        "--data-wyplaty", required=True, metavar="RRRR-MM-DD",
        help="miesiąc wypłaty rozstrzyga o miesiącu DRA i zaliczki PIT",
    )
    place_lista_utworz.add_argument("--numer", default=None, help="numer własny listy")
    place_lista_utworz.add_argument(
        "--nieobecnosci", default="brak", choices=["brak", "wystepuja"],
        help="oświadczenie o nieobecnościach: 'brak' albo 'wystepuja' (wtedy wpisz nieobecności przed pozycjami)",
    )
    place_lista_pozycja = place_lista_sub.add_parser(
        "pozycja", help="dolicz pozycję dla umowy na roboczej liście"
    )
    place_lista_pozycja.add_argument("--lista", type=int, required=True, help="numer z `place lista utworz`")
    place_lista_pozycja.add_argument("--umowa", type=int, required=True, help="numer z `place umowa lista`")
    place_lista_pozycja.add_argument("--brutto", required=True, metavar="KWOTA", help="wynagrodzenie w gotówce, np. 6000,00")
    place_lista_pozycja.add_argument(
        "--natura", default="", metavar="KWOTA",
        help="świadczenie w naturze bez samochodu (przychód, bez wypłaty gotówki); bez niego zostaw puste",
    )
    place_lista_pozycja.add_argument(
        "--samochod", default=None, choices=["do_60kw", "powyzej_60kw", "elektryczny"],
        help="samochód służbowy do celów prywatnych (art. 12 ust. 2a): silnik; tylko pracownik",
    )
    place_lista_pozycja.add_argument(
        "--samochod-dni", default="", metavar="DNI",
        help="dni prywatnego użycia w części miesiąca (1-30, 1/30 stawki za dzień); pusto = cały miesiąc",
    )
    place_lista_pozycja.add_argument(
        "--samochod-odplatnosc", default="", metavar="KWOTA",
        help="odpłatność pracownika za prywatny użytek samochodu (art. 12 ust. 2c): zmniejsza natura; pusto = bez odpłatności",
    )
    place_lista_pozycja.add_argument(
        "--autorskie", default="", metavar="KWOTA",
        help=f"część gotówki z praw autorskich (KUP {rejestr_regul.procent_tekst(rejestr_regul.KUP_PROCENT_TWORCA, date.today())}%%); tylko umowa z KUP tworca",
    )
    place_lista_pozycja.add_argument(
        "--data-rachunku",
        default=None,
        metavar="RRRR-MM-DD",
        help="data rachunku zlecenia albo zarządu (dowód kosztu w KPiR); bez niej dowódem dzień zatwierdzenia listy",
    )
    place_lista_pozycja.add_argument(
        "--godziny",
        default=None,
        metavar="GODZINY",
        help="liczba godzin zlecenia za miesiąc (np. 100); wymagana przy umowie zlecenia, bo z niej program liczy stawkę za godzinę",
    )
    place_lista_pozycja.add_argument(
        "--dni-przepracowane",
        default=None,
        metavar="DNI",
        help="dni przepracowane w miesiącu (1-31) dla umowy o pracę zatrudnionej przez część miesiąca; minimalne wynagrodzenie idzie proporcjonalnie",
    )
    place_lista_nieobecnosc = place_lista_sub.add_parser(
        "nieobecnosc",
        help="wynagrodzenie za czas choroby pracownika na liście 'wystepuja', przed jego pozycją (kwotę liczy program)",
    )
    place_lista_nieobecnosc.add_argument("--lista", type=int, required=True)
    place_lista_nieobecnosc.add_argument("--umowa", type=int, required=True)
    place_lista_nieobecnosc.add_argument(
        "--rodzaj", required=True, choices=["choroba"],
        help="choroba: wynagrodzenie za czas choroby z listy (RSA, kod 331)",
    )
    place_lista_nieobecnosc.add_argument("--od", required=True, metavar="RRRR-MM-DD")
    place_lista_nieobecnosc.add_argument("--do", required=True, metavar="RRRR-MM-DD")
    place_lista_nieobecnosc.add_argument(
        "--przyczyna", required=True, choices=["brak", "ciaza", "dawca", "wypadek_w_drodze"],
        help="art. 92 § 1 Kodeksu pracy: brak (80 %%), ciaza, dawca, wypadek_w_drodze (100 %%)",
    )
    place_lista_nieobecnosc.add_argument(
        "--czas-pracy", required=True, metavar="ODPOWIEDZI",
        help="za 12 miesięcy przed miesiącem należności, po średniku: RRRR-MM:tak:KWOTA albo RRRR-MM:nie[:KWOTA]",
    )
    place_lista_nieobecnosc.add_argument(
        "--podstawa-przejeta",
        metavar="KWOTA",
        help=(
            "przy kontynuacji niezdolności, której poprzedni wpis nie ma zapisanej podstawy (sprzed 0267 albo ZUS): "
            "podstawa wymiaru od płatnika, art. 43; bez niej odmowa"
        ),
    )
    place_lista_ewidencja = place_lista_sub.add_parser(
        "ewidencja",
        help="ewidencja czasu pracy pracownika za miesiąc listy (art. 149 § 1 KP); bez niej nie ma wynagrodzenia za czas choroby",
    )
    place_lista_ewidencja.add_argument("--lista", type=int, required=True)
    place_lista_ewidencja.add_argument("--umowa", type=int, required=True)
    place_lista_ewidencja.add_argument(
        "--przepracowane", required=True, metavar="GODZINY", help="godziny przepracowane w miesiącu, np. 160,00"
    )
    place_lista_ewidencja.add_argument(
        "--wymiar", required=True, metavar="GODZINY", help="wymiar czasu pracy w miesiącu z umowy, np. 160,00"
    )
    place_lista_ekwiwalent = place_lista_sub.add_parser(
        "ekwiwalent",
        help="ekwiwalent za niewykorzystany urlop pracownika na roboczej liście, przed jego pozycją (art. 171 KP)",
    )
    place_lista_ekwiwalent.add_argument("--lista", type=int, required=True)
    place_lista_ekwiwalent.add_argument("--umowa", type=int, required=True)
    place_lista_ekwiwalent.add_argument("--dni", required=True, metavar="N", help="niewykorzystane dni urlopu")
    place_lista_ekwiwalent.add_argument(
        "--podstawa-miesieczna", required=True, metavar="KWOTA",
        help="miesięczna podstawa wynagrodzenia (§ 15-17 rozporządzenia urlopowego), np. 6000,00",
    )
    place_lista_nieobecnosc_usun = place_lista_sub.add_parser(
        "nieobecnosc-usun", help="usuń nieobecność z roboczej listy, dopóki nie ma na niej pozycji tej umowy"
    )
    place_lista_nieobecnosc_usun.add_argument("--id", type=int, required=True, help="numer z `place nieobecnosci`")
    place_lista_pozycja_usun = place_lista_sub.add_parser(
        "pozycja-usun",
        help="usuń pozycję z roboczej listy; najpierw późniejsze pozycje tej osoby na tej liście",
    )
    place_lista_pozycja_usun.add_argument("--id", type=int, required=True, help="numer z `place lista pozycje`")
    place_lista_usun = place_lista_sub.add_parser(
        "usun", help="usuń roboczą listę razem z jej pozycjami (bez nieobecności)"
    )
    place_lista_usun.add_argument("--lista", type=int, required=True)
    place_lista_zatwierdz = place_lista_sub.add_parser(
        "zatwierdz", help="zamknij listę: bez powrotu i bez edycji"
    )
    place_lista_zatwierdz.add_argument("--lista", type=int, required=True)
    place_lista_przekazanie_ppk = place_lista_sub.add_parser(
        "przekazanie-ppk",
        help="dzień przekazania wpłat PPK pracodawcy: przychód wchodzi do listy z wypłatą w tym miesiącu",
    )
    place_lista_przekazanie_ppk.add_argument("--lista", type=int, required=True)
    place_lista_przekazanie_ppk.add_argument("--data", required=True, metavar="RRRR-MM-DD")
    place_lista_zaksieguj = place_lista_sub.add_parser(
        "zaksieguj",
        help="księguj zatwierdzoną listę: wpisy KPiR (JDG, pracownicy i zlecenia) albo dekret (spółka)",
    )
    place_lista_zaksieguj.add_argument("--lista", type=int, required=True)
    place_lista_wydruk = place_lista_sub.add_parser(
        "wydruk", help="wydruk listy z kwotami zapisanymi w bazie"
    )
    place_lista_wydruk.add_argument("--lista", type=int, required=True)
    place_lista_sub.add_parser("spis", help="listy płac, od najnowszej")
    place_lista_pozycje = place_lista_sub.add_parser(
        "pozycje", help="kwoty pozycji jednej listy"
    )
    place_lista_pozycje.add_argument("--lista", type=int, required=True)
    place_pit11_adres = place_sub.add_parser(
        "pit11-adres", help="adres zamieszkania i kod urzędu skarbowego osoby do PIT-11"
    )
    place_pit11_adres.add_argument("--osoba", required=True, metavar="PESEL")
    place_pit11_adres.add_argument("--miejscowosc", required=True)
    place_pit11_adres.add_argument("--kod-pocztowy", required=True, metavar="00-000")
    place_pit11_adres.add_argument(
        "--kod-urzedu", required=True, metavar="KOD",
        help="kod urzędu z wykazu (cztery cyfry); program go nie zgaduje z adresu",
    )
    place_pit11_adres.add_argument("--wojewodztwo", default=None)
    place_pit11_adres.add_argument("--powiat", default=None)
    place_pit11_adres.add_argument("--gmina", default=None)
    place_pit11_adres.add_argument("--ulica", default=None)
    place_pit11_adres.add_argument("--nr-domu", default=None)
    place_pit11_adres.add_argument("--nr-lokalu", default=None)
    place_pit11_parser = place_sub.add_parser(
        "pit11", help="informacje PIT-11 za rok z zatwierdzonych list (plik na osobę)"
    )
    place_pit11_parser.add_argument("--rok", type=int, required=True)
    place_pit11_parser.add_argument(
        "--osoba", default=None, metavar="PESEL", help="tylko ta osoba; brak = wszyscy"
    )
    place_pit11_parser.add_argument("--katalog", required=True, metavar="KATALOG")
    place_pit11_wniosek = place_sub.add_parser(
        "pit11-wniosek",
        help="wniosek pracownika o PIT-11 (art. 39 ust. 2): informacja w 14 dni od daty wniosku",
    )
    place_pit11_wniosek.add_argument("--rok", type=int, required=True)
    place_pit11_wniosek.add_argument("--osoba", required=True, metavar="PESEL")
    place_pit11_wniosek.add_argument(
        "--data", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD",
        help="dzień, w którym pracownik złożył wniosek na piśmie",
    )
    from eliczydlo.core.kwoty import parsuj_kwote

    place_dywidenda = place_sub.add_parser(
        "dywidenda",
        help="dywidenda albo zaliczka na dywidendę wspólnikowi: 19 %% przy wypłacie (KSH art. 193-195)",
    )
    place_dywidenda.add_argument("--rodzaj", required=True, choices=["dywidenda", "zaliczka"])
    place_dywidenda.add_argument("--wspolnik", required=True, metavar="NAZWA")
    place_dywidenda.add_argument("--rok-obrotowy", type=int, required=True, metavar="RRRR")
    place_dywidenda.add_argument(
        "--uchwala", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD",
        help="dzień uchwały wspólników albo zarządu (zaliczka)",
    )
    place_dywidenda.add_argument(
        "--dzien-dywidendy", type=date.fromisoformat, default=None, metavar="RRRR-MM-DD",
        help="tylko dywidenda: dzień dywidendy w ciągu dwóch miesięcy od uchwały (KSH art. 193 § 3)",
    )
    place_dywidenda.add_argument("--kwota", required=True, type=parsuj_kwote, metavar="ZŁ")
    place_dywidenda.add_argument(
        "--wyplata", type=date.fromisoformat, default=None, metavar="RRRR-MM-DD",
        help="dzień wypłaty z uchwały; bez niego program odmawia",
    )
    place_dywidenda.add_argument(
        "--podstawa-zaliczki", type=parsuj_kwote, default=None, metavar="ZŁ",
        help="tylko zaliczka: zysk, od którego liczy się połowę (KSH art. 195 § 1)",
    )
    place_dywidenda.add_argument(
        "--podzial", type=int, default=None, metavar="NR",
        help="spółka na ryczałcie: numer pozycji podziału zysku z `estonski podstawa dodaj`",
    )
    place_dywidenda.add_argument(
        "--udzial", type=_procent, default=None, metavar="PROCENT",
        help="spółka na ryczałcie: udział wspólnika w zysku w procentach (art. 30a ust. 19 ustawy o PIT)",
    )
    place_odsetki = place_sub.add_parser(
        "odsetki-wspolnika",
        help="odsetki od pożyczki udzielonej spółce przez wspólnika: 19 %% przy wypłacie (PIT art. 30a ust. 1 pkt 1)",
    )
    place_odsetki.add_argument("--wspolnik", required=True, metavar="NAZWA")
    place_odsetki.add_argument("--kwota", required=True, type=parsuj_kwote, metavar="ZŁ")
    place_odsetki.add_argument(
        "--wyplata", type=date.fromisoformat, default=None, metavar="RRRR-MM-DD",
        help="dzień wypłaty odsetek; bez niego program odmawia",
    )
    from eliczydlo.uslugi import pozyczka_wspolnika as uslugi_pozyczka

    place_pozyczka = place_sub.add_parser(
        "pozyczka-wspolnika",
        help="pożyczka spółki z wspólnikiem: zwolniona od wspólnika, a dla wspólnika 0,5 %% płaci wspólnik (PCC art. 4 pkt 7)",
    )
    place_pozyczka.add_argument(
        "--kierunek", required=True, choices=list(uslugi_pozyczka.KIERUNKI),
        help="od_wspolnika: wspólnik pożycza spółce; dla_wspolnika: spółka pożycza wspólnikowi",
    )
    place_pozyczka.add_argument("--wspolnik", required=True, metavar="NAZWA")
    place_pozyczka.add_argument("--data", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD")
    place_pozyczka.add_argument("--kwota", required=True, type=parsuj_kwote, metavar="ZŁ")
    place_pit8 = place_sub.add_parser(
        "pit8", help="PIT-8C: program jej nie wystawia, podaje, gdzie złożyć"
    )
    place_pit8.add_argument("--rodzaj", required=True, choices=["8C"])
    place_pit8.add_argument("--rok", type=int, required=True)

    # --- pit37 ---
    from eliczydlo.podatki import pit37 as podatki_pit37

    pit37_parser = subparsers.add_parser(
        "pit37",
        help="JDG: informacje od płatników (PIT-11, PIT-11A, PIT-40A) i zestawienie PIT-37",
    )
    pit37_sub = pit37_parser.add_subparsers(dest="pit37_polecenie")
    pit37_dodaj_parser = pit37_sub.add_parser(
        "informacja-dodaj",
        help="zapisz informację od płatnika — każdą kwotę przepisz z dokumentu",
    )
    pit37_dodaj_parser.add_argument("--rok", type=int, required=True, help="rok podatkowy")
    pit37_dodaj_parser.add_argument(
        "--rodzaj", required=True, choices=list(podatki_pit37.RODZAJE_INFORMACJI)
    )
    pit37_dodaj_parser.add_argument("--platnik", required=True, help="nazwa płatnika")
    pit37_dodaj_parser.add_argument("--nip", required=True, help="NIP płatnika")
    pit37_dodaj_parser.add_argument(
        "--zrodlo", required=True, choices=list(podatki_pit37.ZRODLA),
        help="źródło przychodu (zasiłek z ZUS: inne_zrodla)",
    )
    pit37_dodaj_parser.add_argument("--przychod", required=True)
    pit37_dodaj_parser.add_argument("--koszty", required=True, help="koszty uzyskania przychodu")
    pit37_dodaj_parser.add_argument("--dochod", required=True)
    pit37_dodaj_parser.add_argument("--zaliczka", required=True, help="pobrana zaliczka")
    pit37_dodaj_parser.add_argument("--skladki", required=True, help="składki społeczne")
    pit37_dodaj_parser.add_argument("--uwagi", default=None)
    pit37_usun_parser = pit37_sub.add_parser(
        "informacja-usun", help="usuń błędnie przepisaną informację (ślad w dzienniku)"
    )
    pit37_usun_parser.add_argument("--id", type=int, required=True)
    pit37_lista_parser = pit37_sub.add_parser("lista", help="informacje od płatników")
    pit37_lista_parser.add_argument("--rok", type=int, default=None)
    pit37_zestawienie_parser = pit37_sub.add_parser(
        "zestawienie", help="sumy pozycji PIT-37 per źródło z informacji od płatników"
    )
    pit37_zestawienie_parser.add_argument("--rok", type=int, required=True)

    # --- straty z lat ubiegłych (art. 9 ust. 3) ---
    straty_parser = subparsers.add_parser(
        "straty",
        help="JDG: ewidencja strat z lat ubiegłych i ich odliczenia w PIT-36 / PIT-36L (art. 9 ust. 3)",
    )
    straty_sub = straty_parser.add_subparsers(dest="straty_polecenie")
    straty_sub.add_parser("lista", help="straty z odliczeniami i kwotą pozostałą do odliczenia")
    straty_dodaj = straty_sub.add_parser("dodaj", help="strata przepisana z zeznania za rok powstania")
    straty_dodaj.add_argument("--rok-powstania", type=int, required=True)
    straty_dodaj.add_argument("--kwota", required=True, help="strata w złotych i groszach")
    straty_dodaj.add_argument(
        "--odliczono-przed", required=True,
        help="kwota odliczona w zeznaniach sprzed roku 2026 (0, gdy nic nie odliczono)",
    )
    straty_dodaj.add_argument("--uwagi", default=None)
    straty_z_ksiag = straty_sub.add_parser(
        "z-ksiag", help="strata wyliczona z zamkniętych ksiąg roku (dochód ujemny)"
    )
    straty_z_ksiag.add_argument("--rok-powstania", type=int, required=True)
    straty_z_ksiag.add_argument(
        "--odliczono-przed", required=True,
        help="kwota odliczona w zeznaniach sprzed roku 2026 (0, gdy nic nie odliczono)",
    )
    straty_odlicz = straty_sub.add_parser("odlicz", help="odliczenie straty od dochodu roku")
    straty_odlicz.add_argument("--strata", type=int, required=True, help="numer z `straty lista`")
    straty_odlicz.add_argument("--rok", type=int, required=True, help="rok odliczenia")
    straty_odlicz.add_argument("--kwota", required=True)
    straty_odlicz.add_argument(
        "--jednorazowe", action="store_true",
        help="odliczenie jednorazowe (art. 9 ust. 3 pkt 2), zamiast odliczenia do udziału z pkt 1",
    )
    straty_maks = straty_sub.add_parser("maks", help="najwyższa kwota odliczenia straty za rok")
    straty_maks.add_argument("--strata", type=int, required=True)
    straty_maks.add_argument("--rok", type=int, required=True)
    straty_maks.add_argument("--jednorazowe", action="store_true")
    straty_usun_odliczenie = straty_sub.add_parser("usun-odliczenie", help="usuń błędne odliczenie")
    straty_usun_odliczenie.add_argument("--id", type=int, required=True)
    straty_usun = straty_sub.add_parser("usun", help="usuń stratę bez odliczeń")
    straty_usun.add_argument("--id", type=int, required=True)

    # --- estonski (estoński CIT, ryczałt od dochodów spółek) ---
    from eliczydlo.podatki import estonski as podatki_estonski

    estonski_parser = subparsers.add_parser(
        "estonski",
        help="estoński CIT: oświadczenia, zawiadomienie ZAW-RD, podstawa ryczałtu, wpłaty i CIT-8E",
    )
    estonski_sub = estonski_parser.add_subparsers(dest="estonski_polecenie", required=True)
    est_oswiadczenia = estonski_sub.add_parser(
        "oswiadczenia", help="odpowiedzi na warunki wejścia w ryczałt (art. 28j i 28k ustawy o CIT)"
    )
    est_oswiadczenia.add_argument("--od", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD",
                                  help="początek pierwszego roku w ryczałcie")
    est_oswiadczenia.add_argument("--tak", nargs="*", default=[], choices=podatki_estonski.KODY_OSWIADCZEN,
                                  help="warunki spełnione")
    est_oswiadczenia.add_argument("--nie", nargs="*", default=[], choices=podatki_estonski.KODY_OSWIADCZEN,
                                  help="warunki niespełnione (wtedy ZAW-RD się nie zapisze)")
    est_zawiadomienie = estonski_sub.add_parser(
        "zawiadomienie", help="zawiadomienie ZAW-RD: wybór ryczałtu w kartotece CIT (art. 28j ust. 1 pkt 7)"
    )
    est_zawiadomienie.add_argument("--od", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD")
    est_zawiadomienie.add_argument("--data-zlozenia", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD")
    est_zawiadomienie.add_argument(
        "--stawka", required=True, choices=podatki_estonski.STATUSY_STAWKI,
        help="maly i rozpoczynajacy: 10 %%, pozostaly: 20 %% (art. 28o ust. 1)",
    )
    est_podstawa = estonski_sub.add_parser("podstawa", help="pozycje podstawy ryczałtu i wpłaty")
    est_podstawa_sub = est_podstawa.add_subparsers(dest="estonski_podstawa_polecenie", required=True)
    est_dodaj = est_podstawa_sub.add_parser("dodaj", help="podział zysku, pokrycie straty, ukryte zyski, wydatki")
    est_dodaj.add_argument("--rodzaj", required=True, choices=podatki_estonski.RODZAJE_PODSTAWY)
    est_dodaj.add_argument("--data", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD",
                           help="data uchwały (podział, pokrycie) albo wypłaty lub wydatku")
    est_dodaj.add_argument("--kwota", required=True, metavar="ZŁ", help="kwota, np. 100000,00")
    est_dodaj.add_argument("--rok-zysku", type=int, default=None, metavar="RRRR",
                           help="rok zysku (tylko podział i pokrycie straty)")
    est_dodaj.add_argument("--opis", required=True, help="uchwała, dokument wypłaty albo wydatku")
    est_zaplac = est_podstawa_sub.add_parser("zaplac", help="wpłata ryczałtu od pozycji, w pełnych złotych")
    est_zaplac.add_argument("--id", required=True, type=int)
    est_zaplac.add_argument("--kwota", required=True, type=int, metavar="ZŁ")
    est_usun = est_podstawa_sub.add_parser(
        "usun", help="usunięcie błędnie wpisanej pozycji (bez wpłaty i bez dywidendy)"
    )
    est_usun.add_argument("--id", required=True, type=int)
    est_status = estonski_sub.add_parser(
        "status", help="stawka ryczałtu za rok: potwierdzenie na każdy rok (art. 28o ust. 1 ustawy o CIT)"
    )
    est_status.add_argument("--rok", required=True, type=int)
    est_status.add_argument(
        "--stawka", required=True, choices=podatki_estonski.STATUSY_STAWKI,
        help="maly i rozpoczynajacy: 10 %%, pozostaly: 20 %% (art. 28o ust. 1)",
    )
    est_zestawienie = estonski_sub.add_parser("zestawienie", help="zawiadomienia, oświadczenia i pozycje roku")
    est_zestawienie.add_argument("--rok", required=True, type=int)
    est_cit8e = estonski_sub.add_parser("cit8e", help="deklaracja CIT-8E za rok, walidowana schematem MF")
    est_cit8e.add_argument("--rok", required=True, type=int)
    est_cit8e.add_argument("--imie", required=True, help="osoba do kontaktu (P_224)")
    est_cit8e.add_argument("--nazwisko", required=True, help="osoba do kontaktu (P_225)")
    est_cit8e.add_argument("--data-wypelnienia", required=True, type=date.fromisoformat, metavar="RRRR-MM-DD",
                           help="data wypełnienia deklaracji (P_226), po końcu roku")
    est_cit8e.add_argument("--nadpisz", action="store_true", help="zastąp istniejący plik za rok")
    # --- edeklaracje (parser) ---
    dzialalnosc_parser = subparsers.add_parser(
        "dzialalnosc", help="zakończenie działalności: data i wykaz składników majątku (JDG), spis z natury też dla spółki cywilnej"
    )
    dzialalnosc_sub = dzialalnosc_parser.add_subparsers(dest="dzialalnosc_polecenie")
    dzialalnosc_zakonczenie_parser = dzialalnosc_sub.add_parser(
        "zakonczenie",
        help="zapisuje datę zakończenia w dzienniku i podaje blok do wklejenia do config.toml",
    )
    dzialalnosc_zakonczenie_parser.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD", help="ostatni dzień działalności"
    )
    dzialalnosc_spis_parser = dzialalnosc_sub.add_parser(
        "spis",
        help="spis z natury na dzień zakończenia, każda pozycja ze stawką VAT (art. 14 ust. 5 ustawy o VAT)",
    )
    dzialalnosc_spis_parser.add_argument(
        "--pozycja",
        action="append",
        metavar="NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA:STAWKA_VAT:ZBIOR",
        help=(
            "pozycja spisu, można podać wiele razy; stawka 23, 8, 5, 0 albo zw, a - gdy składnik nie ma VAT; "
            "zbiór remanent (w remanencie KPiR), spis_vat (tylko spis VAT, np. wyposażenie) albo oba"
        ),
    )
    dzialalnosc_spis_parser.add_argument(
        "--spis-pusty",
        action="store_true",
        help="spis bez towarów (wartość 0,00 zł), zamiast pozycji",
    )
    dzialalnosc_sub.add_parser(
        "stan",
        help="czy działalność ma datę zakończenia w configu i jakie z niej wynikają skutki (tylko odczyt)",
    )
    dzialalnosc_sub.add_parser(
        "wykaz",
        help="wykaz składników majątku na dzień zakończenia (art. 24 ust. 3a ustawy o PIT)",
    )

    przeksztalcenie_parser = subparsers.add_parser(
        "przeksztalcenie", help="przekształcenie JDG w spółkę: data wpisu do KRS i jego skutki"
    )
    przeksztalcenie_sub = przeksztalcenie_parser.add_subparsers(dest="przeksztalcenie_polecenie")
    przeksztalcenie_zapisz_parser = przeksztalcenie_sub.add_parser(
        "zapisz", help="zapisuje datę wpisu do KRS w dzienniku i podaje jej skutki"
    )
    przeksztalcenie_zapisz_parser.add_argument(
        "--data", required=True, metavar="RRRR-MM-DD", help="dzień wpisu spółki do KRS"
    )
    przeksztalcenie_spis_parser = przeksztalcenie_sub.add_parser(
        "spis",
        help="spis z natury na dzień wpisu (JDG), każda pozycja ze stawką VAT (art. 14 ust. 5 ustawy o VAT)",
    )
    przeksztalcenie_spis_parser.add_argument(
        "--pozycja",
        action="append",
        metavar="NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA:STAWKA_VAT:ZBIOR",
        help=(
            "pozycja spisu, można podać wiele razy; stawka 23, 8, 5, 0 albo zw, a - gdy składnik nie ma VAT; "
            "zbiór remanent (w remanencie KPiR), spis_vat (tylko spis VAT, np. wyposażenie) albo oba"
        ),
    )
    przeksztalcenie_spis_parser.add_argument(
        "--spis-pusty",
        action="store_true",
        help="spis bez towarów (wartość 0,00 zł), zamiast pozycji",
    )
    przeksztalcenie_sub.add_parser(
        "stan", help="data wpisu do KRS z bazy i jej skutki (tylko odczyt)"
    )
    przeksztalcenie_sub.add_parser(
        "wykaz",
        help="wykaz składników majątku na dzień wpisu (JDG, art. 24 ust. 3f ustawy o PIT)",
    )

    rr_parser = subparsers.add_parser(
        "rr", help="faktury VAT RR (art. 116 ustawy o VAT): rolnicy ryczałtowi, wystawienie, zapłata, lista"
    )
    rr_sub = rr_parser.add_subparsers(dest="rr_polecenie")
    rr_rolnik = rr_sub.add_parser("rolnik", help="rolnik ryczałtowy do faktur VAT RR")
    rr_rolnik_sub = rr_rolnik.add_subparsers(dest="rr_rolnik_polecenie")
    rr_rolnik_dodaj = rr_rolnik_sub.add_parser("dodaj", help="zapisz rolnika (PESEL albo NIP)")
    rr_rolnik_dodaj.add_argument("--nazwa", required=True, help="imię i nazwisko albo nazwa rolnika")
    rr_rolnik_dodaj.add_argument("--adres", required=True, help="adres zamieszkania rolnika")
    rr_rolnik_dodaj.add_argument("--pesel", default=None, help="PESEL rolnika (11 cyfr)")
    rr_rolnik_dodaj.add_argument("--nip", default=None, help="NIP rolnika (10 cyfr)")
    rr_rolnik_dodaj.add_argument(
        "--rachunek", default=None, help="numer NRB rolnika (26 cyfr), bez niego zwrot nie wchodzi do odliczenia"
    )
    rr_rolnik_dodaj.add_argument(
        "--data-oswiadczenia", required=True, metavar="YYYY-MM-DD", help="data oświadczenia rolnika (art. 116 ust. 3)"
    )
    rr_rolnik_dodaj.add_argument(
        "--wskazany-w-ksef",
        action="store_true",
        help="rolnik wskazał nabywcę w KSeF: faktura RR idzie wtedy wyłącznie przez KSeF",
    )
    rr_rolnik_sub.add_parser("lista", help="rolnicy ryczałtowi z numerami do `rr wystaw --rolnik`")
    rr_wystaw = rr_sub.add_parser("wystaw", help="wystaw fakturę VAT RR poza KSeF (bez księgowania)")
    rr_wystaw.add_argument("--rolnik", required=True, type=int, help="numer rolnika (`rr rolnik dodaj`)")
    rr_wystaw.add_argument("--data-nabycia", required=True, metavar="YYYY-MM-DD", help="dzień nabycia produktów")
    rr_wystaw.add_argument(
        "--data-wystawienia", default=None, metavar="YYYY-MM-DD", help="data wystawienia (domyślnie dzień nabycia)"
    )
    rr_wystaw.add_argument("--produkt", required=True, help="nazwa produktu rolnego, np. pszenica konsumpcyjna")
    rr_wystaw.add_argument(
        "--klasa-jakosc", required=True, help="klasa albo jakość produktu, np. klasa I albo II gatunek"
    )
    rr_wystaw.add_argument("--jednostka", required=True, help="jednostka miary, np. t albo kg")
    rr_wystaw.add_argument("--ilosc", required=True, help="ilość, np. 10 albo 10,5")
    rr_wystaw.add_argument("--cena", required=True, help="cena jednostkowa netto bez zwrotu, np. 1000,00")
    rr_wystaw.add_argument(
        "--nabycie-niezwiazane-z-dostawa",
        action="store_true",
        help="nabycie niezwiązane z dostawą opodatkowaną: zwrot nie wchodzi do odliczenia (art. 116 ust. 6 pkt 1)",
    )
    rr_zaplac = rr_sub.add_parser(
        "zaplac", help="zapłata faktury VAT RR: rejestr VAT zakupu i ocena prawa do zwrotu (zwrot bez prawa idzie w KPiR)"
    )
    rr_zaplac.add_argument("--id", required=True, type=int, help="numer faktury RR (`rr lista`)")
    rr_zaplac.add_argument("--data", required=True, metavar="YYYY-MM-DD", help="dzień zapłaty")
    rr_zaplac.add_argument(
        "--forma", required=True, choices=("przelew", "gotowka"), help="przelew na rachunek rolnika albo gotówka"
    )
    rr_zaplac.add_argument("--rachunek", default=None, help="numer NRB, na który poszła zapłata (przy przelewie)")
    rr_zaplac.add_argument(
        "--tytul",
        default=None,
        help="tytuł przelewu z numerem i datą faktury RR (art. 116 ust. 6 pkt 3); bez niego zwrot nie wchodzi do odliczenia",
    )
    rr_lista = rr_sub.add_parser("lista", help="faktury VAT RR i ich zapłata")
    rr_lista.add_argument("--rok", default=None, type=int, help="rok wystawienia (domyślnie wszystkie)")
    rr_pdf = rr_sub.add_parser("pdf", help="wydruk faktury VAT RR do PDF")
    rr_pdf.add_argument("--id", required=True, type=int, help="numer faktury RR")

    ryczalt_parser = subparsers.add_parser(
        "ryczalt", help="ewidencja przychodów ryczałtowca i JPK_EWP(4)"
    )
    ryczalt_sub = ryczalt_parser.add_subparsers(dest="ryczalt_polecenie")
    ryczalt_przychod_parser = ryczalt_sub.add_parser("przychod", help="przychody w ewidencji")
    ryczalt_przychod_sub = ryczalt_przychod_parser.add_subparsers(dest="ryczalt_przychod_polecenie")
    ryczalt_dodaj = ryczalt_przychod_sub.add_parser(
        "dodaj", help="zapisz przychód z punktem art. 12 ust. 1 ustawy o zryczałtowanym podatku dochodowym"
    )
    ryczalt_dodaj.add_argument("--data", required=True, metavar="YYYY-MM-DD", help="data uzyskania przychodu")
    ryczalt_dodaj.add_argument("--kwota", required=True, help="kwota przychodu, np. 1234,56")
    ryczalt_dodaj.add_argument(
        "--punkt", required=True, help="punkt art. 12 ust. 1: 1, 1b, 2, 2a, 2b, 3, 4, 5, 6 albo 7"
    )
    ryczalt_dodaj.add_argument("--dowod", required=True, help="numer dowodu, np. numer faktury")
    ryczalt_dodaj.add_argument(
        "--podmiot-powiazany",
        action="store_true",
        help="przychód od podmiotu powiązanego (wymagany dla punktu 1b; dla punktu 4 od 1.01.2027 r.)",
    )
    ryczalt_dodaj.add_argument(
        "--najem-prywatny",
        choices=["tak", "nie"],
        default=None,
        help="dla punktu 4 wymagane: tak to najem prywatny (art. 6 ust. 1a), nie to działalność (lit. b-g)",
    )
    ryczalt_dodaj.add_argument(
        "--data-wpisu", default=None, metavar="YYYY-MM-DD", help="data wpisu (domyślnie dziś)"
    )
    ryczalt_najem_ustaw = ryczalt_przychod_sub.add_parser(
        "najem-ustaw",
        help="ustal cechę najmu prywatnego wpisu punktu 4 sprzed migracji 0252 (cecha nieznana)",
    )
    ryczalt_najem_ustaw.add_argument("--id", required=True, type=int, help="numer wpisu punktu 4")
    ryczalt_najem_ustaw.add_argument("--najem", required=True, choices=["tak", "nie"])
    ryczalt_skoryguj = ryczalt_przychod_sub.add_parser(
        "skoryguj", help="korekta wpisu: osobny wiersz z kwotą ujemną, wskazujący wpis pierwotny"
    )
    ryczalt_skoryguj.add_argument("--id", required=True, type=int, help="numer wpisu korygowanego")
    ryczalt_skoryguj.add_argument(
        "--kwota", required=True, help="kwota korekty dodatnia, np. 1234,56 (program zapisze ją ze znakiem minus)"
    )
    ryczalt_skoryguj.add_argument("--data", required=True, metavar="YYYY-MM-DD", help="data uzyskania korekty")
    ryczalt_skoryguj.add_argument("--dowod", required=True, help="numer dowodu korekty")
    ryczalt_skoryguj.add_argument(
        "--data-wpisu", default=None, metavar="YYYY-MM-DD", help="data wpisu korekty (domyślnie dziś)"
    )
    ryczalt_ewidencja_parser = ryczalt_sub.add_parser("ewidencja", help="przychody roku")
    ryczalt_ewidencja_parser.add_argument("--rok", type=int, required=True)
    ryczalt_jpk_parser = ryczalt_sub.add_parser("jpk-ewp", help="JPK_EWP(4) za okres")
    ryczalt_jpk_parser.add_argument("--od", required=True, metavar="YYYY-MM-DD")
    ryczalt_jpk_parser.add_argument("--do", required=True, metavar="YYYY-MM-DD")
    ryczalt_jpk_parser.add_argument(
        "--pierwsze-zlozenie",
        action="store_true",
        help="CelZlozenia 1 (obligatoryjne złożenie po raz pierwszy): tylko za pełny, zakończony rok z obowiązkiem",
    )
    ryczalt_jpk_parser.add_argument(
        "--korekta",
        action="store_true",
        help="CelZlozenia 2 (korekta obligatoryjnego JPK za rok): tylko po zapisanym pierwszym pliku za ten rok",
    )
    ryczalt_zaliczka_parser = ryczalt_sub.add_parser(
        "zaliczka", help="ryczałt za miesiąc z ewidencji po odliczeniu składki zdrowotnej (art. 21 ust. 1)"
    )
    ryczalt_zaliczka_parser.add_argument("--miesiac", required=True, metavar="RRRR-MM")
    ryczalt_kwartalna_parser = ryczalt_sub.add_parser(
        "zaliczka-kwartalna",
        help="ryczałt za kwartał z ewidencji (art. 21 ust. 1a i 1b), dla profilu z wpłatami kwartalnymi",
    )
    ryczalt_kwartalna_parser.add_argument("--rok", type=int, required=True)
    ryczalt_kwartalna_parser.add_argument("--kwartal", type=int, required=True, choices=[1, 2, 3, 4])
    ryczalt_kwartalna_parser.add_argument(
        "--kurs-euro",
        default=None,
        metavar="KURS",
        help=(
            "kurs NBP euro z ostatniego dnia roku poprzedniego, np. 4,3770; wymagany, gdy działalność "
            "nie zaczęła się w tym roku"
        ),
    )
    ryczalt_zdrowotna_parser = ryczalt_sub.add_parser(
        "zdrowotna", help="składka zdrowotna ryczałtu za miesiąc (art. 81 ust. 2f)"
    )
    ryczalt_zdrowotna_parser.add_argument("--miesiac", required=True, metavar="RRRR-MM")
    ryczalt_roczna_parser = ryczalt_sub.add_parser(
        "zdrowotna-roczna", help="roczna składka zdrowotna ryczałtu i dopłata (art. 81 ust. 2e i 2g)"
    )
    ryczalt_roczna_parser.add_argument("--rok", type=int, required=True)
    ryczalt_roczna_parser.add_argument(
        "--miesiace", type=int, required=True, metavar="1-12", help="miesiące podlegania ubezpieczeniu w roku"
    )

    pit28_parser = ryczalt_sub.add_parser(
        "pit28", help="wydruk PIT-28 za rok z ewidencji; --xml zapisuje zeznanie do dane/eksport"
    )
    pit28_parser.add_argument("--rok", type=int, required=True)
    pit28_parser.add_argument(
        "--xml", action="store_true", help="zeznanie PIT-28(28) w XML do dane/eksport (wzór 2026)"
    )

    import_parser = subparsers.add_parser(
        "import-historii", help="import historii z innego programu (faktury FA(3))"
    )
    import_sub = import_parser.add_subparsers(dest="import_polecenie")

    import_fa3_parser = import_sub.add_parser(
        "fa3", help="podgląd faktur z plików XML FA(3); z --zatwierdz wstawienie do rejestru"
    )
    import_fa3_parser.add_argument(
        "pliki", nargs="+", metavar="PLIK", help="pliki XML FA(3) v1-0E (wzór MF 2025/06/25/13775)"
    )
    import_fa3_parser.add_argument(
        "--zatwierdz",
        action="store_true",
        help="po podglądzie wstaw faktury do rejestru importu (bez tego sam podgląd)",
    )

    import_lista_parser = import_sub.add_parser(
        "lista", help="pokaż rejestr zaimportowanej historii faktur"
    )
    import_lista_parser.add_argument("--rok", type=int, default=None, help="tylko jeden rok")

    edeklaracje_parser = subparsers.add_parser(
        "edeklaracje",
        help="bramka e-Deklaracji MF: wysyłka zeznania i UPO (tylko środowisko testowe)",
    )
    edeklaracje_sub = edeklaracje_parser.add_subparsers(dest="edeklaracje_polecenie")
    edeklaracje_wyslij_parser = edeklaracje_sub.add_parser(
        "wyslij",
        help="wyślij plik XML zeznania na bramkę TESTOWĄ danymi autoryzującymi i odbierz UPO",
    )
    edeklaracje_wyslij_parser.add_argument(
        "--plik", required=True, metavar="ŚCIEŻKA", help="plik XML zeznania (bez DaneAutoryzujace)"
    )
    edeklaracje_wyslij_parser.add_argument(
        "--kwota-przychodu",
        default=None,
        metavar="KWOTA",
        help="AWARYJNIE: przychód z zeznania/obliczenia podatku za rok (rok składania "
        "minus 2), 0 gdy za ten rok nic nie złożono; bez niej kwota idzie z "
        "config.toml [jpk] kwota_przychodu_2024 (tylko gdy rok kwoty to 2024). "
        "Argument zostaje w historii powłoki",
    )
    edeklaracje_wyslij_parser.add_argument(
        "--srodowisko",
        choices=["test", "prod"],
        default="test",
        help="prod jest odmawiane (brak dokumentu MF o przyjmowaniu PIT-36L przez bramkę SOAP)",
    )
    edeklaracje_wyslij_parser.add_argument("--rok", type=int, default=None, help="rok zeznania")
    edeklaracje_status_parser = edeklaracje_sub.add_parser(
        "status", help="sprawdź stan wysłanego dokumentu (requestUPO) i zapisz UPO"
    )
    edeklaracje_status_parser.add_argument(
        "--plik", required=True, metavar="ŚCIEŻKA", help="plik XML zeznania (UPO trafi obok)"
    )
    edeklaracje_status_parser.add_argument("--numer", required=True, help="numer referencyjny z wysyłki")
    edeklaracje_status_parser.add_argument(
        "--srodowisko", choices=["test", "prod"], default="test"
    )
    edeklaracje_status_parser.add_argument("--rok", type=int, default=None, help="rok zeznania")
    # --- edeklaracje (koniec parsera) ---

    args = parser.parse_args(argv)

    if args.version:
        print(f"eliczydlo {__version__}")
        return 0

    if args.polecenie is not None:
        # Serwer: timery i wrapper `eliczydlo` wychodzą do sieci
        # wyłącznie przez proxy, a hasło do niego jest w poświadczeniu
        # systemd — ta sama droga co worker (`klienci.sesja`). Config, którego
        # nie da się wczytać, zgłosi samo polecenie, więc tu go nie ruszamy.
        from eliczydlo.core import config as core_config_proxy
        from eliczydlo.klienci import sesja as sesja_proxy

        try:
            cfg_proxy = core_config_proxy.wczytaj(sciezka_config=args.config)
        except (KonfiguracjaError, OSError, ValueError):
            cfg_proxy = None
        if cfg_proxy is not None:
            sesja_proxy.ustaw_proxy_jesli_jest_poswiadczenie(cfg_proxy)

    if args.polecenie == "ordynacja":
        return _polecenie_ordynacja(args)
    if args.polecenie == "zdalnie":
        from eliczydlo.klienci import wykonawca_zdalny

        return wykonawca_zdalny.uruchom(sciezka_config=args.config)

    if args.polecenie == "mcp":
        # Konsument adapterów odczytu, nie nowy adapter: okno i strona
        # `mcp_serwer` nie znają, patrz docs/MCP-ODCZYT.md.
        from eliczydlo.mcp import serwer as mcp_serwer

        return mcp_serwer.uruchom(sciezka_config=args.config)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "pull":
        return _polecenie_ksef_pull(args)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "srodowisko-offline":
        return _polecenie_ksef_srodowisko_offline(args)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "dosylka":
        return _polecenie_ksef_dosylka(args)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "identyfikator-zbiorczy":
        return _polecenie_ksef_identyfikator_zbiorczy(args)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "przypadek":
        return _polecenie_ksef_przypadek(args)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "proby":
        return _polecenie_ksef_proby(args)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "rozstrzygnij":
        return _polecenie_ksef_rozstrzygnij(args)

    if (
        args.polecenie == "ksef"
        and getattr(args, "ksef_polecenie", None) == "rozstrzygnij-recznie"
    ):
        return _polecenie_ksef_rozstrzygnij_recznie(args)

    if args.polecenie == "ksef" and getattr(args, "ksef_polecenie", None) == "pomin":
        return _polecenie_ksef_pomin(args)

    if (
        args.polecenie == "ksef"
        and getattr(args, "ksef_polecenie", None) == "cofnij-pominiecie"
    ):
        return _polecenie_ksef_cofnij_pominiecie(args)

    if (
        args.polecenie == "ksef"
        and getattr(args, "ksef_polecenie", None) == "certyfikat-wniosek"
    ):
        return _polecenie_ksef_certyfikat_wniosek(args)

    if args.polecenie == "srodki-trwale":
        wynik_srodkow = _dyspozytor_srodkow_trwalych(args)
        if wynik_srodkow is not None:
            return wynik_srodkow

    if args.polecenie == "kpir":
        # Brama rodzaju księgi PRZED pierwszym dotknięciem bazy.
        # `kpir_polecenie is None` to samo `eliczydlo kpir` — polecenia
        # nie ma, więc nie ma czego odmawiać; niżej wypisuje się pomoc.
        if args.kpir_polecenie == "eksportuj":
            pod_brama = (
                args.kpir_eksportuj_co is not None
                and args.kpir_eksportuj_co not in _KPIR_EKSPORTUJ_POZA_BRAMA
            )
        elif args.kpir_polecenie == "srodek-trwaly":
            # Brama tej grupy biegnie WEWNĄTRZ niej i stoi we wspólnym
            # dyspozytorze `_dyspozytor_srodkow_trwalych` — tym samym,
            # który obsługuje grupę `srodki-trwale`. Druga jej kopia
            # tutaj rozjechałaby się z tamtą przy pierwszej zmianie.
            pod_brama = False
        else:
            pod_brama = args.kpir_polecenie is not None
        if pod_brama:
            odmowa = _brama_ksiege_kpir(args)
            if odmowa is not None:
                return odmowa

        if args.kpir_polecenie == "remanent":
            return _polecenie_kpir_remanent(args)
        if args.kpir_polecenie == "zaksieguj":
            if args.zaksieguj_typ == "zakup":
                return _polecenie_kpir_zaksieguj_zakup(args)
            if args.zaksieguj_typ == "zakup-zagraniczny":
                return _polecenie_kpir_zaksieguj_zakup_zagraniczny(args)
            if args.zaksieguj_typ == "przychod":
                return _polecenie_kpir_zaksieguj_przychod(args)
        if args.kpir_polecenie == "korekta-vat":
            return _polecenie_kpir_korekta_vat(args)
        if args.kpir_polecenie == "reprezentacja":
            return _polecenie_kpir_reprezentacja(args)
        if args.kpir_polecenie == "reguly-zakupu":
            if args.reguly_zakupu_polecenie == "lista":
                return _polecenie_kpir_reguly_zakupu_lista(args)
            if args.reguly_zakupu_polecenie == "podpowiedz":
                return _polecenie_kpir_reguly_zakupu_podpowiedz(args)
            if args.reguly_zakupu_polecenie == "zapisz":
                return _polecenie_kpir_reguly_zakupu_zapisz(args)
            if args.reguly_zakupu_polecenie == "usun":
                return _polecenie_kpir_reguly_zakupu_usun(args)
            if args.reguly_zakupu_polecenie == "odrzuc":
                return _polecenie_kpir_reguly_zakupu_odrzuc(args)
        if args.kpir_polecenie == "zamknij":
            return _polecenie_kpir_zamknij(args)
        if args.kpir_polecenie == "natura":
            return _polecenie_kpir_natura(args)
        if args.kpir_polecenie == "status":
            return _polecenie_kpir_status(args)
        if args.kpir_polecenie == "remanent-koncowy":
            return _polecenie_kpir_remanent_koncowy(args)
        if args.kpir_polecenie == "zamknij-rok":
            return _polecenie_kpir_zamknij_rok(args)
        if args.kpir_polecenie == "wydruk":
            return _polecenie_kpir_wydruk(args)
        if args.kpir_polecenie == "srodek-trwaly":
            # Alias — dosłownie ta sama droga co `srodki-trwale`.
            wynik_srodkow = _dyspozytor_srodkow_trwalych(args)
            if wynik_srodkow is not None:
                return wynik_srodkow

        if args.kpir_polecenie == "eksportuj":
            if args.kpir_eksportuj_co == "srodki-trwale":
                return _polecenie_kpir_eksportuj_srodki_trwale(args)
            if args.kpir_eksportuj_co == "remanenty":
                return _polecenie_kpir_eksportuj_remanenty(args)
            if args.kpir_eksportuj_co == "zamkniecia":
                return _polecenie_kpir_eksportuj_zamkniecia(args)

    if args.polecenie == "ksiegi":
        # Symetria bramy: cała grupa jest pojęciem ksiąg rachunkowych
        # (plan kont, dziennik, dekret, bilans otwarcia, amortyzacja
        # bilansowa, obroty i salda), więc jednoosobowa działalność
        # dostaje odmowę na każdym podpoleceniu bez wyjątku.
        if args.ksiegi_polecenie is not None:
            odmowa = _brama_ksiegi_handlowe(args)
            if odmowa is not None:
                return odmowa

        if args.ksiegi_polecenie == "okres":
            if args.ksiegi_okres_polecenie == "otworz":
                return _polecenie_ksiegi_okres_otworz(args)
            if args.ksiegi_okres_polecenie == "lista":
                return _polecenie_ksiegi_okres_lista(args)
        if args.ksiegi_polecenie == "likwidacja":
            if args.ksiegi_likwidacja_polecenie == "otworz":
                return _polecenie_ksiegi_likwidacja_otworz(args)
            if args.ksiegi_likwidacja_polecenie == "ogloszenie":
                return _polecenie_ksiegi_likwidacja_ogloszenie(args)
        if args.ksiegi_polecenie == "konto":
            if args.ksiegi_konto_polecenie == "zasiej":
                return _polecenie_ksiegi_konto_zasiej(args)
            if args.ksiegi_konto_polecenie == "lista":
                return _polecenie_ksiegi_konto_lista(args)
            if args.ksiegi_konto_polecenie == "dodaj":
                return _polecenie_ksiegi_konto_dodaj(args)
            if args.ksiegi_konto_polecenie == "zamknij":
                return _polecenie_ksiegi_konto_zamknij(args)
            if args.ksiegi_konto_polecenie == "znacznik":
                return _polecenie_ksiegi_konto_znacznik(args)
        if args.ksiegi_polecenie == "dekret":
            if args.ksiegi_dekret_polecenie == "ksieguj":
                return _polecenie_ksiegi_dekret_ksieguj(args)
            if args.ksiegi_dekret_polecenie == "lista":
                return _polecenie_ksiegi_dekret_lista(args)
            if args.ksiegi_dekret_polecenie == "storno":
                return _polecenie_ksiegi_dekret_storno(args)
            if args.ksiegi_dekret_polecenie == "sprzedaz":
                return _polecenie_ksiegi_dekret_sprzedaz(args)
            if args.ksiegi_dekret_polecenie == "zakup":
                return _polecenie_ksiegi_dekret_zakup(args)
        if args.ksiegi_polecenie == "rozrachunki":
            if args.ksiegi_rozrachunki_polecenie == "domknij":
                return _polecenie_ksiegi_rozrachunki_domknij(args)
        if args.ksiegi_polecenie == "bilans-otwarcia":
            return _polecenie_ksiegi_bilans_otwarcia(args)
        if args.ksiegi_polecenie == "amortyzacja":
            if args.ksiegi_amortyzacja_polecenie == "stawka":
                return _polecenie_ksiegi_amortyzacja_stawka(args)
            if args.ksiegi_amortyzacja_polecenie == "samochod":
                return _polecenie_ksiegi_amortyzacja_samochod(args)
            if args.ksiegi_amortyzacja_polecenie == "plan":
                return _polecenie_ksiegi_amortyzacja_plan(args)
            if args.ksiegi_amortyzacja_polecenie == "ksieguj":
                return _polecenie_ksiegi_amortyzacja_ksieguj(args)
        if args.ksiegi_polecenie == "polityka":
            if args.ksiegi_polityka_polecenie == "ustal":
                return _polecenie_ksiegi_polityka_ustal(args)
            if args.ksiegi_polityka_polecenie == "pokaz":
                return _polecenie_ksiegi_polityka_pokaz(args)
            if args.ksiegi_polityka_polecenie == "dokumentacja":
                return _polecenie_ksiegi_polityka_dokumentacja(args)
        if args.ksiegi_polecenie == "zamknij":
            return _polecenie_ksiegi_zamknij(args)
        if args.ksiegi_polecenie == "wynik-rozlicz":
            return _polecenie_ksiegi_wynik_rozlicz(args)
        if args.ksiegi_polecenie == "sprawozdanie":
            if getattr(args, "sprawozdanie_polecenie", None) == "xml":
                return _polecenie_ksiegi_sprawozdanie_xml(args)
            if getattr(args, "sprawozdanie_polecenie", None) == "tekst":
                return _polecenie_ksiegi_sprawozdanie_tekst(args)
            if args.okres is None:
                print(
                    "ksiegi sprawozdanie: podaj --okres ID (wydruk) albo podkomendę xml lub tekst.",
                    file=sys.stderr,
                )
                return 2
            return _polecenie_ksiegi_sprawozdanie(args)
        if args.ksiegi_polecenie == "osoba":
            if args.ksiegi_osoba_polecenie == "ustal":
                return _polecenie_ksiegi_osoba_ustal(args)
            if args.ksiegi_osoba_polecenie == "pokaz":
                return _polecenie_ksiegi_osoba_pokaz(args)
        if args.ksiegi_polecenie == "wydruk-dziennika":
            return _polecenie_ksiegi_wydruk_dziennika(args)
        if args.ksiegi_polecenie == "progi":
            return _polecenie_ksiegi_progi(args)
        if args.ksiegi_polecenie == "zatrudnienie":
            return _polecenie_ksiegi_zatrudnienie(args)
        if args.ksiegi_polecenie == "podpis":
            return _polecenie_ksiegi_podpis(args)
        if args.ksiegi_polecenie == "obroty":
            return _polecenie_ksiegi_obroty(args)
        if args.ksiegi_polecenie == "ksiega":
            return _polecenie_ksiegi_ksiega(args)

    if args.polecenie == "maly-podatnik":
        if args.maly_podatnik_polecenie == "kurs":
            if args.maly_podatnik_kurs_polecenie == "zapisz":
                return _polecenie_maly_podatnik_kurs_zapisz(args)
            if args.maly_podatnik_kurs_polecenie == "pokaz":
                return _polecenie_maly_podatnik_kurs_pokaz(args)

    if args.polecenie == "cit":
        # Cała grupa za bramą, bez wyjątków: nie ma tu ani jednego
        # polecenia, które by miało sens dla podmiotu płacącego PIT.
        # `podatki wplata --rodzaj zaliczka_cit` stoi POZA tą bramą i
        # tak zostaje — ewidencja wpłat jest jedna dla obu torów, tak
        # samo jak dla VAT-u (patrz `_PODATKI_POZA_BRAMA`).
        if args.cit_polecenie is not None:
            odmowa = _brama_cit(args)
            if odmowa is not None:
                return odmowa

        if args.cit_polecenie == "profil":
            if args.cit_profil_polecenie == "ustal":
                return _polecenie_cit_profil_ustal(args)
            if args.cit_profil_polecenie == "pokaz":
                return _polecenie_cit_profil_pokaz(args)
        if args.cit_polecenie == "roznica":
            if args.cit_roznica_polecenie == "dodaj":
                return _polecenie_cit_roznica_dodaj(args)
            if args.cit_roznica_polecenie == "usun":
                return _polecenie_cit_roznica_usun(args)
            if args.cit_roznica_polecenie == "lista":
                return _polecenie_cit_roznica_lista(args)
        if args.cit_polecenie == "zle-dlugi":
            if args.cit_zle_dlugi_polecenie == "kandydaci":
                return _polecenie_cit_zle_dlugi_kandydaci(args)
            if args.cit_zle_dlugi_polecenie == "ujmij":
                return _polecenie_cit_zle_dlugi_ujmij(args)
        if args.cit_polecenie == "samochod" and args.cit_samochod_polecenie == "nkup":
            return _polecenie_cit_samochod_nkup(args)
        if args.cit_polecenie == "stawka":
            if args.cit_stawka_polecenie == "potwierdz":
                return _polecenie_cit_stawka_potwierdz(args)
            if args.cit_stawka_polecenie == "pokaz":
                return _polecenie_cit_stawka_pokaz(args)
        if args.cit_polecenie == "art38ae":
            if args.cit_art38ae_polecenie == "odpowiedz":
                return _polecenie_cit_art38ae_odpowiedz(args)
            if args.cit_art38ae_polecenie == "kurs":
                return _polecenie_cit_art38ae_kurs(args)
        if args.cit_polecenie == "zaliczka":
            return _polecenie_cit_zaliczka(args)
        if args.cit_polecenie == "roczne":
            return _polecenie_cit_roczne(args)
        if args.cit_polecenie == "cit8":
            return _polecenie_cit8(args)

    if args.polecenie == "podatki":
        # Podatek dochodowy OSOBY FIZYCZNEJ i składka zdrowotna
        # przedsiębiorcy — spółka płaci CIT i ma dostać odmowę, a nie
        # wyliczenie PIT-u z pustej księgi. Wyjątki i ich powody:
        # `_PODATKI_POZA_BRAMA`.
        if (
            args.podatki_polecenie is not None
            and args.podatki_polecenie not in _PODATKI_POZA_BRAMA
        ):
            odmowa = _brama_kpir(args)
            if odmowa is not None:
                return odmowa

        if args.podatki_polecenie == "reguly":
            return _polecenie_podatki_reguly(args)
        if args.podatki_polecenie == "urzady":
            return _polecenie_podatki_urzady(args)
        if args.podatki_polecenie == "gotowosc":
            return _polecenie_podatki_gotowosc(args)
        if args.podatki_polecenie == "ile-odlozyc":
            return _polecenie_podatki_ile_odlozyc(args)
        if args.podatki_polecenie == "zaliczka":
            return _polecenie_podatki_zaliczka(args)
        if args.podatki_polecenie == "zaliczka-uproszczona":
            if args.zaliczka_uproszczona_polecenie == "zapisz":
                return _polecenie_podatki_zaliczka_uproszczona(args)
            if args.zaliczka_uproszczona_polecenie == "pokaz":
                return _polecenie_podatki_zaliczka_uproszczona(args)
        if args.podatki_polecenie == "pit36l":
            return _polecenie_podatki_pit36l(args)
        if args.podatki_polecenie == "pit36l-xml":
            return _polecenie_podatki_pit36l_xml(args)
        if args.podatki_polecenie == "pit36-xml":
            return _polecenie_podatki_pit36_xml(args)
        if args.podatki_polecenie == "pit36-dane":
            return _polecenie_podatki_pit36_dane(args)
        if args.podatki_polecenie == "pit36-ulgi":
            return _polecenie_podatki_pit36_ulgi(args)
        if args.podatki_polecenie == "pit36":
            return _polecenie_podatki_pit36(args)
        if args.podatki_polecenie == "danina-solidarnosciowa":
            return _polecenie_podatki_danina(args)
        if args.podatki_polecenie == "os-progi":
            return _polecenie_podatki_os_progi(args)
        if args.podatki_polecenie == "skladka-roczna":
            return _polecenie_podatki_skladka_roczna(args)
        if args.podatki_polecenie == "wplata":
            if args.wplata_polecenie == "dodaj":
                return _polecenie_podatki_wplata_dodaj(args)
            if args.wplata_polecenie == "usun":
                return _polecenie_podatki_wplata_usun(args)
            if args.wplata_polecenie == "przeklasyfikuj":
                return _polecenie_podatki_wplata_przeklasyfikuj(args)
            if args.wplata_polecenie == "lista":
                return _polecenie_podatki_wplata_lista(args)
            if args.wplata_polecenie == "uzupelnij-okres":
                return _polecenie_podatki_wplata_uzupelnij_okres(args)
        if args.podatki_polecenie == "decyzja":
            if args.decyzja_polecenie == "dodaj":
                return _polecenie_podatki_decyzja(args)
            if args.decyzja_polecenie == "lista":
                return _polecenie_podatki_decyzja(args)
            if args.decyzja_polecenie == "usun":
                return _polecenie_podatki_decyzja(args)
            if args.decyzja_polecenie == "zaplac":
                return _polecenie_podatki_decyzja(args)
        if args.podatki_polecenie == "rachunek-vat":
            if args.rachunek_polecenie == "wniosek-dodaj":
                return _polecenie_podatki_rachunek_vat(args)
            if args.rachunek_polecenie == "wniosek-postanowienie":
                return _polecenie_podatki_rachunek_vat(args)
            if args.rachunek_polecenie == "wniosek-lista":
                return _polecenie_podatki_rachunek_vat(args)
            if args.rachunek_polecenie == "obnizenie-dodaj":
                return _polecenie_podatki_rachunek_vat(args)
            if args.rachunek_polecenie == "obnizenie-usun":
                return _polecenie_podatki_rachunek_vat(args)
            if args.rachunek_polecenie == "obnizenie-lista":
                return _polecenie_podatki_rachunek_vat(args)
        if args.podatki_polecenie == "postepowanie" and args.postepowanie_polecenie == "dodaj":
            return _polecenie_podatki_postepowanie(args)
        if args.podatki_polecenie == "postepowanie" and args.postepowanie_polecenie == "zakoncz":
            return _polecenie_podatki_postepowanie(args)
        if args.podatki_polecenie == "postepowanie" and args.postepowanie_polecenie == "doreczenie":
            return _polecenie_podatki_postepowanie(args)
        if args.podatki_polecenie == "postepowanie" and args.postepowanie_polecenie == "lista":
            return _polecenie_podatki_postepowanie(args)
        if args.podatki_polecenie == "zawieszenie":
            if args.zawieszenie_polecenie == "dodaj":
                return _polecenie_podatki_zawieszenie(args)
            if args.zawieszenie_polecenie == "usun":
                return _polecenie_podatki_zawieszenie(args)
            if args.zawieszenie_polecenie == "lista":
                return _polecenie_podatki_zawieszenie(args)
            if args.zawieszenie_polecenie == "ustaw-kasowe":
                return _polecenie_podatki_zawieszenie(args)
            if args.zawieszenie_polecenie == "kontrahent-powiazany":
                return _polecenie_podatki_zawieszenie(args)
        if args.podatki_polecenie == "vat-kasowy":
            if args.vat_kasowy_polecenie == "zaplata":
                return _polecenie_podatki_vat_kasowy_zaplata(args)
            if args.vat_kasowy_polecenie == "zaplata-zakup":
                return _polecenie_podatki_vat_kasowy_zaplata_zakup(args)
        if args.podatki_polecenie == "profil":
            if args.profil_polecenie == "zapisz":
                return _polecenie_podatki_profil_zapisz(args)
            if args.profil_polecenie == "zaplanuj-zmiane":
                return _polecenie_podatki_profil_zaplanuj_zmiane(args)
            if args.profil_polecenie == "pokaz":
                return _polecenie_podatki_profil_pokaz(args)
            if args.profil_polecenie == "ustaw-metode-kasowa":
                return _polecenie_podatki_profil_ustaw_metode_kasowa(args)
            if args.profil_polecenie == "historia":
                return _polecenie_podatki_profil_historia(args)
            if args.profil_polecenie == "status":
                return _polecenie_podatki_profil_status(args)
        if args.podatki_polecenie == "zwiazek-zakupu":
            if args.zwiazek_polecenie == "lista":
                return _polecenie_podatki_zwiazek_lista(args)
            if args.zwiazek_polecenie == "ustaw":
                return _polecenie_podatki_zwiazek_ustaw(args)
            if args.zwiazek_polecenie == "cofnij":
                return _polecenie_podatki_zwiazek_cofnij(args)

    if args.polecenie == "korekty-vat":
        if args.korekty_vat_polecenie == "pojazd":
            return _polecenie_korekty_vat(args)
        if args.korekty_vat_polecenie == "zmiana-przeznaczenia":
            return _polecenie_korekty_vat(args)
        if args.korekty_vat_polecenie == "ulga-zle-dlugi":
            return _polecenie_korekty_vat(args)
        if args.korekty_vat_polecenie == "proporcja":
            return _polecenie_korekty_vat(args)
        if args.korekty_vat_polecenie == "vat26":
            return _polecenie_korekty_vat(args)

    if args.polecenie == "vat-spolki":
        if args.vat_spolki_polecenie == "ustal":
            return _polecenie_vat_spolki_ustal(args)
        if args.vat_spolki_polecenie == "lista":
            return _polecenie_vat_spolki_lista(args)

    if args.polecenie == "rozliczenie":
        # BEZ `_brama_kpir`: to świadome zdjęcie odmowy, nie jej przeoczenie.
        # Kroki 1–5 i 7 procesu miesięcznego — dokumenty miesiąca,
        # duplikaty, bank, kontrola ksiąg, wysyłka JPK_V7M i domknięcie —
        # spółka ma tak samo jak jednoosobowa działalność.
        #
        # `uslugi.rozliczenie.stan_miesiaca` rozgałęzia się dziś w środku
        # (wzorzec `jpk/v7m.py:399-424`): spółce liczy
        # zaliczkę CIT, jej własne kontrole bilansowe i jej okres
        # obrotowy, a PIT-36L i składki zdrowotnej przedsiębiorcy nie
        # pokazuje wcale. Brama toru KPiR została tam, gdzie jest
        # naprawdę potrzebna — w funkcjach liczących PIT i piszących
        # `kpir_wpis`.
        if args.rozliczenie_polecenie == "status":
            return _polecenie_rozliczenie_status(args)
        if args.rozliczenie_polecenie == "skrzynka":
            return _polecenie_rozliczenie_skrzynka(args)
        if args.rozliczenie_polecenie == "zaleglosci":
            return _polecenie_rozliczenie_zaleglosci(args)
        if args.rozliczenie_polecenie == "pulpit":
            return _polecenie_rozliczenie_pulpit(args)
        if args.rozliczenie_polecenie == "kalendarz":
            return _polecenie_rozliczenie_kalendarz(args)
        if args.rozliczenie_polecenie == "domknij":
            return _polecenie_rozliczenie_domknij(args)

    if args.polecenie == "dokumenty":
        if getattr(args, "dokumenty_polecenie", None) == "dodaj":
            return _polecenie_dokumenty_dodaj(args)
        if getattr(args, "dokumenty_polecenie", None) == "lezace":
            return _polecenie_dokumenty_lezace(args)
        if getattr(args, "dokumenty_polecenie", None) == "wersje":
            return _polecenie_dokumenty_wersje(args)
        if getattr(args, "dokumenty_polecenie", None) == "ustaw-date":
            return _polecenie_dokumenty_ustaw_date(args)
        if getattr(args, "dokumenty_polecenie", None) == "powiaz":
            return _polecenie_dokumenty_powiaz(args)

    if args.polecenie == "harmonogram":
        if getattr(args, "harmonogram_polecenie", None) == "pokaz":
            return _polecenie_harmonogram_pokaz(args)
        if getattr(args, "harmonogram_polecenie", None) == "sprawdz":
            return _polecenie_harmonogram_sprawdz(args)

    if args.polecenie == "backup":
        if getattr(args, "backup_polecenie", None) == "zrzut":
            return _polecenie_backup_zrzut(args)
        if getattr(args, "backup_polecenie", None) == "sprawdz":
            return _polecenie_backup_sprawdz(args)

    if args.polecenie == "aktualizacja":
        if getattr(args, "aktualizacja_polecenie", None) == "sprawdz":
            return _polecenie_aktualizacja_sprawdz(args)
        if getattr(args, "aktualizacja_polecenie", None) == "kopia":
            return _polecenie_aktualizacja_kopia(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "wystaw":
        return _polecenie_faktury_wystaw(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "podobna":
        return _polecenie_faktury_podobna(args)

    if (
        args.polecenie == "faktury"
        and getattr(args, "faktury_polecenie", None) == "wystaw-z-planu"
    ):
        return _polecenie_faktury_wystaw_z_planu(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "cykliczne":
        if args.cykliczne_polecenie == "dodaj":
            return _polecenie_faktury_cykliczne_dodaj(args)
        if args.cykliczne_polecenie == "lista":
            return _polecenie_faktury_cykliczne_lista(args)
        if args.cykliczne_polecenie == "zatrzymaj":
            return _polecenie_faktury_cykliczne_stan(args, zatrzymaj=True)
        if args.cykliczne_polecenie == "wznow":
            return _polecenie_faktury_cykliczne_stan(args, zatrzymaj=False)
        if args.cykliczne_polecenie == "uruchom":
            return _polecenie_faktury_cykliczne_uruchom(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "plan":
        if args.plan_polecenie == "lista":
            return _polecenie_faktury_plan_lista(args)
        if args.plan_polecenie == "podgląd":
            return _polecenie_faktury_plan_podglad(args)
        if args.plan_polecenie == "odrzuc":
            return _polecenie_faktury_plan_odrzuc(args)
        if args.plan_polecenie == "wznow":
            return _polecenie_faktury_plan_wznow(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) in ("zaliczka", "rozliczenie"):
        return _polecenie_faktury_zaliczkowa(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "koryguj":
        # Tor (KPiR albo księgi spółki) wybiera `_polecenie_faktury_koryguj`.
        return _polecenie_faktury_koryguj(args)

    if args.polecenie == "faktury" and (
        getattr(args, "faktury_polecenie", None) == "odrzucone"
    ):
        return _polecenie_faktury_odrzucone(args)

    if args.polecenie == "faktury" and (
        getattr(args, "faktury_polecenie", None) == "niezaksiegowane"
    ):
        return _polecenie_faktury_niezaksiegowane(args)

    if args.polecenie == "faktury" and (
        getattr(args, "faktury_polecenie", None) == "dokoncz-ksiegowanie"
    ):
        return _polecenie_faktury_dokoncz_ksiegowanie(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "wykonanie-zaliczki":
        return _polecenie_faktury_wykonanie_zaliczki(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "email":
        return _polecenie_faktury_email(args)

    if args.polecenie == "faktury" and getattr(args, "faktury_polecenie", None) == "teka":
        return _polecenie_faktury_teka(args)

    if args.polecenie == "faktury" and (
        getattr(args, "faktury_polecenie", None) == "wezwanie"
    ):
        return _polecenie_faktury_wezwanie(args)

    if args.polecenie == "faktury" and (
        getattr(args, "faktury_polecenie", None) == "wezwanie-wystaw"
    ):
        return _polecenie_faktury_wezwanie_wystaw(args)

    if args.polecenie == "vat-ue":
        return _polecenie_vat_ue(args)

    if args.polecenie == "oss":
        return _polecenie_oss(args)

    if args.polecenie == "zlozenia":
        if getattr(args, "zlozenia_polecenie", None) == "dodaj":
            return _polecenie_zlozenia_dodaj(args)
        if getattr(args, "zlozenia_polecenie", None) == "lista":
            return _polecenie_zlozenia_lista(args)
        if getattr(args, "zlozenia_polecenie", None) == "zestawienie":
            return _polecenie_zlozenia_zestawienie(args)
        if getattr(args, "zlozenia_polecenie", None) == "status":
            return _polecenie_zlozenia_status(args)

    if args.polecenie == "zus":
        if getattr(args, "zus_polecenie", None) == "dra-kedu":
            return _polecenie_zus_dra_kedu(args)
        if getattr(args, "zus_polecenie", None) == "zgloszenie":
            return _polecenie_zus_zgloszenie(args)
        if getattr(args, "zus_polecenie", None) == "wyrejestrowanie":
            return _polecenie_zus_wyrejestrowanie(args)
        if getattr(args, "zus_polecenie", None) == "zgloszenie-platnika":
            return _polecenie_zus_zgloszenie_platnika(args)
        if getattr(args, "zus_polecenie", None) == "zgloszenie-wspolnika":
            return _polecenie_zus_zgloszenie_wspolnika(args)
        if getattr(args, "zus_polecenie", None) == "dra-rca-kedu":
            return _polecenie_zus_dra_rca_kedu(args)
        if getattr(args, "zus_polecenie", None) == "dra-rca-kedu-zlozenie":
            return _polecenie_zus_dra_rca_kedu_zlozenie(args)

    if args.polecenie == "wyposazenie":
        # Ewidencja wyposażenia towarzyszy KPiR (kolumna 15 księgi); tor
        # ksiąg rachunkowych nie ma jej odpowiednika, więc odmowa przed
        # otwarciem bazy.
        odmowa = _brama_kpir(args)
        if odmowa is not None:
            return odmowa
        if getattr(args, "wyposazenie_polecenie", None) == "dodaj":
            return _polecenie_wyposazenie_dodaj(args)
        if getattr(args, "wyposazenie_polecenie", None) == "lista":
            return _polecenie_wyposazenie_lista(args)

    if args.polecenie == "podmiot":
        if getattr(args, "podmiot_polecenie", None) == "zaloz":
            return _polecenie_podmiot_zaloz(args)
        if getattr(args, "podmiot_polecenie", None) == "lista":
            return _polecenie_podmiot_lista(args)
        if getattr(args, "podmiot_polecenie", None) == "zarejestruj":
            return _polecenie_podmiot_zarejestruj(args)

    if args.polecenie == "sekrety" and (
        getattr(args, "sekrety_polecenie", None) == "zaszyfruj-haslo-p12"
    ):
        return _polecenie_sekrety_zaszyfruj_haslo_p12(args)

    if args.polecenie == "sekrety" and (
        getattr(args, "sekrety_polecenie", None) == "zaszyfruj-haslo-smtp"
    ):
        return _polecenie_sekrety_zaszyfruj_haslo_smtp(args)

    if args.polecenie == "kontrahenci" and getattr(args, "kontrahenci_polecenie", None) == "sprawdz":
        return _polecenie_kontrahenci_sprawdz(args)

    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "sprawdz-rachunek"
    ):
        return _polecenie_kontrahenci_sprawdz_rachunek(args)

    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "dodaj"
    ):
        return _polecenie_kontrahenci_dodaj(args)

    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "lista"
    ):
        return _polecenie_kontrahenci_lista(args)

    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "do-zaplaty"
    ):
        return _polecenie_kontrahenci_do_zaplaty(args)

    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "zaw-nr"
    ):
        return _polecenie_kontrahenci_zaw_nr(args)

    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "zaplata-bez-rachunku"
    ):
        return _polecenie_kontrahenci_zaplata_bez_rachunku(args)

    if args.polecenie == "kurs" and getattr(args, "kurs_polecenie", None) == "uzupelnij":
        return _polecenie_kurs_uzupelnij(args)
    if args.polecenie == "kurs" and getattr(args, "kurs_polecenie", None) == "nbp":
        return _polecenie_kurs_nbp(args)
    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "sprawdz-gus"
    ):
        return _polecenie_kontrahenci_sprawdz_gus(args)

    if args.polecenie == "kontrahenci" and (
        getattr(args, "kontrahenci_polecenie", None) == "sprawdz-vies"
    ):
        return _polecenie_kontrahenci_sprawdz_vies(args)

    if args.polecenie == "pozycje":
        if args.pozycje_polecenie == "dodaj":
            return _polecenie_pozycje_dodaj(args)
        if args.pozycje_polecenie == "lista":
            return _polecenie_pozycje_lista(args)
        if args.pozycje_polecenie == "cena":
            return _polecenie_pozycje_cena(args)
        if args.pozycje_polecenie == "dezaktywuj":
            return _polecenie_pozycje_stan(args, aktywna=False)
        if args.pozycje_polecenie == "aktywuj":
            return _polecenie_pozycje_stan(args, aktywna=True)


    if args.polecenie == "jpk":
        # Pod bramą stoi WYŁĄCZNIE `pkpir` — struktura JPK_PKPiR(3) jest
        # księgą przychodów i rozchodów przepisaną do XML-a. Reszta
        # grupy przechodzi dla obu form: `v7m`/`wyslij`/`uzgodnij` to
        # VAT, a `st` to ewidencja środków trwałych, którą składa każdy
        # podatnik obowiązany przesyłać JPK_V7M (patrz nagłówek
        # `jpk/st.py`). Okno mówi to samo: `VAT i JPK` ma domyślne
        # `OBIE_KSIEGI`.
        if args.jpk_polecenie == "pkpir":
            odmowa = _brama_ksiege_kpir(args)
            if odmowa is not None:
                return odmowa

        if args.jpk_polecenie == "v7m":
            return _polecenie_jpk_v7m(args)
        if args.jpk_polecenie == "v7k":
            return _polecenie_jpk_v7k(args)
        if args.jpk_polecenie == "wyslij-v7k":
            return _polecenie_jpk_wyslij_v7k(args)
        if args.jpk_polecenie == "wyslij":
            return _polecenie_jpk_wyslij(args)
        if args.jpk_polecenie == "uzgodnij":
            return _polecenie_jpk_uzgodnij(args)
        if args.jpk_polecenie == "podglad":
            return _polecenie_jpk_podglad(args)
        if args.jpk_polecenie == "podglad-upo":
            return _polecenie_jpk_podglad_upo(args)
        if args.jpk_polecenie == "pkpir":
            return _polecenie_jpk_pkpir(args)
        if args.jpk_polecenie == "st":
            return _polecenie_jpk_st(args)
        if args.jpk_polecenie == "przenies-upo":
            return _polecenie_jpk_przenies_upo(args)
        if args.jpk_polecenie == "zamknij-probe":
            return _polecenie_jpk_zamknij_probe(args)
        if args.jpk_polecenie == "kr-pd" and args.jpk_kr_pd_polecenie == "generuj":
            return _jpk_kr_pd_generuj(args)
        if args.jpk_polecenie == "kr-pd" and args.jpk_kr_pd_polecenie == "podglad":
            return _jpk_kr_pd_podglad(args)
        if args.jpk_polecenie == "kr-pd" and args.jpk_kr_pd_polecenie == "potwierdz-zera":
            return _jpk_kr_pd_potwierdz_zera(args)
        if args.jpk_polecenie == "kr-pd" and args.jpk_kr_pd_polecenie == "potwierdz-zakres":
            return _jpk_kr_pd_potwierdz_zakres(args)

    if args.polecenie == "bank":
        if args.bank_polecenie in ("import-mt940", "import-csv"):
            return _polecenie_bank_import(args)
        if args.bank_polecenie == "dopasuj":
            return _polecenie_bank_dopasuj(args)
        if args.bank_polecenie == "rozstrzygnij":
            return _polecenie_bank_rozstrzygnij(args)
        if args.bank_polecenie == "eksportuj":
            return _polecenie_bank_eksportuj(args)
        if args.bank_polecenie == "rozrachunki":
            return _polecenie_bank_rozrachunki(args)
        if args.bank_polecenie == "rachunek":
            if args.rachunek_polecenie == "dodaj":
                return _polecenie_bank_rachunek_dodaj(args)
            if args.rachunek_polecenie == "ustaw-domyslny":
                return _polecenie_bank_rachunek_ustaw_domyslny(args)
            if args.rachunek_polecenie == "ustaw-walute":
                return _polecenie_bank_rachunek_ustaw_walute(args)
            if args.rachunek_polecenie == "lista":
                return _polecenie_bank_rachunek_lista(args)
            if args.rachunek_polecenie == "dezaktywuj":
                return _polecenie_bank_rachunek_dezaktywuj(args)
        if args.bank_polecenie == "propozycje":
            if args.propozycje_polecenie == "lista":
                return _polecenie_bank_propozycje(args)
            if args.propozycje_polecenie == "zatwierdz":
                return _polecenie_bank_propozycje_zatwierdz(args)
            if args.propozycje_polecenie == "odrzuc":
                return _polecenie_bank_propozycje_odrzuc(args)
            if args.propozycje_polecenie == "cofnij":
                return _polecenie_bank_propozycje_cofnij(args)
            if args.propozycje_polecenie == "decyzje":
                return _polecenie_bank_propozycje_decyzje(args)
        if args.bank_polecenie == "regula":
            if args.regula_polecenie == "lista":
                return _polecenie_bank_regula_lista(args)
            if args.regula_polecenie == "dodaj":
                return _polecenie_bank_regula_dodaj(args)
            if args.regula_polecenie == "usun":
                return _polecenie_bank_regula_usun(args)
        if args.bank_polecenie == "salda":
            if args.salda_polecenie == "rozstrzygnij":
                return _polecenie_bank_salda_rozstrzygnij(args)
            return _polecenie_bank_salda(args)

    if args.polecenie == "prognoza":
        if args.prognoza_polecenie == "gotowki":
            return _polecenie_prognoza_gotowki(args)

    if args.polecenie == "rejestr-vat":
        if args.rejestr_vat_polecenie == "eksportuj-sprzedaz":
            return _polecenie_rejestr_vat_eksportuj_sprzedaz(args)
        if args.rejestr_vat_polecenie == "eksportuj-zakup":
            return _polecenie_rejestr_vat_eksportuj_zakup(args)
        if args.rejestr_vat_polecenie == "dokument-wewnetrzny":
            return _polecenie_rejestr_vat_dokument_wewnetrzny(args)
        if args.rejestr_vat_polecenie == "dokument-wewnetrzny-anuluj":
            return _polecenie_rejestr_vat_dokument_wewnetrzny_anuluj(args)
        if args.rejestr_vat_polecenie == "nabycie-wnt":
            return _polecenie_rejestr_vat_nabycie_wnt(args)
        if args.rejestr_vat_polecenie == "nabycie-import":
            return _polecenie_rejestr_vat_nabycie_import(args)
        if args.rejestr_vat_polecenie == "nabycie-odliczenie":
            return _polecenie_rejestr_vat_nabycie_odliczenie(args)
        if args.rejestr_vat_polecenie == "import-uslug-odliczenie":
            return _polecenie_rejestr_vat_import_uslug_odliczenie(args)
        if args.rejestr_vat_polecenie == "dowod-wdt":
            return _polecenie_rejestr_vat_dowod_wdt(args)
        if args.rejestr_vat_polecenie == "stawka-krajowa":
            return _polecenie_rejestr_vat_stawka_krajowa(args)
        if args.rejestr_vat_polecenie == "raport-kasy":
            return _polecenie_rejestr_vat_raport_kasy(args)
        if args.rejestr_vat_polecenie == "raport-kasy-usun":
            return _polecenie_rejestr_vat_raport_kasy_usun(args)

    # --- parytet z oknem ---
    # Bramy rodzaju księgi grup `kpir` i `podatki` biegną wyżej, w ich
    # własnych blokach, dla KAŻDEGO podpolecenia spoza list wyjątków —
    # tutaj dochodzi tylko polecenie, które je przeszło.
    if args.polecenie == "rozliczenie" and args.rozliczenie_polecenie == "kontrola-zakoncz":
        return _polecenie_rozliczenie_kontrola_zakoncz(args)
    if args.polecenie == "podatki":
        if args.podatki_polecenie == "profil-ubezpieczonego":
            return _polecenie_podatki_profil_ubezpieczonego(args)
        if args.podatki_polecenie == "okres-ubezpieczenia":
            return _polecenie_podatki_okres_ubezpieczenia(args)
        if args.podatki_polecenie == "okres-zamknij":
            return _polecenie_podatki_okres_zamknij(args)
        if args.podatki_polecenie == "okres-podstawa":
            return _polecenie_podatki_okres_podstawa(args)
        if args.podatki_polecenie == "mzp-zapisz":
            return _polecenie_podatki_mzp_zapisz(args)
        if args.podatki_polecenie == "wspolnik-okres":
            return _polecenie_podatki_wspolnik_okres(args)
        if args.podatki_polecenie == "wspolnik-zamknij":
            return _polecenie_podatki_wspolnik_zamknij(args)
        if args.podatki_polecenie == "wspolnik-skladka":
            return _polecenie_podatki_wspolnik_skladka(args)
        if args.podatki_polecenie == "ulga-skladkowa":
            return _polecenie_podatki_ulga_skladkowa(args)
        if args.podatki_polecenie == "skladka-reczna":
            return _polecenie_podatki_skladka_reczna(args)
        if args.podatki_polecenie == "podstawa-etatu":
            return _polecenie_podatki_podstawa_etatu(args)
        if args.podatki_polecenie == "wydruk-skladki":
            return _polecenie_podatki_wydruk_skladki(args)
        if args.podatki_polecenie == "qr-przelew":
            return _polecenie_podatki_qr_przelew(args)
        if args.podatki_polecenie == "mzp-podstawa":
            return _polecenie_podatki_mzp_podstawa(args)
    if args.polecenie == "podsumowanie":
        # Tor KPiR: dochód księgi, zaliczka PIT i składka przedsiębiorcy
        # są pojęciami księgi podatkowej — spółka dostaje odmowę z bramy,
        # zanim cokolwiek policzy się albo otworzy.
        odmowa = _brama_kpir(args, prefiks="ODMOWA")
        if odmowa is not None:
            return odmowa
        if args.podsumowanie_polecenie == "miesiac":
            return _polecenie_podsumowanie_miesiac(args)
        if args.podsumowanie_polecenie == "pdf":
            return _polecenie_podsumowanie_pdf(args)
        if args.podsumowanie_polecenie == "email":
            return _polecenie_podsumowanie_email(args)
    if args.polecenie == "dokumenty":
        if getattr(args, "dokumenty_polecenie", None) == "duplikat":
            return _polecenie_dokumenty_duplikat(args)
        if getattr(args, "dokumenty_polecenie", None) == "nie-duplikat":
            return _polecenie_dokumenty_nie_duplikat(args)
    if (
        args.polecenie == "kpir"
        and args.kpir_polecenie == "eksportuj"
        and args.kpir_eksportuj_co == "ksiega"
    ):
        return _polecenie_kpir_eksportuj_ksiega(args)
    if args.polecenie == "backup":
        if getattr(args, "backup_polecenie", None) == "integralnosc":
            return _polecenie_backup_integralnosc(args)
        if getattr(args, "backup_polecenie", None) == "pliki":
            return _polecenie_backup_pliki(args)
    if args.polecenie == "ustawienia":
        if args.ustawienia_polecenie == "firma":
            return _polecenie_ustawienia_firma(args)
        if args.ustawienia_polecenie == "srodowisko-ksef":
            return _polecenie_ustawienia_srodowisko_ksef(args)
    if args.polecenie == "monitoring":
        if args.monitoring_polecenie == "stan":
            return _polecenie_monitoring_stan(args)
        if args.monitoring_polecenie == "potwierdz":
            return _polecenie_monitoring_potwierdz(args)
    if args.polecenie == "zdarzenia" and args.zdarzenia_polecenie == "dodaj":
        return _polecenie_zdarzenia(args)
    if args.polecenie == "zdarzenia" and args.zdarzenia_polecenie == "pkd-potwierdz":
        return _polecenie_zdarzenia(args)
    if args.polecenie == "diagnostyka" and args.diagnostyka_polecenie == "stan":
        return _polecenie_diagnostyka_stan(args)
    if args.polecenie == "serwis":
        if args.serwis_polecenie == "przepisz-sciezki":
            return _polecenie_serwis_przepisz_sciezki(args)
        if args.serwis_polecenie == "sprawdz-pliki":
            return _polecenie_serwis_sprawdz_pliki(args)
        if args.serwis_polecenie == "migruj":
            return _polecenie_serwis_migruj(args)
    if args.polecenie == "web":
        if args.web_polecenie == "konto-zaloz":
            return _polecenie_web_konto_zaloz(args)
        if args.web_polecenie == "konto-odblokuj":
            return _polecenie_web_konto_odblokuj(args)
        if args.web_polecenie == "konto-resetuj-2fa":
            return _polecenie_web_konto_resetuj_2fa(args)
        if args.web_polecenie == "konto-zmien-haslo":
            return _polecenie_web_konto_zmien_haslo(args)
    if args.polecenie == "umowy":
        if args.umowy_polecenie == "dodaj":
            return _polecenie_umowy_dodaj(args)
        if args.umowy_polecenie == "lista":
            return _polecenie_umowy_lista(args)
        if args.umowy_polecenie == "zamknij":
            return _polecenie_umowy_zamknij(args)
    if args.polecenie == "place":
        if args.place_polecenie == "umowa":
            if args.place_umowa_polecenie == "dodaj":
                return _polecenie_place_umowa_dodaj(args)
            if args.place_umowa_polecenie == "lista":
                return _polecenie_place_umowa_lista(args)
            if args.place_umowa_polecenie == "zakoncz":
                return _polecenie_place_umowa_zakoncz(args)
            if args.place_umowa_polecenie == "zwolnienie":
                return _polecenie_place_umowa_zwolnienie(args)
            if args.place_umowa_polecenie == "skoryguj":
                return _polecenie_place_umowa_skoryguj(args)
        if args.place_polecenie == "stopa-wypadkowa":
            if args.place_stopa_polecenie == "dodaj":
                return _polecenie_place_stopa_dodaj(args)
            if args.place_stopa_polecenie == "zakoncz":
                return _polecenie_place_stopa_zakoncz(args)
            if args.place_stopa_polecenie == "skoryguj":
                return _polecenie_place_stopa_skoryguj(args)
            if args.place_stopa_polecenie == "lista":
                return _polecenie_place_stopa_lista(args)
        if args.place_polecenie == "iwa":
            if args.place_iwa_polecenie == "potwierdz":
                return _polecenie_place_iwa_potwierdz(args)
        if args.place_polecenie == "osoba":
            if args.place_osoba_polecenie == "status":
                return _polecenie_place_osoba_status(args)
            if args.place_osoba_polecenie == "dane":
                return _polecenie_place_osoba_dane(args)
        if args.place_polecenie == "znacznik":
            if args.place_znacznik_polecenie == "ustaw":
                return _polecenie_place_znacznik_ustaw(args)
        if args.place_polecenie == "zfss":
            if args.place_zfss_polecenie == "dobrowolny":
                return _polecenie_place_zfss_dobrowolny(args)
            if args.place_zfss_polecenie == "zestawienie":
                return _polecenie_place_zfss_zestawienie(args)
        if args.place_polecenie == "pfron":
            if args.place_pfron_polecenie == "zestawienie":
                return _polecenie_place_pfron_zestawienie(args)
        if args.place_polecenie == "ift1r":
            if args.place_ift1r_polecenie == "zestawienie":
                return _polecenie_place_ift1r_zestawienie(args)
        if args.place_polecenie == "rezydencja":
            if args.place_rezydencja_polecenie == "ustaw":
                return _polecenie_place_rezydencja_ustaw(args)
            if args.place_rezydencja_polecenie == "lista":
                return _polecenie_place_rezydencja_lista(args)
        if args.place_polecenie == "wplata":
            return _polecenie_place_wplata(args)
        if args.place_polecenie == "fep" and args.place_fep_polecenie == "ustaw":
            return _polecenie_place_fep_ustaw(args)
        if args.place_polecenie == "fep" and args.place_fep_polecenie == "zakoncz":
            return _polecenie_place_fep_zakoncz(args)
        if args.place_polecenie == "zasilek-zus":
            if args.place_zasilek_polecenie == "dodaj":
                return _polecenie_place_zasilek_zus(args)
            if args.place_zasilek_polecenie == "usun":
                return _polecenie_place_zasilek_zus_usun(args)
        if args.place_polecenie == "nieobecnosci":
            return _polecenie_place_nieobecnosci(args)
        if args.place_polecenie == "nkup":
            return _polecenie_place_nkup(args)
        if args.place_polecenie == "lista":
            if args.place_lista_polecenie == "utworz":
                return _polecenie_place_lista_utworz(args)
            if args.place_lista_polecenie == "pozycja":
                return _polecenie_place_lista_pozycja(args)
            if args.place_lista_polecenie == "nieobecnosc":
                return _polecenie_place_lista_nieobecnosc(args)
            if args.place_lista_polecenie == "ewidencja":
                return _polecenie_place_lista_ewidencja(args)
            if args.place_lista_polecenie == "ekwiwalent":
                return _polecenie_place_lista_ekwiwalent(args)
            if args.place_lista_polecenie == "nieobecnosc-usun":
                return _polecenie_place_lista_nieobecnosc_usun(args)
            if args.place_lista_polecenie == "pozycja-usun":
                return _polecenie_place_lista_pozycja_usun(args)
            if args.place_lista_polecenie == "usun":
                return _polecenie_place_lista_usun(args)
            if args.place_lista_polecenie == "zatwierdz":
                return _polecenie_place_lista_zatwierdz(args)
            if args.place_lista_polecenie == "przekazanie-ppk":
                return _polecenie_place_lista_przekazanie_ppk(args)
            if args.place_lista_polecenie == "zaksieguj":
                return _polecenie_place_lista_zaksieguj(args)
            if args.place_lista_polecenie == "wydruk":
                return _polecenie_place_lista_wydruk(args)
            if args.place_lista_polecenie == "spis":
                return _polecenie_place_lista_spis(args)
            if args.place_lista_polecenie == "pozycje":
                return _polecenie_place_lista_pozycje(args)
        if args.place_polecenie == "pit11-adres":
            return _polecenie_place_pit11_adres(args)
        if args.place_polecenie == "pit11":
            return _polecenie_place_pit11(args)
        if args.place_polecenie == "pit11-wniosek":
            return _polecenie_place_pit11_wniosek(args)
        if args.place_polecenie == "dywidenda":
            return _polecenie_place_dywidenda(args)
        if args.place_polecenie == "odsetki-wspolnika":
            return _polecenie_place_odsetki_wspolnika(args)
        if args.place_polecenie == "pozyczka-wspolnika":
            return _polecenie_place_pozyczka_wspolnika(args)
        if args.place_polecenie == "pit8":
            return _polecenie_place_pit8(args)
    if args.polecenie == "place" and args.place_polecenie == "pit4r" and args.place_pit4r_polecenie is not None:
        if args.place_pit4r_polecenie == "zbuduj":
            return _polecenie_place_pit4r_zbuduj(args)
        if args.place_pit4r_polecenie == "zapisz":
            return _polecenie_place_pit4r_zapisz(args)
        if args.place_pit4r_polecenie == "odnotuj":
            return _polecenie_place_pit4r_odnotuj(args)
    if args.polecenie == "place" and args.place_polecenie == "pit8ar" and args.place_pit8ar_polecenie is not None:
        if args.place_pit8ar_polecenie == "wpisz":
            return _polecenie_place_pit8ar_wpisz(args)
        if args.place_pit8ar_polecenie == "zbuduj":
            return _polecenie_place_pit8ar_zbuduj(args)
        if args.place_pit8ar_polecenie == "usun":
            return _polecenie_place_pit8ar_usun(args)
        if args.place_pit8ar_polecenie == "pokaz":
            return _polecenie_place_pit8ar_pokaz(args)
        if args.place_pit8ar_polecenie == "zapisz":
            return _polecenie_place_pit8ar_zapisz(args)
    if args.polecenie == "pit37" and args.pit37_polecenie is not None:
        # Dochody osoby fizycznej spoza firmy — spółka dostaje odmowę
        # przed otwarciem bazy, jak grupa `podatki`.
        odmowa = _brama_kpir(args)
        if odmowa is not None:
            return odmowa
        if args.pit37_polecenie == "informacja-dodaj":
            return _polecenie_pit37_informacja_dodaj(args)
        if args.pit37_polecenie == "informacja-usun":
            return _polecenie_pit37_informacja_usun(args)
        if args.pit37_polecenie == "lista":
            return _polecenie_pit37_lista(args)
        if args.pit37_polecenie == "zestawienie":
            return _polecenie_pit37_zestawienie(args)

    if args.polecenie == "estonski":
        return _polecenie_estonski(args)

    if args.polecenie == "dzialalnosc" and args.dzialalnosc_polecenie is not None:
        # Spis z natury na dzień zakończenia sporządza też spółka cywilna (art. 14 ust. 5 ustawy o VAT),
        # więc idzie bramą księgi. Zakończenie, stan i wykaz (art. 24 ust. 3a ustawy o PIT) zostają przy PIT.
        brama = _brama_ksiege_kpir if args.dzialalnosc_polecenie == "spis" else _brama_kpir
        odmowa = brama(args)
        if odmowa is not None:
            return odmowa
        if args.dzialalnosc_polecenie == "zakonczenie":
            return _polecenie_dzialalnosc_zakonczenie(args)
        if args.dzialalnosc_polecenie == "spis":
            return _polecenie_dzialalnosc_spis(args)
        if args.dzialalnosc_polecenie == "stan":
            return _polecenie_dzialalnosc_stan(args)
        if args.dzialalnosc_polecenie == "wykaz":
            return _polecenie_dzialalnosc_wykaz(args)

    if args.polecenie == "przeksztalcenie" and args.przeksztalcenie_polecenie is not None:
        if args.przeksztalcenie_polecenie == "zapisz":
            return _polecenie_przeksztalcenie(args)
        if args.przeksztalcenie_polecenie == "spis":
            return _polecenie_przeksztalcenie(args)
        if args.przeksztalcenie_polecenie == "stan":
            return _polecenie_przeksztalcenie(args)
        if args.przeksztalcenie_polecenie == "wykaz":
            return _polecenie_przeksztalcenie(args)

    if args.polecenie == "rr" and args.rr_polecenie is not None:
        # Zapłata faktury RR księguje zakup w KPiR, więc wymaga księgi podatkowej jak `kpir`.
        odmowa = _brama_ksiege_kpir(args)
        if odmowa is not None:
            return odmowa
        if args.rr_polecenie == "rolnik" and args.rr_rolnik_polecenie in ("dodaj", "lista"):
            return _polecenie_rr(args)
        if args.rr_polecenie in ("wystaw", "zaplac", "lista", "pdf"):
            return _polecenie_rr(args)

    if args.polecenie == "ryczalt":
        if args.ryczalt_polecenie == "przychod" and args.ryczalt_przychod_polecenie == "dodaj":
            return _polecenie_ryczalt_dodaj(args)
        if args.ryczalt_polecenie == "przychod" and args.ryczalt_przychod_polecenie == "skoryguj":
            return _polecenie_ryczalt_skoryguj(args)
        if args.ryczalt_polecenie == "przychod" and args.ryczalt_przychod_polecenie == "najem-ustaw":
            return _polecenie_ryczalt_najem_ustaw(args)
        if args.ryczalt_polecenie == "ewidencja":
            return _polecenie_ryczalt_ewidencja(args)
        if args.ryczalt_polecenie == "jpk-ewp":
            return _polecenie_ryczalt_jpk_ewp(args)
        if args.ryczalt_polecenie == "zaliczka":
            return _polecenie_ryczalt_zaliczka(args)
        if args.ryczalt_polecenie == "zaliczka-kwartalna":
            return _polecenie_ryczalt_zaliczka_kwartalna(args)
        if args.ryczalt_polecenie == "zdrowotna":
            return _polecenie_ryczalt_zdrowotna(args)
        if args.ryczalt_polecenie == "zdrowotna-roczna":
            return _polecenie_ryczalt_zdrowotna_roczna(args)
        if args.ryczalt_polecenie == "pit28":
            return _polecenie_ryczalt_pit28(args)

    if args.polecenie == "straty" and args.straty_polecenie is not None:
        # Strata z art. 9 to strata ze źródła działalności, więc JDG z KPiR;
        # spółka dostaje odmowę przed otwarciem bazy, jak grupy `pit37`.
        odmowa = _brama_kpir(args)
        if odmowa is not None:
            return odmowa
        if args.straty_polecenie == "lista":
            return _polecenie_straty_lista(args)
        if args.straty_polecenie == "dodaj":
            return _polecenie_straty_dodaj(args)
        if args.straty_polecenie == "z-ksiag":
            return _polecenie_straty_z_ksiag(args)
        if args.straty_polecenie == "odlicz":
            return _polecenie_straty_odlicz(args)
        if args.straty_polecenie == "maks":
            return _polecenie_straty_maks(args)
        if args.straty_polecenie == "usun-odliczenie":
            return _polecenie_straty_usun_odliczenie(args)
        if args.straty_polecenie == "usun":
            return _polecenie_straty_usun(args)

    if args.polecenie == "import-historii" and args.import_polecenie is not None:
        if args.import_polecenie == "fa3":
            return _polecenie_import_historii_fa3(args)
        if args.import_polecenie == "lista":
            return _polecenie_import_historii_lista(args)

    # --- edeklaracje (dyspozytor) ---
    if args.polecenie == "edeklaracje":
        if getattr(args, "edeklaracje_polecenie", None) in ("wyslij", "status"):
            return _polecenie_edeklaracje(args)
    # --- edeklaracje (koniec dyspozytora) ---

    if args.polecenie == "spolka" and args.spolka_polecenie is not None:
        odmowa = _brama_spolki_cywilnej(args)
        if odmowa is not None:
            return odmowa
        if args.spolka_polecenie == "wspolnik" and args.spolka_wspolnik_polecenie == "dodaj":
            return _polecenie_spolka_wspolnik_dodaj(args)
        if args.spolka_polecenie == "wspolnik" and args.spolka_wspolnik_polecenie == "popraw":
            return _polecenie_spolka_wspolnik_popraw(args)
        if args.spolka_polecenie == "wspolnik" and args.spolka_wspolnik_polecenie == "zakoncz":
            return _polecenie_spolka_wspolnik_zakoncz(args)
        if args.spolka_polecenie == "wspolnik" and args.spolka_wspolnik_polecenie == "lista":
            return _polecenie_spolka_wspolnik_lista(args)
        if args.spolka_polecenie == "zaliczki" and args.spolka_zaliczki_polecenie == "policz":
            return _polecenie_spolka_zaliczki_policz(args)
        if args.spolka_polecenie == "zaliczki" and args.spolka_zaliczki_polecenie == "lista":
            return _polecenie_spolka_zaliczki_lista(args)

    if args.polecenie == "podmiot" and args.podmiot_polecenie == "zmiana-danych":
        return _polecenie_podmiot_zmiana_danych(args)
    if args.polecenie == "podatki-lokalne" and args.podatki_lokalne_polecenie == "zapisz":
        return _polecenie_podatki_lokalne_zapisz(args)
    if args.polecenie == "podatki-lokalne" and args.podatki_lokalne_polecenie == "stan":
        return _polecenie_podatki_lokalne_stan(args)
    if args.polecenie == "czynnosci-cywilnoprawne" and args.czynnosci_polecenie == "zapisz":
        return _polecenie_czynnosci_cywilnoprawne_zapisz(args)
    if args.polecenie == "czynnosci-cywilnoprawne" and args.czynnosci_polecenie == "lista":
        return _polecenie_czynnosci_cywilnoprawne_lista(args)

    if args.polecenie == "sme" and args.sme_polecenie == "pokaz":
        return _polecenie_sme(args)
    if args.polecenie == "sme" and args.sme_polecenie == "ustaw":
        return _polecenie_sme(args)
    if args.polecenie == "sme" and args.sme_polecenie == "kurs":
        return _polecenie_sme(args)
    if args.polecenie == "sme" and args.sme_polecenie == "kurs-waluty":
        return _polecenie_sme(args)
    if args.polecenie == "sme" and args.sme_polecenie == "informacja":
        return _polecenie_sme(args)
    if args.polecenie == "sme" and args.sme_polecenie == "zlozenie":
        return _polecenie_sme(args)
    if args.polecenie == "plik" and args.plik_polecenie == "ponow":
        return _polecenie_plik_ponow(args)

    parser.print_help()
    return 0


def _brama_spolki_cywilnej(args: argparse.Namespace) -> int | None:
    """Grupa `spolka` tylko dla spółki cywilnej. Odmowa pada przed otwarciem bazy."""
    from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

    return _brama_rodzaju_ksiegi(args, uslugi_spolka.wymagaj_spolki_cywilnej)


def _polecenie_spolka_wspolnik_dodaj(args: argparse.Namespace) -> int:
    """`spolka wspolnik dodaj --nazwa N --udzial L/M --forma F`: udział wpisuje człowiek."""
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
    from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

    cfg, conn = _otworz_baze(args)
    try:
        wspolnik = uslugi_spolka.dodaj_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "spolka wspolnik dodaj"),
            nazwa=args.nazwa,
            udzial=args.udzial,
            forma_opodatkowania=args.forma,
            obowiazuje_od=args.od_dnia,
        )
    except (ValueError, NieprawidloweDaneError, KonfiguracjaError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Wspólnik id={wspolnik.id} {wspolnik.nazwa}: udłiał {wspolnik.udzial.numerator}/"
        f"{wspolnik.udzial.denominator}, {wspolnik.forma_opodatkowania}."
    )
    conn.close()
    return 0


def _polecenie_spolka_wspolnik_lista(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import KonfiguracjaError
    from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

    cfg, conn = _otworz_baze(args)
    try:
        lista = uslugi_spolka.wspolnicy(cfg, conn)
    except KonfiguracjaError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    if not lista:
        print("Brak wspólników. Dodaj: spolka wspolnik dodaj --nazwa N --udzial L/M --forma liniowy --od-dnia RRRR-MM-DD")
    for w in lista:
        od = "brak (popraw wpis)" if w.obowiazuje_od is None else w.obowiazuje_od.isoformat()
        do = "bez końca" if w.obowiazuje_do is None else w.obowiazuje_do.isoformat()
        print(
            f"{w.id}  {w.nazwa}  udział {w.udzial.numerator}/{w.udzial.denominator}  {w.forma_opodatkowania}"
            f"  od {od}  do {do}"
        )
    conn.close()
    return 0


def _polecenie_spolka_wspolnik_popraw(args: argparse.Namespace) -> int:
    """`spolka wspolnik popraw --id N --udzial L/M --forma F --od-dnia D`: poprawka wpisu. Ta sama usługa co okno i strona."""
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
    from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

    cfg, conn = _otworz_baze(args)
    try:
        wspolnik = uslugi_spolka.popraw_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "spolka wspolnik popraw"),
            wspolnik_id=args.id,
            udzial=args.udzial,
            forma_opodatkowania=args.forma,
            obowiazuje_od=args.od_dnia,
        )
    except (ValueError, NieprawidloweDaneError, KonfiguracjaError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(
        f"Poprawiono wspólnika id={wspolnik.id} {wspolnik.nazwa}: udział {wspolnik.udzial.numerator}/"
        f"{wspolnik.udzial.denominator}, {wspolnik.forma_opodatkowania}, od {args.od_dnia}."
    )
    conn.close()
    return 0


def _polecenie_spolka_wspolnik_zakoncz(args: argparse.Namespace) -> int:
    """`spolka wspolnik zakoncz --id N --do-dnia D`: ostatni dzień udziału. Ta sama usługa co okno i strona."""
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
    from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

    cfg, conn = _otworz_baze(args)
    try:
        wspolnik = uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=_kontekst(cfg, "spolka wspolnik zakoncz"),
            wspolnik_id=args.id,
            obowiazuje_do=args.do_dnia,
        )
    except (ValueError, NieprawidloweDaneError, KonfiguracjaError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    print(f"Zakończono udział wspólnika id={wspolnik.id} {wspolnik.nazwa} z dniem {args.do_dnia}.")
    conn.close()
    return 0


def _polecenie_spolka_zaliczki_policz(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_spolka.policz_zaliczki(
            cfg, conn, kontekst=_kontekst(cfg, "spolka zaliczki policz"), miesiac=args.miesiac
        )
    except (KonfiguracjaError, NieprawidloweDaneError) as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    for z in wynik:
        print(
            f"{z.miesiac}  {z.nazwa}  dochód udziału {formatuj_kwote(z.dochod_udzialu)} zł, "
            f"podstawa narastająco {z.podstawa_narastajaco_zl} zł, "
            f"zaliczka {formatuj_kwote(z.zaliczka)} zł (stawka {z.stawka * 100}%)"
        )
    conn.close()
    return 0


def _polecenie_spolka_zaliczki_lista(args: argparse.Namespace) -> int:
    from eliczydlo.bledy import KonfiguracjaError
    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

    cfg, conn = _otworz_baze(args)
    try:
        wynik = uslugi_spolka.zaliczki(cfg, conn, args.miesiac)
    except KonfiguracjaError as e:
        print(f"BŁĄD: {e}")
        conn.close()
        return 1
    if not wynik:
        print(f"Brak zapisanych zaliczek wspólników za {args.miesiac}.")
    for z in wynik:
        print(f"{z.miesiac}  {z.nazwa}  zaliczka {formatuj_kwote(z.zaliczka)} zł")
    conn.close()
    return 0



if __name__ == "__main__":
    sys.exit(main())
