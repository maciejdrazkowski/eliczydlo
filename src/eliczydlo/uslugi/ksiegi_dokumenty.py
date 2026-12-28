"""Dokument spółki w księgach: dekretacja faktury, kompozycja
„wystaw → KSeF → zadekretuj → zasil rejestr VAT", storno przy korekcie i
domknięcie rozrachunku po dopasowaniu bankowym.


## Dlaczego to jest OSOBNY moduł, a nie gałąź w `uslugi.faktury`

Macierz mówi wprost: kompozycja dla spółki ma być „osobną funkcją,
wybieraną po formie prawnej w warstwie usług". Gałąź w
`uslugi.faktury.wystaw_i_zaksieguj` znaczyłaby `if spółka` w module,
który obsługuje jednoosobową działalność — a granica, której ten moduł
pilnuje, brzmi: `uslugi/faktury.py` i `kpir/**` nie dostają ani jednego
warunku o formie prawnej. Osobny plik czyni tę granicę widoczną:
`uslugi.faktury` nie importuje tego modułu i nie ma powodu, żeby kiedyś
zaczął.

Rozgałęzienie mieszka TUTAJ, w jednej funkcji `wymagaj_ksiegi_handlowe`,
i pyta o `cfg.rodzaj_ksiegi` — czyli o odpowiedź WYPROWADZONĄ z formy
prawnej (`core.config.RODZAJ_KSIEGI`), nie o samą formę. Dzięki temu
dopisanie trzeciej formy prawnej prowadzącej pełne księgi nie wymaga
zmiany ani jednej linii tego pliku.

## Co robi kompozycja i czego NIE robi

Robi to samo, co `uslugi.faktury.wystaw_i_zaksieguj` dla KPiR, z jedną
podmianą w środku: zamiast wpisu KPiR powstaje DEKRET. Wszystko inne —
wystawienie, wysyłka do KSeF, PDF, rejestr VAT, eksport audytowy —
zostaje bez zmian, bo to są te same czynności niezależnie od formy
prawnej podmiotu.

## Zakup: dekret i rejestr VAT razem albo wcale

`zadekretuj_fakture_zakupu` robi DWIE rzeczy jednym wywołaniem, w JEDNEJ
transakcji: dekret w dzienniku (Wn koszt, Wn 222, Ma dostawca) i wiersz w
rejestrze VAT zakupu. Zasada jest przepisana z toru KPiR
(`uslugi.kpir.zaksieguj_zakup_i_eksportuj`), gdzie brzmi: „Koszt w
księdze i podatek naliczony w rejestrze VAT muszą powstać razem albo
wcale. Osobno: koszt w KPIR bez wpisu w rejestrze daje deklarację
niezgodną z księgą, a program nie ma czym takiej rozbieżności wykryć."

W księgach rachunkowych ta rozbieżność jest tym samym defektem pod inną
nazwą: konto 222 obciążone kwotą, której deklaracja VAT nie wykaże.
Dlatego przepisana jest ZASADA, nie kod — tor KPiR pisze do `kpir_wpis`,
ten pisze do `dekret`/`zapis`, a wspólne mają wyłącznie to, że drugim
skutkiem obu jest ten sam wiersz `rejestr_vat_zakup`.

NIE robi bilansu otwarcia, amortyzacji bilansowej ani ewidencji CIT.
Wszystkie trzy powstały gdzie indziej i tak zostaje: bilans otwarcia i
druga stawka amortyzacji w `ksiegi`, CIT w `podatki/cit.py` i
`uslugi/cit.py`. Dołożenie ich tutaj byłoby drugą drogą do tych
samych tabel.

## Domknięcie rozrachunku po dopasowaniu bankowym

To jest punkt, który migracja 0034 odłożyła jawnie: „nie automatyzuje
domknięcia rozrachunku po dopasowaniu bankowym; most «faktura → dekret»
jest przedmiotem osobnej zmiany o dekretacji". Most powstał (`ksiegi.dekretacja`),
więc automat da się zbudować bez zgadywania: `bank.dopasowanie` wiąże
pozycję wyciągu z FAKTURĄ, `dokument` wiąże fakturę z dowodem, a
`dekret.dokument_id` wiąże dowód z dekretem — łańcuch jest pełny i w
żadnym ogniwie nie ma dopasowania po kwocie ani po dacie.

`bank/**` nie dostaje ani jednej zmiany: ten moduł CZYTA `wyciag_pozycja`
przez `ksiegi.rozrachunki.pozycje_wyciagu_bez_rozliczenia` i pisze
wyłącznie do ksiąg. Reguła 6 architektury z drugiej strony.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable, Mapping

import httpx

from eliczydlo.bledy import (
    BladFormularzaFakturyError,
    FakturyError,
    KonfiguracjaError,
    KsiegiError,
    NieprawidloweDaneError,
)
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.config import FORMY_PRAWNE, RODZAJ_KSIEGI, Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury import korekta as faktury_korekta
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury import wizualizacja
from eliczydlo.faktury.model import DaneFaktury
from eliczydlo.faktury.numeracja import Seria
from eliczydlo.faktury.widok import WierszFaktury, faktury_roku
from eliczydlo.faktury.wystaw import (
    OfflinePrzypadek,
    TrybWystawienia,
    WynikWystawienia,
)
from eliczydlo.kpir.model import NAZWA_SPRZEDAWCY_TESTOWEGO
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba as ksiegi_osoba
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.kursy import nbp as kursy_nbp
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.ksiegi.dekretacja import KwotyDokumentu, SchematDekretu
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat.model import PrawoDoOdliczenia
from eliczydlo.terminarz.swieta import ostatni_dzien_roboczy_przed
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi.faktury import FakturaNiezaksiegowana
from eliczydlo.bank.dopasowanie import waluta_wyciagu
from eliczydlo.bank.rachunki import znormalizuj_rachunek_wlasny
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi.zakup_kwarantanna import wymagaj_xsd_zakupu

__all__ = [
    "DomkniecieRozrachunku",
    "PominietaPozycja",
    "WynikDekretacjiFaktury",
    "WynikDekretacjiZakupu",
    "WynikDokonczeniaDekretacji",
    "WynikDomkniecia",
    "WynikWystawieniaIZadekretowania",
    "dokoncz_dekretacje",
    "domknij_rozrachunki_z_wyciagu",
    "niezaksiegowane_w_ksiegach",
    "prowadzi_ksiegi_handlowe",
    "koryguj_zadekretuj_i_zasil_rejestr",
    "wiersze_roku_z_brakami_w_ksiegach",
    "wymagaj_ksiegi_handlowe",
    "wymagaj_terminu_platnosci",
    "wystaw_zadekretuj_i_zasil_rejestr",
    "sprawdz_przed_numerem",
    "wycofaj_wiersz_vat_zakupu_i_eksportuj",
    "zadekretuj_fakture_sprzedazy",
    "zadekretuj_fakture_zakupu",
]

#: Rodzaj księgi, dla którego dekretacja ma sens. Pytanie idzie o
#: `cfg.rodzaj_ksiegi`, nie o `cfg.forma_prawna` — patrz docstring modułu.
RODZAJ_KSIEGI_DEKRETOWANEJ = "ksiegi_handlowe"


def wymagaj_ksiegi_handlowe(cfg: Konfiguracja) -> None:
    """Odmawia dekretacji podmiotowi, który nie prowadzi ksiąg.

    To jest CAŁE rozgałęzienie po formie prawnej w tym torze. Nie ma go
    ani w `ksiegi/**` (moduły domenowe nie wiedzą o formach prawnych),
    ani w `uslugi/faktury.py`, ani w `kpir/**`."""
    if cfg.rodzaj_ksiegi == RODZAJ_KSIEGI_DEKRETOWANEJ:
        return
    raise KonfiguracjaError(
        f"Podmiot o forma_prawna = {cfg.forma_prawna!r} prowadzi "
        f"{cfg.rodzaj_ksiegi!r}, a nie księgi rachunkowe — nie ma dziennika "
        "księgowań, w którym miałby powstać dekret.\n"
        "CO ZROBIĆ: fakturę jednoosobowej działalności księguje "
        "`uslugi.faktury.wystaw_i_zaksieguj` (wpis KPiR). Forma prawna jest "
        "tożsamością podmiotu i nie zmienia się przełącznikiem — spółka to "
        "osobny podmiot, założony `podmiot zaloz --forma sp_zoo`.", kod="konfiguracja.forma_prawna_bez_ksieg"
    )


def wymagaj_spolki_wspolnika(cfg: Konfiguracja) -> None:
    """Odmawia czynności ze wspólnikiem podmiotowi, który nie jest spółką z o.o.

    Dywidenda, odsetki od pożyczki wspólnika i pożyczka między spółką a wspólnikiem
    zakładają wspólnika i dywidendę. Jednoosobowa działalność ich nie ma, więc odmowa
    idzie przed wyliczeniem podatku i przed zapisem. Predykat formy jest ten sam, co
    przy dekretacji (`prowadzi_ksiegi_handlowe`), a nie osobna lista form."""
    if not prowadzi_ksiegi_handlowe(cfg):
        raise NieprawidloweDaneError(
            "Dywidenda, odsetki od pożyczki wspólnika i pożyczka między spółką a wspólnikiem "
            "dotyczą spółki z o.o. Jednoosobowa działalność nie ma wspólników ani dywidendy. "
            "Jej czynności cywilnoprawne wpisuje ekran Czynności cywilnoprawne "
            "(`czynnosci-cywilnoprawne zapisz`).",
            kod="place.wspolnik_tylko_spolka",
        )


def sprawdz_przed_numerem(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    nabywca_nip: str,
    potwierdzono_9a: bool,
    tryb: TrybWystawienia,
    srodowisko: str | None,
) -> None:
    """Odmowy toru ksiąg PRZED rezerwacją numeru — lustro
    `uslugi.faktury.sprawdz_przed_numerem` (kompozycja toru KPiR, spółkę
    odmawia bramą toru): zły wpis `[faktura]` w configu, bo szata graficzna
    PDF czytana jest PRZED wysyłką do KSeF, oraz wspólne sprawdzenie
    domenowe — art. 9a nie ma na spółce desygnatu (`nip_pracodawcow` jest
    pusty), rachunek własny i otwarta próba KSeF na niedokończonym szkicu.
    Adapter planu toru ksiąg woła to przed oznaczeniem planu jako
    `wystawiana`; `wystaw_zadekretuj_i_zasil_rejestr` czyta markę ponownie,
    a `wystaw` te same warunki sprawdza w swojej transakcji."""
    wizualizacja.marka_z_konfiguracji(cfg)
    faktury_wystaw.sprawdz_przed_numerem(
        cfg,
        conn,
        rok=rok,
        seria="FV",
        nabywca_nip=nabywca_nip,
        potwierdzono_9a=potwierdzono_9a,
        tryb=tryb,
        srodowisko=srodowisko,
    )

def prowadzi_ksiegi_handlowe(cfg: Konfiguracja) -> bool:
    """Czy podmiot prowadzi księgi rachunkowe — do WYBORU GAŁĘZI w
    miejscach wołających (krok 3 procesu, lista
    kontrolna zamknięcia roku, CLI `faktury niezaksiegowane`/
    `dokoncz-ksiegowanie`), BEZ podnoszenia wyjątku.

    Różnica względem `cfg.rodzaj_ksiegi == RODZAJ_KSIEGI_DEKRETOWANEJ`:
    ta funkcja czyta `[firma] forma_prawna` przez SUROWY słownik
    `cfg.dane_surowe` (ten sam wzorzec, którym `uslugi.ustawienia` i
    `gui.okno_glowne` już czytają sekcję `[firma]`), nie przez
    `cfg.forma_prawna` — bo TA właściwość odmawia (`KonfiguracjaError`),
    gdy pole nie jest ustawione, a miejsca wołające stąd muszą działać
    także na konfiguracji SPRZED tego pola, gdzie istniał wyłącznie tor
    KPiR (`cfg.forma_prawna.__doc__`). Brak pola daje więc `False` —
    dokładnie to zachowanie, jakie te miejsca miały wcześniej —
    a nie odmowę i nie zgadywanie wartości `forma_prawna` samego
    podmiotu: `wymagaj_ksiegi_handlowe` (odmowa dekretacji) i ta
    funkcja (wybór, którą listę pokazać) odpowiadają na różne pytania.

    BRAK pola daje `False`, ale wartość NIEZNANA (literówka `sp_zo`,
    `spzoo`) daje ODMOWĘ, nie `False`. To są dwie różne sytuacje i
    program nie ma prawa zlewać ich w jedną: brak pola to konfiguracja
    SPRZED tego pola, czyli podmiot z czasów, gdy istniał wyłącznie tor
    KPiR — odpowiedź „nie prowadzi ksiąg” jest wtedy prawdziwa.
    Literówka to podmiot, którego formy prawnej program NIE ZNA, a
    wybranie za niego toru KPiR byłoby zgadywaniem tożsamości podatnika
    (reguła twarda 5): spółka dostałaby ekran KPiR i wpis do księgi,
    której nie prowadzi."""
    firma = cfg.dane_surowe.get("firma", {})
    if "forma_prawna" not in firma:
        return False
    wartosc = firma["forma_prawna"]
    if wartosc not in FORMY_PRAWNE:
        raise KonfiguracjaError(
            f"config.toml [firma] forma_prawna={wartosc!r} nieznana — "
            f"dozwolone: {', '.join(repr(f) for f in FORMY_PRAWNE)}.\n"
            "CO ZROBIĆ: popraw wartość w config.toml. Program nie wybiera "
            "toru księgowego za podmiot, którego formy prawnej nie zna — "
            "tor KPiR wzięty „na wszelki wypadek” dałby spółce ekran i "
            "wpis do księgi, której ona nie prowadzi.", kod="konfiguracja.forma_prawna_nieznana"
        )
    return RODZAJ_KSIEGI[wartosc] == RODZAJ_KSIEGI_DEKRETOWANEJ


def tekst_vat_nie_dotyczy(cfg: Konfiguracja) -> str:
    """Zdanie „VAT nie dotyczy”: spółka czyta o swojej kartotece statusu VAT, firma o profilu podatkowym,
    bo każda z nich poprawia status w innym miejscu."""
    if prowadzi_ksiegi_handlowe(cfg):
        return podatki_profil.TEKST_VAT_NIE_DOTYCZY_SPOLKI
    return podatki_profil.TEKST_VAT_NIE_DOTYCZY


def wymagaj_terminu_platnosci(termin: date | None) -> date:
    """Termin płatności albo odmowa — jedna funkcja dla wiersza poleceń
    i dla okna (reguła twarda 4: obie powłoki wołają to samo, więc obie
    odmawiają tym samym zdaniem)."""
    if termin is not None:
        return termin
    raise KonfiguracjaError(
        "Faktura sprzedaży w księgach rachunkowych wymaga TERMINU "
        "PŁATNOŚCI — to on wyznacza wymagalność rozrachunku z odbiorcą, "
        "a program go nie zgaduje.\n"
        "CO ZROBIĆ: powtórz polecenie z `--termin RRRR-MM-DD` "
        "(w oknie: wypełnij pole `Termin płatności`).", kod="konfiguracja.brak_terminu_platnosci"
    )


def wymagaj_terminu_roz(seria: str, termin: date | None) -> None:
    """Faktura ROZ w spółce otwiera rozrachunek z odbiorcą, więc bez terminu odmawia. Woła to wystawienie
    i sprawdzenie przed kolejką (`klienci.polecenia.sprawdz_zaliczke_z_formularza`), więc zdanie jest jedno."""
    if seria == "ROZ" and termin is None:
        raise KsiegiError(
            "Faktura ROZ otwiera rozrachunek z odbiorcą, a terminu płatności nie podano.",
            kod="ksiegi.termin_niewskazany",
        )


#: Forma zapłaty zaliczki w księgach spółki i konto, na które wpływa wpłata (plan wzorcowy). Brak formy to
#: odmowa: program nie zgaduje, czy pieniądze weszły na rachunek, do kasy, czy na rachunek VAT (MPP).
FORMY_ZAPLATY_ZALICZKI: dict[str, str] = {"rachunek": "130", "kasa": "100"}
#: Forma MPP nie ma jednego konta: VAT zaliczki idzie na rachunek VAT (131), reszta na bieżący (130), więc
#: wybiera osobny schemat wpłaty `zaliczka_wplata_mpp`, a nie podstawienie konta.
FORMA_ZAPLATY_MPP = "mpp"


def forma_zaplaty_zaliczki_wymagana(cfg: Konfiguracja, seria: str) -> bool:
    """Forma zapłaty dotyczy tylko faktury ZAL w księgach spółki. Okno, strona i CLI pytają o to tą funkcją, a nie
    o formę prawną, więc żaden klient nie dostaje własnego rozgałęzienia."""
    return seria == "ZAL" and prowadzi_ksiegi_handlowe(cfg)


def konta_i_schemat_wplaty_zaliczki(forma: str | None) -> tuple[dict[str, str], str]:
    """Konta i schemat wpłaty zaliczki dla formy zapłaty. Woła to wystawienie ZAL, ponowienie wysyłki ZAL,
    dokończenie dekretacji i ręczne dekretowanie ZAL, więc forma i odmowa są jedne."""
    if forma == FORMA_ZAPLATY_MPP:
        return {}, "zaliczka_wplata_mpp"
    if forma is None or forma not in FORMY_ZAPLATY_ZALICZKI:
        raise FakturyError(
            "Wpłata zaliczki w księgach spółki wymaga formy zapłaty, na którą wpłynęły pieniądze: "
            "rachunek (130), kasa (100) albo mpp (VAT na 131, reszta na 130). Program nie zgaduje konta. "
            "CO ZROBIĆ: podaj formę zapłaty `--forma-zaplaty rachunek|kasa|mpp` w poleceniu: "
            "`faktury zaliczka`, `faktury ponow-wysylke --id N` albo `faktury dokoncz-ksiegowanie --faktura N "
            "--termin RRRR-MM-DD` (N to id faktury). W oknie i na stronie wybierz ją w polu „Forma zapłaty zaliczki”.",
            kod="faktury.forma_zaplaty_brak",
        )
    return {"srodki_pieniezne": FORMY_ZAPLATY_ZALICZKI[forma]}, "zaliczka_wplata"


def _wymagaj_termin_nie_przed_sprzedaza(termin: date | None, data_sprzedazy: date) -> None:
    """Termin płatności nie może być wcześniejszy niż data sprzedaży, która jest datą operacji rozrachunku.

    `rozrachunki.otworz_rozrachunek` odmawia tego dopiero przy dekrecie, czyli PO wysyłce do KSeF
    (reguła 8). Program nie przesuwa terminu ani daty za właściciela: zapłatę przed dostawą księguje
    się jako zaliczkę (ZAL), a faktura podaje termin nie wcześniejszy niż sprzedaż."""
    if termin is None or termin >= data_sprzedazy:
        return
    raise KsiegiError(
        f"Termin płatności ({termin.isoformat()}) jest wcześniejszy niż data sprzedaży "
        f"({data_sprzedazy.isoformat()}). Dług byłby wymagalny, zanim powstał. "
        "CO ZROBIĆ: podaj termin nie wcześniejszy niż data sprzedaży. Jeśli zapłata przyszła przed "
        "dostawą, wystaw zaliczkę (ZAL). Nic nie zostało wysłane ani zapisane.",
        kod="ksiegi.termin_przed_sprzedaza",
    )


def _dowod_faktury(conn: sqlite3.Connection, *, encja_typ: str, encja_id: int) -> int:
    """Identyfikator dowodu (`dokument`) tej faktury — albo odmowa.

    Przy fakturze zastępczej dowód jest kolejną WERSJĄ tego samego
    dokumentu, więc bierzemy najwyższą wersję: to ona opisuje fakturę,
    która faktycznie poszła do KSeF."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        """
        SELECT id FROM dokument
         WHERE encja_typ = ? AND encja_id = ?
         ORDER BY wersja DESC, id DESC
         LIMIT 1
        """,
        (encja_typ, encja_id),
    ).fetchone()
    if wiersz is None:
        raise FakturyError(
            f"Faktura {encja_typ} #{encja_id} nie ma wiersza w rejestrze "
            "dokumentów, więc nie ma dowodu, na który dekret mógłby wskazać. "
            "Bez tego wskazania program nie odpowie później na pytanie, czy ta "
            "faktura jest już zaksięgowana — a druga dekretacja zaksięgowałaby "
            "ją po raz drugi.", kod="faktury.faktura_bez_dowodu"
        )
    return int(wiersz["id"])


@dataclass(frozen=True)
class WynikDekretacjiFaktury:
    """Co powstało z zadekretowania jednej faktury."""

    faktura_id: int
    dokument_id: int
    dekret_id: int
    rozrachunek_id: int | None
    konto_rozrachunkowe: str | None


@dataclass(frozen=True)
class WynikDekretacjiZakupu(WynikDekretacjiFaktury):
    """Dekret zakupu WRAZ z wierszem rejestru VAT zakupu.

    Osobny typ, a nie pole dołożone do `WynikDekretacjiFaktury`, bo
    dekretacja SPRZEDAŻY rejestru VAT nie zasila (robi to kompozycja
    `wystaw_zadekretuj_i_zasil_rejestr`, w innym momencie i z innych
    danych) — wspólne pole zawsze puste udawałoby, że tamta funkcja też
    miała szansę coś tu wpisać."""

    # Typ zostaje `int | None` z ostrożności, ale od w praktyce ZAWSZE
    #: `int`: jedyna droga do `None` była faktura syntetyczna z
    #: api-test.ksef.mf.gov.pl (`NAZWA_SPRZEDAWCY_TESTOWEGO`), a tę
    #: `zadekretuj_fakture_zakupu` odcina wcześniej — sprawdzeniem PRZED
    #: `with operacja`, które podnosi odmowę `faktury.faktura_testowa` i nie
    #: tworzy dekretu. `rv_model.zasilanie_zakup` nie jest wtedy w ogóle
    #: wołany.
    rejestr_vat_id: int | None
    #: Kurs, którym przeliczono kwoty; `None` dla faktury w PLN.
    kurs: KursDekretu | None = None
    #: Zdanie o okresie VAT, gdy okres odliczenia jest już w złożonym JPK (`rejestr_vat.ostrzezenie_okresu_zakupu`).
    #: `None`, gdy nic do powiedzenia. Dekret przechodzi, a użytkownik dostaje tekst obok wyniku.
    informacja: str | None = None


def _wiersz_faktury(
    conn: sqlite3.Connection, *, tabela: str, faktura_id: int
) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        f"SELECT * FROM {tabela} WHERE id = ?", (faktura_id,)  # noqa: S608 — nazwa tabeli ze stałej
    ).fetchone()
    if wiersz is None:
        raise FakturyError(f"Nie ma faktury w `{tabela}` o id={faktura_id}.", kod="faktury.nieznana")
    return wiersz


def _dec(wartosc: object) -> Decimal:
    return Decimal(str(wartosc or "0"))


def _data(wartosc: object) -> date:
    return date.fromisoformat(str(wartosc)[:10])


#: Korekta `fk` sprowadza dokument `zal` do 0,00. Wiersz FK niesie różnicę „po minus przed”, więc zero po korekcie
#: to suma brutto obu wierszy, a nie brutto samej korekty. Dokument ma najwyżej jedną korektę.
_STAN_PO_KOREKCIE_ZERO_SQL = "ABS(CAST(fk.brutto AS REAL) + CAST(zal.brutto AS REAL)) < 0.005"


def _korekta_do_zera(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Czy faktura jest FK, która sprowadza zaliczkę ZAL albo fakturę FV do 0,00. Taka korekta nie ma dekretu."""
    wiersz = conn.execute(
        f"""
        SELECT 1
          FROM faktura_sprzedazy AS fk
          JOIN faktura_sprzedazy AS zal ON zal.id = fk.koryguje_fakture_id
         WHERE fk.id = ? AND fk.seria = 'FK' AND zal.seria IN ('ZAL', 'FV') AND {_STAN_PO_KOREKCIE_ZERO_SQL}
        """,
        (faktura_id,),
    ).fetchone()
    return wiersz is not None


def _zerowa_korekta_ujeta(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Korekta do 0,00 jest ujęta, gdy ma wiersz rejestru VAT, a korygowana nie ma czynnego dekretu: storno już
    zdjęło dekret. Ten sam warunek co wyjątek w `_BRAK_DEKRETU_SQL`. Bez wiersza albo z czynnym dekretem korekta
    czeka na dokończenie."""
    korygowana = conn.execute(
        "SELECT koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0]
    ma_wiersz_rejestru = conn.execute(
        "SELECT 1 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone() is not None
    czynny_dekret = conn.execute(
        """
        SELECT 1 FROM dokument AS dk JOIN dekret AS d ON d.dokument_id = dk.id
         WHERE dk.encja_typ = 'faktura_sprzedazy' AND dk.encja_id = ?
           AND d.storno_do_dekretu_id IS NULL AND d.status IN ('roboczy', 'zatwierdzony')
        """,
        (korygowana,),
    ).fetchone() is not None
    return ma_wiersz_rejestru and not czynny_dekret


def _dane_z_xml_do_dekretu(conn: sqlite3.Connection, faktura_id: int) -> DaneFaktury:
    """Dane faktury sprzedaży do dekretu, odtworzone z jej XML (ten, który poszedł do KSeF). Gdy XML nie daje się
    wiernie odtworzyć, odmowa z drogą: bez tych danych nie da się zaksięgować ujęcia zaliczki ani rozliczenia."""
    try:
        return faktury_odtworz.odtworz_z_bazy(conn, faktura_id)
    except (ValueError, FakturyError) as blad:
        raise KsiegiError(
            f"Nie da się wiernie odtworzyć danych faktury id={faktura_id} z jej XML: {blad} Dekret NIE POWSTAŁ. "
            "CO ZROBIĆ: sprawdź, czy plik XML faktury jest na dysku i zgadza się z tym, co poszło do KSeF.",
            kod="ksiegi.dane_faktury_nieodtwarzalne",
        ) from blad


def zadekretuj_fakture_sprzedazy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    termin: date,
    konta: Mapping[str, str] | None = None,
    forma_zaplaty: str | None = None,
) -> WynikDekretacjiFaktury:
    """Sklejka `faktury` -> `ksiegi`, lustro
    `uslugi.faktury.zaksieguj_przychod_z_faktury` (tam: wpis KPiR).

    DATĄ OPERACJI jest data sprzedaży, nie data wystawienia: operacja
    gospodarcza należy do okresu, w którym zaszła. Datą zaksięgowania
    jest późniejsza z dwóch dat — schemat wymaga
    `data_zaksiegowania >= data_operacji` (migracja 0033), a faktura
    zaliczkowa bywa wystawiona przed sprzedażą.

    `konta` podmienia numery ze schematu (np. `{"przychod": "701"}` dla
    sprzedaży towarów zamiast usług).

    `forma_zaplaty` dotyczy tylko ZAL i jest przy niej wymagana: dekret ZAL zapisuje też wpłatę zaliczki, a konta
    wpłaty faktura nie niesie (patrz `konta_i_schemat_wplaty_zaliczki`)."""
    wymagaj_ksiegi_handlowe(cfg)
    with operacja(conn, kontekst):
        faktura = _wiersz_faktury(
            conn, tabela="faktura_sprzedazy", faktura_id=faktura_id
        )
        # Księgi przyjmują tylko fakturę wysłaną albo offline. Robocza nie wyszła, a odrzucona nie istnieje
        # w KSeF; dekret takiej faktury tworzyłby przychód, VAT i należność bez dokumentu.
        if faktura["status"] not in ("wyslana", "przyjeta", "offline"):
            raise KsiegiError(
                f"Faktura {faktura['numer']} ma status {faktura['status']!r}: księgi przyjmują tylko "
                "fakturę wysłaną, przyjętą albo offline. Nic nie zostało zaksięgowane.",
                kod="ksiegi.faktura_nieprzyjeta",
            )
        # Korekta do 0,00 nie ma dekretu z definicji: storno i wiersz rejestru VAT już ujmują cały dokument.
        # Dekret takiej FK kwotowałby go drugi raz, więc odmowa pada przed zapisem.
        if _korekta_do_zera(conn, faktura_id):
            if _zerowa_korekta_ujeta(conn, faktura_id):
                raise KsiegiError(
                    f"Faktura {faktura['numer']} koryguje dokument do 0,00 i nie ma dekretu: storno dekretu "
                    "i wiersz rejestru VAT korekty już ją ujmują. Nic nie zostało zaksięgowane.",
                    kod="ksiegi.korekta_do_zera",
                )
            raise KsiegiError(
                f"Faktura {faktura['numer']} koryguje dokument do 0,00, a jej storno i wiersz rejestru VAT nie są "
                "w księgach. Dekret NIE POWSTAŁ. CO ZROBIĆ: dokończ księgowanie korekty poleceniem "
                f"`{polecenie_dokonczenia(faktura_id)}`, które zapisze storno i wiersz rejestru razem.",
                kod="ksiegi.korekta_do_zera",
            )
        seria: Seria = faktura["seria"]
        # Korekta niesie storno pierwotnej i nowy dekret, a oba zapisuje razem wystawienie korekty albo
        # `dokoncz_dekretacje`. Ręczne „Zadekretuj” storna nie odtwarza, więc odmawia.
        if seria == "FK":
            raise KsiegiError(
                f"Faktura {faktura['numer']} jest korektą (FK): jej ujęcie niesie storno pierwotnej, a ręczne "
                "„Zadekretuj” tego storna nie odtwarza. Dekret NIE POWSTAŁ. CO ZROBIĆ: dokończ księgowanie korekty "
                f"poleceniem `{polecenie_dokonczenia(faktura_id)}`, które zapisuje storno i nowy dekret razem. "
                "Nie wystawiaj drugiej korekty.",
                kod="ksiegi.korekta_bez_storna_w_torze",
            )
        dokument_id = _dowod_faktury(
            conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id
        )
        # ZAL i ROZ niosą dekret pomocniczy (wpłata albo rozliczenie zaliczek). Gdy czynny został po stornie
        # samego dekretu faktury, ponowny dekret zaksięgowałby go drugi raz.
        rola = _ROLA_POMOCNICZA.get(seria)
        if rola is not None:
            pomocniczy_id = ksiegi_dekretacja.pomocniczy_czynny(conn, faktura_id=faktura_id, rola=rola)
            if pomocniczy_id is not None:
                raise KsiegiError(
                    f"Faktura {faktura['numer']} ma czynny dekret pomocniczy {pomocniczy_id} ({rola}), więc ponowny "
                    "dekret zaksięgowałby go drugi raz. Dekret NIE POWSTAŁ. CO ZROBIĆ: stornuj go "
                    f"(`ksiegi dekret storno --dekret {pomocniczy_id}`) i zadekretuj fakturę ponownie.",
                    kod="ksiegi.dekret_pomocniczy_czynny",
                )
        konta_dekretu = konta
        schemat_wplaty = "zaliczka_wplata"
        if seria == "ZAL":
            konta_wplaty, schemat_wplaty = konta_i_schemat_wplaty_zaliczki(forma_zaplaty)
            konta_dekretu = {**(konta or {}), **konta_wplaty}
        data_sprzedazy = _data(faktura["data_sprzedazy"] or faktura["data_wystawienia"])
        data_wystawienia = _data(faktura["data_wystawienia"] or faktura["data_sprzedazy"])
        _wymagaj_termin_nie_przed_sprzedaza(termin, data_sprzedazy)
        # Zastępcza zdejmuje ujęcie odrzuconej i całego łańcucha w tej samej transakcji co swój dekret,
        # tak jak przy wystawieniu. Bez tego dokończenie i ręczne „Zadekretuj” liczyły sprzedaż dwa razy.
        with transakcja(conn):
            _zdejmij_ujecie_zastepowanej(conn, faktura_id)
            if seria == "FV":
                wynik = ksiegi_dekretacja.zadekretuj(
                    conn,
                    wzor=ksiegi_dekretacja.schemat("sprzedaz_krajowa"),
                    kwoty=KwotyDokumentu(
                        netto=_dec(faktura["netto"]),
                        vat=_dec(faktura["vat"]),
                        brutto=_dec(faktura["brutto"]),
                        # Faktura OSS/IOSS niesie VAT państwa poza netto i VAT z faktury (brutto = netto + vat + vat_panstwa).
                        # Zwykła faktura ma tę różnicę zerową, więc jej dekret się nie zmienia.
                        vat_panstwa=_dec(faktura["brutto"]) - _dec(faktura["netto"]) - _dec(faktura["vat"]),
                    ),
                    data_operacji=data_sprzedazy,
                    data_zaksiegowania=max(data_sprzedazy, data_wystawienia),
                    opis=f"Faktura {faktura['numer']}",
                    nip=str(faktura["nabywca_nip"] or ""),
                    nazwa_kontrahenta=(
                        None if faktura["nabywca_nazwa"] is None else str(faktura["nabywca_nazwa"])
                    ),
                    dokument_id=dokument_id,
                    termin=termin,
                    konta=konta,
                )
            else:
                # ZAL i ROZ: ten sam dekret i te same dekrety pomocnicze co przy wystawieniu, z danych odtworzonych
                # z XML faktury, który poszedł do KSeF. Dekret z innych danych byłby ujęciem, którego faktura nie ma.
                dane = _dane_z_xml_do_dekretu(conn, faktura_id)
                wynik, dekrety_dodatkowe = _zadekretuj_fakture(
                    conn,
                    seria=seria,
                    dane=dane,
                    dokument_id=dokument_id,
                    termin=termin,
                    konta=konta_dekretu,
                    schemat_wplaty=schemat_wplaty,
                )
                _zapisz_pomocnicze(
                    conn,
                    seria=seria,
                    faktura_id=faktura_id,
                    dekrety_dodatkowe=dekrety_dodatkowe,
                )
    return WynikDekretacjiFaktury(
        faktura_id=faktura_id,
        dokument_id=dokument_id,
        dekret_id=wynik.dekret_id,
        rozrachunek_id=wynik.rozrachunek_id,
        konto_rozrachunkowe=wynik.konto_rozrachunkowe,
    )


# ---------------------------------------------------------------------
# Tryb awarii nr 2 w torze ksiąg: faktura wyszła z programu, ale dekret
# nie doszedł do końca
# ---------------------------------------------------------------------

#: Lustro `uslugi.faktury._ZAPYTANIE_NIEZAKSIEGOWANE` dla toru ksiąg
#: rachunkowych: to samo pytanie („faktura wyszła do KSeF/offline24, ale
#: księgowanie nie doszło do końca"), ale odpowiednikiem wpisu KPiR jest
#: tu AKTYWNY DEKRET tego dokumentu — dokładnie ta sama definicja
#: „aktywny", której już używa `dekret_dokumentu`
#: (`ksiegi.dekretacja`): nie storno (`storno_do_dekretu_id IS NULL`) i
#: status `roboczy` albo `zatwierdzony`. `EXISTS` zamiast `LEFT JOIN`
# przez `dekret`, bo faktura zastąpiona ma więcej niż jeden
#: wiersz `dokument` — zwykły `LEFT JOIN` rozmnożyłby wiersz wyniku.
#: Brak dekretu faktury w torze ksiąg. Są dwa wąskie wyjątki. Pierwszy: faktura, której dekret zdjęła stornem
#: zaksięgowana korekta (korekta ma czynny dekret), jest zaksięgowana, bo stan po korekcie niesie dekret korekty.
#: Drugi: korekta do 0,00 zaliczki (ZAL) albo faktury (FV) i dokument, którego dotyczy: zero nie ma zapisów, więc
#: dekret z definicji nie powstaje, a storno dekretu i wiersz rejestru VAT korekty już ujmują całość. Wymaga on
#: wiersza rejestru VAT korekty i zdjętego dekretu korygowanego. Zwykła faktura bez dekretu, faktura ze stornem
#: bez zaksięgowanej korekty i korekta bez dekretu dalej są na liście.
_BRAK_DEKRETU_SQL = f"""(
    NOT EXISTS (
        SELECT 1
          FROM dokument AS dok
          JOIN dekret AS d ON d.dokument_id = dok.id
         WHERE dok.encja_typ = 'faktura_sprzedazy'
           AND dok.encja_id = f.id
           AND d.storno_do_dekretu_id IS NULL
           AND d.status IN ('roboczy', 'zatwierdzony')
    )
    AND NOT EXISTS (
        SELECT 1
          FROM faktura_sprzedazy AS fk
          JOIN dokument AS dk ON dk.encja_typ = 'faktura_sprzedazy' AND dk.encja_id = fk.id
          JOIN dekret AS dn ON dn.dokument_id = dk.id
          JOIN dokument AS dp ON dp.encja_typ = 'faktura_sprzedazy' AND dp.encja_id = fk.koryguje_fakture_id
          JOIN dekret AS ds ON ds.dokument_id = dp.id
         WHERE fk.koryguje_fakture_id = f.id
           AND fk.seria = 'FK'
           AND fk.status IN ('wyslana', 'przyjeta', 'offline')
           AND dn.storno_do_dekretu_id IS NULL
           AND dn.status IN ('roboczy', 'zatwierdzony')
           AND ds.status = 'stornowany'
    )
    AND NOT EXISTS (
        SELECT 1
          FROM faktura_sprzedazy AS fk
          JOIN rejestr_vat_sprzedaz AS rfk ON rfk.faktura_sprzedazy_id = fk.id
          JOIN faktura_sprzedazy AS zal ON zal.id = fk.koryguje_fakture_id
         WHERE fk.seria = 'FK'
           AND fk.status IN ('wyslana', 'przyjeta', 'offline')
           AND zal.seria IN ('ZAL', 'FV')
           AND {_STAN_PO_KOREKCIE_ZERO_SQL}
           AND (fk.id = f.id OR zal.id = f.id)
           AND NOT EXISTS (
               SELECT 1
                 FROM dokument AS dz
                 JOIN dekret AS dd ON dd.dokument_id = dz.id
                WHERE dz.encja_typ = 'faktura_sprzedazy'
                  AND dz.encja_id = zal.id
                  AND dd.storno_do_dekretu_id IS NULL
                  AND dd.status IN ('roboczy', 'zatwierdzony')
           )
    )
)"""

_ZAPYTANIE_NIEZAKSIEGOWANE_W_KSIEGACH = f"""
SELECT
    f.id                AS faktura_id,
    f.numer             AS numer,
    f.rok               AS rok,
    f.data_wystawienia  AS data_wystawienia,
    f.data_sprzedazy    AS data_sprzedazy,
    f.status            AS status,
    f.nr_ksef           AS nr_ksef,
    f.netto             AS netto,
    f.nabywca_nip       AS nabywca_nip,
    f.nabywca_nazwa     AS nabywca_nazwa,
    f.nabywca_kod_kraju AS nabywca_kod_kraju,
    f.potwierdzono_9a   AS potwierdzono_9a,
    {_BRAK_DEKRETU_SQL} AS brak_dekretu,
    (r.id IS NULL)      AS brak_rejestru_vat
FROM faktura_sprzedazy AS f
LEFT JOIN rejestr_vat_sprzedaz AS r
       ON r.faktura_sprzedazy_id = f.id
WHERE f.status IN ('wyslana', 'przyjeta', 'offline')
  AND ({_BRAK_DEKRETU_SQL} OR r.id IS NULL)
ORDER BY f.rok, f.nr_w_roku
"""


def niezaksiegowane_w_ksiegach(conn: sqlite3.Connection) -> list[FakturaNiezaksiegowana]:
    """Lustro `uslugi.faktury.niezaksiegowane` dla toru ksiąg
    rachunkowych.

    Zwraca DOKŁADNIE ten sam typ `FakturaNiezaksiegowana`, co tor KPiR,
    bo oba tory karmią te same pięć miejsc wołających (kontrola kroku 3,
    lista kontrolna zamknięcia roku, CLI, GUI). Pole `brak_kpir` w
    obiektach zwracanych stąd mówi w rzeczywistości „brak aktywnego
    dekretu" — nazwa pola zostaje po stronie KPiR, bo typ jest
    współdzielony; treść właściwości `czego_brakuje` („wpisu w KPiR")
    jest w tym torze myląca i wołający NIE powinien brać jej wprost do
    komunikatu użytkownika (patrz `czego_brakuje` w `uslugi.faktury`)."""
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(_ZAPYTANIE_NIEZAKSIEGOWANE_W_KSIEGACH).fetchall()
    finally:
        conn.row_factory = poprzednie_row_factory

    wynik = []
    for w in wiersze:
        # Ta sama decyzja co w `uslugi.faktury.niezaksiegowane`: faktura
        # bez daty wystawienia ZOSTAJE na liście z `miesiac = None` —
        # znika jej wypadnięcie stąd byłoby gorsze niż `miesiac = None`.
        surowa_data = w["data_wystawienia"]
        data_wystawienia = (
            date.fromisoformat(surowa_data) if surowa_data is not None else None
        )
        miesiac = data_wystawienia.strftime("%Y-%m") if data_wystawienia else None
        okres = (
            ksiegi_model.okres_dla_daty(conn, data_wystawienia)
            if data_wystawienia is not None
            else None
        )
        wynik.append(
            FakturaNiezaksiegowana(
                faktura_id=w["faktura_id"],
                numer=w["numer"],
                rok=w["rok"],
                data_wystawienia=data_wystawienia,
                data_sprzedazy=(
                    date.fromisoformat(w["data_sprzedazy"]) if w["data_sprzedazy"] is not None else None
                ),
                miesiac=miesiac,
                status=w["status"],
                nr_ksef=w["nr_ksef"],
                netto=Decimal(w["netto"] or "0"),
                nabywca_nip=w["nabywca_nip"] or "",
                nabywca_nazwa=w["nabywca_nazwa"] or "",
                nabywca_kod_kraju=w["nabywca_kod_kraju"],
                potwierdzono_9a=bool(w["potwierdzono_9a"]),
                brak_kpir=bool(w["brak_dekretu"]),
                brak_rejestru_vat=bool(w["brak_rejestru_vat"]),
                brak_daty_wystawienia=miesiac is None,
                # `False` znaczy „nie twierdzę, że zamknięty" (patrz
                # `uslugi.faktury.niezaksiegowane`) — okres, którego
                # jeszcze nie otwarto, nie jest tu ogłaszany zamknięty.
                miesiac_zamkniety=(
                    okres is not None and okres.status == "zamkniety"
                ),
            )
        )
    return wynik


def polecenie_dokonczenia(faktura_id: int) -> str:
    """Polecenie domknięcia dla ksiąg spółki. `--termin` jest wymagany przez CLI (reguła 5), więc
    komunikat go podaje; przy samym PDF-ie termin nie jest używany, ale polecenie musi przejść."""
    return f"faktury dokoncz-ksiegowanie --faktura {faktura_id} --termin RRRR-MM-DD"


@dataclass(frozen=True)
class WynikDokonczeniaDekretacji:
    """Co powstało z dokończenia dekretacji faktury w torze ksiąg —
    lustro `uslugi.faktury.WynikDokonczenia` bez pola `eksport`.

    Eksport JEST wołany (patrz `dokoncz_dekretacje` niżej)
    — nie ma go tylko w tym wyniku: listę zapisanych plików
    pokazuje wołającemu tor KPiR, a tor ksiąg nie ma dziś ekranu ani
    polecenia, które by ją czytało. Wizualizacja jest: dokończenie
    odtwarza PDF faktury, gdy po wysyłce go zabrakło."""

    faktura: FakturaNiezaksiegowana
    dekret_id: int | None
    rejestr_vat_id: int | None
    wizualizacja: uslugi_faktury.OdswiezenieWizualizacji = uslugi_faktury.OdswiezenieWizualizacji()
    #: Zdanie, gdy eksport po zatwierdzonym dekrecie nie przeszedł (`uslugi.faktury.nie_dokonczono_po_wysylce`).
    nie_dokonczono: str | None = None


#: Dokończenie, które nie ma czego księgować: zwykle drugie wywołanie po pierwszym, które już zapisało dekret.
_KOD_BRAK_DOKONCZENIA = "faktury.brak_niedokonczonej_dekretacji"


def _wymagaj_niedokonczonej(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Odmowa, gdy faktura nie czeka już na zaksięgowanie. Wołać w transakcji, przed zapisem próby dziennika:
    odmowa wycofuje się bez wpisu `.nieudana`, więc drugie dokończenie po sukcesie pierwszego nie zostawia incydentu."""
    if faktura_id not in {f.faktura_id for f in niezaksiegowane_w_ksiegach(conn)}:
        raise FakturyError(
            f"Faktura id={faktura_id} nie ma niedokończonej dekretacji w księgach. Listę faktur do domknięcia "
            "pokazuje `faktury niezaksiegowane`.",
            kod=_KOD_BRAK_DOKONCZENIA,
        )


def _odmowa_dokonczenia_korekty(
    conn: sqlite3.Connection, faktura: FakturaNiezaksiegowana, blad: Exception
) -> WynikDokonczeniaDekretacji:
    """Odmowa dokończenia korekty, która już jest w KSeF. Transakcja się wycofała, więc korekty nie ma w księgach.
    Wynik niesie numer KSeF i polecenie z terminem, którym księgowanie domknie się po usunięciu przyczyny."""
    return WynikDokonczeniaDekretacji(
        faktura=faktura,
        dekret_id=None,
        rejestr_vat_id=None,
        nie_dokonczono=uslugi_faktury.nie_dokonczono_po_wysylce(
            conn,
            faktura_id=faktura.faktura_id,
            numer=faktura.numer,
            nr_ksef=faktura.nr_ksef,
            slad="faktura_dokonczenie_dekretacji",
            blad=blad,
            polecenie=polecenie_dokonczenia(faktura.faktura_id),
        ),
    )


def dokoncz_dekretacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    termin: date,
    gtu: frozenset[str] | None = None,
    tp: bool | None = None,
    forma_zaplaty: str | None = None,
) -> WynikDokonczeniaDekretacji:
    """Domknięcie trybu awarii nr 2 w torze ksiąg rachunkowych — BEZ
    ponownej wysyłki. Lustro `uslugi.faktury.dokoncz_ksiegowanie`, nad
    `zadekretuj_fakture_sprzedazy`: zamiast wpisu KPiR powstaje DEKRET.

    `termin` jest argumentem OBOWIĄZKOWYM z tego samego powodu, co w
    `zadekretuj_fakture_sprzedazy`: nie jest faktem księgowym, więc
    program go nie zgaduje (reguła 5).

    `forma_zaplaty` jest potrzebna tylko wtedy, gdy ten krok zakłada dekret zaliczki (ZAL) w księgach spółki:
    wpłata idzie na konto tej formy, tak jak przy wystawieniu i ponowieniu. Bez niej ZAL odmawia.

    Okres zamknięty kończy się odmową `ksiegi.okres_zamkniety` z
    wnętrza `zadekretuj_fakture_sprzedazy` — bez własnego tłumaczenia
    na inny typ, dokładnie jak w `wystaw_zadekretuj_i_zasil_rejestr`."""
    wymagaj_ksiegi_handlowe(cfg)
    with operacja(conn, kontekst):
        do_zrobienia = [
            f for f in niezaksiegowane_w_ksiegach(conn) if f.faktura_id == faktura_id
        ]
        if not do_zrobienia:
            # Dekret i rejestr są, a po zatwierdzeniu został błąd PDF-u albo eksportu: domknięcie to odtworzenie PDF-u i eksport.
            pdf = uslugi_faktury.faktura_do_domkniecia_po_zatwierdzeniu(cfg, conn, faktura_id)
            do_zrobienia = [pdf] if pdf is not None else []
        if not do_zrobienia:
            raise FakturyError(
                f"Faktura id={faktura_id} nie ma niedokończonej dekretacji w "
                "księgach. Listę faktur do domknięcia pokazuje "
                "`faktury niezaksiegowane`.", kod=_KOD_BRAK_DOKONCZENIA
            )
        faktura = do_zrobienia[0]

        # Korekta bez dekretu jest już w KSeF: jej odmowy (także GTU i TP) wracają wynikiem z numerem, nie wyjątkiem.
        korekta_bez_dekretu = faktura.brak_kpir and seria_faktury_sprzedazy(conn, faktura_id) == "FK"
        # GTU i TP sprawdza się PRZED transakcją: odmowa nie może zostawić dekretu bez rejestru VAT.
        # Przy fakturze zapisują się w transakcji tylko wtedy, gdy zasilamy rejestr VAT.
        gtu_rejestru: frozenset[str] = frozenset()
        tp_rejestru = False
        if not korekta_bez_dekretu and faktura.brak_rejestru_vat:
            gtu_rejestru, tp_rejestru = rv_model.gtu_i_tp_faktury(conn, faktura_id, gtu=gtu, tp=tp)
        elif not korekta_bez_dekretu and (gtu is not None or tp is not None):
            # Rejestr VAT jest już zasilony: podane oznaczenia tylko się sprawdzają, niczego nie zapisują.
            rv_model.gtu_i_tp_faktury(conn, faktura_id, gtu=gtu, tp=tp)

        dekret_id: int | None = None
        rejestr_vat_id: int | None = None
        if korekta_bez_dekretu:
            try:
                zaksiegowana = _dokoncz_korekte_spolki(conn, faktura=faktura, termin=termin, gtu=gtu, tp=tp)
            except FakturyError as blad:
                # Korekta już zaksięgowana przez drugie dokończenie to odpowiedź na pytanie, a nie odmowa po wysyłce.
                if blad.kod == _KOD_BRAK_DOKONCZENIA:
                    raise
                return _odmowa_dokonczenia_korekty(conn, faktura, blad)
            except Exception as blad:
                return _odmowa_dokonczenia_korekty(conn, faktura, blad)
            dekret_id = None if zaksiegowana.dekret is None else zaksiegowana.dekret.dekret_id
            rejestr_vat_id = zaksiegowana.rejestr_vat_id
        else:
            with transakcja(conn):
                # Brak z początku wywołania mógł się już zmienić, bo równoległe dokończenie zapisało dekret albo
                # rejestr. Ścieżka samego PDF-u nie ma braku w księgach i zostaje bez tego sprawdzenia.
                if faktura.brak_kpir or faktura.brak_rejestru_vat:
                    _wymagaj_niedokonczonej(conn, faktura_id)
                # Ślad próby i ślad skutku — komplet, jak w lustrze
                # `uslugi.faktury.dokoncz_ksiegowanie`. Do ta
                # funkcja nie zostawiała w `dziennik_zdarzen` ANI JEDNEGO
                # wpisu: udane domknięcie było w księgach nie do odróżnienia
                # od pierwszego zaksięgowania, a nieudane nie zostawiało po
                # sobie nic (reguła twarda 3 — dowodem jest wiersz, nie
                # komunikat na ekranie).
                core_dziennik.zapisz_probe(
                    conn,
                    operacja="faktura_dokonczenie_dekretacji",
                    encja="faktura_sprzedazy",
                    dane_przed={
                        "faktura_id": faktura.faktura_id,
                        "numer": faktura.numer,
                        "nr_ksef": faktura.nr_ksef,
                        "brak_dekretu": faktura.brak_kpir,
                        "brak_rejestru_vat": faktura.brak_rejestru_vat,
                    },
                    encja_id=faktura.faktura_id,
                )
                if faktura.brak_kpir or faktura.brak_rejestru_vat:
                    # Jak w `uslugi.faktury.dokoncz_ksiegowanie`: zastępcza zdejmuje ujęcie poprzednika,
                    # zanim dostanie własny dekret albo wiersz rejestru. Zdjęcie jest idempotentne.
                    _zdejmij_ujecie_zastepowanej(conn, faktura_id)
                if faktura.brak_kpir:  # w tym torze: brak aktywnego dekretu
                    wynik_dekretacji = zadekretuj_fakture_sprzedazy(
                        cfg,
                        conn,
                        kontekst=kontekst,
                        faktura_id=faktura_id,
                        termin=termin,
                        forma_zaplaty=forma_zaplaty,
                    )
                    dekret_id = wynik_dekretacji.dekret_id
                if faktura.brak_rejestru_vat:
                    rv_model.zapisz_gtu_i_tp(conn, faktura_id, gtu_rejestru, tp_rejestru)
                    rejestr_vat_id = rv_model.zasilanie_sprzedaz(
                        conn, faktura_id, gtu=gtu_rejestru, tp=tp_rejestru
                    )
                core_dziennik.zapisz(
                    conn,
                    operacja="faktura_dokonczenie_dekretacji",
                    encja="faktura_sprzedazy",
                    dane_przed={"faktura_id": faktura.faktura_id},
                    dane_po={
                        "dekret_id": dekret_id,
                        "rejestr_vat_id": rejestr_vat_id,
                    },
                    encja_id=faktura.faktura_id,
                )

        # Zapis dekretu jest zatwierdzony: błąd eksportu wraca jako `nie_dokonczono` i idzie do dziennika,
        # żeby kolejne `dokoncz-ksiegowanie` miało co domknąć (jak w `uslugi.faktury`).
        nie_dokonczono: str | None = None
        try:
            eksportuj_po_zmianie(cfg, conn, *_lata_eksportu_korekty(conn, faktura_id=faktura_id, rok=faktura.rok))
        except Exception as blad_eksportu:
            numer, nr_ksef = conn.execute(
                "SELECT numer, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
            ).fetchone()
            nie_dokonczono = uslugi_faktury.nie_dokonczono_po_wysylce(
                conn,
                faktura_id=faktura_id,
                numer=str(numer),
                nr_ksef=nr_ksef,
                slad="faktura_dokonczenie_dekretacji",
                blad=blad_eksportu,
                polecenie=polecenie_dokonczenia(faktura_id),
            )
        wizualizacja = uslugi_faktury.odswiez_pdf_po_zatwierdzeniu(
            cfg,
            conn,
            faktura_id,
            slad="faktura_dokonczenie_dekretacji",
            polecenie=polecenie_dokonczenia(faktura_id),
        )
        # Odmowa PDF-u wynikiem to niedokończony zapis, tak jak wyjątek: kod wyjścia dokończenia to odnotowuje.
        if wizualizacja.powod_odmowy is not None:
            nie_dokonczono = (
                wizualizacja.powod_odmowy
                if nie_dokonczono is None
                else f"{nie_dokonczono}\n{wizualizacja.powod_odmowy}"
            )

    return WynikDokonczeniaDekretacji(
        faktura=faktura,
        dekret_id=dekret_id,
        rejestr_vat_id=rejestr_vat_id,
        wizualizacja=wizualizacja,
        nie_dokonczono=nie_dokonczono,
    )


#: Nazwa brakującego ogniwa PO STRONIE KSIĄG. Tor KPiR mówi w tym miejscu
#: „wpisu w KPiR" (`uslugi.faktury.FakturaNiezaksiegowana.czego_brakuje`),
#: bo typ wyniku jest współdzielony przez oba tory — a spółce zdanie
#: o KPiR nic nie mówi i wskazuje księgę, której ona nie prowadzi.
_BRAK_DEKRETU = "dekretu w dzienniku"
_BRAK_REJESTRU_VAT = "wiersza w rejestrze VAT sprzedaży"
_BRAK_DATY = "daty wystawienia"


def _czego_brakuje_w_ksiegach(faktura: FakturaNiezaksiegowana) -> str:
    """`czego_brakuje` w słowniku toru ksiąg — pole nazwy ogniwa należy
    do TEJ funkcji, nie do podmiany napisu u wołającego.

    `FakturaNiezaksiegowana` jest współdzielona z torem KPiR i jej
    `brak_kpir` znaczy tutaj „brak aktywnego dekretu" (patrz
    `niezaksiegowane_w_ksiegach`). Tłumaczenie tej nazwy na zdanie dla
    właściciela stoi po stronie toru, który ją zna."""
    braki = []
    if faktura.brak_daty_wystawienia:
        braki.append(_BRAK_DATY)
    if faktura.brak_kpir:
        braki.append(_BRAK_DEKRETU)
    if faktura.brak_rejestru_vat:
        braki.append(_BRAK_REJESTRU_VAT)
    return " i ".join(braki)


def wiersze_roku_z_brakami_w_ksiegach(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[WierszFaktury, ...]:
    """Lustro `uslugi.faktury.wiersze_roku_z_brakami` dla toru ksiąg
    rachunkowych — jedno wywołanie dla ekranu „Faktury sprzedaży" spółki.

    POWSTAŁA Z DEFEKTU, nie z nowej potrzeby: ekran „Faktury sprzedaży"
    jest w nawigacji OBU form prawnych, a jego adapter wołał wyłącznie
    wersję KPiR-ową — od bramkowaną `wymagaj_kpir`. Spółce
    lista nie wstawała wcale (odmowa zamiast wierszy), więc przycisk
    „Zadekretuj" z był nieosiągalny.

    Kształt zwracany bez zmian (`WierszFaktury`), bo model tabeli jest
    ten sam dla obu form — różni się WYŁĄCZNIE to, względem czego liczony
    jest brak: aktywny dekret zamiast wpisu KPiR.

    `cfg` jest tu z tego samego powodu, co w lustrze: żeby zapytać bramę
    `wymagaj_ksiegi_handlowe`. Podmiotowi na KPiR ta kolumna mówiłaby
    o dekrecie w księgach, których on nie prowadzi."""
    wymagaj_ksiegi_handlowe(cfg)
    braki = {
        f.faktura_id: _czego_brakuje_w_ksiegach(f)
        for f in niezaksiegowane_w_ksiegach(conn)
    }
    wiersze = faktury_roku(conn, rok)
    po_zatwierdzeniu = uslugi_faktury.braki_po_zatwierdzeniu(conn, [w.id for w in wiersze])
    # Korekta FK w spółce nie ma ponowienia: dekretacja jej nie księguje, a wysłanie po raz drugi zostawiłoby
    # korektę w KSeF bez storna. Przycisk znika, a odmowa usługi stoi przed wysyłką (`faktury koryguj` wznawia szkic).
    return tuple(
        replace(
            w,
            braki_ksiegowania=", ".join(
                z for z in (braki.get(w.id, ""), po_zatwierdzeniu.get(w.id, "")) if z
            ),
            ponowienie_mozliwe=w.ponowienie_mozliwe and w.seria != "FK",
            forma_zaplaty_wymagana=forma_zaplaty_zaliczki_wymagana(cfg, w.seria),
        )
        for w in wiersze
    )


@dataclass(frozen=True)
class KursDekretu:
    """Kurs, którym dekret zakupu w walucie obcej przeliczył kwoty na złote.

    `zrodlo` mówi, skąd jest kurs: `'faktura'` to `faktura_zakupu.kurs_nbp`,
    `'nbp'` to tabela A NBP pobrana dla dnia operacji. Ten sam zapis trafia
    do `dekret_kurs_waluty`."""

    waluta: str
    kurs: Decimal
    tabela: str
    data_kursu: date
    zrodlo: str


def _dzien_operacji_zakupu(conn: sqlite3.Connection, faktura: sqlite3.Row) -> date:
    """Dzień operacji zakupu: wcześniejszy z dnia wykonania i dnia wystawienia.

    Wykonanie po wystawieniu (np. abonament z góry) nie przesuwa operacji na później: dekret datuje się wystawieniem,
    a kurs w walucie bierze się z dnia roboczego przed wystawieniem (art. 31a ust. 2 ustawy o VAT)."""
    wystawienie = _data(faktura["data_wystawienia"])
    # Wykonanie idzie przez ten sam odczyt co rejestr VAT: stary zakup z KSeF ma kolumnę pustą do utrwalenia.
    wykonanie = rv_model.data_wykonania_zakupu(conn, int(faktura["id"]))
    return ksef_widok.data_operacji_zakupu(wystawienie, wykonanie)


def _kurs_zakupu_w_walucie(
    faktura: sqlite3.Row, dzien_operacji: date, kursy_client: httpx.Client | None
) -> KursDekretu:
    """Kurs z faktury, gdy jego dzień kursowy jest dniem operacji; inaczej kurs NBP.

    Kurs z faktury to kurs z ostatniego dnia roboczego przed wystawieniem (tak
    zapisuje go odbiór KSeF i import usług). Dzień kursowy operacji liczy ten
    sam kalendarz, więc porównanie nie idzie przez sieć; sieć dotyczy tylko
    kursu z NBP, a program nie zgaduje, gdy go nie ma."""
    waluta = str(faktura["waluta"])
    dzien_kursu_faktury = ostatni_dzien_roboczy_przed(_data(faktura["data_wystawienia"]))
    if (
        faktura["kurs_nbp"] is not None
        and faktura["tabela_nbp"] is not None
        and dzien_kursu_faktury == ostatni_dzien_roboczy_przed(dzien_operacji)
    ):
        return KursDekretu(
            waluta=waluta,
            # Kurs wpisany ręcznie bywa zapisany z przecinkiem, a „4.310” to kurs, nie tysiące.
            kurs=Decimal(str(faktura["kurs_nbp"]).replace(",", ".")),
            tabela=str(faktura["tabela_nbp"]),
            data_kursu=dzien_kursu_faktury,
            zrodlo="faktura",
        )
    try:
        wynik = kursy_nbp.pobierz(waluta, dzien_operacji, client=kursy_client)
    except NieprawidloweDaneError as blad:
        raise KsiegiError(str(blad), kod="ksiegi.brak_kursu_waluty") from blad
    if wynik.kurs is None or wynik.tabela is None or wynik.data_publikacji is None:
        raise KsiegiError(
            f"Brak kursu {waluta} na dzień operacji {dzien_operacji.isoformat()}: "
            f"{wynik.blad or 'NBP nie podał kursu'}. Dekret nie powstał, bo program nie "
            "zgaduje kursu. Nic nie zostało zapisane.",
            kod="ksiegi.brak_kursu_waluty",
        )
    return KursDekretu(
        waluta=waluta,
        kurs=wynik.kurs,
        tabela=wynik.tabela,
        data_kursu=wynik.data_publikacji,
        zrodlo="nbp",
    )


def _kurs_korekty_z_oryginalu(conn: sqlite3.Connection, oryginal_id: int) -> KursDekretu:
    """Kurs, którym przeliczono dekret faktury pierwotnej. Korekta w walucie obcej przelicza się po nim (art. 31b ust. 1
    ustawy o VAT), a nie po własnym kursie. Czynny dekret wybiera ten sam warunek co `_CZYNNY_DEKRET_SQL`.

    Brak czynnego dekretu z kursem to odmowa: program nie zgaduje kursu, więc najpierw trzeba zadekretować oryginał."""
    wiersz = conn.execute(
        "SELECT k.waluta, k.kurs, k.tabela_nbp, k.data_kursu "
        "FROM dekret_kurs_waluty AS k JOIN dekret AS d ON d.id = k.dekret_id "
        "JOIN dokument AS dk ON dk.id = d.dokument_id "
        "WHERE dk.encja_typ = 'faktura_zakupu' AND dk.encja_id = ? "
        "AND d.storno_do_dekretu_id IS NULL AND d.status IN ('roboczy', 'zatwierdzony') "
        "ORDER BY d.id DESC LIMIT 1",
        (oryginal_id,),
    ).fetchone()
    if wiersz is None:
        numer = conn.execute("SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (oryginal_id,)).fetchone()[0]
        raise KsiegiError(
            f"Korekta w walucie przelicza się po kursie faktury pierwotnej {numer}, a ta faktura nie ma czynnego dekretu "
            f"z kursem. CO ZROBIĆ: najpierw zadekretuj fakturę pierwotną {numer}, a potem jej korektę. "
            "Dekret NIE POWSTAŁ.",
            kod="ksiegi.korekta_waluta_bez_oryginalu",
        )
    waluta, kurs, tabela, data_kursu = wiersz
    return KursDekretu(
        waluta=str(waluta),
        kurs=Decimal(str(kurs)),
        tabela=str(tabela),
        data_kursu=date.fromisoformat(str(data_kursu)),
        zrodlo="faktura",
    )


def _zapisz_kurs_dekretu(
    conn: sqlite3.Connection,
    *,
    dekret_id: int,
    kurs: KursDekretu,
    netto_waluty: Decimal,
    vat_waluty: Decimal,
) -> None:
    conn.execute(
        "INSERT INTO dekret_kurs_waluty (dekret_id, waluta, kurs, tabela_nbp, data_kursu, "
        "zrodlo, netto_waluty, vat_waluty) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            dekret_id,
            kurs.waluta,
            str(kurs.kurs),
            kurs.tabela,
            kurs.data_kursu.isoformat(),
            kurs.zrodlo,
            str(netto_waluty),
            str(vat_waluty),
        ),
    )


@dataclass(frozen=True)
class _ZaliczkaDoRozliczenia:
    """Zaliczka zakupu otwarta do rozliczenia fakturą końcową. Kwoty w złotych, jak w jej dekrecie."""

    faktura_id: int
    numer: str
    rozrachunek_id: int
    konto_zaliczek: str
    netto: Decimal
    vat: Decimal
    #: VAT z zaliczki, którego program nie odlicza (ten sam wzór co przy dekrecie zaliczki).
    nieodliczony: Decimal


_SQL_ZALICZKI_ZAKUPU = """
    SELECT z.faktura_zakupu_id, z.rozrachunek_id, z.konto_zaliczek, z.prawo_do_odliczenia,
           z.proporcja, z.srodek_trwaly, z.rozliczona_przez_faktura_id,
           f.numer_faktury, f.sprzedawca_nip, f.netto, f.vat,
           d.status, d.storno_do_dekretu_id
      FROM zaliczka_zakupu AS z
      JOIN faktura_zakupu AS f ON f.id = z.faktura_zakupu_id
      JOIN dekret AS d ON d.id = z.dekret_id
"""


def _wymagaj_braku_otwartych_zaliczek(conn: sqlite3.Connection, *, faktura: sqlite3.Row) -> None:
    """Faktura końcowa bez wskazanych zaliczek nie zdejmuje zaliczki z konta zaliczek, a jej koszt zostaje
    niepełny, bo faktura niesie tylko resztę. Odmowa wymienia zaliczki, które trzeba wskazać."""
    conn.row_factory = sqlite3.Row
    otwarte = conn.execute(
        _SQL_ZALICZKI_ZAKUPU
        + """ WHERE z.rozliczona_przez_faktura_id IS NULL
               AND d.storno_do_dekretu_id IS NULL
               AND d.status IN ('roboczy', 'zatwierdzony')
               AND f.sprzedawca_nip = ?
         ORDER BY z.faktura_zakupu_id""",
        (str(faktura["sprzedawca_nip"] or ""),),
    ).fetchall()
    if otwarte:
        ids = ", ".join(str(w["faktura_zakupu_id"]) for w in otwarte)
        raise KsiegiError(
            f"Dostawca tej faktury ma nierozliczone zaliczki (faktury zakupu id={ids}). Faktura końcowa bez "
            "ich wskazania nie zdjęłaby zaliczki z konta zaliczek, a jej koszt zostałby niepełny. Dwie drogi: "
            "wskazać je poleceniem `--zaliczka ID` (każde osobno) albo, jeśli ta faktura nie dotyczy tych zaliczek, "
            "podać decyzję `--nie-rozlicza-zaliczek`. Zaliczka, która nie należy do żadnej faktury, idzie do storna. "
            "Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_nierozliczona_niewskazana",
        )


def _zaliczka_do_rozliczenia(
    conn: sqlite3.Connection,
    *,
    zal_id: int,
    faktura: sqlite3.Row,
    odliczenie: PrawoDoOdliczenia,
    srodek_trwaly: bool,
) -> _ZaliczkaDoRozliczenia:
    """Zaliczka wskazana do rozliczenia, albo odmowa bez zapisu. Każda musi być otwarta, od tego samego
    dostawcy i z tym samym prawem do odliczenia i środkiem trwałym co faktura końcowa. Własna proporcja
    zaliczki zostaje, bo art. 90 ust. 4 ustawy o VAT każe ją liczyć co rok od nowa."""
    conn.row_factory = sqlite3.Row
    w = conn.execute(_SQL_ZALICZKI_ZAKUPU + " WHERE z.faktura_zakupu_id = ?", (zal_id,)).fetchone()
    if w is None:
        raise KsiegiError(
            f"Faktura zakupu id={zal_id} nie jest zaliczką od dostawcy zadekretowaną w księgach, więc nie ma "
            "czego zdjąć. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_niewskazana",
        )
    if w["rozliczona_przez_faktura_id"] is not None:
        raise KsiegiError(
            f"Zaliczka {w['numer_faktury']} jest już rozliczona fakturą id={w['rozliczona_przez_faktura_id']}. "
            "Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_rozliczona",
        )
    if w["storno_do_dekretu_id"] is not None or w["status"] not in ("roboczy", "zatwierdzony"):
        raise KsiegiError(
            f"Dekret zaliczki {w['numer_faktury']} jest stornowany, więc zaliczki nie ma czego zdjąć. "
            "Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_stornowana",
        )
    if str(w["sprzedawca_nip"] or "") != str(faktura["sprzedawca_nip"] or ""):
        raise KsiegiError(
            f"Zaliczka {w['numer_faktury']} jest od innego dostawcy niż ta faktura. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_innego_dostawcy",
        )
    prawo_zal = str(w["prawo_do_odliczenia"])
    proporcja_zal = None if w["proporcja"] is None else Decimal(str(w["proporcja"]))
    if (prawo_zal, bool(w["srodek_trwaly"])) != (odliczenie, srodek_trwaly):
        raise KsiegiError(
            f"Zaliczka {w['numer_faktury']} była zadekretowana z innym prawem do odliczenia VAT albo innym "
            "środkiem trwałym niż ta faktura końcowa. Rozliczenie musi mieć te same zasady, inaczej VAT nie "
            "zgadza się z rejestrem. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_prawo_niezgodne",
        )
    netto = _dec(w["netto"])
    vat = _dec(w["vat"])
    return _ZaliczkaDoRozliczenia(
        faktura_id=int(w["faktura_zakupu_id"]),
        numer=str(w["numer_faktury"]),
        rozrachunek_id=int(w["rozrachunek_id"]),
        konto_zaliczek=str(w["konto_zaliczek"]),
        netto=netto,
        vat=vat,
        nieodliczony=rv_model.vat_nieodliczony(vat, odliczenie, proporcja_zal),
    )


def _zadekretuj_zaliczke_zakupu(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    faktura: sqlite3.Row,
    konto_kosztu: str | None,
    konto_zaliczek: str | None,
    termin: date,
    odliczenie: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None,
) -> WynikDekretacjiZakupu:
    """Faktura zaliczkowa od dostawcy: netto i VAT nieodliczony na konto zaliczek, VAT odliczony na 222.
    Konto zaliczek wskazuje człowiek, bo plan wzorcowy go nie ma. Zapis zaliczki zostaje w `zaliczka_zakupu`,
    z której rozliczy ją faktura końcowa."""
    if konto_kosztu is not None:
        raise KsiegiError(
            f"Faktura zakupu {faktura['numer_faktury']} jest zaliczkowa: zaliczka nie ma konta kosztu. "
            "Podaj konto zaliczek (`--konto-zaliczek`), a konto kosztu zostaw puste. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_konto_kosztu",
        )
    if konto_zaliczek is None or not konto_zaliczek.strip():
        raise KsiegiError(
            f"Faktura zakupu {faktura['numer_faktury']} jest zaliczkowa od dostawcy, a konta zaliczek na dostawy "
            "nie podano. Plan wzorcowy go nie ma, a program nie zgaduje konta: wskaż je poleceniem "
            "`--konto-zaliczek`. Dekret NIE POWSTAŁ.",
            kod="ksiegi.konto_zaliczek_niewskazane",
        )
    if str(faktura["waluta"]) != "PLN":
        raise KsiegiError(
            f"Zaliczka zakupu {faktura['numer_faktury']} jest w walucie obcej. Program prowadzi zaliczki "
            "zakupu tylko w złotych. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_waluta_obca_nieobslugiwana",
        )
    netto = _dec(faktura["netto"])
    vat = _dec(faktura["vat"])
    brutto = _dec(faktura["brutto"])
    data_wystawienia = _data(faktura["data_wystawienia"])
    nieodliczony = rv_model.vat_nieodliczony(vat, odliczenie, proporcja)
    with operacja(conn, kontekst):
        dokument_id = _dowod_faktury(conn, encja_typ="faktura_zakupu", encja_id=faktura_id)
        po_stornie = ksiegi_dekretacja.ma_stornowany_dekret(conn, dokument_id)
        with transakcja(conn):
            # Data wykonania z XML idzie przed dekretem. Po dekrecie zakup jest zapisany w księgach, `utrwal` nic nie
            # robi, a okres VAT liczy się z daty wystawienia. Ta sama reguła `wymagaj_xml` co w `zadekretuj_fakture_zakupu`;
            # waluta obca odmówiła wyżej, więc zostaje prawo.
            rv_model.utrwal_data_wykonania_zakupu(conn, faktura_id, wymagaj_xml=odliczenie != "brak")
            wynik = ksiegi_dekretacja.zadekretuj(
                conn,
                wzor=ksiegi_dekretacja.schemat("zakup_zaliczka"),
                kwoty=KwotyDokumentu(netto=netto + nieodliczony, vat=vat - nieodliczony, brutto=brutto),
                data_operacji=data_wystawienia,
                data_zaksiegowania=data_wystawienia,
                opis=f"Faktura zaliczkowa {faktura['numer_faktury']}",
                nip=str(faktura["sprzedawca_nip"] or ""),
                nazwa_kontrahenta=(
                    None if faktura["sprzedawca_nazwa"] is None else str(faktura["sprzedawca_nazwa"])
                ),
                dokument_id=dokument_id,
                termin=termin,
                konta={"zaliczka": konto_zaliczek.strip()},
            )
            if wynik.rozrachunek_id is None:
                raise KsiegiError(
                    f"Zaliczka {faktura['numer_faktury']} nie otworzyła rozrachunku z dostawcą. Dekret NIE POWSTAŁ.",
                    kod="ksiegi.zaliczka_bez_rozrachunku",
                )
            rejestr_vat_id = rv_model.zasilanie_zakup(
                conn,
                faktura_id,
                prawo_do_odliczenia=odliczenie,
                proporcja=proporcja,
                podstawa_czesciowego=podstawa_czesciowego,
                srodek_trwaly=srodek_trwaly,
                po_stornie=po_stornie,
            )
            conn.execute(
                """
                INSERT INTO zaliczka_zakupu (faktura_zakupu_id, dekret_id, rozrachunek_id, konto_zaliczek,
                                             prawo_do_odliczenia, proporcja, srodek_trwaly)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (faktura_zakupu_id) DO UPDATE SET
                    dekret_id = excluded.dekret_id,
                    rozrachunek_id = excluded.rozrachunek_id,
                    konto_zaliczek = excluded.konto_zaliczek,
                    prawo_do_odliczenia = excluded.prawo_do_odliczenia,
                    proporcja = excluded.proporcja,
                    srodek_trwaly = excluded.srodek_trwaly,
                    rozliczona_przez_faktura_id = NULL,
                    dekret_faktury_koncowej_id = NULL,
                    dekret_rozliczenia_id = NULL
                """,
                (
                    faktura_id,
                    wynik.dekret_id,
                    wynik.rozrachunek_id,
                    konto_zaliczek.strip(),
                    odliczenie,
                    None if proporcja is None else str(proporcja),
                    int(srodek_trwaly),
                ),
            )
    return WynikDekretacjiZakupu(
        faktura_id=faktura_id,
        dokument_id=dokument_id,
        dekret_id=wynik.dekret_id,
        rozrachunek_id=wynik.rozrachunek_id,
        konto_rozrachunkowe=wynik.konto_rozrachunkowe,
        rejestr_vat_id=rejestr_vat_id,
        kurs=None,
        # Tor ksiąg handlowych: spółka nie ma danych autoryzujących, więc JPK idzie poza program.
        informacja=rv_model.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=False),
    )


def _rozlicz_zaliczki_zakupu(
    conn: sqlite3.Connection,
    *,
    zaliczki: list[_ZaliczkaDoRozliczenia],
    faktura: sqlite3.Row,
    faktura_id: int,
    dekret_faktury_id: int | None,
    dokument_id: int | None = None,
    konto_kosztu: str,
    data_operacji: date,
    data_zaksiegowania: date,
) -> int:
    """Dekret rozliczenia na każdą zaliczkę: koszt dostaje jej netto wraz z VAT nieodliczonym, a konto zaliczek
    się zamyka. Faktura końcowa niesie resztę po zaliczce (art. 106f ust. 3 ustawy o VAT), więc rozrachunku
    dostawcy ten dekret nie rusza: zaliczka zostaje na nim otwarta, dopóki jej nie zapłacono. VAT odliczony
    z zaliczki zostaje na 222.

    Gdy `dekret_faktury_id` jest `None`, faktura niesie tylko rozliczenie (zerowa faktura końcowa), więc pierwszy
    dekret rozliczenia dostaje dokument faktury i staje się dekretem faktury dla wszystkich zaliczek. Zwraca id
    dekretu faktury końcowej."""
    nip = str(faktura["sprzedawca_nip"] or "")
    nazwa = None if faktura["sprzedawca_nazwa"] is None else str(faktura["sprzedawca_nazwa"])
    faktura_dekret = dekret_faktury_id
    for zal in zaliczki:
        rozliczenie = ksiegi_dekretacja.zadekretuj(
            conn,
            wzor=ksiegi_dekretacja.schemat("rozliczenie_zaliczki_zakupu"),
            kwoty=KwotyDokumentu(
                netto=zal.netto + zal.nieodliczony, vat=Decimal("0.00"), brutto=zal.netto + zal.nieodliczony
            ),
            data_operacji=data_operacji,
            data_zaksiegowania=data_zaksiegowania,
            opis=f"Rozliczenie zaliczki {zal.numer} fakturą {faktura['numer_faktury']}",
            nip=nip,
            nazwa_kontrahenta=nazwa,
            dokument_id=dokument_id if faktura_dekret is None else None,
            termin=None,
            konta={"koszt": konto_kosztu, "zaliczka": zal.konto_zaliczek},
        )
        if faktura_dekret is None:
            faktura_dekret = rozliczenie.dekret_id
        conn.execute(
            """
            UPDATE zaliczka_zakupu
               SET rozliczona_przez_faktura_id = ?,
                   dekret_faktury_koncowej_id = ?,
                   dekret_rozliczenia_id = ?
             WHERE faktura_zakupu_id = ?
            """,
            (faktura_id, faktura_dekret, rozliczenie.dekret_id, zal.faktura_id),
        )
    if faktura_dekret is None:  # pragma: no cover — wołajacy podaje co najmniej jedną zaliczkę
        raise RuntimeError(f"Rozliczenie faktury {faktura_id} bez zaliczek nie ma dekretu faktury.")
    return faktura_dekret


def droga_korekty_zaliczki(conn: sqlite3.Connection, faktura_id: int) -> str:
    """Droga ręczna dla korekty zaliczki (KOR_ZAL), której program jeszcze nie księguje.

    Tę samą treść piszą odmowa dekretu, kontrola zamknięcia okresu i bramka miesiąca, żeby żadna nie
    odsyłała gdzie indziej. Dekret ręczny zachowuje kwotę korekty, ale nie zasila rejestru VAT zakupu.
    Pominięcie nie księguje kwoty wcale, bo to tylko odnotowana decyzja.

    Dowód to wiersz rejestru dokumentów tej faktury. Dokument z KSeF jest od pobrania powiązany z fakturą,
    więc nie ma go na liście dokumentów leżących; komunikat podaje jego id z tego samego rejestru."""
    dowod = conn.execute(
        """
        SELECT id, numer_dokumentu FROM dokument
         WHERE encja_typ = 'faktura_zakupu' AND encja_id = ?
         ORDER BY wersja DESC, id DESC
         LIMIT 1
        """,
        (faktura_id,),
    ).fetchone()
    if dowod is None:
        wskazanie = "ta faktura nie ma wiersza w rejestrze dokumentów"
    else:
        wskazanie = f"{dowod[0]} (numer {dowod[1] or 'brak'})"
    return (
        "Droga ręczna: (1) zaksięguj korektę własnym dekretem na dowód tej faktury: "
        "`python -m eliczydlo ksiegi dekret ksieguj --dokument-id D --data-operacji RRRR-MM-DD "
        "--data-ksiegowania RRRR-MM-DD --opis OPIS --pozycja KONTO:Wn:KWOTA --pozycja KONTO:Ma:KWOTA`, "
        f"gdzie D to id dowodu tej faktury w rejestrze dokumentów: {wskazanie}. Ten dekret nie zasila "
        "rejestru VAT zakupu i nie otwiera rozrachunku z dostawcą, więc VAT korekty i rozliczenie z dostawcą "
        "trzeba uwzględnić osobno. "
        "Albo (2) odnotuj, że korekty nie księgujesz: "
        f"`python -m eliczydlo ksef pomin --faktura-id {faktura_id} --powod '…'`; wtedy kwota korekty "
        "nie wchodzi do ksiąg."
    )


def zadekretuj_fakture_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    konto_kosztu: str | None,
    termin: date,
    konta: Mapping[str, str] | None = None,
    # Zawężone do `Literal` z `rejestr_vat.model`, bo wartość leci wprost
    # do `zasilanie_zakup(prawo_do_odliczenia=...)` — dokładnie tak samo
    # jak w lustrzanym `uslugi.kpir.zaksieguj_zakup_i_eksportuj`.
    #
    # BEZ wartości domyślnych:
    # żadnej z tych trzech odpowiedzi nie da się wyprowadzić z faktury ani
    # z `konto_kosztu` — patrz akapit niżej. Wołający musi podać wszystkie
    # trzy jawnie, także `proporcja=None`, gdy nie dotyczy.
    odliczenie: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    # Źródło proporcji, wymagane przy `czesciowe` (migracja 0407). `None` przy `pelne` i `brak`; program nie zgaduje
    # źródła, więc brak przy `czesciowe` to odmowa `rejestr_vat.podstawa_brak`.
    podstawa_czesciowego: rv_model.PodstawaCzesciowego | None = None,
    # Tylko dla faktury zaliczkowej (ZAL): konto zaliczek na dostawy, bez domyślnego (plan wzorcowy go nie ma).
    konto_zaliczek: str | None = None,
    # Tylko dla faktury końcowej: zaliczki tego dostawcy, które ta faktura rozlicza. Pusto, gdy brak zaliczek.
    zaliczki: tuple[int, ...] = (),
    # Tylko dla faktury końcowej: decyzja, że ta faktura nie rozlicza zaliczek tego dostawcy, bo dotyczy innej dostawy.
    # Bez niej i bez `zaliczki` odmowa, bo otwarta zaliczka tego dostawcy wymaga wskazania albo tej decyzji.
    nie_rozlicza_zaliczek: bool = False,
    # Tylko faktura w złotych z dniem wykonania w zamkniętym okresie: decyzja, że dekret idzie datą wystawienia
    # w okresie bieżącym. Bez niej odmowa, bo program nie przenosi kosztu do innego okresu sam.
    w_biezacym_okresie: bool = False,
    # Klient HTTP tylko dla kursu NBP z dnia operacji (testy); poza testami `None`.
    kursy_client: httpx.Client | None = None,
) -> WynikDekretacjiZakupu:
    """Dekretuje fakturę zakupu pobraną z KSeF I ZASILA REJESTR VAT
    ZAKUPU — jedno wywołanie, jedna transakcja.

    `konto_kosztu` jest argumentem OBOWIĄZKOWYM i nie ma wartości
    domyślnej: faktura zakupu nie niesie w sobie informacji, czy kupiono
    usługę obcą, materiał czy paliwo. Konto podstawione „na wszelki
    wypadek" trafiłoby do księgi bez wiedzy właściciela i odwróciłoby się
    dopiero przy rachunku zysków i strat.

    VAT, którego nie odlicza się (`rejestr_vat.model.vat_nieodliczony`), wchodzi do konta kosztu
    razem z netto, a na 222 idzie tylko część odliczona. Dekret zawsze bilansuje się do brutto.

    `odliczenie`, `proporcja` i `srodek_trwaly` idą wprost do
    `rejestr_vat.model.zasilanie_zakup` i mają tam te same znaczenia, co
    w torze KPiR — ale WARTOŚCI DOMYŚLNEJ nie ma tu żadna z nich i to
    jest świadoma różnica względem tamtego toru, nie przeoczenie
: wołający podaje wszystkie
    trzy jawnie, także `proporcja=None`. Powód jest ten sam, co przy
    `konto_kosztu`: faktura nie mówi, czy prawo do odliczenia jest pełne,
    ani czy kupionym dobrem jest środek trwały (to rozstrzyga o K_40/K_41
    kontra K_42/K_43). ŻADNA z tych odpowiedzi NIE JEST wyprowadzana z
    `konto_kosztu`: numer konta należy do planu kont podmiotu, a
    przypisanie „konto 010 znaczy środek trwały w rejestrze VAT" byłoby
    regułą podatkową ukrytą w planie kont, którą właściciel zmieniłby
    nieświadomie, przenumerowując plan.

    Rejestr VAT zakupu jest zasilany W TEJ SAMEJ TRANSAKCJI, co dekret —
    patrz sekcja „Zakup: dekret i rejestr VAT razem albo wcale" w
    docstringu modułu. Wyjątek z `zasilanie_zakup` propaguje się BEZ
    zmiany typu (`ValueError` przy sprzecznej `proporcja`), bo ten moduł
    z zasady nie tłumaczy cudzych odmów na własne — inaczej nie byłoby
    widać, która księga odmówiła.

    Sprzedawcę testowego (`NAZWA_SPRZEDAWCY_TESTOWEGO`) sprawdza PRZED
    `with operacja` i odmawia przez `faktury.faktura_testowa` (
    wariant A) — dekret dla takiej faktury NIE POWSTAJE, w tej funkcji
    ani w `rv_model.zasilanie_zakup`, do którego wywołanie w ogóle nie
    dochodzi.

    Faktura w walucie obcej dostaje kurs (`KursDekretu`) i kwoty przeliczone na złote,
    zanim dekret powstanie. Kurs z faktury wygrywa, gdy jego dzień kursowy jest dniem
    roboczym przed dniem operacji; inaczej program bierze kurs NBP dla dnia operacji.
    Kurs zapisuje się w `dekret_kurs_waluty`, a brak kursu odmawia przed zapisem."""
    wymagaj_ksiegi_handlowe(cfg)
    faktura = _wiersz_faktury(conn, tabela="faktura_zakupu", faktura_id=faktura_id)
    if faktura["sprzedawca_nazwa"] == NAZWA_SPRZEDAWCY_TESTOWEGO:
        raise FakturyError(
            f"Faktura zakupu id={faktura_id} pochodzi od sprzedawcy "
            f"{NAZWA_SPRZEDAWCY_TESTOWEGO!r} — syntetycznej faktury testowej "
            "ze środowiska api-test.ksef.mf.gov.pl. Faktura testowa ze "
            "środowiska testowego KSeF nie ma prawa wejść do ksiąg: dekret "
            "bez wiersza rejestru VAT pokazałby w JPK_V7M mniej podatku, niż "
            "widzą księgi. Dekret NIE POWSTAŁ.\n"
            "CO ZROBIĆ: jeśli ta faktura ma przestać czekać na "
            "zaksięgowanie, zapisz decyzję poleceniem "
            f"`ksef pomin --faktura-id {faktura_id} --powod '…'`. "
            "Jeśli chodzi o PRAWDZIWĄ fakturę zakupu, pobierz ją na "
            "środowisku produkcyjnym (`ksef pull --srodowisko prod "
            "--potwierdzam-srodowisko`) — dokument ze środowiska "
            "testowego nie stanie się prawdziwy przez zadekretowanie.", kod="faktury.faktura_testowa"
        )
    # Faktura z KSeF bez `ok` z walidacji XSD FA(3) jest w kwarantannie: dekret i rejestr VAT nie
    # mogą powstać z dokumentu o błędnej strukturze (ta sama odmowa co w KPiR, wpisie pojazdu i przyjęciu środka).
    wymagaj_xsd_zakupu(conn, faktura_id)
    faktura = _wiersz_faktury(conn, tabela="faktura_zakupu", faktura_id=faktura_id)
    # Pominięta faktura nie wchodzi do ksiąg. Odmowa jak w KPiR, żeby decyzja o pominięciu nie dała się
    # obejść tym torem.
    if conn.execute(
        "SELECT 1 FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?", (faktura_id,)
    ).fetchone() is not None:
        raise KsiegiError(
            f"Faktura zakupu id={faktura_id} jest pominięta. Jedno pojęcie, jedna droga: żeby ją zaksięgować, "
            "najpierw cofnij decyzję poleceniem "
            f"`ksef cofnij-pominiecie --faktura-id {faktura_id}`. Dekret NIE POWSTAŁ.",
            kod="ksiegi.faktura_zakupu_pominieta",
        )
    # Zaliczka od dostawcy nie jest kosztem: idzie na konto zaliczek i zdejmuje ją faktura końcowa.
    rodzaj = str(faktura["rodzaj_faktury"] or "")
    if rodzaj == "KOR_ZAL":
        raise KsiegiError(
            f"Faktura zakupu {faktura['numer_faktury']} jest korektą zaliczki od dostawcy (KOR_ZAL). Korekta "
            "zmienia saldo zaliczki, a program takiej korekty jeszcze nie zdejmuje. Dekret NIE POWSTAŁ. "
            + droga_korekty_zaliczki(conn, faktura_id),
            kod="ksiegi.zakup_korekta_zaliczki_nieobslugiwana",
        )
    if rodzaj == "ZAL":
        if zaliczki or nie_rozlicza_zaliczek:
            raise KsiegiError(
                f"Faktura zakupu {faktura['numer_faktury']} jest zaliczkowa, więc sama nie rozlicza zaliczek i nie "
                "przyjmuje ani wskazania zaliczek, ani decyzji o ich nierozliczaniu. Dekret NIE POWSTAŁ.",
                kod="ksiegi.zaliczka_zaliczkowa_rozlicza",
            )
        return _zadekretuj_zaliczke_zakupu(
            conn,
            kontekst=kontekst,
            faktura_id=faktura_id,
            faktura=faktura,
            konto_kosztu=konto_kosztu,
            konto_zaliczek=konto_zaliczek,
            termin=termin,
            odliczenie=odliczenie,
            proporcja=proporcja,
            srodek_trwaly=srodek_trwaly,
            podstawa_czesciowego=podstawa_czesciowego,
        )
    if konto_zaliczek is not None:
        raise KsiegiError(
            f"Konto zaliczek dotyczy tylko faktury zaliczkowej od dostawcy (ZAL), a ta faktura jest {rodzaj or 'zwykła'}. "
            "Dekret NIE POWSTAŁ.",
            kod="ksiegi.konto_zaliczek_niepotrzebne",
        )
    # Dekret zapisuje kwoty w złotych (art. 21 ust. 3 ustawy o rachunkowości). Faktura
    # w walucie obcej przelicza się jednym kursem z `_kurs_zakupu_w_walucie`. Ten sam
    # przelicznik idzie do rejestru VAT, bo dekret i rejestr zapisują jedną kwotę podatku.
    data_wystawienia = _data(faktura["data_wystawienia"])
    netto = _dec(faktura["netto"])
    vat = _dec(faktura["vat"])
    brutto = _dec(faktura["brutto"])
    # Koszt należy do okresu wykonania, a nie wystawienia (art. 6 ust. 1 ustawy o rachunkowości). Faktura
    # wystawiona przed wykonaniem zostaje przy dniu wystawienia, bo dekret nie wyprzedza dowodu.
    # Zakup złotówkowy z prawem `brak` nie wchodzi do JPK, więc brak pliku XML go nie zatrzymuje i zostaje dzień
    # wystawienia. Waluta pliku wymaga, bo od dnia wykonania zależy kurs.
    wymagaj_xml = odliczenie != "brak" or str(faktura["waluta"]) != "PLN"
    data_operacji = ksef_widok.data_operacji_zakupu(
        data_wystawienia,
        rv_model.data_wykonania_zakupu(conn, int(faktura["id"]), wymagaj_xml=wymagaj_xml),
    )
    if ksef_widok.przesuwa_na_wystawienie(
        conn, data_wystawienia=data_wystawienia, data_operacji=data_operacji
    ):
        if not w_biezacym_okresie:
            raise KsiegiError(
                f"Dzień wykonania {data_operacji.isoformat()} leży w zamkniętym okresie, a dekret zakupu nie przechodzi "
                "do okresu bieżącego bez decyzji. CO ZROBIĆ: podaj `--w-biezacym-okresie`, a faktura pójdzie "
                f"datą wystawienia {data_wystawienia.isoformat()} w otwartym okresie. Dekret NIE POWSTAŁ.",
                kod="ksiegi.okres_wykonania_zamkniety",
            )
        data_operacji = data_wystawienia
    kurs: KursDekretu | None = None
    korekta_z_oryginalem = False
    if str(faktura["waluta"]) != "PLN":
        # Kurs bierze się z dnia operacji, także gdy dekret idzie datą wystawienia: przesunięcie zmienia tylko
        # dzień zapisu, a dzień kursu zostaje ten sam.
        dzien_operacji = _dzien_operacji_zakupu(conn, faktura)
        oryginal = rv_model.oryginal_korekty_waluty(conn, faktura_id)
        if oryginal is not None:
            kurs = _kurs_korekty_z_oryginalu(conn, oryginal)
            korekta_z_oryginalem = True
        else:
            kurs = _kurs_zakupu_w_walucie(faktura, dzien_operacji, kursy_client)
        netto = kursy_nbp.przelicz_na_zlote(netto, kurs.kurs)
        vat = kursy_nbp.przelicz_na_zlote(vat, kurs.kurs)
        brutto = netto + vat
    # VAT, którego program nie odlicza, jest częścią ceny nabycia (art. 28 ust. 2 UoR), więc idzie
    # na konto kosztu razem z netto, a na 222 zostaje tylko część odliczana. Tę samą kwotę liczy
    # rejestr VAT (K_43), więc 222 i deklaracja zgadzają się co do grosza. Brutto się nie zmienia.
    # Zaliczki tego dostawcy zdejmowane tą fakturą. Każda jest w złotych, więc faktura w walucie odpada.
    if zaliczki and kurs is not None:
        raise KsiegiError(
            "Rozliczenie zaliczek dostawcy obsługuje program tylko przy fakturze w złotych. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_waluta_obca_nieobslugiwana",
        )
    if zaliczki and nie_rozlicza_zaliczek:
        raise KsiegiError(
            "Faktura ma wskazane zaliczki i jednocześnie decyzję, że nie rozlicza zaliczek. Te dwie rzeczy się wykluczają: "
            "albo wskazuje się zaliczki, albo podaje decyzję bez nich. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_decyzja_sprzeczna",
        )
    if len(set(zaliczki)) != len(zaliczki):
        raise KsiegiError(
            "Ta sama zaliczka jest podana dwa razy. Każdy numer zaliczki podaj raz, bo druga pozycja odjęłaby ją "
            "drugi raz. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_powtorzona",
        )
    if not zaliczki and not nie_rozlicza_zaliczek:
        _wymagaj_braku_otwartych_zaliczek(conn, faktura=faktura)
        # Faktura końcowa bez zaliczki i bez decyzji o nierozliczaniu zostawia koszt niepełny, bo zaliczki tego dostawcy
        # jeszcze nie są zadekretowane i ochrona powyżej ich nie widzi. Program nie zgaduje, więc pyta wprost.
        if rodzaj == "ROZ" and str(faktura["waluta"]) != "PLN":
            raise KsiegiError(
                f"Faktura końcowa {faktura['numer_faktury']} jest w walucie obcej i nie wskazuje zaliczki. Gdy zaliczka "
                "tego dostawcy też jest w walucie obcej, program jej nie rozlicza (`ksiegi.zaliczka_waluta_obca_nieobslugiwana`), "
                "więc `--zaliczka` nie zadziała. Po `--nie-rozlicza-zaliczek` zaliczkę trzeba przenieść na koszt ręcznym "
                "dekretem poza programem. Dekret NIE POWSTAŁ.",
                kod="ksiegi.roz_bez_decyzji_o_zaliczkach",
            )
        if rodzaj == "ROZ":
            raise KsiegiError(
                f"Faktura końcowa {faktura['numer_faktury']} nie wskazuje zaliczki i nie ma decyzji o nierozliczaniu zaliczek. "
                "CO ZROBIĆ: zadekretuj najpierw fakturę zaliczkową tego dostawcy i wskaż ją `--zaliczka ID`, albo, gdy ta "
                "faktura nie dotyczy zaliczek, podaj `--nie-rozlicza-zaliczek`. Dekret NIE POWSTAŁ.",
                kod="ksiegi.roz_bez_decyzji_o_zaliczkach",
            )
    zal_rozliczane = [
        _zaliczka_do_rozliczenia(
            conn,
            zal_id=zal_id,
            faktura=faktura,
            odliczenie=odliczenie,
            srodek_trwaly=srodek_trwaly,
        )
        for zal_id in zaliczki
    ]
    # Faktura końcowa z zaliczkami niesie resztę po nich (art. 106f ust. 3 ustawy o VAT), więc jej netto i VAT
    # idą do dekretu i rejestru VAT wprost. Zaliczki zdejmuje rozliczenie, osobnym dekretem na każdą zaliczkę.
    nieodliczony = rv_model.vat_nieodliczony(vat, odliczenie, proporcja)
    kwoty_rejestru = None if kurs is None else (netto, vat)
    podstawienia = dict(konta or {})
    if konto_kosztu is not None:
        podstawienia["koszt"] = konto_kosztu
    with operacja(conn, kontekst):
        dokument_id = _dowod_faktury(
            conn, encja_typ="faktura_zakupu", encja_id=faktura_id
        )
        # Dekret po stornie: wiersz rejestru VAT tej faktury wolno poprawić ponownym zadekretowaniem.
        po_stornie = ksiegi_dekretacja.ma_stornowany_dekret(conn, dokument_id)
        with transakcja(conn):
            # Data wykonania starego zakupu z KSeF idzie z XML w tej samej transakcji co dekret: odmowa wyżej i odmowa
            # okresu nie zostawiają daty ani wpisu dziennika. Dalsze odczyty czytają ją z tego samego źródła.
            rv_model.utrwal_data_wykonania_zakupu(conn, faktura_id, wymagaj_xml=wymagaj_xml)
            # Faktura zerowa z zaliczkami niesie tylko rozliczenie. Dekret zakupu bez kwot jest pusty i dziennik go
            # odrzuca, więc jego miejsce zajmuje pierwszy dekret rozliczenia, z dokumentem tej faktury.
            zerowa = netto == 0 and vat == 0 and brutto == 0
            if zerowa and zal_rozliczane:
                dekret_id = _rozlicz_zaliczki_zakupu(
                    conn,
                    zaliczki=zal_rozliczane,
                    faktura=faktura,
                    faktura_id=faktura_id,
                    dekret_faktury_id=None,
                    dokument_id=dokument_id,
                    konto_kosztu=podstawienia["koszt"],
                    data_operacji=data_operacji,
                    data_zaksiegowania=data_wystawienia,
                )
                rozrachunek_id: int | None = None
                konto_rozrachunkowe: str | None = None
            else:
                wynik = ksiegi_dekretacja.zadekretuj(
                    conn,
                    wzor=ksiegi_dekretacja.schemat("zakup_krajowy"),
                    kwoty=KwotyDokumentu(
                        netto=netto + nieodliczony, vat=vat - nieodliczony, brutto=brutto
                    ),
                    data_operacji=data_operacji,
                    data_zaksiegowania=data_wystawienia,
                    opis=f"Faktura zakupu {faktura['numer_faktury']}",
                    nip=str(faktura["sprzedawca_nip"] or ""),
                    nazwa_kontrahenta=(
                        None
                        if faktura["sprzedawca_nazwa"] is None
                        else str(faktura["sprzedawca_nazwa"])
                    ),
                    dokument_id=dokument_id,
                    termin=termin,
                    konta=podstawienia,
                )
                dekret_id = wynik.dekret_id
                rozrachunek_id = wynik.rozrachunek_id
                konto_rozrachunkowe = wynik.konto_rozrachunkowe
                if zal_rozliczane:
                    _rozlicz_zaliczki_zakupu(
                        conn,
                        zaliczki=zal_rozliczane,
                        faktura=faktura,
                        faktura_id=faktura_id,
                        dekret_faktury_id=dekret_id,
                        konto_kosztu=podstawienia["koszt"],
                        data_operacji=data_operacji,
                        data_zaksiegowania=data_wystawienia,
                    )
            if kurs is not None:
                _zapisz_kurs_dekretu(
                    conn,
                    dekret_id=dekret_id,
                    kurs=kurs,
                    netto_waluty=_dec(faktura["netto"]),
                    vat_waluty=_dec(faktura["vat"]),
                )
            if korekta_z_oryginalem and kurs is not None:
                # Kurs dekretu oryginału zostaje na korekcie przed zapisem rejestru VAT (migracja 0501): koszt i VAT z tej
                # korekty idą z jednego kursu. Kursu VAT oryginału spółka nie liczy.
                rv_model.zapisz_kurs_korekty(
                    conn,
                    faktura_id,
                    rv_model.KursKorekty(
                        kurs_pit=str(kurs.kurs),
                        tabela_pit=kurs.tabela,
                        kurs_vat=str(kurs.kurs),
                        tabela_vat=kurs.tabela,
                        data_kursu_vat=kurs.data_kursu,
                        netto_pln=netto,
                    ),
                )
            rejestr_vat_id = rv_model.zasilanie_zakup(
                conn,
                faktura_id,
                prawo_do_odliczenia=odliczenie,
                proporcja=proporcja,
                srodek_trwaly=srodek_trwaly,
                podstawa_czesciowego=podstawa_czesciowego,
                kwoty_pln=kwoty_rejestru,
                po_stornie=po_stornie,
            )
    return WynikDekretacjiZakupu(
        faktura_id=faktura_id,
        dokument_id=dokument_id,
        dekret_id=dekret_id,
        rozrachunek_id=rozrachunek_id,
        konto_rozrachunkowe=konto_rozrachunkowe,
        rejestr_vat_id=rejestr_vat_id,
        kurs=kurs,
        # Tor ksiąg handlowych: spółka nie ma danych autoryzujących, więc JPK idzie poza program.
        informacja=rv_model.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=False),
    )


# ---------------------------------------------------------------------
# Kompozycja: wystaw -> KSeF -> zadekretuj -> zasil rejestr VAT
# ---------------------------------------------------------------------


def wycofaj_wiersz_vat_zakupu_i_eksportuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dekret_id: int
) -> tuple[int, list[Path]]:
    """Wycofuje wiersz rejestru VAT zakupu faktury, której dekret `dekret_id` został stornowany.

    Storno dekretu (`ksiegi dekret storno`) zostawia wiersz rejestru, bo JPK za jego okres mógł już pójść. Ten
    krok zdejmuje go osobno, po stornie, i to jest jedyna droga do wycofania (CLI `ksiegi dekret wycofaj-vat`,
    okno i strona). Numer dekretu jest ten sam, który podano przy stornie.

    Odmowy przed zapisem, każda z kodem `ksiegi.wycofanie_vat_*`: dekret nie jest stornowany (albo jest samym
    storno), nie ma dokumentu albo dokument nie wskazuje faktury zakupu, faktura ma czynny dekret, faktura nie ma
    wiersza, okres wiersza jest zamknięty w księgach, oraz to, co zostawia `_odmow_jesli_wiersz_zamkniety`
    (złożony JPK, wysyłka bez wyniku, KPiR, środek trwały, korekta przeznaczenia, pojazd).

    Treść wiersza idzie do dziennika przed usunięciem, a eksport roku wiersza odświeża się tak jak po każdej mutacji
    księgi. Ponowne zadekretowanie po wycofaniu tworzy wiersz od nowa (`zadekretuj_fakture_zakupu`).
    Zwraca id usuniętego wiersza i listę zapisanych plików eksportu."""
    wymagaj_ksiegi_handlowe(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        dekret = conn.execute(
            "SELECT dokument_id, status, storno_do_dekretu_id FROM dekret WHERE id = ?", (dekret_id,)
        ).fetchone()
        if dekret is None:
            raise KsiegiError(f"Nie ma dekretu nr {dekret_id}.", kod="ksiegi.wycofanie_vat_dekret_nieznany")
        dokument_id, status, storno_do_id = dekret[0], dekret[1], dekret[2]
        if status != "stornowany" or storno_do_id is not None:
            raise KsiegiError(
                f"Dekret {dekret_id} nie jest stornowany. Wiersz VAT zostaje, dopóki dekret jest czynny: najpierw "
                f"`ksiegi dekret storno --dekret {dekret_id}`, potem wycofanie. Nic nie zmieniono.",
                kod="ksiegi.wycofanie_vat_bez_storna",
            )
        dokument = dokumenty_model.po_id(conn, dokument_id) if dokument_id is not None else None
        if dokument is None or dokument.encja_typ != "faktura_zakupu" or dokument.encja_id is None:
            raise KsiegiError(
                f"Dekret {dekret_id} nie wskazuje faktury zakupu, więc nie ma wiersza rejestru VAT do wycofania. "
                "Nic nie zmieniono.",
                kod="ksiegi.wycofanie_vat_bez_faktury",
            )
        faktura_id = int(dokument.encja_id)
        if ksiegi_dekretacja.faktura_zakupu_ma_dekret(conn, faktura_id):
            raise KsiegiError(
                f"Faktura zakupu nr {faktura_id} ma czynny dekret, więc jej wiersz VAT zostaje. Najpierw storno "
                "tego dekretu (`ksiegi dekret storno --dekret <id dekretu>`), potem wycofanie. Nic nie zmieniono.",
                kod="ksiegi.wycofanie_vat_dekret_czynny",
            )
        wiersz = conn.execute(
            "SELECT okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
        ).fetchone()
        if wiersz is None:
            raise KsiegiError(
                f"Faktura zakupu nr {faktura_id} nie ma wiersza rejestru VAT zakupu, więc nie ma czego wycofać. "
                "Nic nie zmieniono.",
                kod="ksiegi.wycofanie_vat_bez_wiersza",
            )
        okres = str(wiersz[0])
        if any(miesiac.status == "zamkniety" for miesiac in ksiegi_model.okresy_miesiaca(conn, okres)):
            raise KsiegiError(
                f"Okres {okres} wiersza VAT jest w zamkniętym okresie obrotowym, więc wiersz zostaje. Korekta "
                "idzie poza programem. Nic nie zmieniono.",
                kod="ksiegi.wycofanie_vat_okres_zamkniety",
            )
        wiersz_id = rv_model.wycofaj_zakup(conn, faktura_id)
        if wiersz_id is None:
            raise KsiegiError(
                f"Wiersz rejestru VAT faktury zakupu nr {faktura_id} zniknął w trakcie. Nic nie zmieniono.",
                kod="ksiegi.wycofanie_vat_bez_wiersza",
            )
    return wiersz_id, eksportuj_po_zmianie(cfg, conn, int(okres[:4]))


@dataclass(frozen=True)
class WynikWystawieniaIZadekretowania:
    wystawienie: WynikWystawienia
    #: `None` tylko, gdy zapis po wysyłce padł zanim zbudowano dane (patrz `nie_dokonczono`).
    dane: DaneFaktury | None
    #: `None`, gdy dekret albo PDF nie doszedł do skutku (patrz `nie_dokonczono`).
    sciezka_pdf: Path | None
    #: `None`, gdy dekret nie został zapisany (wycofany razem z resztą zapisu).
    dekret_id: int | None
    rozrachunek_id: int | None
    konto_rozrachunkowe: str | None
    rejestr_vat_id: int | None
    #: Dekrety pomocnicze tej samej faktury: wpłata zaliczki (ZAL) albo rozliczenie zaliczek (ROZ).
    #: Pusto dla FV.
    dekrety_dodatkowe: tuple[int, ...] = ()
    #: Zdanie dla właściciela, gdy faktura jest w KSeF, a zapis po wysyłce padł wyjątkiem. `None`, gdy zapis
    #: się dopełnił. Wtedy nie wolno wysyłać ponownie: numer KSeF jest już zajęty.
    nie_dokonczono: str | None = None


@dataclass(frozen=True)
class _DatyKorekty:
    """Daty dekretów korekty: data operacji (dekret korekty) i data zaksięgowania (dzień wystawienia korekty)."""

    operacji: date
    zaksiegowania: date


def _lata_eksportu_korekty(conn: sqlite3.Connection, *, faktura_id: int, rok: int) -> tuple[int, ...]:
    """Lata, których dotyczy eksport po korekcie sprzedaży: rok wystawienia i lata dat operacji jej dekretów.
    TypKorekty 1 księguje storno i nowy dekret w miesiącu faktury pierwotnej, więc przy przełomie roku plik roku
    faktury zmienia się razem z korektą, a nie tylko plik roku wystawienia."""
    lata = {rok}
    lata.update(
        int(wiersz[0])
        for wiersz in conn.execute(
            "SELECT DISTINCT CAST(substr(d.data_operacji, 1, 4) AS INTEGER) FROM dekret AS d "
            "JOIN dokument AS dok ON dok.id = d.dokument_id "
            "WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ?",
            (faktura_id,),
        )
    )
    return tuple(sorted(lata))


def _data_operacji_korekty(typ_korekty: int, data_operacji_glownego: date, data_wystawienia: date) -> date:
    """Typ 2 ujmuje skutek w miesiącu korekty, a typ 1 w miesiącu operacji faktury pierwotnej (art. 12 ust. 3j CIT)."""
    return data_wystawienia if typ_korekty == 2 else data_operacji_glownego


def _sprawdz_dekret_przed_numerem(
    conn: sqlite3.Connection,
    *,
    seria: Seria,
    dane: DaneFaktury,
    termin: date | None,
    konta: Mapping[str, str] | None,
    korekta: _DatyKorekty | None = None,
    schemat_wplaty: str = "zaliczka_wplata",
) -> None:
    """Dekret faktury spółki sprawdzony PRZED rezerwacją numeru i wysyłką (reguła 8).

    Lustro `_zadekretuj_fakture`: te same schematy, kwoty, daty i NIP-y, ale bez zapisu. Odmowy, które
    dziennik zgłosi przy zapisie, pojawiają się tu wcześniej: okres (`wymagaj_okres_otwarty`), osoba
    odpowiedzialna na dzień zaksięgowania, konta schematu czynne w dniu operacji, termin rozrachunku
    nie wcześniejszy niż sprzedaż. Brak konta albo NIP-u odmawia `zbuduj_pozycje` (czysta).

    `korekta` niesie daty dekretu korekty (operacji i zaksięgowania); bez niego daty bierze się z faktury."""
    netto_zaliczek = sum((z.zaliczka.netto for z in dane.rozliczone_zaliczki), Decimal("0.00"))
    kwoty_dokumentu = KwotyDokumentu(
        netto=dane.netto, vat=dane.vat, brutto=dane.brutto, vat_panstwa=dane.vat_panstwa
    )
    data_sprzedazy = dane.data_sprzedazy if korekta is None else korekta.operacji
    data_zaksiegowania = (
        max(dane.data_sprzedazy, dane.data_wystawienia) if korekta is None else korekta.zaksiegowania
    )
    if seria in ("FV", "ROZ"):
        _wymagaj_termin_nie_przed_sprzedaza(termin, data_sprzedazy)
    # (schemat, kwoty, data operacji, data zaksięgowania, NIP przekazywany do dekretu)
    kroki: list[tuple[str, KwotyDokumentu, date, date, str | None]]
    if seria == "FV":
        kroki = [
            ("sprzedaz_krajowa", kwoty_dokumentu, data_sprzedazy, data_zaksiegowania, dane.nabywca.nip)
        ]
    elif seria == "ZAL" and dane.zaliczka is not None:
        data_zaplaty = dane.zaliczka.data_otrzymania if korekta is None else korekta.operacji
        data_zaksiegowania_zal = max(data_zaplaty, dane.data_wystawienia)
        kroki = [("zaliczka_faktura", kwoty_dokumentu, data_zaplaty, data_zaksiegowania_zal, None)]
        if korekta is None:
            # Wpłatę zaliczki księguje tylko wystawienie; korekta jej nie rusza (patrz koryguj_zadekretuj_i_zasil_rejestr).
            kroki.insert(0, (schemat_wplaty, kwoty_dokumentu, data_zaplaty, data_zaksiegowania_zal, None))
    elif seria == "ROZ" and termin is not None:
        kroki = [
            (
                "sprzedaz_krajowa",
                KwotyDokumentu(netto=dane.netto + netto_zaliczek, vat=dane.vat, brutto=dane.brutto + netto_zaliczek),
                data_sprzedazy,
                data_zaksiegowania,
                dane.nabywca.nip,
            ),
            (
                "rozliczenie_zaliczki",
                KwotyDokumentu(netto=netto_zaliczek, vat=Decimal("0.00"), brutto=netto_zaliczek),
                data_sprzedazy,
                data_zaksiegowania,
                dane.nabywca.nip,
            ),
        ]
    else:
        # Brak zaliczki albo terminu ROZ to odmowy `_zadekretuj_fakture`, które padną w tej samej kolejności.
        return
    for schemat, kwoty, data_operacji, data_zaksiegowania_kroku, nip in kroki:
        ksiegi_model.wymagaj_okres_otwarty(conn, data_operacji)
        ksiegi_osoba.wymagaj_obowiazujacej(conn, data_zaksiegowania_kroku)
        wzor_kroku = ksiegi_dekretacja.schemat(schemat)
        # Zakładanie konta kontrahenta odmawia PRZED numerem: to samo konto, które założy `zadekretuj`.
        for wiersz in wzor_kroku.wiersze:
            if wiersz.analityka_nip and wiersz.konto is not None and (nip or "").strip():
                ksiegi_rozrachunki.sprawdz_konto_rozrachunkowe(
                    conn,
                    nip=str(nip),
                    konto_syntetyczne=(konta or {}).get(wiersz.rola, wiersz.konto),
                )
        for pozycja in ksiegi_dekretacja.zbuduj_pozycje(
            wzor_kroku, kwoty, konta=konta, nip=nip
        ):
            _wymagaj_konto_schematu(conn, pozycja.konto_numer, data_operacji)


def _wymagaj_konto_schematu(conn: sqlite3.Connection, numer: str, dzien: date) -> None:
    """Konto, na które wejdzie zapis, czynne w dniu operacji.

    Konto analityczne (`200.<NIP>`) zakłada dekretacja dopiero przy zapisie, pod syntetycznym kontem,
    więc przed numerem sprawdza się konto syntetyczne, z którego powstaje."""
    ksiegi_plan_kont.wymagaj_konto_czynne(conn, numer.split(".", 1)[0], dzien)


def sprawdz_walute_ksiegowa(waluta: str) -> None:
    """Księgi handlowe księgują kwoty jak złote, więc faktura w walucie obcej nie ma dekretu.

    `BladFormularzaFakturyError`, nie `FakturyError`: okno i strona pokazują ją przy polu
    „waluta”, a CLI drukuje ją jak pozostałe odmowy formularza. Wołane przed rezerwacją numeru
    i wysyłką, w domenie i w adapterze."""
    if waluta != "PLN":
        raise BladFormularzaFakturyError(
            "waluta",
            "faktura w walucie obcej nie jest jeszcze obsługiwana na księgach handlowych "
            "(spółka): dekret nie przelicza kwot na złote. Nic nie zostało wysłane.",
        )


def _zadekretuj_fakture(
    conn: sqlite3.Connection,
    *,
    seria: Seria,
    dane: DaneFaktury,
    dokument_id: int,
    termin: date | None,
    konta: Mapping[str, str] | None,
    korekta: _DatyKorekty | None = None,
    schemat_wplaty: str = "zaliczka_wplata",
) -> tuple[ksiegi_dekretacja.WynikDekretacji, tuple[int, ...]]:
    """Dekret faktury spółki i jego dekrety pomocnicze, wszystko w tej samej transakcji.

    FV: sprzedaż krajowa (netto, VAT, brutto z faktury).

    ZAL: wpłata zaliczki na rachunek (bez dokumentu, bo wpłata to zdarzenie kasowe; korekta jej nie zapisuje), a na
    dokumencie faktury VAT należny od zaliczki. Data operacji obu to dzień otrzymania zapłaty
    (art. 19a ust. 8 ustawy o VAT). Kwoty z `DaneZaliczki`, ten sam wzór co w XML i rejestrze.

    ROZ: sprzedaż na kwotę pozostałą z faktury, powiększoną o netto zaliczek, plus
    rozliczenie zaliczek. Dzięki powiększeniu rozrachunek po rozliczeniu wynosi dokładnie
    kwotę do zapłaty z faktury, a VAT należny jest tylko od dołącza, zgodnie z XML. Rozliczenie
    zdejmuje konto zaliczek (201) i rozrachunek odbiorcy.
    """
    numer = dane.numer
    kwoty = KwotyDokumentu(
        netto=dane.netto, vat=dane.vat, brutto=dane.brutto, vat_panstwa=dane.vat_panstwa
    )
    # Korekta (`korekta`) niesie datę operacji i datę zaksięgowania swoich dekretów; bez niej daty bierze się z faktury,
    # jak przy wystawieniu.
    data_sprzedazy = dane.data_sprzedazy if korekta is None else korekta.operacji
    data_zaksiegowania = (
        max(dane.data_sprzedazy, dane.data_wystawienia) if korekta is None else korekta.zaksiegowania
    )
    if seria == "FV":
        dekret = ksiegi_dekretacja.zadekretuj(
            conn,
            wzor=ksiegi_dekretacja.schemat("sprzedaz_krajowa"),
            kwoty=kwoty,
            data_operacji=data_sprzedazy,
            data_zaksiegowania=data_zaksiegowania,
            opis=f"Faktura {numer}",
            nip=dane.nabywca.nip,
            nazwa_kontrahenta=dane.nabywca.nazwa,
            dokument_id=dokument_id,
            termin=termin,
            konta=konta,
        )
        return dekret, ()
    if seria == "ZAL":
        zaliczka = dane.zaliczka
        if zaliczka is None:
            raise KsiegiError(
                f"Faktura ZAL {numer} nie niesie kwoty zaliczki, więc nie ma czego zadekretować.",
                kod="ksiegi.dokument_niespojny",
            )
        data_zaplaty = zaliczka.data_otrzymania if korekta is None else korekta.operacji
        data_zaksiegowania_zal = max(data_zaplaty, dane.data_wystawienia)
        # Korekta (`korekta`) nie zapisuje wpłaty: ta zostaje tak, jak ją zaksięgowano przy wystawieniu.
        wplaty_ids: tuple[int, ...] = ()
        if korekta is None:
            wplata = ksiegi_dekretacja.zadekretuj(
                conn,
                wzor=ksiegi_dekretacja.schemat(schemat_wplaty),
                kwoty=kwoty,
                data_operacji=data_zaplaty,
                data_zaksiegowania=data_zaksiegowania_zal,
                opis=f"Wpłata zaliczki na fakturę {numer}",
                dokument_id=None,
                konta=konta,
            )
            wplaty_ids = (wplata.dekret_id,)
        dekret = ksiegi_dekretacja.zadekretuj(
            conn,
            wzor=ksiegi_dekretacja.schemat("zaliczka_faktura"),
            kwoty=kwoty,
            data_operacji=data_zaplaty,
            data_zaksiegowania=data_zaksiegowania_zal,
            opis=f"Faktura zaliczkowa {numer}",
            dokument_id=dokument_id,
            konta=konta,
        )
        return dekret, wplaty_ids
    if seria != "ROZ":
        raise KsiegiError(
            f"Seria {seria} nie ma dekretu w księgach spółki.", kod="ksiegi.dokument_niespojny"
        )
    if termin is None:
        raise KsiegiError(
            "Faktura ROZ otwiera rozrachunek z odbiorcą, a terminu płatności nie podano.",
            kod="ksiegi.termin_niewskazany",
        )
    netto_zaliczek = sum(
        (z.zaliczka.netto for z in dane.rozliczone_zaliczki), Decimal("0.00")
    )
    dekret = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("sprzedaz_krajowa"),
        kwoty=KwotyDokumentu(
            netto=dane.netto + netto_zaliczek,
            vat=dane.vat,
            brutto=dane.brutto + netto_zaliczek,
        ),
        data_operacji=data_sprzedazy,
        data_zaksiegowania=data_zaksiegowania,
        opis=f"Faktura {numer}",
        nip=dane.nabywca.nip,
        nazwa_kontrahenta=dane.nabywca.nazwa,
        dokument_id=dokument_id,
        termin=termin,
        konta=konta,
    )
    if netto_zaliczek == 0:
        # Zaliczka do 0,00 nie ma czego rozliczyć: dekret rozliczenia byłby pusty, a rozrachunku nie ma do zdjęcia.
        return dekret, ()
    rozliczenie = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("rozliczenie_zaliczki"),
        kwoty=KwotyDokumentu(
            netto=netto_zaliczek, vat=Decimal("0.00"), brutto=netto_zaliczek
        ),
        data_operacji=data_sprzedazy,
        data_zaksiegowania=data_zaksiegowania,
        opis=f"Rozliczenie zaliczek w fakturze {numer}",
        nip=dane.nabywca.nip,
        nazwa_kontrahenta=dane.nabywca.nazwa,
        dokument_id=None,
        konta=konta,
    )
    if dekret.rozrachunek_id is None or rozliczenie.zapis_rozrachunkowy_id is None:
        raise KsiegiError(
            f"Rozliczenie faktury ROZ {numer} nie znalazło rozrachunku do zdjęcia.",
            kod="ksiegi.dokument_niespojny",
        )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=dekret.rozrachunek_id,
        zapis_id=rozliczenie.zapis_rozrachunkowy_id,
        kwota=netto_zaliczek,
    )
    return dekret, (rozliczenie.dekret_id,)


def _sprawdz_nowy_okres_zastepczej(conn: sqlite3.Connection, odrzucona_id: int, data_sprzedazy: date) -> None:
    """Zmiana daty sprzedaży zastępczej przenosi dekret do okresu `data_sprzedazy`: ten okres musi być otwarty,
    a JPK_V7M za jego miesiąc jeszcze niewysłany. Sprawdzane PRZED numerem, bo dekret powstaje już po wysyłce."""
    data_odrzuconej = conn.execute(
        "SELECT data_sprzedazy FROM faktura_sprzedazy WHERE id = ?", (odrzucona_id,)
    ).fetchone()[0]
    if str(data_odrzuconej) == data_sprzedazy.isoformat():
        return
    ksiegi_model.wymagaj_okres_otwarty(conn, data_sprzedazy)
    miesiac = f"{data_sprzedazy:%Y-%m}"
    if rv_model.okres_zamkniety_jpk(conn, miesiac):
        raise KsiegiError(
            f"JPK za {miesiac} jest złożony albo wysłany bez znanego wyniku, a zastępcza z datą sprzedaży w tym okresie zmieniłaby ten plik. "
            "Program nie koryguje złożonego JPK.",
            kod="ksiegi.zastepcza_po_wyslanym_jpk",
        )


def _sprawdz_zdjecie_ujecia_odrzuconej(conn: sqlite3.Connection, odrzucona_id: int) -> None:
    """Odmowa PRZED rezerwacją numeru zastępczej dla odrzuconej i całego łańcucha jej poprzedników
    (`faktury_wystaw.lancuch_odrzuconych`): każdy z nich ma mieć ujęcie, którego nie wolno odkładać."""
    for id_odrzuconej in faktury_wystaw.lancuch_odrzuconych(conn, odrzucona_id):
        _sprawdz_zdjecie_ujecia_jednej(conn, id_odrzuconej)


def _sprawdz_zdjecie_ujecia_jednej(conn: sqlite3.Connection, odrzucona_id: int) -> None:
    """Odmowa PRZED rezerwacją numeru zastępczej: zdjęcia ujęcia odrzuconej nie wolno odkładać
    na czas po wysyłce do KSeF, bo wtedy odmowa nie ma czym się zakończyć. Te same warunki co
    storno w korekcie: otwarty okres dekretu, rozrachunek nierozliczony, brak dekretu
    pomocniczego (ZAL/ROZ, którego program nie zdejmuje) i JPK_V7M za okres wiersza rejestru
    jeszcze niewysłany."""
    dokument_id = _dowod_faktury(conn, encja_typ="faktura_sprzedazy", encja_id=odrzucona_id)
    glowny = ksiegi_dekretacja.dekret_dokumentu(conn, dokument_id)
    if glowny is not None:
        numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (odrzucona_id,)).fetchone()[0]
        for rola in _ROLA_POMOCNICZA.values():
            if ksiegi_dekretacja.pomocniczy_czynny(conn, faktura_id=odrzucona_id, rola=rola) is not None:
                raise KsiegiError(
                    f"Faktura {numer} ma czynny dekret pomocniczy (rola {rola!r}). Program zdejmuje "
                    "tylko dekret główny, więc zastępczej nie wystawiam. Uzgodnij z biurem sposób ujęcia.",
                    kod="ksiegi.zastepcza_z_dekretem_pomocniczym",
                )
        _wymagaj_nierozliczonego_rozrachunku(
            conn,
            numer=numer,
            dekret_glowny_id=int(glowny["id"]),
            dekret_pomocniczy_id=None,
            czynnosc="zastępcza",
            kod="ksiegi.zastepcza_rozliczona",
        )
        dzien = date.fromisoformat(str(glowny["data_operacji"]))
        try:
            ksiegi_model.wymagaj_okres_otwarty(conn, dzien)
        except KsiegiError as zamkniety:
            raise KsiegiError(
                f"Faktura {numer} odrzucona przez KSeF jest ujęta w okresie zamkniętym (dzień {dzien.isoformat()}). "
                "Zdjęcie jej ujęcia wymagałoby storna w tym okresie, a program tego nie robi. "
                "CO ZROBIĆ: uzgodnij z biurem sposób ujęcia, zanim wystawisz zastępczą.",
                kod="ksiegi.zastepcza_w_zamknietym_okresie",
            ) from zamkniety
    _sprawdz_jpk_wiersza_odrzuconej(conn, odrzucona_id, kod="ksiegi.zastepcza_po_wyslanym_jpk")


def _sprawdz_jpk_wiersza_odrzuconej(conn: sqlite3.Connection, odrzucona_id: int, *, kod: str) -> None:
    """Wiersz rejestru VAT odrzuconej nie zejdzie, gdy JPK za jego okres (albo za późniejszy, który go niesie)
    jest złożony albo wysłany bez wyniku. Ta sama reguła co w `uslugi.faktury` (JDG), dla zastępczej i dosyłki."""
    okres = rv_model.okres_wiersza_zamkniety_jpk(conn, odrzucona_id)
    if okres is not None:
        raise KsiegiError(
            f"JPK obejmujący {okres} (albo późniejszy okres, który go niesie) jest złożony albo wysłany bez "
            "znanego wyniku, a zdjęcie ujęcia odrzuconej faktury zmieniłoby ten okres. Program nie koryguje "
            "złożonego JPK.",
            kod=kod,
        )


def _zdejmij_ujecie_odrzuconej(
    conn: sqlite3.Connection, odrzucona_id: int, *, numer_zastepczej: str
) -> None:
    """Zdejmuje ujęcie odrzuconej i całego łańcucha jej poprzedników. Każdy poprzednik zdejmowany
    jest z numerem faktury, która go zastąpiła (odrzucona przez KSeF, zastępcza odrzucona online)."""
    zastepujacy = numer_zastepczej
    for id_odrzuconej in faktury_wystaw.lancuch_odrzuconych(conn, odrzucona_id):
        numer = conn.execute(
            "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (id_odrzuconej,)
        ).fetchone()[0]
        _zdejmij_ujecie_jednej(conn, id_odrzuconej, numer_zastepczej=zastepujacy)
        zastepujacy = numer


def _zdejmij_ujecie_jednej(
    conn: sqlite3.Connection, odrzucona_id: int, *, numer_zastepczej: str | None
) -> None:
    """Storno czerwone dekretu odrzuconej (w okresie jej operacji, z domknięciem rozrachunku)
    i usunięcie jej wiersza rejestru VAT. Wołane w tej samej transakcji co dekret zastępczej,
    po odmowie `_sprawdz_zdjecie_ujecia_odrzuconej`. Odrzucona online nie ma dekretu ani wiersza:
    wtedy nic się nie dzieje."""
    _sprawdz_jpk_wiersza_odrzuconej(conn, odrzucona_id, kod="ksiegi.zastepcza_po_wyslanym_jpk")
    dokument_id = _dowod_faktury(conn, encja_typ="faktura_sprzedazy", encja_id=odrzucona_id)
    glowny = ksiegi_dekretacja.dekret_dokumentu(conn, dokument_id)
    if glowny is not None:
        numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (odrzucona_id,)).fetchone()[0]
        ksiegi_dekretacja.stornuj_dokument(
            conn,
            dokument_id=dokument_id,
            data_zaksiegowania=date.fromisoformat(str(glowny["data_zaksiegowania"])),
            opis=(
                f"Storno {numer} (odrzucona przez KSeF, zastąpiona {numer_zastepczej})"
                if numer_zastepczej is not None
                else f"Storno {numer} (odrzucona przez KSeF przy dosyłce)"
            ),
        )
    rv_model.wycofaj_sprzedaz(conn, odrzucona_id)


def _zdejmij_ujecie_zastepowanej(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Faktura `faktura_id` jest zastępczą: zdejmuje ujęcie faktury, którą zastępuje, i całego jej
    łańcucha. Najpierw odmowa (zamknięty okres, wysłany JPK, rozliczony rozrachunek), potem storno.
    Wołane przed dekretem zastępczej, więc jej dekret nie powstaje obok ujęcia poprzednika. Brak
    wskazania (zwykła faktura) nic nie robi."""
    wiersz = conn.execute(
        "SELECT zastepuje_fakture_id, numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz[0] is None:
        return
    _sprawdz_zdjecie_ujecia_odrzuconej(conn, int(wiersz[0]))
    _zdejmij_ujecie_odrzuconej(conn, int(wiersz[0]), numer_zastepczej=str(wiersz[1]))


def wycofaj_ujecie_odrzuconej_dosylki(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Storno dekretów faktury offline odrzuconej przy dosyłce i usunięcie jej wiersza rejestru VAT.
    Pomocniczy (ZAL, ROZ) idzie PRZED głównym: storno pomocniczego ROZ zdejmuje rozliczenie rozrachunku, a storno
    głównego odmawia przy rozrachunku rozliczonym w całości. Odmowy (wysłany JPK_V7M, rozrachunek rozliczony
    wpłatą) padają przed pierwszym zapisem. Wołane w osobnej transakcji po zapisie odrzucenia (`ksef.dosylka`),
    więc cała operacja wychodzi w całości albo wcale."""
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    _sprawdz_jpk_wiersza_odrzuconej(conn, faktura_id, kod="ksiegi.odrzucona_po_wyslanym_jpk")
    dokument_id = _dowod_faktury(conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id)
    glowny = ksiegi_dekretacja.dekret_dokumentu(conn, dokument_id)
    pomocnicze: list[int] = []
    for rola in _ROLA_POMOCNICZA.values():
        dekret_id = ksiegi_dekretacja.pomocniczy_czynny(conn, faktura_id=faktura_id, rola=rola)
        if dekret_id is not None:
            pomocnicze.append(dekret_id)
    if glowny is not None:
        rozliczenie_zaliczek = ksiegi_dekretacja.pomocniczy_czynny(
            conn, faktura_id=faktura_id, rola=_ROLA_POMOCNICZA["ROZ"]
        )
        _wymagaj_nierozliczonego_rozrachunku(
            conn,
            numer=numer,
            dekret_glowny_id=int(glowny["id"]),
            dekret_pomocniczy_id=rozliczenie_zaliczek,
            czynnosc="zdjęcie ujęcia odrzuconej",
            kod="ksiegi.odrzucona_rozliczona",
        )
    for dekret_id in pomocnicze:
        data_dekretu = conn.execute("SELECT data_zaksiegowania FROM dekret WHERE id = ?", (dekret_id,)).fetchone()[0]
        ksiegi_dekretacja.stornuj_dekret(
            conn,
            dekret_id=dekret_id,
            data_zaksiegowania=date.fromisoformat(str(data_dekretu)),
            opis=f"Storno dekretu pomocniczego {numer} (odrzucona przez KSeF przy dosyłce)",
        )
    _zdejmij_ujecie_jednej(conn, faktura_id, numer_zastepczej=None)


def wystaw_zadekretuj_i_zasil_rejestr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zbuduj_dane: Callable[[str], DaneFaktury],
    *,
    kontekst: Kontekst,
    rok: int,
    nabywca_nip: str,
    termin: date | None,
    tryb: TrybWystawienia = "online",
    offline_przypadek: OfflinePrzypadek | None = None,
    srodowisko: str | None = None,
    zastepuje_fakture_id: int | None = None,
    potwierdzono_zmiane_daty: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
    konta: Mapping[str, str] | None = None,
    schemat_wplaty: str = "zaliczka_wplata",
    http: httpx.Client | None = None,
    seria: Seria = "FV",
    zaliczki_ids: tuple[int, ...] = (),
    zbycie_srodka_trwalego: bool = False,
) -> WynikWystawieniaIZadekretowania:
    """Wystawienie faktury, wysyłka (albo tryb offline24), zapis PDF,
    DEKRET w dzienniku księgowań, rozrachunek z odbiorcą, zasilenie
    rejestru VAT sprzedaży — jedna kompozycja, jedno wywołanie.

    Lustro `uslugi.faktury.wystaw_i_zaksieguj` z jedną podmianą: zamiast
    wpisu KPiR powstaje dekret. Różnice, których lustro celowo NIE
    powtarza:

    * `potwierdzono_9a` NIE JEST tu argumentem. Art. 9a ust. 3 ustawy o
      PIT dotyczy osoby fizycznej świadczącej usługi na rzecz byłego
      pracodawcy — spółka nie ma pracodawcy i pojęcie nie ma desygnatu.
      `faktury.wystaw` dostaje `potwierdzono_9a=False`, a blokada i tak
      nie zadziała, bo `cfg.nip_pracodawcow` spółki jest pusty (gałąź
      `sp_zoo` szablonu `config.toml` tej sekcji nie ma).
    * Nie ma odpowiednika odmowy `faktury.w_zamknietym_miesiacu` z KPiR. Księgi
      rachunkowe odmawiają księgowania w ZAMKNIĘTYM OKRESIE
      (`ksiegi.okres_zamkniety`), a nie w zamkniętym miesiącu, i mówią
      to własnym komunikatem — tłumaczenie go na wyjątek KPiR
      zaciemniałoby, która księga odmówiła.

    `eksportuj_po_zmianie` na końcu jest natomiast BEZ podmiany: od
    ta funkcja rozgałęzia się po `prowadzi_ksiegi_handlowe`
    (`uslugi/eksport.py`) i dla spółki zapisuje dziennik księgowań oraz
    zestawienie obrotów i sald zamiast czterech plików toru KPiR. Do
    stało tu zdanie, że wołać jej nie wolno, bo wiedziała
    tylko o KPiR — po było nieprawdą, a `dane/eksport/` spółki
    zostawał pusty po `faktury wystaw`."""
    wymagaj_ksiegi_handlowe(cfg)
    sprawdz_walute_ksiegowa(zbuduj_dane("PROBA").waluta)
    # Termin rozrachunku ROZ jest wymagany PRZED numerem i wysyłką (reguła 8).
    wymagaj_terminu_roz(seria, termin)
    # Szata graficzna PDF czytana PRZED wysyłką do KSeF: zły wpis [faktura]
    # w config.toml ma odmówić, zanim faktura trafi do rejestru krajowego,
    # a nie zostawić jej tam bez wizualizacji.
    marka = wizualizacja.marka_z_konfiguracji(cfg)
    with operacja(conn, kontekst):
        # Wznowienie przerwanego szkicu bez flagi idzie po jego zapisanym wskazaniu, tak jak w `faktury.wystaw`.
        zastepuje_fakture_id = faktury_wystaw.zastepowana_wystawienia(
            conn, rok, seria, zastepuje_fakture_id, zbuduj_dane(f"{seria}/{rok}/0").nabywca
        )
        if zastepuje_fakture_id is not None:
            _sprawdz_zdjecie_ujecia_odrzuconej(conn, zastepuje_fakture_id)
            if potwierdzono_zmiane_daty:
                _sprawdz_nowy_okres_zastepczej(conn, zastepuje_fakture_id, zbuduj_dane("PROBA").data_sprzedazy)
        # Dekret i zamknięty okres sprawdzone PRZED numerem i wysyłką: odmowa po KSeF cofałaby zapis.
        # Po kontroli zastępczej, bo jej odmowa mówi więcej: co zrobić z ujęciem odrzuconej faktury.
        _sprawdz_dekret_przed_numerem(
            conn,
            seria=seria,
            dane=zbuduj_dane(f"{seria}/{rok}/0"),
            termin=termin,
            konta=konta,
            schemat_wplaty=schemat_wplaty,
        )
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane,
            rok=rok,
            nabywca_nip=nabywca_nip,
            tryb=tryb,
            offline_przypadek=offline_przypadek,
            srodowisko=srodowisko,
            potwierdzono_9a=False,
            zastepuje_fakture_id=zastepuje_fakture_id,
            potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
            seria=seria,
            gtu=gtu,
            tp=tp,
            zaliczki_ids=zaliczki_ids,
            zbycie_srodka_trwalego=zbycie_srodka_trwalego,
            http=http,
        )

        dane: DaneFaktury | None = None
        try:
            # Drugie wywołanie `zbuduj_dane` i doklejenie rachunku — z tego
            # samego powodu, co w `uslugi.faktury.wystaw_i_zaksieguj`:
            # `wystaw` rozstrzyga rachunek własny dopiero po stronie bazy,
            # a wołający nie ma jak go wpisać z góry. Bez tego PDF pokazywałby
            # pustą linijkę mimo zapisanego wiersza i mimo XML-a w KSeF.
            dane = replace(
                zbuduj_dane(wynik.numer),
                rachunek_iban=wynik.rachunek_iban,
                rachunek_bank=wynik.rachunek_bank,
                metoda_kasowa=wynik.metoda_kasowa,
            )
            srodowisko_pdf = srodowisko or cfg.ksef_srodowisko_domyslne
            # Ten sam certyfikat i ta sama odmowa co w torze JDG (`uslugi.faktury.wystaw_i_zaksieguj`):
            # faktura offline bez numeru KSeF i bez KOD II nie dostaje PDF-u, bo KOD II nie ma czym się podpisać.
            kod_ii = uslugi_faktury.certyfikat_kod_ii_przy_wystawieniu(
                cfg, srodowisko_pdf, offline=tryb == "offline"
            )
            sciezka_pdf = wynik.sciezka_xml.with_suffix(".pdf")
            bez_pdf = wizualizacja.pdf_bez_kodu_ii(
                offline=tryb == "offline", nr_ksef=wynik.nr_ksef, kod_ii=kod_ii
            )

            # Ścieżka PDF, dekret i rejestr VAT w JEDNEJ transakcji — z tego
            # samego powodu, dla którego zrobiła to dla KPiR:
            # awaria po dekrecie zostawiłaby fakturę zaksięgowaną w księgach i
            # poza rejestrem VAT, czyli deklarację niezgodną z księgą, bez
            # żadnego sygnału, że tak się stało.
            with transakcja(conn):
                core_dziennik.zapisz_probe(
                    conn,
                    operacja="faktura_dekretacja",
                    encja="faktura_sprzedazy",
                    dane_przed={
                        "faktura_id": wynik.faktura_id,
                        "numer": wynik.numer,
                        "nr_ksef": wynik.nr_ksef,
                        "status_ksef": wynik.status,
                    },
                    encja_id=wynik.faktura_id,
                )
                conn.execute(
                    "UPDATE faktura_sprzedazy SET sciezka_pdf = ? WHERE id = ?",
                    (None if bez_pdf else str(sciezka_pdf), wynik.faktura_id),
                )
                dokument_id = _dowod_faktury(
                    conn, encja_typ="faktura_sprzedazy", encja_id=wynik.faktura_id
                )
                if zastepuje_fakture_id is not None:
                    _zdejmij_ujecie_odrzuconej(
                        conn, zastepuje_fakture_id, numer_zastepczej=wynik.numer
                    )
                dekret, dekrety_dodatkowe = _zadekretuj_fakture(
                    conn,
                    seria=seria,
                    dane=dane,
                    dokument_id=dokument_id,
                    termin=termin,
                    konta=konta,
                    schemat_wplaty=schemat_wplaty,
                )
                _zapisz_pomocnicze(
                    conn,
                    seria=seria,
                    faktura_id=wynik.faktura_id,
                    dekrety_dodatkowe=dekrety_dodatkowe,
                )
                rejestr_vat_id = rv_model.zasilanie_sprzedaz(
                    conn, wynik.faktura_id, gtu=gtu, tp=tp
                )
            # Zapis jest zatwierdzony: błąd PDF albo eksportu nie cofa dekretu ani rejestru VAT.
            # Wraca w `nie_dokonczono`, a zapisane pola zostają.
            niedokonczone: list[str] = []
            sciezka_wynik: Path | None = None if bez_pdf else sciezka_pdf
            if not bez_pdf:
                try:
                    wizualizacja.generuj_pdf(
                        dane,
                        wynik.sciezka_xml.read_bytes(),
                        srodowisko=srodowisko_pdf,
                        nr_ksef=wynik.nr_ksef,
                        sciezka_wyjsciowa=sciezka_pdf,
                        marka=marka,
                        offline=tryb == "offline",
                        kod_ii=kod_ii,
                    )
                except Exception as blad_pdf:
                    sciezka_wynik = None
                    niedokonczone.append(
                        uslugi_faktury.nie_dokonczono_po_wysylce(
                            conn,
                            faktura_id=wynik.faktura_id,
                            numer=wynik.numer,
                            nr_ksef=wynik.nr_ksef,
                            slad="faktura_dekretacja",
                            blad=blad_pdf,
                            polecenie=polecenie_dokonczenia(wynik.faktura_id),
                        )
                    )

            try:
                eksportuj_po_zmianie(cfg, conn, rok)
            except Exception as blad_eksportu:
                niedokonczone.append(
                    uslugi_faktury.nie_dokonczono_po_wysylce(
                        conn,
                        faktura_id=wynik.faktura_id,
                        numer=wynik.numer,
                        nr_ksef=wynik.nr_ksef,
                        slad="faktura_dekretacja",
                        blad=blad_eksportu,
                        polecenie=polecenie_dokonczenia(wynik.faktura_id),
                    )
                )

            return WynikWystawieniaIZadekretowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=sciezka_wynik,
                dekret_id=dekret.dekret_id,
                rozrachunek_id=dekret.rozrachunek_id,
                konto_rozrachunkowe=dekret.konto_rozrachunkowe,
                rejestr_vat_id=rejestr_vat_id,
                dekrety_dodatkowe=dekrety_dodatkowe,
                nie_dokonczono="\n\n".join(niedokonczone) or None,
            )
        except Exception as blad:
            # Faktura jest już w KSeF (`wynik`): każdy błąd po wysyłce wraca wynikiem z numerem, nie wyjątkiem.
            return WynikWystawieniaIZadekretowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=None,
                dekret_id=None,
                rozrachunek_id=None,
                konto_rozrachunkowe=None,
                rejestr_vat_id=None,
                nie_dokonczono=uslugi_faktury.nie_dokonczono_po_wysylce(
                    conn,
                    faktura_id=wynik.faktura_id,
                    numer=wynik.numer,
                    nr_ksef=wynik.nr_ksef,
                    slad="faktura_dekretacja",
                    blad=blad,
                    polecenie=polecenie_dokonczenia(wynik.faktura_id),
                ),
            )


# ---------------------------------------------------------------------
# Domknięcie rozrachunku po dopasowaniu bankowym
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class DomkniecieRozrachunku:
    """Jedna pozycja wyciągu zamieniona na dekret wpłaty i rozliczenie."""

    pozycja_id: int
    faktura_id: int
    rozrachunek_id: int
    dekret_id: int
    rozliczenie_id: int
    kwota: Decimal


@dataclass(frozen=True)
class PominietaPozycja:
    """Pozycja, której automat nie tknął — z powodem, nie po cichu."""

    pozycja_id: int
    powod: str


@dataclass(frozen=True)
class WynikDomkniecia:
    domkniete: tuple[DomkniecieRozrachunku, ...]
    pominiete: tuple[PominietaPozycja, ...]


#: Rola dekretu pomocniczego, który niesie faktura ZAL (wpłata) albo ROZ (rozliczenie).
_ROLA_POMOCNICZA: dict[str, ksiegi_dekretacja.RolaPomocnicza] = {
    "ZAL": "wplata_zaliczki",
    "ROZ": "rozliczenie_zaliczek",
}


def _zapisz_pomocnicze(
    conn: sqlite3.Connection,
    *,
    seria: Seria,
    faktura_id: int,
    dekrety_dodatkowe: tuple[int, ...],
) -> None:
    """Wiąże dekret wpłaty zaliczki (ZAL) albo rozliczenia (ROZ) z fakturą, w tej samej
    transakcji co dekret. Bez tego wiązania korekta nie znajdzie tych dekretów do storna."""
    if not dekrety_dodatkowe:
        return
    rola = _ROLA_POMOCNICZA[seria]
    for dekret_id in dekrety_dodatkowe:
        ksiegi_dekretacja.zapisz_pomocniczy(
            conn, dekret_id=dekret_id, faktura_id=faktura_id, rola=rola
        )


#: Slad dziennika po zapisie korekty w spółce; ten sam co w torze KPiR (`uslugi.faktury.koryguj_i_zaksieguj`).
_SLAD_KOREKTY_SPOLKI = "faktura_korygujaca_zaksiegowanie"


@dataclass(frozen=True)
class _PrzedZapisemKorekty:
    """Co sprawdzono przed zapisem korekty w księgach spółki i co z tego wynika dla storna."""

    dokument_korygowanej: int
    #: Pomocniczy dekret (ZAL albo ROZ) faktury korygowanej, który storno zdejmuje przed głównym.
    pomocniczy_id: int | None
    #: Korekta do 0,00: storno zwraca cały dokument, więc nowego dekretu nie ma.
    zerowa: bool
    #: Data operacji dekretu faktury pierwotnej, czynnego przed korektą.
    data_operacji_glownego: date


@dataclass(frozen=True)
class _ZaksiegowanieKorekty:
    dekret: ksiegi_dekretacja.WynikDekretacji | None
    dekrety_dodatkowe: tuple[int, ...]
    rejestr_vat_id: int


def _sprawdz_korekte_przed_zapisem(
    conn: sqlite3.Connection,
    *,
    seria: Seria,
    numer_korygowanej: str,
    korygowana_id: int,
    korygowana: DaneFaktury,
    dane: DaneFaktury,
    lp_zmienione: tuple[int, ...],
    termin_platnosci: date | None,
    data_wystawienia: date,
    typ_korekty: int,
    konta: Mapping[str, str] | None,
) -> _PrzedZapisemKorekty:
    """Odmowy zapisu korekty w księgach spółki. Wołane PRZED rezerwacją numeru i wysyłką (reguła 8); przy dokończeniu
    po wysyłce wynik tej funkcji decyduje, czy dekret w ogóle wejdzie, a odmowa wraca wynikiem.

    `dane` to korekta w stanie, który pójdzie do księgi: próbny z `zbuduj_dane` przy wystawieniu, a z XML przy dokończeniu.
    """
    # FV i ROZ otwierają rozrachunek na nowo, więc termin jest potrzebny przed numerem.
    if seria != "ZAL" and termin_platnosci is None:
        raise KsiegiError(
            f"Korekta faktury {numer_korygowanej} otwiera rozrachunek z odbiorcą na nowo, a terminu "
            "płatności nie podano. Termin nie wynika z faktury korygowanej i program go nie przenosi.",
            kod="ksiegi.termin_niewskazany",
        )
    dokument_korygowanej = _dowod_faktury(conn, encja_typ="faktura_sprzedazy", encja_id=korygowana_id)
    glowny = ksiegi_dekretacja.dekret_dokumentu(conn, dokument_korygowanej)
    if glowny is None:
        raise KsiegiError(
            f"Faktura {numer_korygowanej} nie ma czynnego dekretu — nie ma czego stornować.",
            kod="ksiegi.dokument_bez_dekretu",
        )
    # Wpłata zaliczki (130 / 201) nie zmienia się przy korekcie ZAL: pieniądze są na rachunku, a
    # nadwyżka nad nową kwotą zostaje zobowiązaniem wobec nabywcy aż do zwrotu z wyciągu. Storno i
    # ponowne zapisanie wpłaty zdejmowały z konta 130 kwotę, której bank nie oddał.
    rola = _ROLA_POMOCNICZA["ROZ"] if seria == "ROZ" else None
    pomocniczy_id: int | None = None
    if rola is not None:
        pomocniczy_id = ksiegi_dekretacja.pomocniczy_czynny(conn, faktura_id=korygowana_id, rola=rola)
        # Dekret rozliczenia powstaje tylko dla zaliczek z netto (patrz `_zadekretuj_fakture`), więc przy zerowych
        # zaliczkach ROZ brak dekretu pomocniczego jest prawidłowy, a nie zgubiony dekret.
        rozliczono_netto = sum((z.zaliczka.netto for z in korygowana.rozliczone_zaliczki), Decimal("0.00"))
        if pomocniczy_id is None and rozliczono_netto != 0:
            raise KsiegiError(
                f"Faktura {numer_korygowanej} nie ma czynnego dekretu pomocniczego (rola "
                f"{rola!r}), a bez niego nie wiadomo, co stornować. Dekrety sprzed "
                "migracji 0094 nie są powiązane z fakturą i program ich nie zgaduje.",
                kod="ksiegi.dokument_bez_dekretu",
            )
    if seria != "ZAL":
        _wymagaj_nierozliczonego_rozrachunku(
            conn,
            numer=numer_korygowanej,
            dekret_glowny_id=int(glowny["id"]),
            dekret_pomocniczy_id=pomocniczy_id,
        )

    # Dziennik odmawia zamkniętego okresu dopiero po wysyłce, więc okresy storna i nowego dekretu sprawdza się PRZED
    # numerem (reguła 8). Storno zdejmuje dekret w jego okresie operacji, a przy typie 2 dostaje też dzień wystawienia.
    data_operacji_glownego = date.fromisoformat(str(glowny["data_operacji"]))
    daty_do_storna = [data_operacji_glownego]
    if pomocniczy_id is not None:
        wiersz_pomocniczego = conn.execute("SELECT data_operacji FROM dekret WHERE id = ?", (pomocniczy_id,)).fetchone()
        daty_do_storna.append(date.fromisoformat(str(wiersz_pomocniczego[0])))
    if typ_korekty == 2:
        daty_do_storna.append(data_wystawienia)
    for dzien_storna in daty_do_storna:
        ksiegi_model.wymagaj_okres_otwarty(conn, dzien_storna)
    # Sumy korekty są różnicą „po minus przed”, więc zero po korekcie to suma z brutto dokumentu korygowanego.
    zerowa = seria in ("ZAL", "FV") and korygowana.brutto + dane.brutto == 0
    if zerowa:
        # Korekta do 0,00 zwraca cały dokument: storno zdejmuje dekret, a nowy nie ma zapisów. Zaliczka 0 bez
        # korekty odmawia `DaneFaktury`, a faktura 0 dałaby pusty dekret dopiero po wysyłce do KSeF. Przed numerem
        # zostaje więc osoba odpowiedzialna na dzień storna (zapis storna ją wymaga).
        ksiegi_osoba.wymagaj_obowiazujacej(conn, data_wystawienia)
    else:
        stan = faktury_korekta.stan_po_korekcie(korygowana, dane, lp_zmienione)
        _sprawdz_dekret_przed_numerem(
            conn,
            seria=seria,
            dane=stan,
            termin=termin_platnosci,
            konta=konta,
            korekta=_DatyKorekty(
                operacji=_data_operacji_korekty(typ_korekty, data_operacji_glownego, data_wystawienia),
                zaksiegowania=data_wystawienia,
            ),
        )
    return _PrzedZapisemKorekty(
        dokument_korygowanej=dokument_korygowanej,
        pomocniczy_id=pomocniczy_id,
        zerowa=zerowa,
        data_operacji_glownego=data_operacji_glownego,
    )


def _zaksieguj_korekte(
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    dane: DaneFaktury,
    korygowana: DaneFaktury,
    korygowana_id: int,
    numer_korygowanej: str,
    seria: Seria,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None,
    konta: Mapping[str, str] | None,
    lp_zmienione: tuple[int, ...],
    sprawdzona: _PrzedZapisemKorekty,
    sciezka_pdf: Path,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
) -> _ZaksiegowanieKorekty:
    """Storno faktury korygowanej, dekret korekty według stanu PO korekcie i wiersz rejestru VAT korekty.

    Wołać w transakcji. Odmowy są już za nami (`_sprawdz_korekte_przed_zapisem`), więc tu pada tylko błąd zapisu.
    Ten sam kod zapisuje korektę przy wystawieniu i przy dokończeniu, dlatego oba dają te same salda i wiersze."""
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_pdf = ? WHERE id = ?", (str(sciezka_pdf), faktura_id))
    dokument_nowej = _dowod_faktury(conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id)
    # Storno przed nowym dekretem: nowy dekret otwiera rozrachunek na nowo, więc storno nie może
    # zostać po nim, bo zostawiłoby podwójne saldo. Pomocniczy (ROZ) idzie PRZED głównym, jak w
    # dosyłce: `stornuj_dekret` pomocniczego zdejmuje rozliczenie zaliczki, a storno głównego
    # domyka jego rozrachunek.
    # Typ 2 ujmuje skutek w miesiącu korekty: storno dostaje dzień wystawienia. Typ 1 zostaje w miesiącu operacji
    # faktury pierwotnej, więc storno dziedziczy jej datę (`None`), a nowy dekret ma tę samą datę.
    op_storna = data_wystawienia if typ_korekty == 2 else None
    op_korekty = _data_operacji_korekty(typ_korekty, sprawdzona.data_operacji_glownego, data_wystawienia)
    storno_pomocniczego: int | None = None
    if sprawdzona.pomocniczy_id is not None:
        storno_pomocniczego = ksiegi_dekretacja.stornuj_dekret(
            conn,
            dekret_id=sprawdzona.pomocniczy_id,
            data_zaksiegowania=data_wystawienia,
            opis=f"Storno dekretu pomocniczego faktury {numer_korygowanej} w korekcie {dane.numer}",
            data_operacji=op_storna,
        )
    storno_glownego = ksiegi_dekretacja.stornuj_dokument(
        conn,
        dokument_id=sprawdzona.dokument_korygowanej,
        data_zaksiegowania=data_wystawienia,
        opis=f"Storno faktury {numer_korygowanej} w korekcie {dane.numer}",
        data_operacji=op_storna,
    )
    dekret: ksiegi_dekretacja.WynikDekretacji | None
    dekrety_dodatkowe: tuple[int, ...]
    if sprawdzona.zerowa:
        # Storno zwraca cały dokument: nowego dekretu nie ma, więc i dekretu pomocniczego też.
        dekret, dekrety_dodatkowe = None, ()
    else:
        stan = faktury_korekta.stan_po_korekcie(korygowana, dane, lp_zmienione)
        dekret, dekrety_dodatkowe = _zadekretuj_fakture(
            conn,
            seria=seria,
            dane=stan,
            dokument_id=dokument_nowej,
            termin=termin_platnosci,
            konta=konta,
            korekta=_DatyKorekty(operacji=op_korekty, zaksiegowania=data_wystawienia),
        )
    _zapisz_pomocnicze(
        conn,
        seria=seria,
        faktura_id=faktura_id,
        dekrety_dodatkowe=dekrety_dodatkowe,
    )
    rejestr_vat_id = rv_model.zasilanie_sprzedaz(conn, faktura_id, gtu=gtu, tp=tp)
    core_dziennik.zapisz(
        conn,
        operacja="faktura_korygujaca_zaksiegowana",
        encja="faktura_sprzedazy",
        dane_po={
            "faktura_id": faktura_id,
            "numer": dane.numer,
            "koryguje_fakture_id": korygowana_id,
            "koryguje": numer_korygowanej,
            "typ_korekty": typ_korekty,
            "przyczyna": dane.korekta.przyczyna if dane.korekta else None,
            "roznica_netto": str(dane.netto),
            "roznica_vat": str(dane.vat),
            "roznica_brutto": str(dane.brutto),
            "storno_dekretu": storno_glownego,
            "storno_dekretu_pomocniczego": storno_pomocniczego,
            "dekret_id": None if dekret is None else dekret.dekret_id,
            "dekrety_dodatkowe": list(dekrety_dodatkowe),
            "rejestr_vat_id": rejestr_vat_id,
        },
        encja_id=faktura_id,
    )
    return _ZaksiegowanieKorekty(dekret=dekret, dekrety_dodatkowe=dekrety_dodatkowe, rejestr_vat_id=rejestr_vat_id)


def _lp_zmienione_z_xml(korygowana: DaneFaktury, korekta: DaneFaktury) -> tuple[int, ...]:
    """Numery pozycji korygowanej, które niesie korekta, w kolejności par „przed/po” z XML.

    Wiersz „przed” dopasowuje się do pierwszej jeszcze nieużytej pozycji korygowanej o tej samej treści (nazwa, jm,
    ilość, cena, netto, stawka). Brak dopasowania to odmowa: bez niego nie wiadomo, którą pozycję zdjąć z dekretu."""
    wolne = list(range(len(korygowana.pozycje)))
    lp: list[int] = []
    for przed in (p for p in korekta.pozycje if p.stan_przed):
        znaleziona = None
        for indeks in wolne:
            pozycja = korygowana.pozycje[indeks]
            if (pozycja.nazwa, pozycja.jm, pozycja.ilosc, pozycja.cena_netto, pozycja.stawka_vat, pozycja.wartosc_netto) == (
                przed.nazwa,
                przed.jm,
                przed.ilosc,
                przed.cena_netto,
                przed.stawka_vat,
                przed.wartosc_netto,
            ):
                znaleziona = indeks
                break
        if znaleziona is None:
            raise KsiegiError(
                f"Pozycji {przed.nazwa!r} z korekty nie ma w fakturze korygowanej. Dekret NIE POWSTAŁ. "
                "CO ZROBIĆ: nie zmieniaj tej korekty, a zgłoś, że faktura korygowana w programie różni się od wysłanej.",
                kod="ksiegi.korekta_pozycja_nieznana",
            )
        wolne.remove(znaleziona)
        lp.append(znaleziona + 1)
    return tuple(lp)


def seria_faktury_sprzedazy(conn: sqlite3.Connection, faktura_id: int) -> str:
    return str(conn.execute("SELECT seria FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0])


def _dokoncz_korekte_spolki(
    conn: sqlite3.Connection,
    *,
    faktura: FakturaNiezaksiegowana,
    termin: date,
    gtu: frozenset[str] | None,
    tp: bool | None,
) -> _ZaksiegowanieKorekty:
    """Dekret i wiersz rejestru korekty, która już jest w KSeF, a w księgach jej nie ma (awaria po wysyłce).

    Dane do dekretu odtwarza się z XML wysłanej korekty i jej korygowanej, bo pamięci wystawienia już nie ma. Zapis
    idzie tą samą funkcją co przy wystawieniu, więc wynik jest taki jak bez awarii. Wołający przechwytuje odmowę
    i zwraca ją wynikiem: transakcja wycofuje się w całości, a numer KSeF zostaje w wyniku."""
    faktura_id = faktura.faktura_id
    wiersz = _wiersz_faktury(conn, tabela="faktura_sprzedazy", faktura_id=faktura_id)
    korygowana_id = int(wiersz["koryguje_fakture_id"])
    wiersz_korygowanej = _wiersz_faktury(conn, tabela="faktura_sprzedazy", faktura_id=korygowana_id)
    seria: Seria = wiersz_korygowanej["seria"]
    data_wystawienia = _data(wiersz["data_wystawienia"])
    dane = _dane_z_xml_do_dekretu(conn, faktura_id)
    korygowana = _dane_z_xml_do_dekretu(conn, korygowana_id)
    # Korekta ZAL nie zmienia pozycji, więc wystawienie przekazuje `()`; tu odtwarzamy to samo.
    lp_zmienione = () if seria == "ZAL" else _lp_zmienione_z_xml(korygowana, dane)
    numer_korygowanej = str(wiersz_korygowanej["numer"])
    with transakcja(conn):
        # Lista z początku dokończenia mogła się zdezaktualizować: drugie dokończenie czeka na blokadę i dopiero tu
        # widzi, że pierwsze już zapisało korektę. Sprawdzenie idzie w tej samej transakcji co zapis.
        _wymagaj_niedokonczonej(conn, faktura_id)
        core_dziennik.zapisz_probe(
            conn,
            operacja="faktura_dokonczenie_dekretacji",
            encja="faktura_sprzedazy",
            dane_przed={
                "faktura_id": faktura_id,
                "numer": faktura.numer,
                "nr_ksef": faktura.nr_ksef,
                "brak_dekretu": True,
                "brak_rejestru_vat": faktura.brak_rejestru_vat,
            },
            encja_id=faktura_id,
        )
        sprawdzona = _sprawdz_korekte_przed_zapisem(
            conn,
            seria=seria,
            numer_korygowanej=numer_korygowanej,
            korygowana_id=korygowana_id,
            korygowana=korygowana,
            dane=dane,
            lp_zmienione=lp_zmienione,
            termin_platnosci=termin,
            data_wystawienia=data_wystawienia,
            typ_korekty=int(wiersz["typ_korekty"]),
            konta=None,
        )
        gtu_rejestru: frozenset[str] = frozenset()
        tp_rejestru = False
        if faktura.brak_rejestru_vat:
            gtu_rejestru, tp_rejestru = rv_model.gtu_i_tp_faktury(conn, faktura_id, gtu=gtu, tp=tp)
            rv_model.zapisz_gtu_i_tp(conn, faktura_id, gtu_rejestru, tp_rejestru)
        zaksiegowana = _zaksieguj_korekte(
            conn,
            faktura_id=faktura_id,
            dane=dane,
            korygowana=korygowana,
            korygowana_id=korygowana_id,
            numer_korygowanej=numer_korygowanej,
            seria=seria,
            typ_korekty=int(wiersz["typ_korekty"]),
            data_wystawienia=data_wystawienia,
            termin_platnosci=termin,
            konta=None,
            lp_zmienione=lp_zmienione,
            sprawdzona=sprawdzona,
            sciezka_pdf=Path(str(wiersz["sciezka_xml"])).with_suffix(".pdf"),
            gtu=gtu_rejestru,
            tp=tp_rejestru,
        )
        core_dziennik.zapisz(
            conn,
            operacja="faktura_dokonczenie_dekretacji",
            encja="faktura_sprzedazy",
            dane_przed={"faktura_id": faktura_id},
            dane_po={
                "dekret_id": None if zaksiegowana.dekret is None else zaksiegowana.dekret.dekret_id,
                "rejestr_vat_id": zaksiegowana.rejestr_vat_id,
            },
            encja_id=faktura_id,
        )
    return zaksiegowana


def koryguj_zadekretuj_i_zasil_rejestr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_korygowanej: str,
    nowe_netto: Mapping[int, Decimal] | None = None,
    nowa_kwota_zaplaty: Decimal | None = None,
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None = None,
    srodowisko: str | None = None,
    konta: Mapping[str, str] | None = None,
    http: httpx.Client | None = None,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: date | None = None,
    dzisiaj: date,
) -> WynikWystawieniaIZadekretowania:
    """Faktura korygująca (FK) w księgach spółki: storno dekretów faktury korygowanej i nowy
    dekret według stanu PO korekcie, wszystko datowane dniem wystawienia korekty.

    Wystawienie, wysyłka do KSeF, PDF i wiersz rejestru VAT są te same co przy KPiR
    (`uslugi.faktury.koryguj_i_zaksieguj`); zmienia się tylko księgowanie. Każda odmowa
    (treść i stan przed, termin, rozliczony rozrachunek, brak czynnego dekretu) pada PRZED
    rezerwacją numeru i wysyłką (reguła 8).
    """
    wymagaj_ksiegi_handlowe(cfg)
    plan = uslugi_faktury._przygotuj_korekte(
        cfg,
        conn,
        numer_korygowanej=numer_korygowanej,
        nowe_netto=nowe_netto,
        nowa_kwota_zaplaty=nowa_kwota_zaplaty,
        przyczyna=przyczyna,
        typ_korekty=typ_korekty,
        data_wystawienia=data_wystawienia,
        termin_platnosci=termin_platnosci,
        dzisiaj=dzisiaj,
        srodowisko=srodowisko,
        kpir=False,
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
    )
    lp_zmienione = tuple(sorted(nowe_netto)) if nowe_netto is not None else ()
    sprawdzona = _sprawdz_korekte_przed_zapisem(
        conn,
        seria=plan.seria,
        numer_korygowanej=numer_korygowanej,
        korygowana_id=plan.korygowana_id,
        korygowana=plan.korygowana,
        dane=plan.zbuduj_dane("PROBA"),
        lp_zmienione=lp_zmienione,
        termin_platnosci=termin_platnosci,
        data_wystawienia=data_wystawienia,
        typ_korekty=typ_korekty,
        konta=konta,
    )

    marka = wizualizacja.marka_z_konfiguracji(cfg)
    with operacja(conn, kontekst):
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            plan.zbuduj_dane,
            rok=data_wystawienia.year,
            nabywca_nip=plan.nabywca_nip,
            tryb="online",
            srodowisko=srodowisko,
            potwierdzono_9a=plan.potwierdzono_9a,
            seria="FK",
            koryguje_fakture_id=plan.korygowana_id,
            typ_korekty=plan.typ_korekty,
            zaliczki_ids=plan.zaliczki_ids,
            http=http,
        )
        # Od wysyłki faktura JEST w KSeF: każdy błąd po niej wraca wynikiem z numerem, nie wyjątkiem (jak przy
        # `wystaw_zadekretuj_i_zasil_rejestr`). Przed wysyłką odmowy idą wyjątkiem, bo nic jeszcze nie poszło.
        dane: DaneFaktury | None = None
        try:
            dane = replace(
                plan.zbuduj_dane(wynik.numer),
                rachunek_iban=wynik.rachunek_iban,
                rachunek_bank=wynik.rachunek_bank,
                metoda_kasowa=wynik.metoda_kasowa,
            )
            srodowisko_pdf = srodowisko or cfg.ksef_srodowisko_domyslne
            sciezka_pdf = wynik.sciezka_xml.with_suffix(".pdf")

            # Storno, dekret korekty i rejestr VAT w JEDNEJ transakcji: błąd w połowie cofa wszystkie trzy naraz,
            # więc faktura pierwotna zostaje z dekretem, a korekta bez dekretu i bez rejestru. Dokończenie
            # (`dokoncz_dekretacje`) zapisuje to samo w ten sam sposób.
            with transakcja(conn):
                core_dziennik.zapisz_probe(
                    conn,
                    operacja="faktura_korygujaca_zaksiegowanie",
                    encja="faktura_sprzedazy",
                    dane_przed={
                        "faktura_id": wynik.faktura_id,
                        "numer": wynik.numer,
                        "nr_ksef": wynik.nr_ksef,
                        "status_ksef": wynik.status,
                        "koryguje": numer_korygowanej,
                    },
                    encja_id=wynik.faktura_id,
                )
                zaksiegowana = _zaksieguj_korekte(
                    conn,
                    faktura_id=wynik.faktura_id,
                    dane=dane,
                    korygowana=plan.korygowana,
                    korygowana_id=plan.korygowana_id,
                    numer_korygowanej=numer_korygowanej,
                    seria=plan.seria,
                    typ_korekty=plan.typ_korekty,
                    data_wystawienia=data_wystawienia,
                    termin_platnosci=termin_platnosci,
                    konta=konta,
                    lp_zmienione=lp_zmienione,
                    sprawdzona=sprawdzona,
                    sciezka_pdf=sciezka_pdf,
                )
            dekret = zaksiegowana.dekret
            dekrety_dodatkowe = zaksiegowana.dekrety_dodatkowe
            rejestr_vat_id = zaksiegowana.rejestr_vat_id

            # Zapis jest zatwierdzony: błąd PDF-u albo eksportu nie cofa storna ani dekretu korekty. Wraca w
            # `nie_dokonczono`, a zapisane pola zostają. Dokończenie odtwarza PDF i eksport bez powtórnego storna.
            niedokonczone: list[str] = []
            sciezka_wynik: Path | None = sciezka_pdf
            try:
                wizualizacja.generuj_pdf(
                    dane,
                    wynik.sciezka_xml.read_bytes(),
                    srodowisko=srodowisko_pdf,
                    nr_ksef=wynik.nr_ksef,
                    sciezka_wyjsciowa=sciezka_pdf,
                    marka=marka,
                )
            except Exception as blad_pdf:
                sciezka_wynik = None
                niedokonczone.append(
                    uslugi_faktury.nie_dokonczono_po_wysylce(
                        conn,
                        faktura_id=wynik.faktura_id,
                        numer=wynik.numer,
                        nr_ksef=wynik.nr_ksef,
                        slad=_SLAD_KOREKTY_SPOLKI,
                        blad=blad_pdf,
                        polecenie=polecenie_dokonczenia(wynik.faktura_id),
                    )
                )
            try:
                eksportuj_po_zmianie(
                    cfg, conn, *_lata_eksportu_korekty(conn, faktura_id=wynik.faktura_id, rok=data_wystawienia.year)
                )
            except Exception as blad_eksportu:
                niedokonczone.append(
                    uslugi_faktury.nie_dokonczono_po_wysylce(
                        conn,
                        faktura_id=wynik.faktura_id,
                        numer=wynik.numer,
                        nr_ksef=wynik.nr_ksef,
                        slad=_SLAD_KOREKTY_SPOLKI,
                        blad=blad_eksportu,
                        polecenie=polecenie_dokonczenia(wynik.faktura_id),
                    )
                )

            return WynikWystawieniaIZadekretowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=sciezka_wynik,
                dekret_id=None if dekret is None else dekret.dekret_id,
                rozrachunek_id=None if dekret is None else dekret.rozrachunek_id,
                konto_rozrachunkowe=None if dekret is None else dekret.konto_rozrachunkowe,
                rejestr_vat_id=rejestr_vat_id,
                dekrety_dodatkowe=dekrety_dodatkowe,
                nie_dokonczono="\n\n".join(niedokonczone) or None,
            )
        except Exception as blad:
            # Transakcja wycofała się w całości (albo błąd był przed nią), więc korekty nie ma w księgach.
            # Wynik niesie numer KSeF, a zdanie wskazuje dokończenie, które zapisze brakujące ogniwa.
            return WynikWystawieniaIZadekretowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=None,
                dekret_id=None,
                rozrachunek_id=None,
                konto_rozrachunkowe=None,
                rejestr_vat_id=None,
                nie_dokonczono=uslugi_faktury.nie_dokonczono_po_wysylce(
                    conn,
                    faktura_id=wynik.faktura_id,
                    numer=wynik.numer,
                    nr_ksef=wynik.nr_ksef,
                    slad=_SLAD_KOREKTY_SPOLKI,
                    blad=blad,
                    polecenie=polecenie_dokonczenia(wynik.faktura_id),
                ),
            )


def _wymagaj_nierozliczonego_rozrachunku(
    conn: sqlite3.Connection,
    *,
    numer: str,
    dekret_glowny_id: int,
    dekret_pomocniczy_id: int | None,
    czynnosc: str = "korekta",
    kod: str = "ksiegi.korekta_rozliczona",
) -> None:
    """Korekta FV i ROZ zamienia rozrachunek na nowy, a zastępcza za odrzuconą zdejmuje go storno.
    Rozrachunek już rozliczony wpłatą nie ma gdzie wrócić: program nie przenosi wpłat i nie
    zgaduje alokacji. Rozliczenie samego ROZ (dekret pomocniczy) jest częścią rozrachunku, nie
    wpłatą, więc go nie liczy."""
    liczba = conn.execute(
        """
        SELECT COUNT(*)
          FROM rozliczenie_rozrachunku AS rr
          JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id
          JOIN zapis AS z ON z.id = r.zapis_id
         WHERE z.dekret_id = ?
           AND rr.zapis_id NOT IN (SELECT id FROM zapis WHERE dekret_id = ?)
        """,
        (dekret_glowny_id, -1 if dekret_pomocniczy_id is None else dekret_pomocniczy_id),
    ).fetchone()[0]
    if liczba:
        raise KsiegiError(
            f"Rozrachunek faktury {numer} jest już rozliczony wpłatą albo zapłatą, więc {czynnosc} "
            "nie ma jak przenieść go na nowy dekret. Program nie zgaduje alokacji wpłat. "
            "Zdejmij rozliczenie przed tą operacją.",
            kod=kod,
        )


def _korekta_bez_dekretu(conn: sqlite3.Connection, *, faktura_id: int) -> int | None:
    """Korekta sprzedaży tej faktury (korzeń), która jeszcze nie ma własnego czynnego dekretu, albo `None`. Warunek jak
    w `_BRAK_DEKRETU_SQL`. Roboczej korekty nie bierze się pod uwagę: nikt jej jeszcze nie przypisał do wpłaty."""
    wiersz = conn.execute(
        f"""
        SELECT f.id FROM faktura_sprzedazy AS f
         WHERE f.koryguje_fakture_id = ?
           AND f.status IN ('wyslana', 'przyjeta', 'offline')
           AND {_BRAK_DEKRETU_SQL}
         ORDER BY f.id
         LIMIT 1
        """,  # noqa: S608 — stały fragment SQL, wartości idą przez parametry
        (faktura_id,),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def _rozrachunek_faktury(
    conn: sqlite3.Connection, *, encja_typ: str, faktura_id: int
) -> tuple[int, str] | None:
    """(identyfikator rozrachunku, numer konta) dla czynnego dekretu tej
    faktury — albo `None`, gdy faktury nikt jeszcze nie zadekretował. Dla sprzedaży szuka po korzeniu, więc
    rozrachunek korekty (FK) znajduje się przez fakturę pierwotną."""
    conn.row_factory = sqlite3.Row
    korzen = (
        ksiegi_rozrachunki.korzen_faktury_sprzedazy(conn, faktura_id) if encja_typ == "faktura_sprzedazy" else faktura_id
    )
    wiersz = conn.execute(
        f"""
        SELECT r.id AS rozrachunek_id, z.konto_numer AS konto_numer
          FROM dokument AS dok
          JOIN dekret AS d
            ON d.dokument_id = dok.id
           AND d.storno_do_dekretu_id IS NULL
           AND d.status = 'zatwierdzony'
          JOIN zapis AS z ON z.dekret_id = d.id
          JOIN rozrachunek AS r ON r.zapis_id = z.id
         WHERE dok.encja_typ = ? AND {ksiegi_rozrachunki.KORZEN_DOKUMENTU_SQL} = ?
         ORDER BY r.id DESC
         LIMIT 1
        """,  # noqa: S608 — stały fragment SQL, wartości idą przez parametry
        (encja_typ, korzen),
    ).fetchone()
    if wiersz is None:
        return None
    return int(wiersz["rozrachunek_id"]), str(wiersz["konto_numer"])


#: Korzeń faktury z wiersza wpłaty (alias `l`): sprzedaż wg korzenia sprzedaży, zakup bez zmian. Wiersz zapisany
#: przed tą zmianą niesie id korekty, więc porównanie idzie po korzeniu, a nie po surowym id.
_KORZEN_LINII_WPLATY_SQL = (
    "(CASE WHEN l.typ = 'sprzedaz' THEN " + ksiegi_rozrachunki.korzen_sprzedazy_sql("l.faktura_id") + " ELSE l.faktura_id END)"
)


def _korzen_wplaty(conn: sqlite3.Connection, *, typ: str, faktura_id: int) -> int:
    """Korzeń faktury, z którą porównuje się wiersz wpłaty tego typu."""
    return ksiegi_rozrachunki.korzen_faktury_sprzedazy(conn, faktura_id) if typ == "sprzedaz" else faktura_id


def _wplata_pozycji(
    conn: sqlite3.Connection, *, pozycja_id: int, typ: str, faktura_id: int
) -> sqlite3.Row | None:
    """Dekret wpłaty, którym domknięcie już zdjęło dług tej faktury z tej pozycji wyciągu, albo `None`."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        f"""
        SELECT l.rozrachunek_id, l.zapis_rozrachunkowy_id, l.dekret_id, l.dekret_roznicy_id, l.kwota_grosze
          FROM wyciag_pozycja_dekret_wplaty AS l
         WHERE l.pozycja_id = ? AND l.typ = ? AND {_KORZEN_LINII_WPLATY_SQL} = ?
        """,  # noqa: S608 — stały fragment SQL, wartości idą przez parametry
        (pozycja_id, typ, _korzen_wplaty(conn, typ=typ, faktura_id=faktura_id)),
    ).fetchone()
    return wiersz


def _dekret_wplaty_obcy(
    conn: sqlite3.Connection, *, pozycja_id: int, typ: str, faktura_id: int
) -> sqlite3.Row | None:
    """Czynny dekret wpłaty tej pozycji, który zdjął dług INNEJ faktury niż ta, którą domknięcie rozlicza teraz,
    i nie jest już przypisany do pozycji wyciągu. Taka pozycja nie dostaje drugiego dekretu: najpierw storno.
    Faktura, która nadal jest przypisana do pozycji (przydział rozdzielonej wpłaty), nie jest obca."""
    conn.row_factory = sqlite3.Row
    # Przypisanie do faktury sprzedaży liczy się po korzeniu: przypisana korekta chroni wpłatę tej samej należności.
    wiersz: sqlite3.Row | None = conn.execute(
        f"""
        SELECT l.dekret_id, l.typ, l.faktura_id
          FROM wyciag_pozycja_dekret_wplaty AS l
          JOIN dekret AS d ON d.id = l.dekret_id
         WHERE l.pozycja_id = ? AND NOT (l.typ = ? AND {_KORZEN_LINII_WPLATY_SQL} = ?)
           AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL
           AND NOT EXISTS (
                SELECT 1 FROM wyciag_pozycja_przypisanie AS a
                 WHERE a.pozycja_id = l.pozycja_id AND l.typ = 'sprzedaz'
                   AND {ksiegi_rozrachunki.korzen_sprzedazy_sql('a.faktura_sprzedazy_id')} = {_KORZEN_LINII_WPLATY_SQL}
           )
           AND NOT EXISTS (
                SELECT 1 FROM wyciag_pozycja_przypisanie_zakup AS a
                 WHERE a.pozycja_id = l.pozycja_id AND l.typ = 'zakup'
                   AND a.faktura_zakupu_id = l.faktura_id
           )
           AND NOT EXISTS (
                SELECT 1 FROM wyciag_pozycja AS w
                 WHERE w.id = l.pozycja_id
                   AND ((l.typ = 'sprzedaz'
                         AND {ksiegi_rozrachunki.korzen_sprzedazy_sql('w.faktura_sprzedazy_id')} = {_KORZEN_LINII_WPLATY_SQL})
                        OR (l.typ = 'zakup' AND w.faktura_zakupu_id = l.faktura_id))
           )
         ORDER BY l.id
         LIMIT 1
        """,  # noqa: S608 — stały fragment SQL, wartości idą przez parametry
        (pozycja_id, typ, _korzen_wplaty(conn, typ=typ, faktura_id=faktura_id)),
    ).fetchone()
    return wiersz


def _kwota_przydzialu(conn: sqlite3.Connection, *, pozycja_id: int, faktura_id: int) -> int | None:
    """Suma przydziałów rozdzielonej wpłaty na fakturę o korzeniu `faktura_id`, w groszach (korekta i jej faktura
    pierwotna to jedna należność), albo `None`, gdy pozycja nie ma takiego przydziału."""
    wiersz = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(p.kwota_grosze), 0) FROM wyciag_pozycja_przypisanie AS p "
        f"WHERE p.pozycja_id = ? AND {ksiegi_rozrachunki.korzen_sprzedazy_sql('p.faktura_sprzedazy_id')} = ?",  # noqa: S608 — stały fragment SQL
        (pozycja_id, faktura_id),
    ).fetchone()
    return int(wiersz[1]) if int(wiersz[0]) else None


def _dekret_czynny(conn: sqlite3.Connection, dekret_id: int) -> bool:
    """Dekret zatwierdzony i nie stornowany: ten sam warunek, co `_rozrachunek_faktury`."""
    return (
        conn.execute(
            "SELECT 1 FROM dekret WHERE id = ? AND status = 'zatwierdzony' AND storno_do_dekretu_id IS NULL",
            (dekret_id,),
        ).fetchone()
        is not None
    )


def _zapamietaj_wplate_pozycji(
    conn: sqlite3.Connection,
    *,
    pozycja_id: int,
    typ: str,
    faktura_id: int,
    rozrachunek_id: int,
    zapis_id: int,
    dekret_id: int,
    dekret_roznicy_id: int | None,
    rozliczenie_id: int,
) -> None:
    """Powiązanie wpłaty z fakturą pozycji wyciągu, zapisywane w tej samej transakcji co dekret: bez niego kolejne
    domknięcie po `cofnij` księgowałoby wpłatę drugi raz. Przy ponownym powstaniu po stornie wiersz zastępuje stary.
    Kwota powiązania to kwota ROZLICZONA (z `rozliczenie_rozrachunku`), a nie kwota dekretu: rozrachunek może mieć
    mniej do zdjęcia, a ponowne domknięcie rozlicza właśnie tę kwotę."""
    rozliczona_g = int(
        conn.execute(
            "SELECT kwota_grosze FROM rozliczenie_rozrachunku WHERE id = ?", (rozliczenie_id,)
        ).fetchone()[0]
    )
    conn.execute(
        """
        INSERT INTO wyciag_pozycja_dekret_wplaty
            (pozycja_id, typ, faktura_id, rozrachunek_id, zapis_rozrachunkowy_id,
             dekret_id, dekret_roznicy_id, kwota_grosze)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (pozycja_id, typ, faktura_id) DO UPDATE SET
            rozrachunek_id = excluded.rozrachunek_id,
            zapis_rozrachunkowy_id = excluded.zapis_rozrachunkowy_id,
            dekret_id = excluded.dekret_id,
            dekret_roznicy_id = excluded.dekret_roznicy_id,
            kwota_grosze = excluded.kwota_grosze
        """,
        (pozycja_id, typ, faktura_id, rozrachunek_id, zapis_id, dekret_id, dekret_roznicy_id, rozliczona_g),
    )


def waluta_pozycji_wyciagu(conn: sqlite3.Connection, pozycja_id: int) -> str | None:
    """Waluta rachunku, z którego poszła pozycja wyciągu (kartoteka), albo `None`, gdy pozycji albo waluty nie ma.

    Rozliczenie dostaje ją jako argument, bo tylko warstwa usług czyta kartotekę rachunków."""
    wiersz = conn.execute(
        "SELECT rachunek_wlasny FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    if wiersz is None:
        return None
    return waluta_wyciagu(conn, str(wiersz[0]))


def _nip_faktury(
    conn: sqlite3.Connection, *, tabela: str, kolumna: str, faktura_id: int
) -> str:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        f"SELECT {kolumna} AS nip FROM {tabela} WHERE id = ?",  # noqa: S608 — nazwy ze stałych
        (faktura_id,),
    ).fetchone()
    return "" if wiersz is None else str(wiersz["nip"] or "")


#: Największa nadwyżka złotych nad zobowiązaniem, którą program uznaje za różnicę kursową (10%).
#: Większa może być tylko zapłatą innej faktury w tym samym przelewie, więc program jej nie zalicza.
_GRANICA_NADWYZKI_KURSOWEJ = Decimal("0.10")


def _roznica_kursowa_zaplaty(
    conn: sqlite3.Connection,
    *,
    rozrachunek: ksiegi_rozrachunki.Rozrachunek,
    pozycja: ksiegi_rozrachunki.PozycjaWyciaguDoRozliczenia,
) -> Decimal | str:
    """Różnica kursowa z art. 15a CIT przy zapłacie zobowiązania w walucie obcej.

    Zwraca różnicę w złotych (zapłacone minus zobowiązanie po kursie NBP z dnia powstania),
    zawsze nieujemną, albo napis z powodem pominięcia pozycji. Pominięcie zostaje w wyniku,
    a nie cichym zapisem.

    Zapłatę z rachunku w złotych program traktuje jak zapłatę całej faktury, tak jak
    `kpir.roznice_kursowe`. Kwota z wyciągu jest wtedy faktycznym kosztem złotych, a art. 15a
    ust. 4 każe uwzględnić kurs banku. Kwota mniejsza od zobowiązania w złotych nie da się
    odróżnić po kwocie od zapłaty częściowej (albo od przychodu kursowego), więc program nie
    zgaduje i zostawia ją człowiekowi, zamiast zamykać fakturę przed czasem. Rachunek w walucie
    obcej odmawia wcześniej, w `domknij_rozrachunki_z_wyciagu`, bo kursu NBP z dnia poprzedzającego zapłatę
    ta droga nie pobiera. Tu zostaje tylko rachunek bez waluty w kartotece.
    """
    if rozrachunek.rozliczono != 0:
        return (
            "Zobowiązanie w walucie było już częściowo zapłacone. Program liczy różnicę "
            "kursową tylko z zapłaty całej faktury, więc tę pozycję trzeba zadekretować ręcznie."
        )
    rachunek_wlasny = conn.execute(
        "SELECT rachunek_wlasny FROM wyciag_pozycja WHERE id = ?", (pozycja.pozycja_id,)
    ).fetchone()[0]
    waluta_rachunku = waluta_wyciagu(conn, str(rachunek_wlasny))
    if waluta_rachunku is None:
        return (
            "Zapłata faktury w walucie obcej z rachunku bez waluty w kartotece: program nie wie, czy kwota "
            "to złote, a liczy różnicę kursową tylko z zapłaty w złotych. Ustaw walutę rachunku w kartotece "
            "albo zadekretuj zapłatę ręcznie."
        )
    roznica = abs(pozycja.kwota) - rozrachunek.pozostalo
    if roznica < 0:
        return (
            f"Zapłata w złotych ({abs(pozycja.kwota)} zł) jest mniejsza niż zobowiązanie po kursie "
            f"z dnia powstania ({rozrachunek.pozostalo} zł). Może to być część faktury albo przychód "
            "kursowy, a z kwoty nie da się tego odróżnić, więc program nie zamknie faktury sam."
        )
    if roznica > rozrachunek.pozostalo * _GRANICA_NADWYZKI_KURSOWEJ:
        return (
            f"Zapłata w złotych ({abs(pozycja.kwota)} zł) jest większa od zobowiązania po kursie "
            f"z dnia powstania ({rozrachunek.pozostalo} zł) o {roznica} zł, czyli o więcej niż 10%. "
            "Kurs waluty tak nie przesuwa, więc nadwyżka to najpewniej zapłata innej faktury. "
            "Program jej nie zalicza do różnic kursowych; zadekretuj zapłatę ręcznie."
        )
    return roznica


def _zamknij_rozdzielona_zaplate(
    conn: sqlite3.Connection,
    pozycja: ksiegi_rozrachunki.PozycjaWyciaguDoRozliczenia,
    *,
    konta: Mapping[str, str] | None,
    waluta_pozycji: str | None,
) -> list[DomkniecieRozrachunku]:
    """Zdejmuje z ksiąg zapłatę wydatku rozdzieloną na kilka faktur zakupu (C001#9). Każdy przydział to osobny
    dekret zapłaty i osobne rozliczenie rozrachunku tej faktury, z kwotą przydziału. Odmowa jednego przydziału odmawia
    całą pozycję: rozdział to jedna zapłata z wyciągu, więc nic nie zapisuje się w połowie.

    `waluta_pozycji` idzie do `rozlicz`: bez niej limit pozycji traktuje kwotę jak obcą walutę i odmawia drugiej faktury."""
    wzor = ksiegi_dekretacja.schemat("zaplata_dostawcy")
    domkniete: list[DomkniecieRozrachunku] = []
    with transakcja(conn):
        for faktura_id, przydzial in pozycja.przydzialy_zakupu:
            znaleziony = _rozrachunek_faktury(conn, encja_typ="faktura_zakupu", faktura_id=faktura_id)
            if znaleziony is None:
                raise KsiegiError(
                    f"Faktura zakupu #{faktura_id} nie ma zatwierdzonego dekretu z rozrachunkiem — zadekretuj ją, "
                    "zanim zapłata zdejmie dług, którego księgi jeszcze nie widzą.",
                    kod="ksiegi.rozdzial_bez_rozrachunku",
                )
            rozrachunek_id, _konto = znaleziony
            rozrachunek = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id)
            # Rozliczenia tej faktury z tej pozycji (ręczne albo wcześniejsze domknięcie) zdjęły już część przydziału,
            # więc domknięcie księguje tylko resztę, tak jak przy pojedynczej fakturze.
            rozliczone_g = ksiegi_rozrachunki.rozliczone_z_pozycji(
                conn, pozycja_id=pozycja.pozycja_id, encja_typ="faktura_zakupu", faktura_id=faktura_id
            )
            kwota = przydzial - Decimal(rozliczone_g) / Decimal(100)
            if _dekret_wplaty_obcy(conn, pozycja_id=pozycja.pozycja_id, typ="zakup", faktura_id=faktura_id) is not None:
                raise KsiegiError(
                    "Wpłata tej pozycji ma czynny dekret, który zdjął dług innej faktury zakupu, a pozycja nie jest już "
                    "do niej przypisana. Najpierw storno tego dekretu, potem domknięcie.",
                    kod="ksiegi.rozdzial_dekret_obcy",
                )
            powiazana = _wplata_pozycji(conn, pozycja_id=pozycja.pozycja_id, typ="zakup", faktura_id=faktura_id)
            if rozrachunek.pozostalo < kwota:
                raise KsiegiError(
                    f"Faktura zakupu #{faktura_id}: w księgach zostało {rozrachunek.pozostalo} zł, a przydział to {kwota} zł. "
                    "Zapłata nie zdejmie więcej, niż jest do zapłaty.",
                    kod="ksiegi.rozdzial_nadmiarowy",
                )
            if powiazana is not None and _dekret_czynny(conn, int(powiazana["dekret_id"])):
                # Ta sama wpłata tej faktury już zdjęła dług. `ksiegi rozrachunki cofnij` zdjął tylko rozliczenie, zapis
                # został, więc ponowne domknięcie rozlicza ten zapis. Drugi dekret zdjąłby dług ponownie.
                if int(powiazana["rozrachunek_id"]) != rozrachunek_id:
                    raise KsiegiError(
                        f"Wpłata tej pozycji już zdjęła dług faktury zakupu #{faktura_id} z rozrachunku "
                        f"{int(powiazana['rozrachunek_id'])}, a faktura ma dziś rozrachunek {rozrachunek_id}. "
                        "Program nie wybiera, który dług zdjąć; sprawdź dekrety tej faktury.",
                        kod="ksiegi.rozdzial_rozrachunek_zmieniony",
                    )
                zapis_id = int(powiazana["zapis_rozrachunkowy_id"])
                zapis_g = int(conn.execute("SELECT kwota_grosze FROM zapis WHERE id = ?", (zapis_id,)).fetchone()[0])
                uznane_inne = ksiegi_rozrachunki.rozliczone_z_pozycji(
                    conn,
                    pozycja_id=pozycja.pozycja_id,
                    encja_typ="faktura_zakupu",
                    faktura_id=faktura_id,
                    pomin_zapis_id=zapis_id,
                )
                # Przydział zmieniony po zaksięgowaniu wpłaty nie może zdjąć długu z nową kwotą pod starą wpłatą.
                if int(przydzial.scaleb(2)) - uznane_inne != zapis_g:
                    raise KsiegiError(
                        f"Przydział tej pozycji dla faktury zakupu #{faktura_id} ma {przydzial} zł, a wpłata zaksięgowana "
                        f"dekretem {int(powiazana['dekret_id'])} ma {Decimal(zapis_g) / 100} zł. "
                        f"Najpierw storno dekretu {int(powiazana['dekret_id'])}, potem domknięcie.",
                        kod="ksiegi.rozdzial_przydzial_zmieniony",
                    )
                rozliczenie_id = ksiegi_rozrachunki.rozlicz(
                    conn,
                    rozrachunek_id=rozrachunek_id,
                    zapis_id=zapis_id,
                    kwota=kwota,
                    wyciag_pozycja_id=pozycja.pozycja_id,
                    waluta_pozycji=waluta_pozycji,
                )
                dekret_id = int(powiazana["dekret_id"])
            else:
                nip = _nip_faktury(conn, tabela="faktura_zakupu", kolumna="sprzedawca_nip", faktura_id=faktura_id)
                wplata = ksiegi_dekretacja.zadekretuj(
                    conn,
                    wzor=wzor,
                    kwoty=KwotyDokumentu(netto=Decimal("0"), vat=Decimal("0"), brutto=kwota),
                    data_operacji=pozycja.data_waluty,
                    data_zaksiegowania=pozycja.data_waluty,
                    opis=f"Wyciąg: {pozycja.opis}".strip(),
                    nip=nip,
                    dokument_id=None,
                    konta=konta,
                )
                if wplata.zapis_rozrachunkowy_id is None:  # pragma: no cover
                    raise RuntimeError(
                        f"Schemat {wzor.nazwa!r} nie dał zapisu rozrachunkowego, więc nie ma czym rozliczyć "
                        f"rozrachunku {rozrachunek_id}. Rozdział pozycji wyciągu {pozycja.pozycja_id} został wycofany."
                    )
                rozliczenie_id = ksiegi_rozrachunki.rozlicz(
                    conn,
                    rozrachunek_id=rozrachunek_id,
                    zapis_id=wplata.zapis_rozrachunkowy_id,
                    kwota=kwota,
                    wyciag_pozycja_id=pozycja.pozycja_id,
                    waluta_pozycji=waluta_pozycji,
                )
                # Powiązanie w tej samej transakcji co dekret, żeby po `cofnij` domknięcie nie księgowało wpłaty drugi raz.
                _zapamietaj_wplate_pozycji(
                    conn,
                    pozycja_id=pozycja.pozycja_id,
                    typ="zakup",
                    faktura_id=faktura_id,
                    rozrachunek_id=rozrachunek_id,
                    zapis_id=wplata.zapis_rozrachunkowy_id,
                    dekret_id=wplata.dekret_id,
                    dekret_roznicy_id=None,
                    rozliczenie_id=rozliczenie_id,
                )
                dekret_id = wplata.dekret_id
            domkniete.append(
                DomkniecieRozrachunku(
                    pozycja_id=pozycja.pozycja_id,
                    faktura_id=faktura_id,
                    rozrachunek_id=rozrachunek_id,
                    dekret_id=dekret_id,
                    rozliczenie_id=rozliczenie_id,
                    kwota=kwota,
                )
            )
    return domkniete


def domknij_rozrachunki_z_wyciagu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    od: date | None = None,
    do: date | None = None,
    konta: Mapping[str, str] | None = None,
) -> WynikDomkniecia:
    """Zamienia dopasowania bankowe na dekrety wpłat i rozliczenia
    rozrachunków — punkt odłożony przez migrację 0034 do chwili, w której
    powstanie most „dokument → dekret".

    Dla każdej pozycji wyciągu, którą `bank.dopasowanie` związał z
    fakturą i której żadne rozliczenie jeszcze nie użyło, powstaje:
    dekret wpłaty (schemat `wplata_od_odbiorcy` albo `zaplata_dostawcy`)
    i rozliczenie rozrachunku ze wskazaniem TEJ pozycji wyciągu jako
    dowodu.

    Kwota rozliczenia to `kwota=None` z `rozrachunki.rozlicz`, czyli
    „ile się da": przy wpłacie równej fakturze rozliczenie jest pełne,
    przy częściowej — częściowe, a nadwyżka nie zostaje dopisana do
    zamkniętego rozrachunku (odmówiłby wyzwalacz, i słusznie).

    Pozycja, której faktury nikt nie zadekretował, jest POMIJANA z
    powodem, a nie księgowana na siłę: dekret wpłaty zdejmujący dług,
    którego księgi nie widziały, postawiłby saldo konta rozrachunkowego
    po niewłaściwej stronie.

    Każda pozycja jest domykana ATOMOWO: dekret wpłaty i rozliczenie
    rozrachunku powstają w jednej transakcji albo nie powstaje żadne z
    nich (uzasadnienie przy samym bloku). Pozycje są od siebie
    niezależne, więc awaria jednej nie wycofuje wcześniejszych.
    """
    wymagaj_ksiegi_handlowe(cfg)
    domkniete: list[DomkniecieRozrachunku] = []
    pominiete: list[PominietaPozycja] = []
    with operacja(conn, kontekst):
        for pozycja in ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(
            conn, od=od, do=do
        ):
            # Kwota z rachunku w walucie obcej to nie złote, a program nie przelicza kursu. Odmowa stoi przed każdą
            # ścieżką (pierwsze domknięcie, ponowne, przydział), więc żadna z nich nie zrobi z tej kwoty dekretu
            # ani nie zdejmie nią długu.
            waluta_pozycji = waluta_pozycji_wyciagu(conn, pozycja.pozycja_id)
            if waluta_pozycji not in (None, "PLN"):
                pominiete.append(
                    PominietaPozycja(
                        pozycja_id=pozycja.pozycja_id,
                        powod=(
                            f"Pozycja wyciągu {pozycja.pozycja_id} to zapłata z rachunku w walucie obcej ({waluta_pozycji}), "
                            f"na kwotę {abs(pozycja.kwota)} {waluta_pozycji}. Program nie przelicza kursu, więc nie księguje "
                            "tej kwoty jako złotych i nie zdejmuje długu. Dekret NIE POWSTAŁ. Zadekretuj zapłatę ręcznie, "
                            "w złotych po kursie z dnia zapłaty, a potem rozlicz rozrachunek ręcznie: "
                            f"`ksiegi rozrachunki rozlicz --pozycja {pozycja.pozycja_id}`."
                        ),
                    )
                )
                continue
            # Środki wychodzą z rachunku, który podał wyciąg: 131 dla rachunku VAT, 130 dla bieżącego. Konto podane
            # przez wołającego ma pierwszeństwo.
            rachunek_wlasny = str(
                conn.execute("SELECT rachunek_wlasny FROM wyciag_pozycja WHERE id = ?", (pozycja.pozycja_id,)).fetchone()[0]
            )
            konta_pozycji = {"srodki_pieniezne": _konto_srodkow_wyciagu(conn, rachunek_wlasny), **(konta or {})}
            if pozycja.przydzialy_zakupu:
                try:
                    domkniete.extend(
                        _zamknij_rozdzielona_zaplate(conn, pozycja, konta=konta_pozycji, waluta_pozycji=waluta_pozycji)
                    )
                except KsiegiError as odmowa:
                    pominiete.append(PominietaPozycja(pozycja_id=pozycja.pozycja_id, powod=str(odmowa)))
                continue
            if pozycja.faktura_sprzedazy_id is not None:
                # Rozrachunek faktury pierwotnej może się zmienić po zaksięgowaniu korekty, której dekret jeszcze nie ma.
                # Wpłata czeka więc na dokończenie korekty, zamiast zdejmować dług ze starego rozrachunku.
                korekta_bez_dekretu = _korekta_bez_dekretu(conn, faktura_id=pozycja.faktura_sprzedazy_id)
                if korekta_bez_dekretu is not None:
                    pominiete.append(
                        PominietaPozycja(
                            pozycja_id=pozycja.pozycja_id,
                            powod=(
                                f"Faktura sprzedaży #{pozycja.faktura_sprzedazy_id} ma korektę #{korekta_bez_dekretu}, "
                                "która jeszcze nie ma dekretu. Wpłata czeka, bo rozrachunek korekty powstaje dopiero "
                                "przy zaksięgowaniu. Dokończ księgowanie korekty (`faktury dokoncz-ksiegowanie --faktura "
                                f"{korekta_bez_dekretu} --termin RRRR-MM-DD`), potem uruchom domknięcie. Dekret NIE POWSTAŁ."
                            ),
                        )
                    )
                    continue
                encja_typ = "faktura_sprzedazy"
                faktura_id = pozycja.faktura_sprzedazy_id
                wzor: SchematDekretu = ksiegi_dekretacja.schemat("wplata_od_odbiorcy")
                nip = _nip_faktury(
                    conn,
                    tabela="faktura_sprzedazy",
                    kolumna="nabywca_nip",
                    faktura_id=faktura_id,
                )
            elif pozycja.faktura_zakupu_id is not None:
                encja_typ = "faktura_zakupu"
                faktura_id = pozycja.faktura_zakupu_id
                wzor = ksiegi_dekretacja.schemat("zaplata_dostawcy")
                nip = _nip_faktury(
                    conn,
                    tabela="faktura_zakupu",
                    kolumna="sprzedawca_nip",
                    faktura_id=faktura_id,
                )
            else:  # pragma: no cover — odczyt filtruje pozycje bez dopasowania
                continue

            znaleziony = _rozrachunek_faktury(
                conn, encja_typ=encja_typ, faktura_id=faktura_id
            )
            if znaleziony is None:
                pominiete.append(
                    PominietaPozycja(
                        pozycja_id=pozycja.pozycja_id,
                        powod=(
                            f"Faktura {encja_typ} #{faktura_id} nie ma "
                            "zatwierdzonego dekretu z rozrachunkiem — zadekretuj "
                            "ją, zanim wpłata zdejmie dług, którego księgi "
                            "jeszcze nie widzą."
                        ),
                    )
                )
                continue
            rozrachunek_id, konto_rozrachunku = znaleziony

            # Ręczne rozliczenie tej wpłaty z `wyciag_pozycja_id` już zdjęło część przydziału. Domknięcie
            # księguje więc tylko resztę, a nie całą pozycję drugi raz.
            rozliczone_g = ksiegi_rozrachunki.rozliczone_z_pozycji(
                conn, pozycja_id=pozycja.pozycja_id, encja_typ=encja_typ, faktura_id=faktura_id
            )
            kwota = abs(pozycja.kwota) - Decimal(rozliczone_g) / Decimal(100)
            rozrachunek = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id)
            # Rozrachunek rozliczony już ręcznie nie ma czego zdjąć. Bez tej odmowy `rozlicz` rzuca
            # wyjątek przy kwocie `None`, a dekret wpłaty zdjąłby drugi raz tę samą należność.
            if rozrachunek.pozostalo <= 0:
                pominiete.append(
                    PominietaPozycja(
                        pozycja_id=pozycja.pozycja_id,
                        powod=(
                            f"Faktura {encja_typ} #{faktura_id} ma już rozliczony rozrachunek "
                            "(pozostało 0,00 zł). Wpłata z wyciągu nie ma czego zdjąć; sprawdź, "
                            "czy to nie druga zapłata tej samej należności."
                        ),
                    )
                )
                continue
            if kwota <= 0:
                pominiete.append(
                    PominietaPozycja(
                        pozycja_id=pozycja.pozycja_id,
                        powod=(
                            f"Cała kwota wpłaty na fakturę {encja_typ} #{faktura_id} została już rozliczona ręcznie "
                            "z tej pozycji wyciągu. Nie ma czego księgować."
                        ),
                    )
                )
                continue
            typ = "sprzedaz" if encja_typ == "faktura_sprzedazy" else "zakup"
            # Ta sama wpłata tej faktury z tej pozycji już raz zdjęła dług. `ksiegi rozrachunki cofnij` zdejmuje
            # tylko powiązanie, zapisy zostają, więc dług wraca na rozrachunek, a dekret wciąż jest czynny. Drugi
            # dekret zdjąłby go ponownie, więc domknięcie używa tego samego zapisu rozrachunkowego i nie księguje nowej wpłaty.
            # Pozycja, której czynny dekret zdjął dług innej faktury, nie dostaje drugiego dekretu pod tę fakturę:
            # po cofnięciu rozliczenia i zmianie przypisania ta sama wpłata księgowałaby się drugi raz.
            obcy = _dekret_wplaty_obcy(conn, pozycja_id=pozycja.pozycja_id, typ=typ, faktura_id=faktura_id)
            if obcy is not None:
                pominiete.append(
                    PominietaPozycja(
                        pozycja_id=pozycja.pozycja_id,
                        powod=(
                            f"Wpłata tej pozycji ma czynny dekret {int(obcy['dekret_id'])}, który zdjął dług faktury "
                            f"{obcy['typ']} #{int(obcy['faktura_id'])}, a pozycja nie jest już do niej przypisana. "
                            f"Najpierw storno dekretu {int(obcy['dekret_id'])} (`ksiegi dekret storno --dekret "
                            f"{int(obcy['dekret_id'])}`), potem domknięcie."
                        ),
                    )
                )
                continue
            powiazana = _wplata_pozycji(conn, pozycja_id=pozycja.pozycja_id, typ=typ, faktura_id=faktura_id)
            if powiazana is not None and _dekret_czynny(conn, int(powiazana["dekret_id"])):
                if int(powiazana["rozrachunek_id"]) != rozrachunek_id:
                    pominiete.append(
                        PominietaPozycja(
                            pozycja_id=pozycja.pozycja_id,
                            powod=(
                                f"Wpłata tej pozycji już zdjęła dług faktury {encja_typ} #{faktura_id} z rozrachunku "
                                f"{int(powiazana['rozrachunek_id'])}, a faktura ma dziś rozrachunek {rozrachunek_id}. "
                                "Program nie wybiera, który dług zdjąć; sprawdź dekrety tej faktury."
                            ),
                        )
                    )
                    continue
                kwota_powiazana = Decimal(int(powiazana["kwota_grosze"])) / Decimal(100)
                # Przydział zmieniony po zaksięgowaniu wpłaty (inna kwota niż ta, którą dekret zdjął) nie może
                # zdjąć długu z nowej kwoty pod starą wpłatą: najpierw storno tego dekretu.
                przydzial = None
                if typ == "sprzedaz":
                    przydzial = _kwota_przydzialu(conn, pozycja_id=pozycja.pozycja_id, faktura_id=faktura_id)
                uznane_inne = 0
                if przydzial is not None:
                    uznane_inne = ksiegi_rozrachunki.rozliczone_z_pozycji(
                        conn,
                        pozycja_id=pozycja.pozycja_id,
                        encja_typ=encja_typ,
                        faktura_id=faktura_id,
                        pomin_zapis_id=int(powiazana["zapis_rozrachunkowy_id"]),
                    )
                # Porównujemy z kwotą ZAPISU wpłaty, a nie z rozliczoną: rozliczona bywa mniejsza, gdy rozrachunek był już
                # częściowo zdjęty spoza tej pozycji, a to nie zmienia przydziału.
                zapis_g = int(
                    conn.execute(
                        "SELECT kwota_grosze FROM zapis WHERE id = ?", (powiazana["zapis_rozrachunkowy_id"],)
                    ).fetchone()[0]
                )
                if przydzial is not None and przydzial - uznane_inne != zapis_g:
                    pominiete.append(
                        PominietaPozycja(
                            pozycja_id=pozycja.pozycja_id,
                            powod=(
                                f"Przydział tej pozycji dla faktury {encja_typ} #{faktura_id} ma {Decimal(przydzial) / 100} zł, "
                                f"a wpłata zaksięgowana dekretem {int(powiazana['dekret_id'])} ma {Decimal(zapis_g) / 100} zł. "
                                f"Najpierw storno dekretu {int(powiazana['dekret_id'])}, potem domknięcie."
                            ),
                        )
                    )
                    continue
                if rozrachunek.pozostalo < kwota_powiazana:
                    pominiete.append(
                        PominietaPozycja(
                            pozycja_id=pozycja.pozycja_id,
                            powod=(
                                f"Rozrachunek {rozrachunek_id} ma {rozrachunek.pozostalo} zł, a wpłata zdjęła "
                                f"{kwota_powiazana} zł. Program nie zdejmie części długu; sprawdź rozliczenia tego rozrachunku."
                            ),
                        )
                    )
                    continue
                try:
                    with transakcja(conn):
                        rozliczenie_id = ksiegi_rozrachunki.rozlicz(
                            conn,
                            rozrachunek_id=rozrachunek_id,
                            zapis_id=int(powiazana["zapis_rozrachunkowy_id"]),
                            kwota=kwota_powiazana,
                            wyciag_pozycja_id=pozycja.pozycja_id,
                            waluta_pozycji=waluta_pozycji,
                        )
                except KsiegiError as odmowa:
                    pominiete.append(PominietaPozycja(pozycja_id=pozycja.pozycja_id, powod=str(odmowa)))
                    continue
                domkniete.append(
                    DomkniecieRozrachunku(
                        pozycja_id=pozycja.pozycja_id,
                        faktura_id=faktura_id,
                        rozrachunek_id=rozrachunek_id,
                        dekret_id=int(powiazana["dekret_id"]),
                        rozliczenie_id=rozliczenie_id,
                        kwota=kwota,
                    )
                )
                continue
            if (
                powiazana is not None
                and powiazana["dekret_roznicy_id"] is not None
                and _dekret_czynny(conn, int(powiazana["dekret_roznicy_id"]))
            ):
                # Dekret wpłaty jest stornowany, a różnica kursowa z tej samej zapłaty jeszcze czynna. Nowa wpłata
                # zdjęłaby z nią różnicę drugi raz, więc program odmawia, dopóki różnica nie zostanie stornowana.
                pominiete.append(
                    PominietaPozycja(
                        pozycja_id=pozycja.pozycja_id,
                        powod=(
                            "Wpłata tej pozycji miała dekret, który jest już stornowany, ale jej różnica kursowa "
                            f"(dekret {int(powiazana['dekret_roznicy_id'])}) nadal jest czynna. Storno różnicy "
                            "przed ponownym domknięciem."
                        ),
                    )
                )
                continue
            # Zobowiązanie w walucie obcej: dekret zapłaty zdejmuje kwotę z dnia powstania
            # (złote z dekretu zakupu), a różnica kursowa idzie osobnym dekretem na 755 albo
            # 750. Dekret zapłaty ma wtedy tyle złotych, ile zdjęło zobowiązanie, więc
            # rozliczenie zdejmuje je w całości, a bank i tak zamyka się kwotą wyciągu.
            roznica_kursowa = Decimal("0")
            kwota_zapisu = kwota
            if (
                encja_typ == "faktura_zakupu"
                and ksiegi_rozrachunki.waluta_dekretu(conn, rozrachunek.dekret_id) is not None
            ):
                wynik_roznicy = _roznica_kursowa_zaplaty(
                    conn, rozrachunek=rozrachunek, pozycja=pozycja
                )
                if isinstance(wynik_roznicy, str):
                    pominiete.append(
                        PominietaPozycja(pozycja_id=pozycja.pozycja_id, powod=wynik_roznicy)
                    )
                    continue
                roznica_kursowa = wynik_roznicy
                kwota_zapisu = rozrachunek.pozostalo
            # Dekret wpłaty i rozliczenie rozrachunku POWSTAJĄ RAZEM
            # ALBO WCALE. Bez tego bloku każda z tych dwóch funkcji
            # otwierała WŁASNĄ transakcję zewnętrzną (`ksiegi.dekretacja
            # .zadekretuj` i `ksiegi.rozrachunki.rozlicz` obie zaczynają
            # się od `with transakcja(conn)`), więc dekret wpłaty
            # commitował się PRZED rozliczeniem — a awaria pomiędzy
            # zostawiała w księgach zapis zdejmujący należność z konta
            # rozrachunkowego, o którym rozrachunek nic nie wie:
            # `rozrachunki.zgodnosc_z_ksiega` pokazałaby różnicę, a
            # wiekowanie liczyłoby dług, którego na koncie już nie ma.
            # `with operacja` wyżej transakcji NIE otwiera (patrz
            # `uslugi.wejscie`).
            #
            # Blok obejmuje JEDNĄ pozycję, nie całą pętlę: pozycje
            # wyciągu są od siebie niezależne i awaria na dziesiątej nie
            # ma powodu wycofywać dziewięciu domkniętych wcześniej.
            try:
                with transakcja(conn):
                    wplata = ksiegi_dekretacja.zadekretuj(
                        conn,
                        wzor=wzor,
                        kwoty=KwotyDokumentu(
                            netto=Decimal("0"), vat=Decimal("0"), brutto=kwota_zapisu
                        ),
                        data_operacji=pozycja.data_waluty,
                        data_zaksiegowania=pozycja.data_waluty,
                        opis=f"Wyciąg: {pozycja.opis}".strip(),
                        nip=nip,
                        dokument_id=None,
                        konta=konta_pozycji,
                        # Wpłata zdejmuje dług z konta, na którym leży rozrachunek faktury (może być założone starym kluczem).
                        konto_rozrachunku=konto_rozrachunku,
                    )
                    if wplata.zapis_rozrachunkowy_id is None:  # pragma: no cover
                        # Odmowa, nie `continue`: schemat wpłaty BEZ wiersza
                        # rozrachunkowego zostawiłby sam dekret, czyli
                        # dokładnie połowę operacji, której ten blok pilnuje.
                        raise RuntimeError(
                            f"Schemat {wzor.nazwa!r} nie dał zapisu "
                            "rozrachunkowego, więc nie ma czym rozliczyć "
                            f"rozrachunku {rozrachunek_id}. Dekret wpłaty dla "
                            f"pozycji wyciągu {pozycja.pozycja_id} został "
                            "wycofany."
                        )
                    roznica_dekret_id: int | None = None
                    if roznica_kursowa != 0:
                        roznica = ksiegi_dekretacja.zadekretuj(
                            conn,
                            wzor=ksiegi_dekretacja.schemat("zaplata_dostawcy_roznica_koszt"),
                            kwoty=KwotyDokumentu(
                                netto=Decimal("0"),
                                vat=Decimal("0"),
                                brutto=abs(roznica_kursowa),
                            ),
                            data_operacji=pozycja.data_waluty,
                            data_zaksiegowania=pozycja.data_waluty,
                            opis=f"Różnica kursowa przy zapłacie: {pozycja.opis}".strip(),
                            nip=nip,
                            dokument_id=None,
                            konta=konta_pozycji,
                        )
                        roznica_dekret_id = roznica.dekret_id
                        # Storno zapłaty musi znaleźć swoją różnicę bez zgadywania po kwocie (migracja 0437).
                        conn.execute(
                            "INSERT INTO dekret_roznicy_zaplaty (dekret_roznicy_id, dekret_zaplaty_id) "
                            "VALUES (?, ?)",
                            (roznica_dekret_id, wplata.dekret_id),
                        )
                    rozliczenie_id = ksiegi_rozrachunki.rozlicz(
                        conn,
                        rozrachunek_id=rozrachunek_id,
                        zapis_id=wplata.zapis_rozrachunkowy_id,
                        kwota=None,
                        wyciag_pozycja_id=pozycja.pozycja_id,
                        waluta_pozycji=waluta_pozycji,
                    )
                    # Powiązanie zapisywane w tej samej transakcji co dekret: bez niego kolejne domknięcie po `cofnij`
                    # księgowałoby wpłatę drugi raz. Przy ponownym powstaniu po stornie wiersz zastępuje stary.
                    # Kwota powiązania to kwota ROZLICZONA (z `rozliczenie_rozrachunku`), a nie kwota dekretu: rozrachunek może
                    # mieć mniej do zdjęcia, a ponowne domknięcie rozlicza właśnie tę kwotę.
                    _zapamietaj_wplate_pozycji(
                        conn,
                        pozycja_id=pozycja.pozycja_id,
                        typ=typ,
                        faktura_id=faktura_id,
                        rozrachunek_id=rozrachunek_id,
                        zapis_id=wplata.zapis_rozrachunkowy_id,
                        dekret_id=wplata.dekret_id,
                        dekret_roznicy_id=roznica_dekret_id,
                        rozliczenie_id=rozliczenie_id,
                    )
            except KsiegiError as odmowa:
                # Odmowa domenowa jednej pozycji (zamknięty okres, brak NIP-u, rozliczenie) nie
                # przerywa pozostałych: pozycja idzie do pominiętych z powodem, a nie do wyjątku.
                pominiete.append(PominietaPozycja(pozycja_id=pozycja.pozycja_id, powod=str(odmowa)))
                continue
            domkniete.append(
                DomkniecieRozrachunku(
                    pozycja_id=pozycja.pozycja_id,
                    faktura_id=faktura_id,
                    rozrachunek_id=rozrachunek_id,
                    dekret_id=wplata.dekret_id,
                    rozliczenie_id=rozliczenie_id,
                    kwota=kwota,
                )
            )
    return WynikDomkniecia(
        domkniete=tuple(domkniete), pominiete=tuple(pominiete)
    )


# ---------------------------------------------------------------------
# Zwrot nadpłaty zaliczki i dopłata do zaliczki z wyciągu
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class RuchZaliczkiZWyciagu:
    """Pozycja wyciągu zaksięgowana jako zwrot nadpłaty albo dopłata do zaliczki."""

    pozycja_id: int
    #: Faktura ZAL, na której wpisano ruch (korzeń łańcucha korekt, nie korekta).
    faktura_id: int
    rodzaj: str
    kwota: Decimal
    dekret_id: int


#: Statusy faktury sprzedaży (migracje 0004, 0041, 0067), przy których wpłata zaliczki ma fakturę, na którą się
#: przenosi. 'robocza' i 'odrzucona' nie są w KSeF. 'offline' to faktura wystawiona w trybie awaryjnym, już z numerem.
_STATUSY_ZALICZKI_W_KSEF = frozenset({"wyslana", "przyjeta", "offline"})


def _korzen_zaliczki(conn: sqlite3.Connection, faktura_id: int) -> int:
    """Pierwsza faktura ZAL łańcucha korekt, do którego należy `faktura_id`.

    Wpłata i jej zwroty wiążą się z korzeniem, bo korekta ZAL nie przenosi wpłaty na nową
    fakturę (`koryguj_zadekretuj_i_zasil_rejestr`)."""
    biezaca = faktura_id
    while True:
        wiersz = conn.execute(
            "SELECT seria, koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (biezaca,)
        ).fetchone()
        if wiersz is None:
            raise KsiegiError(f"Nie ma faktury sprzedaży #{biezaca}.", kod="ksiegi.dokument_niespojny")
        if wiersz[1] is None:
            if wiersz[0] != "ZAL":
                raise KsiegiError(
                    f"Faktura #{faktura_id} nie należy do łańcucha faktury zaliczkowej (seria {wiersz[0]}). "
                    "Zwrot i dopłata dotyczą tylko zaliczek.",
                    kod="ksiegi.zaliczka_nie_zal",
                )
            return biezaca
        biezaca = int(wiersz[1])


def nadplata_zaliczki(conn: sqlite3.Connection, korzen_id: int) -> Decimal:
    """Ile odbiorca wpłacił na zaliczkę ponad jej stan po korektach. Dodatnie to nadpłata do zwrotu,
    ujemne to dopłata, której jeszcze nie ma na rachunku.

    Wpłaty to wpłata przy wystawieniu (rola `wplata_zaliczki`) i dopłaty z wyciągu, zwroty z wyciągu
    się od nich odejmują. Wpłata przy wystawieniu leży na kasie (100), rachunku (130) albo rachunku VAT
    (131, MPP, z częścią na 130), więc sumuje się Wn na wszystkich trzech kontach. Stan zaliczki to kwota
    brutto po przyjętych korektach KOR_ZAL."""
    wplata_przy_wystawieniu = conn.execute(
        """
        SELECT COALESCE(SUM(z.kwota_grosze), 0)
          FROM dekret_pomocniczy_faktury AS p
          JOIN dekret AS d ON d.id = p.dekret_id
          JOIN zapis AS z ON z.dekret_id = d.id
         WHERE p.faktura_id = ?
           AND p.rola = 'wplata_zaliczki'
           AND z.konto_numer IN ('100', '130', '131') AND z.strona = 'Wn'
           AND d.status IN ('roboczy', 'zatwierdzony')
           AND d.storno_do_dekretu_id IS NULL
        """,
        (korzen_id,),
    ).fetchone()[0]
    # Ruch, którego dekret storno, nie zmienia już stanu zaliczki, więc nie wlicza się do nadpłaty.
    ruchy = {
        str(rodzaj): int(suma)
        for rodzaj, suma in conn.execute(
            "SELECT z.rodzaj, COALESCE(SUM(z.kwota_grosze), 0) FROM zaliczka_ruch_wyciagu AS z "
            "JOIN dekret AS d ON d.id = z.dekret_id "
            "WHERE z.faktura_id = ? AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL "
            "GROUP BY z.rodzaj",
            (korzen_id,),
        ).fetchall()
    }
    wplacone_grosze = int(wplata_przy_wystawieniu) + ruchy.get("doplata", 0) - ruchy.get("zwrot", 0)
    stan_zaliczki = uslugi_faktury.zaliczki_do_rozliczenia(conn, (korzen_id,))[0].zaliczka.kwota_zaplaty
    return Decimal(wplacone_grosze) / Decimal(100) - stan_zaliczki


def _konto_srodkow_wyciagu(conn: sqlite3.Connection, rachunek_wlasny: str) -> str:
    """Konto środków pieniężnych, na którym leży rachunek wyciągu: 131 dla rachunku VAT, 130 dla bieżącego.

    Rachunek VAT to flaga w kartotece (`rachunek_bankowy.rachunek_vat`, migracja 0524), ustawiana przy rachunku
    własnym. Gdy kartoteka go nie oznacza, program czyta wnioski o przekazanie środków z rachunku VAT (art. 108b
    ustawy o VAT, migracja 0246), bo tam podatnik podaje go jako rachunek VAT. Rachunku, którego nie oznaczono
    ani w kartotece, ani we wniosku, nie da się odróżnić od bieżącego, więc dostaje 130."""
    numer = znormalizuj_rachunek_wlasny(rachunek_wlasny)
    for iban, flaga in conn.execute("SELECT iban, rachunek_vat FROM rachunek_bankowy").fetchall():
        if flaga and znormalizuj_rachunek_wlasny(str(iban)) == numer:
            return "131"
    for (rachunek_vat,) in conn.execute("SELECT rachunek_vat FROM wniosek_rachunek_vat").fetchall():
        if znormalizuj_rachunek_wlasny(str(rachunek_vat)) == numer:
            return "131"
    return "130"


def ksieguj_ruch_zaliczki_z_wyciagu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    faktura_id: int,
    konta: Mapping[str, str] | None = None,
) -> RuchZaliczkiZWyciagu:
    """Pozycja wyciągu jako zwrot nadpłaty zaliczki (kwota ujemna) albo dopłata do niej (dodatnia).

    Program nie zgaduje, którą zaliczkę wpłata dotyczy: wskazuje ją wołający (`faktura_id`, ZAL albo jej
    korekta). Zwrot większy od nadpłaty oddaje pieniądze, których odbiorca nie wpłacił, a dopłata większa
    od niedopłaty przekracza stan zaliczki: obie odmowy padają przed zapisem. Dekret datuje się dniem
    waluty pozycji, jak domknięcie rozrachunków."""
    wymagaj_ksiegi_handlowe(cfg)
    pozycja = conn.execute(
        "SELECT id, data_waluty, kwota, opis, rachunek_wlasny FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    if pozycja is None:
        raise KsiegiError(f"Nie ma pozycji wyciągu #{pozycja_id}.", kod="ksiegi.pozycja_nieznana")
    # Nadpłata i konta zaliczek są w złotych, a kwota z wyciągu w walucie rachunku, więc obca waluta odmawia.
    waluta = waluta_wyciagu(conn, str(pozycja[4]))
    if waluta != "PLN":
        raise KsiegiError(
            f"Pozycja wyciągu #{pozycja_id} jest z rachunku w walucie {waluta or 'nieznanej'}, a nie w złotych. "
            "Zwrot i dopłata zaliczki liczą się w złotych, więc kwota z wyciągu nie nadaje się do dekretu. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_waluta_nie_pln",
        )
    # Zapis zaliczki i zapłata tej samej wpłaty to dwa zapisy naraz: przypisana faktura (albo przydział) zostanie
    # kiedyś zaksięgowana jako zapłata, więc zaliczka odmawia, dopóki przypisanie stoi.
    przypisana = conn.execute(
        """
        SELECT 1 FROM wyciag_pozycja
         WHERE id = ? AND (faktura_sprzedazy_id IS NOT NULL OR faktura_zakupu_id IS NOT NULL)
        UNION ALL
        SELECT 1 FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ?
        UNION ALL
        SELECT 1 FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?
        """,
        (pozycja_id, pozycja_id, pozycja_id),
    ).fetchone()
    if przypisana is not None:
        raise KsiegiError(
            f"Pozycja wyciągu #{pozycja_id} jest przypisana do faktury (albo rozdzielona), więc nie może być też ruchem "
            "zaliczki. Najpierw cofnij przypisanie w banku.",
            kod="ksiegi.pozycja_przypisana",
        )
    # Ruch zaliczki blokuje ponowne zaksięgowanie tylko, dopóki jego dekret jest czynny: storno zwalnia wpłatę.
    uzyta = conn.execute(
        """
        SELECT 1 FROM zaliczka_ruch_wyciagu AS z
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE z.pozycja_id = ? AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL
        UNION ALL
        SELECT 1 FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?
        UNION ALL
        SELECT 1 FROM bank_propozycja_decyzja WHERE pozycja_id = ? AND decyzja = 'zatwierdzona'
        """,
        (pozycja_id, pozycja_id, pozycja_id),
    ).fetchone()
    if uzyta is not None:
        raise KsiegiError(
            f"Pozycja wyciągu #{pozycja_id} jest już zaksięgowana albo rozstrzygnięta w banku jako inna wpłata "
            f"(zwrot, dopłata, rozliczenie rozrachunku albo zatwierdzona propozycja). Dekret NIE POWSTAŁ. Jeśli propozycję "
            f"zatwierdzono przez pomyłkę, cofnij ją poleceniem `bank propozycje cofnij --pozycja {pozycja_id}`, potem powtórz.",
            kod="ksiegi.pozycja_uzyta",
        )
    kwota = Decimal(str(pozycja[2]))
    if kwota == 0:
        raise KsiegiError(
            f"Pozycja wyciągu #{pozycja_id} ma kwotę zerową, więc nie ma czego zaksięgować.",
            kod="ksiegi.zaliczka_kwota_zerowa",
        )
    dzien = date.fromisoformat(str(pozycja[1])[:10])
    korzen = _korzen_zaliczki(conn, faktura_id)
    status_korzenia = str(
        conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (korzen,)).fetchone()[0]
    )
    if status_korzenia not in _STATUSY_ZALICZKI_W_KSEF:
        raise KsiegiError(
            f"Zaliczka #{korzen} ma status '{status_korzenia}': nie jest wysłana ani przyjęta w KSeF, "
            "więc wpłata nie ma faktury, na którą zwrot albo dopłata by się opierał. Dekret NIE POWSTAŁ.",
            kod="ksiegi.zaliczka_nie_w_ksef",
        )
    nadplata = nadplata_zaliczki(conn, korzen)
    if kwota < 0:
        rodzaj = "zwrot"
        if nadplata <= 0 or -kwota > nadplata:
            raise KsiegiError(
                f"Zwrot {-kwota} zł na zaliczkę #{korzen} przekracza nadpłatę. Nadpłata wynosi {nadplata} zł "
                "(wpłaty ponad stan zaliczki po korektach). Zwrot większy od nadpłaty oddałby pieniądze, "
                "których odbiorca nie wpłacił. Dekret NIE POWSTAŁ.",
                kod="ksiegi.zaliczka_zwrot_ponad_nadplate",
            )
        wzor = ksiegi_dekretacja.schemat("zwrot_zaliczki")
    else:
        rodzaj = "doplata"
        if nadplata >= 0 or kwota > -nadplata:
            raise KsiegiError(
                f"Wpływ {kwota} zł na zaliczkę #{korzen} nie jest dopłatą: "
                f"niedopłata wynosi {-nadplata if nadplata < 0 else Decimal('0.00')} zł, a nadpłata "
                f"{nadplata if nadplata > 0 else Decimal('0.00')} zł. Dekret NIE POWSTAŁ.",
                kod="ksiegi.zaliczka_doplata_ponad_niedoplate",
            )
        wzor = ksiegi_dekretacja.schemat("zaliczka_wplata")
    ksiegi_model.wymagaj_okres_otwarty(conn, dzien)
    kwota_zapisu = abs(kwota)
    # Podstawienie z wywołującego wygrywa, bo wskazuje je człowiek; bez niego konto to rachunek, z którego wyciąg.
    konta_zapisu = dict(konta or {})
    konta_zapisu.setdefault("srodki_pieniezne", _konto_srodkow_wyciagu(conn, str(pozycja[4])))
    with operacja(conn, kontekst):
        with transakcja(conn):
            wynik = ksiegi_dekretacja.zadekretuj(
                conn,
                wzor=wzor,
                kwoty=KwotyDokumentu(netto=Decimal("0"), vat=Decimal("0"), brutto=kwota_zapisu),
                data_operacji=dzien,
                data_zaksiegowania=dzien,
                opis=(
                    ("Zwrot zaliczki z wyciągu: " if rodzaj == "zwrot" else "Dopłata do zaliczki z wyciągu: ")
                    + str(pozycja[3])
                ).strip(),
                dokument_id=None,
                konta=konta_zapisu,
            )
            # Wiersz, którego dekret jest stornowany, nie blokuje pozycji, ale zajmuje jej klucz główny. Zdejmuje się
            # go przed zapisem nowego ruchu, a jego treść idzie do dziennika, żeby ślad poprzedniego ruchu został.
            stary = conn.execute(
                """
                SELECT z.dekret_id, z.faktura_id, z.rodzaj, z.kwota_grosze
                  FROM zaliczka_ruch_wyciagu AS z
                  JOIN dekret AS d ON d.id = z.dekret_id
                 WHERE z.pozycja_id = ? AND d.status = 'stornowany'
                """,
                (pozycja_id,),
            ).fetchone()
            if stary is not None:
                conn.execute("DELETE FROM zaliczka_ruch_wyciagu WHERE pozycja_id = ?", (pozycja_id,))
                core_dziennik.zapisz(
                    conn,
                    operacja="zaliczka_ruch_wyciagu_zastapienie",
                    encja="wyciag_pozycja",
                    encja_id=pozycja_id,
                    dane_przed={
                        "dekret_id": int(stary[0]),
                        "faktura_id": int(stary[1]),
                        "rodzaj": str(stary[2]),
                        "kwota": str((Decimal(int(stary[3])) / 100).quantize(Decimal("0.01"))),
                    },
                )
            conn.execute(
                "INSERT INTO zaliczka_ruch_wyciagu (pozycja_id, dekret_id, faktura_id, rodzaj, kwota_grosze) "
                "VALUES (?, ?, ?, ?, ?)",
                (pozycja_id, wynik.dekret_id, korzen, rodzaj, int(kwota_zapisu * 100)),
            )
    return RuchZaliczkiZWyciagu(
        pozycja_id=pozycja_id,
        faktura_id=korzen,
        rodzaj=rodzaj,
        kwota=kwota_zapisu,
        dekret_id=wynik.dekret_id,
    )
