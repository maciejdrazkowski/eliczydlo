"""Adaptery wywołań domenowych do jednolitej sygnatury oczekiwanej przez
`watek_bazy.WatekBazy` (`polecenie(cfg, conn, *args, **kwargs)`).

Funkcje domenowe mają różne sygnatury — część nie potrzebuje `cfg`
(np. `kpir.widok.wiersze_roku(conn, rok)`), część tak
(`uslugi.pulpit.dane_pulpitu(cfg, conn, rok)`). Każdy adapter tutaj to
WYŁĄCZNIE przełożenie argumentów na wywołanie funkcji domenowej — zero
logiki, zero decyzji, żeby kolejka wątku roboczego mogła wołać wszystko
jednym, jednolitym protokołem.

SZESNAŚCIE wyjątków, nazwanych i policzonych.

1. `pobierz_faktury_sprzedazy` — dwie funkcje liczące braki faktury.
2. `dokoncz_ksiegowanie` — wpis KPiR albo dekret z rozrachunkiem.
3. `wystaw_fakture` — `wystaw_i_zaksieguj` albo
   `wystaw_zadekretuj_i_zasil_rejestr`.
4. `zaksieguj_odpis` — kolumna 15 KPiR albo dekret Wn 400 / Ma 070.
5. `domknij_miesiac` — pieczęć miesiąca KPiR albo miękkie domknięcie
   miesiąca spółki.
6. `wznow_plan_faktury` — domknięcie księgowania faktury z planu: wpis
   KPiR albo dokończenie dekretacji z terminem rozrachunku.
7. `wystaw_fakture_z_planu` — sprawdzenie przed numerem po torze faktury:
   owijka KPiR albo lustro toru ksiąg (`uslugi.ksiegi_dokumenty
   .sprawdz_przed_numerem`).
8. `wystaw_zaliczke_lub_rozliczenie` — ZAL i ROZ idą torem wybranym po
   `prowadzi_ksiegi_handlowe`: KPiR wpisem, spółka dekretem (wpłata zaliczki,
   VAT od zaliczki, rozliczenie w ROZ). To jedyne wejście do wystawienia ZAL/ROZ,
   więc okno, strona i CLI idą tą samą drogą.
9. `koryguj_fakture` — korekta FV, ZAL albo ROZ: tor wybiera `prowadzi_ksiegi_handlowe`
   (KPiR wpisem, spółka storno dekretów i nowym dekretem). Okno, strona i CLI idą tą samą drogą.
10. `pobierz_zrodla_wyliczen` — źródła kroku 4 Wyliczeń (okno i strona): spółka z księgami
   handlowymi dostaje pustą krotkę, JDG wpisy KPiR. Wyliczenie kwot się udało, więc ekran nie
   może tu dostać odmowy KPiR, której spółka i tak nie ma; odmowa zostaje w `pobierz_wiersze_ksiegi`.
11. `lista_interpretacji` — rejestr interpretacji: czysty odczyt. Tor idzie do `podatki.ordynacja`
   jako argument, bo ta warstwa nie widzi `cfg`; adapter tylko przekazuje predykat, nie wybiera kompozycji.
12. `zapisz_zmiane_interpretacji` — od daty zmiany liczy się ochrona z art. 14k-14m Ordynacji. Tor idzie
   do `uslugi.ordynacja` jako `ksiegi_handlowe`; adapter tylko przekazuje predykat, nie wybiera kompozycji.
13. `sprawdz_zaliczke_z_formularza` — odmowy ZAL i ROZ przed kolejką: termin ROZ wymaga tylko spółka
    (rozrachunek z odbiorcą), więc to sprawdzenie pyta o tor tak samo, jak wystawienie w punkcie 8.
14. `_odmow_9a_w_spolce` — potwierdzenie art. 9a z formularza: spółka (księgi handlowe, CIT) dostaje odmowę,
    JDG przechodzi. Woła ją `wystaw_zaliczke_lub_rozliczenie` (punkt 8) i `sprawdz_zaliczke_z_formularza` (punkt 13),
    więc pytanie o tor idzie tym samym predykatem `prowadzi_ksiegi_handlowe`.
15. `pobierz_plan_odpisow` — plan odpisów: spółka dostaje raty bilansowe z `uslugi.ksiegi`, KPiR plan
    z podatkowej stawki. Tor wybiera `prowadzi_ksiegi_handlowe`, bo to dwa różne obliczenia.
16. `stornuj_odpis` — storno odpisu KPiR za miesiąc; spółka dostaje odmowę z drogą przez storno
    dekretu. Tor wybiera `prowadzi_ksiegi_handlowe`, bo księga handlowa nie ma wpisu KPiR.

Każdy z nich wybiera kompozycję toru księgowego po `cfg`, bo tor KPiR i
tor ksiąg rachunkowych mają dla tych czynności DWIE różne kompozycje w
warstwie usług, a żadna z nich nie ma prawa zawołać drugiej —
uzasadnienie w docstringach tamtych funkcji. Wybór jest tam, gdzie w
wierszu poleceń: w powłoce, nie w module domenowym. Pytanie o tor idzie
w KAŻDYM z nich przez `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe`
— jeden predykat, nie `cfg.rodzaj_ksiegi`. Poza tymi szesnastoma
miejscami zasada „zero decyzji" obowiązuje bez wyjątku, a zupełności tej
listy pilnuje `test_architektura.py`.

Częścią tego protokołu jest `kontekst: Kontekst` — koperta z NIP-em
podmiotu, identyfikatorem polecenia i powodem operacji. Przyjmują ją
WSZYSTKIE adaptery, także czysto odczytowe, które ją po prostu
ignorują. Dzięki temu `watek_bazy` woła każde polecenie dokładnie tak
samo i nie musi wiedzieć, które z nich zmienia bazę. Gdyby część
adapterów koperty nie brała, wątek roboczy musiałby trzymać listę
wyjątków — a taka lista rozjeżdża się z rzeczywistością przy pierwszej
zmianie w warstwie usług i rozjeżdża się po cichu."""

from __future__ import annotations

from typing import Any

import hashlib
import re
import shutil
import sqlite3
import tempfile
from datetime import UTC, date, datetime
from glob import escape as glob_escape
from pathlib import Path
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Callable, Literal, cast, get_args

# `Decimal`, `httpx` i wiersz sprawozdania domeny TYLKO dla adnotacji
# Import pod `TYPE_CHECKING` nie istnieje w
# czasie działania, więc adapter nadal nie ma czym liczyć — reguła 3
# testu architektury pilnuje importów wykonywanych i ten blok pomija.
# Kwoty przychodzą tu gotowe (z usługi albo z `core.kwoty.parsuj_kwote`
# w ekranie) i są tylko przekazywane dalej.
if TYPE_CHECKING:
    from decimal import Decimal

    import httpx

    from eliczydlo.uslugi.straty import WierszStraty

    from eliczydlo.faktury.model import DaneZaliczki as DaneZaliczkiFaktury

    from eliczydlo.ksiegi.model import OkresObrotowy
    from eliczydlo.ksiegi.sprawozdanie import (
        WierszSprawozdania as WierszSprawozdaniaDomeny,
    )
    from eliczydlo.uslugi.podatki import DaneEwidencjiWplat
    from eliczydlo.podatki.maly_podatnik import KursMalego
    from eliczydlo.podatki.zaliczki_sposob import PodstawaUproszczona
    from eliczydlo.kpir.roznice_kursowe import WierszDoPoprawy

from eliczydlo.bank import reguly as bank_reguly
from eliczydlo.bank import salda as bank_salda
from eliczydlo.bank.dopasowanie import (
    Kandydat,
    ParaBezRoznicyKursowej,
    PozycjaNierozliczona,
    ZaplataBezZnacznikaMpp,
    WierszDoPrzejrzenia,
    ZaplataBezDatyZlecenia,
)
from eliczydlo.bledy import FakturyError, KonfiguracjaError, KpirError, KsiegiError, NieprawidloweDaneError
from eliczydlo import __version__
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core import zegar
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import (
    formatuj_kwote,
    formatuj_procent,
    liczba_dziesietna,
    parsuj_kwote,
    parsuj_procent,
    parsuj_proporcje_procent,
    parsuj_proporcje_ulamek,
)
from eliczydlo.bledy import BankError, BladFormularzaFakturyError, FakturyError, OssError, PodatkiError, RozliczenieError
from eliczydlo.core.stop_9a import sprawdz as stop_9a_sprawdz
from eliczydlo.dokumenty.model import Dokument
from eliczydlo.edeklaracje.bramka import rok_kwoty_autoryzujacej
from eliczydlo.faktury.model import (
    ROLA_PODMIOT3_GV,
    ROLA_PODMIOT3_JST,
    DaneFaktury,
    PodgladZaliczki,
    PozycjaFaktury,
    podsumuj_pozycje,
    podsumuj_rozliczenie,
    podsumuj_zaliczke,
)
from eliczydlo.faktury.numeracja import Seria
from eliczydlo.faktury.widok import (

    SzkicDoWznowienia,
    WierszFaktury,
    faktury_roku,
    szkic_do_wznowienia,
)
from eliczydlo.faktury.wystaw import (
    FakturaOdrzuconaError,
    OfflinePrzypadek,
    PodsumowaniePonowienia,
    TrybWystawienia,
    WynikPonowienia,
    polecenie_zamiast_zamknietego_szkicu,
)
from eliczydlo.jpk import uzgodnienie as jpk_uzgodnienie
from eliczydlo.jpk.bramka import TrybAutoryzacji
from eliczydlo.jpk.dane import DaneKwartaluV7K
from eliczydlo.jpk.dane import DaneOkresuJPK
from eliczydlo.jpk.dane import zbierz as jpk_zbierz
from eliczydlo.jpk.dane import zbierz_kwartal as jpk_zbierz_kwartal
from eliczydlo.jpk.kr_pd import PodgladKrPd
from eliczydlo.jpk.podglad import PodgladJPK, PodgladUPO
from eliczydlo.jpk.pkpir import WynikGeneracjiPKPIR
from eliczydlo.jpk.st import WynikGeneracjiST
from eliczydlo.jpk.uzgodnienie import RaportUzgodnienia
from eliczydlo.jpk.v7k import WYKLUCZENIA_KWARTALNE, WynikGeneracjiV7K, ostrzezenie_kwartalne
from eliczydlo.jpk.v7m import WynikGeneracji
from eliczydlo.klienci import formularze_faktury
from eliczydlo.kontrahenci.bialalista import KomunikatKosztu, WynikRachunku, WynikWeryfikacji

from eliczydlo.kontrahenci.gus import WynikGus
from eliczydlo.kontrahenci.vies import WynikVies
from eliczydlo.kontrahenci.cache import KontrahentCache
from eliczydlo.kontrahenci.cache import wszyscy as kontrahenci_wszyscy
from eliczydlo.kpir import widok as kpir_widok
from eliczydlo.kpir.stan import StanKsiegi, stan_ksiegi
from eliczydlo.kpir.srodki_trwale import (

    PozycjaPlanuOdpisow,
    WierszSrodkaTrwalego,
)
from eliczydlo.kpir.srodki_trwale import plan_odpisow as kpir_plan_odpisow
from eliczydlo.kpir.srodki_trwale import (

    wszystkie_srodki_trwale as kpir_wszystkie_srodki_trwale,
)
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.kpir.widok import WierszKpir, wiersze_roku
from eliczydlo.kpir.reguly import PropozycjaReguly, RegulaZakupu
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.ksiegi import reguly_konta as ksiegi_reguly_konta
from eliczydlo.ksiegi.wycena_zobowiazan import Wycena, WynikWyceny
from eliczydlo.ksiegi.zamkniecie import WynikZamknieciaOkresu
from eliczydlo.ksef import certyfikaty as ksef_certyfikaty
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef.pull import WynikPull
from eliczydlo.ksef.zbiorcze import WynikZbiorczych
from eliczydlo.ksef.widok import WierszFakturyZakupu, faktury_zakupu_roku
from eliczydlo.kursy.nbp import WynikKursu, kurs_obowiazujacy
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.podatki import pit37 as podatki_pit37
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import pit36_ulgi, pit36l_roczny
from eliczydlo.podatki import skladka_roczna
from eliczydlo.podatki.cit import (
    CzestotliwoscZaliczek,
    PotwierdzenieStawki,
    RODZAJE_ROZNIC,
    RodzajRoznicy,
    StatusPodatnika,
)
from eliczydlo.podatki import danina_solidarnosciowa
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.podatki.danina_solidarnosciowa import DaninaSolidarnosciowa
from eliczydlo.podatki.pit36l_roczny import DaneRoczneP36L
from eliczydlo.podatki.rejestr_regul import Regula
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.rejestr_vat.model import PodstawaCzesciowego, PrawoDoOdliczenia
from eliczydlo.uslugi import backup as uslugi_backup
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from eliczydlo.uslugi import umowy as uslugi_umowy
from eliczydlo.uslugi import wyposazenie as uslugi_wyposazenie
from eliczydlo.dokumenty.umowy import Umowa
from eliczydlo.uslugi import edeklaracje as uslugi_edeklaracje
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd
from eliczydlo.uslugi import kalendarz as uslugi_kalendarz
from eliczydlo.uslugi import mail as uslugi_mail
from eliczydlo.ksef.zbiorcze import WygenerowanyIdentyfikator
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import teka as uslugi_teka
from eliczydlo.uslugi import ile_odlozyc as uslugi_ile_odlozyc
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.faktury import kartoteka as fak_kartoteka
from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.uslugi import zamkniecie_okresu as uslugi_zamkniecie_okresu
from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza_gotowki
from eliczydlo.uslugi import os_podatkow as uslugi_os_podatkow
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import estonski as uslugi_estonski
from eliczydlo.uslugi import maly_podatnik as uslugi_maly_podatnik
from eliczydlo.uslugi import sme as uslugi_sme
from eliczydlo.uslugi import zaliczki_sposob as uslugi_zaliczki_sposob
from eliczydlo.uslugi import pozyczka_wspolnika as uslugi_pozyczka
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import pit37 as uslugi_pit37
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import nadplaty as uslugi_nadplaty
from eliczydlo.podatki.wspolnik import OkresWspolnika
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie
from eliczydlo.uslugi import postepowania as uslugi_postepowania
from eliczydlo.uslugi import cit8 as uslugi_cit8
from eliczydlo.uslugi import podmiot as uslugi_podmiot
from eliczydlo.uslugi import podsumowanie as uslugi_podsumowanie
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import inicjacja as uslugi_inicjacja
from eliczydlo.uslugi import rejestr_podmiotow as uslugi_rejestr_podmiotow
from eliczydlo.uslugi import ift as uslugi_ift
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi import zakupy_zagraniczne as uslugi_zakupy_zagraniczne
from eliczydlo.uslugi import wezwania as uslugi_wezwania
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import wynagrodzenie_platnika as uslugi_wynagrodzenie
from eliczydlo.uslugi import ustawienia as uslugi_ustawienia
from eliczydlo.uslugi import wydruk_pit36l_xml as uslugi_wydruk_pit36l_xml
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy
from eliczydlo.uslugi import aktualizacje as uslugi_aktualizacje
from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje_organu
from eliczydlo.uslugi import sprawy_urzedu as uslugi_sprawy_urzedu
from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat
from eliczydlo.uslugi.decyzje_organu import DecyzjaOrganu
from eliczydlo.uslugi.aktualizacje import WynikSprawdzenia
from eliczydlo.uslugi.backup import StanKopii, WynikProbnegoOdtworzenia, ZrzutLokalny
from eliczydlo.uslugi.bank import (
    WierszRachunku,
    WynikDopasowania,
    WynikRozstrzygniecia,
    WynikZatwierdzeniaPropozycji,
)
from eliczydlo.uslugi.diagnostyka import StanSystemu
from eliczydlo.uslugi.dokumenty import PorownanieDuplikatu
from eliczydlo.uslugi.edeklaracje import WynikWyslania
from eliczydlo.uslugi.faktury import (

    WynikDokonczenia,
    WynikWykonaniaZaliczki,
    WynikWystawieniaIZaksiegowania,
)
from eliczydlo.uslugi.jpk import WynikWysylkiIZapisu
from eliczydlo.uslugi.jpk_kr_pd import StanZer, WynikGeneracjiKrPd
from eliczydlo.uslugi.kontrahenci import FakturaDoSprawdzenia
from eliczydlo.uslugi.kontrahenci import WierszKontrahenta, WpisWeryfikacji
from eliczydlo.uslugi.ksiegi_dokumenty import WynikWystawieniaIZadekretowania
from eliczydlo.uslugi.kpir import WynikOdpisu, WynikZaksiegowaniaZakupu
from eliczydlo.uslugi.ksiegi_dokumenty import (

    WynikDekretacjiFaktury,
    WynikDekretacjiZakupu,
    WynikDokonczeniaDekretacji,
    WynikDomkniecia,
)
from eliczydlo.uslugi.place import StopaWypadkowa, UmowaPlacowa
from eliczydlo.uslugi.podatki import DaneSkladkiZdrowotnej, DaneZaliczki
from eliczydlo.uslugi.podatki import DaneProfiliPodatkowych, WpisHistorii, WynikZapisuProfilu
from eliczydlo.uslugi.podatki import ProfilUbezpieczonego
from eliczydlo.uslugi.podmiot import OpisSrodowiska
from eliczydlo.uslugi.pulpit import DanePulpitu, dane_pulpitu
# `uslugi.historia` i `uslugi.skrzynka` WYŁĄCZNIE pod nazwą modułu, nigdy
# `from … import WpisHistorii`: `uslugi.podatki.WpisHistorii` (wiersz
# historii składki zdrowotnej) jest już zaimportowany wyżej pod tą samą
# nazwą i drugi import po cichu nadpisałby pierwszy. Dwa różne typy o
# jednej nazwie w jednym module to nie jest ryzyko teoretyczne — to jest
# `AttributeError` w adnotacji, którą mypy sprawdzi dopiero, gdy ktoś jej
# użyje.
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import historia as uslugi_historia
from eliczydlo.uslugi import import_historii as uslugi_import_historii
from eliczydlo.uslugi import monitoring as uslugi_monitoring
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import vat_rr as uslugi_vat_rr
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.sytuacje import silnik as uslugi_sytuacje
from eliczydlo.uslugi.sytuacje import zapis as uslugi_sytuacje_zapis
from eliczydlo.podatki import karty_sytuacji as podatki_karty_sytuacji
from eliczydlo.uslugi import straty as uslugi_straty
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import oss as uslugi_oss
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import towary_ue as uslugi_towary_ue
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat
from eliczydlo.uslugi import przeksztalcenie as uslugi_przeksztalcenie
from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci
from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie
from eliczydlo.uslugi import podatki_lokalne as uslugi_podatki_lokalne
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi import formularz_faktury as uslugi_formularz
from eliczydlo.podatki.wspolnicy import ZaliczkaWspolnika
from eliczydlo.uslugi import zmiana_danych_podmiotu as uslugi_zmiana_danych
from eliczydlo.uslugi import sprzedaz_widok as uslugi_sprzedaz
from eliczydlo.uslugi.ustawienia import DaneFirmy, WynikZapisu, ZmianaUstawienia
from eliczydlo.wyposazenie.model import Wyposazenie


def pobierz_dane_pulpitu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> DanePulpitu:
    """`dzisiaj` (domyślnie dzień z zegara komputera) pozwala stronie podać
    ten sam dzień, z którego liczy „za N dni” — lista terminów i napis obok
    nich nie mogą liczyć z dwóch różnych dat."""
    return dane_pulpitu(cfg, conn, rok, dzisiaj=dzisiaj)

def pobierz_dane_pulpitu_z_kopii(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> DanePulpitu:
    """Pulpit bez połączenia z serwerem: ta sama funkcja, z kopią laptopa. Zaległości VAT bez XML zakupu idą do
    `nie_sprawdzono` z powodem, a nie do kwoty."""
    return dane_pulpitu(cfg, conn, rok, dzisiaj=dzisiaj, z_kopii=True)


def pobierz_stan_ksiegi(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> StanKsiegi:
    """Stan roku księgi (miesiące z sumami i zamknięciem) bez reszty pulpitu:
    to samo, co drukuje `kpir status`."""
    return stan_ksiegi(conn, rok)


def pobierz_wiersze_ksiegi(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[WierszKpir, ...]:
    # Spółka prowadzi księgi handlowe: KPiR dla niej nie istnieje, więc odmowa ta sama co w CLI.
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    return wiersze_roku(conn, rok)


def pobierz_zrodla_wyliczen(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[WierszKpir, ...]:
    """Wpisy księgi, z których ekran Wyliczeń (strona i okno) bierze „źródła” kroku 4.

    Spółka z księgami handlowymi nie ma KPiR, więc nie ma też źródeł: pusta krotka, bez odmowy.
    Ekran Wyliczeń nie może dostać odmowy KPiR, bo wyliczenie kwot się już udało. Odmowa dla
    odczytu wierszy zostaje w `pobierz_wiersze_ksiegi` (MCP i okno księgi)."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ()
    return wiersze_roku(conn, rok)


def eksportuj_ksiege(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> Path | None:
    return uslugi_kpir.eksportuj_ksiege(cfg, conn, rok)


def zaksieguj_przychod(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_zdarzenia: date,
    nip_kontrahenta: str,
    nazwa_kontrahenta: str = "",
    opis_wpisu: str,
    kwota: str,
    nr_dowodu: str,
    potwierdzono_9a: bool = False,
) -> uslugi_kpir.WynikZaksiegowaniaPrzychodu:
    """Ręczny przychód KPiR bez faktury (`kpir zaksieguj przychod`). Okno i strona
    wołają tę samą usługę co CLI. Miesiąc wpisu to miesiąc daty zdarzenia, a kwota
    przychodzi napisem z formularza. Dowód jest wymagany: pusty numer to odmowa,
    nie wartość domyślna. Opis wpisu nazywa się `opis_wpisu`, bo okno przekazuje
    `opis` do `KontekstPowloki.wyslij` jako opis zlecenia w kopercie."""
    return uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=data_zdarzenia.year,
        miesiac=f"{data_zdarzenia.year:04d}-{data_zdarzenia.month:02d}",
        data_zdarzenia=data_zdarzenia,
        nip_kontrahenta=nip_kontrahenta,
        nazwa_kontrahenta=nazwa_kontrahenta,
        opis=opis_wpisu,
        kwota_netto=parsuj_kwote(kwota),
        nip_pracodawcow=cfg.nip_pracodawcow,
        potwierdzono_9a=potwierdzono_9a,
        nr_dowodu=nr_dowodu.strip(),
    )


def drukuj_ksiege(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int) -> Path | None:
    """Wydruk PDF księgi KPiR za rok (`kpir wydruk`). `None`, gdy księga roku nie ma wpisów."""
    return uslugi_kpir.drukuj_ksiege(cfg, conn, rok)


def eksportuj_srodki_trwale(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> Path | None:
    """Re-eksport ewidencji środków trwałych (`kpir eksportuj srodki-trwale`, `srodki-trwale eksportuj`)."""
    return uslugi_kpir.eksportuj_srodki_trwale(cfg, conn)


def eksportuj_zamkniecia(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> Path | None:
    """Re-eksport zamknięć miesięcy KPiR (`kpir eksportuj zamkniecia`)."""
    return uslugi_kpir.eksportuj_zamkniecia(cfg, conn)


def eksportuj_rejestr_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rodzaj: str, rok: int
) -> Path | None:
    """Plik rejestru VAT sprzedaży albo zakupu za `rok` (`rejestr-vat eksportuj-sprzedaz|zakup`).
    Usługa pisze tylko plik tego roku, więc otwarty plik innego roku nie przerywa eksportu; `None`, gdy rejestr roku jest pusty.
    Inny `rodzaj` to odmowa: rejestr nie ma trzeciego rodzaju."""
    if rodzaj == "sprzedaz":
        pliki = uslugi_rejestr_vat.eksportuj_sprzedaz(cfg, conn, rok)
    elif rodzaj == "zakup":
        pliki = uslugi_rejestr_vat.eksportuj_zakup(cfg, conn, rok)
    else:
        raise NieprawidloweDaneError(f"Rejestr VAT {rodzaj!r}: wybierz sprzedaż albo zakup.", kod="rejestr_vat.rodzaj")
    nazwa = f"rejestr-vat-{rodzaj}-{rok}.csv"
    return next((p for p in pliki if p.name == nazwa), None)


def eksportuj_wyciagi(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int) -> Path | None:
    """Plik `wyciagi-{rok}.csv` z pozycjami wyciągów (`bank eksportuj`). Usługa pisze tylko lata podane w zbiorze,
    więc inny rok nie przerywa eksportu; `None`, gdy wyciągi roku nie mają pozycji."""
    nazwa = f"wyciagi-{rok}.csv"
    return next((p for p in uslugi_bank.eksportuj_wyciagi(cfg, conn, lata={rok}) if p.name == nazwa), None)


# --- Faktury sprzedaży ---


def pobierz_faktury_sprzedazy(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[WierszFaktury, ...]:
    """WYJĄTEK 1 z pięciu od zasady „zero decyzji" tego pliku (lista
    w nagłówku modułu), z tego samego
    powodu co `wystaw_fakture` niżej: dwa tory księgowe mają DWIE różne
    funkcje usługowe liczące, czego fakturze brakuje, i żadna nie ma
    prawa zawołać drugiej (każda zaczyna się od własnej bramy).

    Wybór stoi w powłoce, tak samo tutaj, jak w
    `__main__._polecenie_faktury_niezaksiegowane` (`__main__.py:2632`) —
    dokładnie jedno rozgałęzienie, po `cfg`, bez własnego liczenia.

    Bez tego rozgałęzienia ekran „Faktury sprzedaży" spółki NIE ŁADOWAŁ
    LISTY: od `wiersze_roku_z_brakami` zaczyna się bramą
    `wymagaj_kpir`, więc okno spółki dostawało odmowę zamiast wierszy,
    a przycisk „Zadekretuj" był nieosiągalny."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return uslugi_ksiegi_dokumenty.wiersze_roku_z_brakami_w_ksiegach(cfg, conn, rok)
    return uslugi_faktury.wiersze_roku_z_brakami(cfg, conn, rok)


def pobierz_fakture_sprzedazy(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, *, kontekst: Kontekst
) -> WierszFaktury | None:
    """Jedna faktura sprzedaży po id z tym samym rozgałęzieniem na KPiR i księgi co `pobierz_faktury_sprzedazy`.
    `None`, gdy faktury nie ma. Czyta tylko tę fakturę, więc karta faktury nie liczy braków całego roku."""
    return uslugi_sprzedaz.wiersz_faktury(cfg, conn, faktura_id)


def pobierz_sprzedaz_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_sprzedaz.SprzedazMiesiaca:
    """Sprzedaż miesiąca dla okna i strony: ta sama usługa co `faktury miesiac`. Termin płatności idzie z XML,
    więc odczyt stoi na serwerze. Dzień i środowisko biorą się z zegara i configu, nie z formularza."""
    return uslugi_sprzedaz.sprzedaz_miesiaca(
        cfg,
        conn,
        okres,
        dzisiaj=zegar.teraz().date(),
        srodowisko=cfg.ksef_srodowisko_domyslne,
    )


def pobierz_dane_zastepczej(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, *, kontekst: Kontekst
) -> uslugi_sprzedaz.DaneZastepczej:
    """Dane odrzuconej faktury do formularza zastępczej. Ta sama usługa co `faktury wystaw --zastepuje`."""
    return uslugi_sprzedaz.dane_zastepczej(conn, faktura_id)


def pobierz_panel_faktury(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, *, kontekst: Kontekst
) -> uslugi_sprzedaz.PanelFaktury | None:
    """Karta jednej faktury sprzedaży dla okna, strony i CLI `faktury panel`. `None`, gdy faktury nie ma. Pozycje
    i termin dosyłki idą z XML na serwerze, więc odczyt stoi w `ODCZYTY_SERWERA`."""
    return uslugi_sprzedaz.panel_faktury(
        cfg,
        conn,
        faktura_id,
        dzisiaj=zegar.teraz().date(),
        srodowisko=cfg.ksef_srodowisko_domyslne,
    )


def pobierz_faktury_do_doslania(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_ksef.FakturaDoDoslania, ...]:
    """Faktury offline czekające na dosłanie z terminem dosyłki: ta sama lista co `ksef dosylka --lista`."""
    return uslugi_ksef.faktury_do_doslania(conn, zegar.teraz().date())


def podsumowanie_ponowienia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
) -> PodsumowaniePonowienia:
    """Odczyt przed ponowieniem: numer, środowisko próby i data P_1 z zapisanej treści, z ostrzeżeniem o dacie. Okno i strona
    czytają go przez wątek roboczy, a CLI `faktury ponow-wysylke` tą samą funkcją, więc potwierdzenie pokazuje to samo co
    wysyłka. Odczyt nic nie zapisuje; `kontekst` jest tu tylko dla spójności sygnatury z resztą adapterów."""
    return uslugi_faktury.podsumowanie_ponowienia(cfg, conn, faktura_id, dzisiaj=zegar.teraz().date())


def dokoncz_ksiegowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    termin: date | None = None,
    gtu: frozenset[str] | None = None,
    tp: bool | None = None,
    forma_zaplaty: str | None = None,
) -> WynikDokonczenia | WynikDokonczeniaDekretacji:
    """WYJĄTEK 2 z pięciu od zasady „zero decyzji" tego pliku (lista
    w nagłówku modułu).

    Te same dwie funkcje usługowe, co `faktury dokoncz-ksiegowanie`
    w wierszu poleceń (reguła 4, `__main__.py:2686-2712`) — tor KPiR
    dopisuje wpis KPiR, tor ksiąg DEKRET.

    `termin` dotyczy WYŁĄCZNIE toru ksiąg: dekret zakłada rozrachunek
    z odbiorcą, a rozrachunek ma datę wymagalności. Brak terminu kończy
    się odmową Z USŁUGI (`wymagaj_terminu_platnosci`, to samo zdanie co
    w wierszu poleceń), nigdy podstawieniem dzisiejszej daty — reguła
    twarda 5. Tor KPiR ten argument ignoruje: `dokoncz_ksiegowanie`
    nie zakłada rozrachunku i nie ma gdzie zapisać terminu.

    `gtu` i `tp` to oznaczenia dla rejestru VAT. Faktura z zapisanymi oznaczeniami bierze zapisane,
    a podane inne są odmową. Faktura bez zapisanych oznaczeń wymaga podania obu (`None` to brak podania).

    `forma_zaplaty` dotyczy WYŁĄCZNIE toru ksiąg i tylko ZAL: dekret zaliczki zapisuje wpłatę na konto tej formy.
    Na KPiR i przy innych fakturach jest ignorowana, jak przy wystawieniu."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return uslugi_ksiegi_dokumenty.dokoncz_dekretacje(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst,
            termin=uslugi_ksiegi_dokumenty.wymagaj_terminu_platnosci(termin),
            gtu=gtu,
            tp=tp,
            forma_zaplaty=(forma_zaplaty or "").strip() or None,
        )
    return uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst, gtu=gtu, tp=tp)


def lista_zaliczek_bez_przychodu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[uslugi_faktury.ZaliczkaNierozliczona]:
    """Zaliczki, które czekają na przychód w KPiR: na fakturę ROZ albo na wykonanie zamówienia. Tylko odczyt."""
    return uslugi_faktury.zaliczki_nierozliczone(conn)


def zaksieguj_wykonanie_zaliczki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zaliczki_ids: tuple[int, ...],
    *,
    data_wykonania: date,
    kontekst: Kontekst,
) -> WynikWykonaniaZaliczki:
    """`faktury wykonanie-zaliczki`: przychód z zaliczek, które pokryły całe zamówienie.

    Ta sama funkcja usługi co wiersz poleceń (reguła 4 AGENTS.md), więc okno i strona mają tę samą drogę."""
    return uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, zaliczki_ids, data_wykonania=data_wykonania, kontekst=kontekst
    )


def wyslij_fakture_email(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    odbiorcy: tuple[str, ...],
    *,
    kontekst: Kontekst,
    tresc: str | None = None,
    klient: uslugi_mail.KlientSMTP | None = None,
) -> uslugi_mail.WynikWysylkiMaila:
    """Faktura PDF+XML mailem przez SMTP — `uslugi.mail.wyslij_fakture`.
    `klient` to transport wstrzykiwany w testach; kolejka i okno go nie
    podają. Strona zleca ten adapter rodzajem `faktura_email` przez
    `uslugi.kolejka.zlec` (strona nie ma sieci), okno i wiersz poleceń
    wołają go wprost. Połączenie SMTP następuje wyłącznie po poleceniu
    właściciela — rodzaj nie jest nigdzie zaplanowany w tle."""
    return uslugi_mail.wyslij_fakture(
        cfg,
        conn,
        faktura_id=faktura_id,
        odbiorcy=odbiorcy,
        kontekst=kontekst,
        tresc=tresc,
        klient=klient,
    )


def przygotuj_wezwanie_do_zaplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    na_dzien: date | None,
    *,
    kontekst: Kontekst,
) -> uslugi_wezwania.PropozycjaWezwania:
    """Wyliczenie wezwania do zapłaty BEZ żadnego zapisu: odsetki
    ustawowe za opóźnienie w transakcjach handlowych, próg rekompensaty
    i dzień, którego kurs euro trzeba pobrać modułem kursów NBP
    (`pobierz_kurs_nbp` wyżej). Kurs sam nie jest tu pobierany: sieć
    działa tylko na polecenie, a zatwierdzenie zostaje po stronie
    człowieka — tak jak przy `wystaw_wezwanie_do_zaplaty` niżej.
    Bez `na_dzien` liczy na dziś."""
    return uslugi_wezwania.przygotuj(
        cfg, conn, faktura_id, na_dzien, kontekst=kontekst
    )


def wystaw_wezwanie_do_zaplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    na_dzien: date,
    z_rekompensata: bool = False,
    kurs_tekst: str = "",
    tabela: str = "",
    data_kursu_tekst: str = "",
    termin_dni: int = uslugi_wezwania.TERMIN_DNI_DOMYSLNE,
    zalozenia_potwierdzone: bool = False,
    kontekst: Kontekst,
) -> uslugi_wezwania.WynikWezwania:
    """Wystawienie wezwania do zapłaty (PDF) dla nieopłaconej faktury
    sprzedaży — wspólna droga CLI (`faktury wezwanie-wystaw`), okna
    i strony. Rekompensata 40/70/100 euro (art. 10 ustawy o
    przeciwdziałaniu nadmiernym opóźnieniom w transakcjach handlowych)
    wymaga ZATWIERDZONEGO kursu euro: wartości, numeru tabeli i dnia
    publikacji z tabeli A NBP. Te trzy pola przychodzą tu tylko z
    człowieka; funkcja sam ich nie pobiera ani nie wpisuje. Założenia
    wezwania (`uslugi_wezwania.ZALOZENIA_WEZWANIA`) człowiek potwierdza
    przy każdym wystawieniu."""
    return uslugi_wezwania.wystaw(
        cfg,
        conn,
        faktura_id,
        na_dzien=na_dzien,
        z_rekompensata=z_rekompensata,
        kurs_tekst=kurs_tekst,
        tabela=tabela,
        data_kursu_tekst=data_kursu_tekst,
        termin_dni=termin_dni,
        zalozenia_potwierdzone=zalozenia_potwierdzone,
        kontekst=kontekst,
    )


def zbuduj_teke_ksiegowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    miesiac: int,
) -> uslugi_teka.WynikTeki:
    """ZIP miesiąca dla księgowej (faktury, rejestry VAT, JPK_V7M) —
    `uslugi.teka.zbuduj_teke_ksiegowa`. Zbieranie dowodów, zero
    decyzji; braki opisuje sama usługa."""
    return uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, kontekst=kontekst, rok=rok, miesiac=miesiac
    )


def pobierz_szkic_do_wznowienia(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> SzkicDoWznowienia | None:
    return szkic_do_wznowienia(conn, rok)


def odepnij_zastepowana_od_szkicu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, seria: Seria, kontekst: Kontekst
) -> uslugi_faktury.WynikOdpiecia:
    """Okno, strona i `faktury odepnij-zastepowana`: ta sama usluga. Zdejmuje ze szkicu wskazanie zastępowanej faktury."""
    del cfg
    return uslugi_faktury.odepnij_zastepowana_od_szkicu(conn, rok=rok, seria=seria, kontekst=kontekst)


def sprawdz_kontrahenta(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nip: str,
    na_dzien: date,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> WynikWeryfikacji:
    return uslugi_kontrahenci.sprawdz_i_zapisz_cache(
        cfg, conn, nip, na_dzien, kontekst=kontekst, client=client
    )


def zapisz_kontrahenta(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    nip: str,
    nazwa: str,
    adres: str,
    kontekst: Kontekst,
) -> KontrahentCache:
    """Ręczna karta kontrahenta (`kontrahenci dodaj`): ten sam zapis dla okna, strony i wiersza
    poleceń. Pusty albo niepełny NIP, brak nazwy lub adresu to odmowa usługi przed zapisem."""
    del cfg
    return uslugi_kontrahenci.zapisz_kontrahenta(conn, nip=nip, nazwa=nazwa, adres=adres, kontekst=kontekst)


def pobierz_kurs_nbp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    waluta: str,
    na_dzien: date | None = None,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> WynikKursu:
    return uslugi_kursy.pobierz_kurs_nbp(
        cfg, conn, waluta, na_dzien, kontekst=kontekst, client=client
    )


def _dopisz_ostrzezenia_limitu(
    wynik: WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania,
    ostrzezenia: list[str],
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """Ostrzeżenia o limicie zwolnienia z VAT idą obok ostrzeżeń białej listy
    i sekretów: faktura już powstała, więc to ostrzeżenie, a nie blokada."""
    if not ostrzezenia:
        return wynik
    wystawienie = replace(wynik.wystawienie, ostrzezenia_limitu_vat=list(ostrzezenia))
    return replace(wynik, wystawienie=wystawienie)


def ponow_wysylke_zapisanej(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    forma_zaplaty: str | None = None,
    http: httpx.Client | None = None,
) -> WynikPonowienia:
    """Wysyła szkic, którego próba nie miała wyniku, dokładnie tą treścią, którą wysłano wtedy
    (`faktury.wystaw.ponow_wysylke_zapisanej`). Ta sama funkcja dla wiersza poleceń, okna i strony; bez danych
    z formularza, więc nic po stronie wołającego nie zmienia treści."""
    return uslugi_faktury.ponow_wysylke_zapisanej(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst,
        forma_zaplaty=(forma_zaplaty or "").strip() or None,
        http=http,
    )


def wystaw_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zbuduj_dane: Callable[[str], DaneFaktury],
    *,
    kontekst: Kontekst,
    rok: int,
    nabywca_nip: str,
    srodowisko: str | None = None,
    potwierdzono_9a: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    tryb: TrybWystawienia = "online",
    offline_przypadek: OfflinePrzypadek | None = None,
    termin: date | None = None,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
    zbycie_srodka_trwalego: bool = False,
    zastepuje_fakture_id: int | None = None,
    potwierdzono_zmiane_daty: bool = False,
    http: httpx.Client | None = None,
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """WYJĄTEK 3 z pięciu od zasady „zero decyzji" tego pliku (lista
    w nagłówku modułu).

    Wystawienie faktury to jedyne miejsce, gdzie dwa tory księgowe mają
    DWIE różne kompozycje warstwy usług — `wystaw_i_zaksieguj` (wpis
    KPiR) i `wystaw_zadekretuj_i_zasil_rejestr` (dekret, rozrachunek,
    rejestr VAT) — i żadna z nich nie ma prawa zawołać drugiej: obie
    zaczynają się od własnej bramy, a moduł, który wybierałby wewnątrz,
    wiedziałby o obu formach prawnych naraz. Wybór stoi więc w powłoce,
    tak samo tutaj, jak w `__main__._polecenie_faktury_wystaw` —
    dokładnie jedno rozgałęzienie, po `cfg`, bez własnego liczenia.

    Pytanie idzie przez `prowadzi_ksiegi_handlowe`, nie przez
    `cfg.rodzaj_ksiegi`: to jest JEDEN
    predykat toru dla całego programu. Konfiguracja SPRZED pola
    `[firma] forma_prawna` ma w oknie i w adapterze dać tę samą
    odpowiedź — przedtem `cfg.rodzaj_ksiegi` odmawiał (`Konfiguracja
    Error`) tam, gdzie `prowadzi_ksiegi_handlowe` spokojnie zwracał
    `False`."""
    zbuduj_z_limitem, ostrzezenia = uslugi_zwolnienie_vat.z_ostrzezeniami_limitu(
        cfg, conn, zbuduj_dane
    )

    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        wynik_zaksiegowany = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            zbuduj_z_limitem,
            kontekst=kontekst,
            rok=rok,
            nabywca_nip=nabywca_nip,
            tryb=tryb,
            offline_przypadek=offline_przypadek,
            srodowisko=srodowisko,
            potwierdzono_9a=potwierdzono_9a,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
            gtu=gtu,
            tp=tp,
            zbycie_srodka_trwalego=zbycie_srodka_trwalego,
            zastepuje_fakture_id=zastepuje_fakture_id,
            potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
            http=http,
        )
        return _dopisz_ostrzezenia_limitu(wynik_zaksiegowany, ostrzezenia)
    # Księgi handlowe (spółka) księgują kwoty jak złote: dekret i rozrachunek
    # wzięłyby kwotę w walucie za złotówki. Odmowa przed numerem i wysyłką.
    uslugi_ksiegi_dokumenty.sprawdz_walute_ksiegowa(zbuduj_dane("PROBA").waluta)
    wynik_zadekretowany = uslugi_ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        zbuduj_z_limitem,
        kontekst=kontekst,
        rok=rok,
        nabywca_nip=nabywca_nip,
        termin=uslugi_ksiegi_dokumenty.wymagaj_terminu_platnosci(termin),
        tryb=tryb,
        offline_przypadek=offline_przypadek,
        srodowisko=srodowisko,
        potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
        gtu=gtu,
        tp=tp,
        zbycie_srodka_trwalego=zbycie_srodka_trwalego,
        zastepuje_fakture_id=zastepuje_fakture_id,
        potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
        http=http,
    )
    return _dopisz_ostrzezenia_limitu(wynik_zadekretowany, ostrzezenia)


def sprawdz_zaliczke_wobec_art19a(rodzaj: str, *, usluga_art19a_5pkt4: bool, usluga_art19a_ust3_4: bool) -> None:
    """Faktura zaliczkowa nie przyjmuje usługi z art. 19a ust. 5 pkt 4 ani ust. 3 i 4. Przy ust. 5 pkt 4 zaliczka
    nie rodzi obowiązku VAT (art. 19a ust. 8 pkt 2 ustawy o VAT), a przy ust. 3 i 4 znacznik niesie okres
    rozliczeniowy, którego zaliczka z datą otrzymania zapłaty nie ma.
    Odmowa przed `przygotuj_dane_faktury`, tak samo w CLI, oknie i na stronie."""
    if rodzaj == "ZAL" and usluga_art19a_ust3_4:
        raise BladFormularzaFakturyError(
            "usluga_art19a_ust3_4",
            "faktura zaliczkowa nie przyjmuje usługi z art. 19a ust. 3 i 4: niesie datę otrzymania zapłaty, a nie "
            "okres rozliczeniowy usługi. Znacznik z okresem ustawia się na fakturze za usługę albo na rozliczeniu (ROZ).",
        )
    if rodzaj == "ZAL" and usluga_art19a_5pkt4:
        raise BladFormularzaFakturyError(
            "usluga_art19a_5pkt4",
            "dla usługi z art. 19a ust. 5 pkt 4 zaliczka nie rodzi obowiązku VAT (art. 19a ust. 8 pkt 2 "
            "ustawy o VAT), więc wystawia się fakturę za usługę, a nie fakturę zaliczkową.",
        )


def _sprawdz_zestaw_zaliczkowy(
    rodzaj: str,
    termin: date | None,
    zaliczka: DaneZaliczkiFaktury | None,
    zaliczki_ids: tuple[int, ...],
) -> None:
    """Zestaw ZAL albo ROZ sprawdzają zapis, podgląd i sprawdzenie przed kolejką tym samym kodem, więc zły zestaw
    odmawia wszędzie tak samo."""
    if rodzaj == "ZAL" and termin is not None:
        raise FakturyError(
            "Faktura ZAL nie ma terminu płatności: zapłata zaliczki jest już otrzymana.",
            kod="faktury.zaliczka_zly_zestaw",
        )
    if rodzaj == "ZAL":
        if zaliczka is None or zaliczki_ids:
            raise FakturyError(
                "Faktura ZAL wymaga kwoty zaliczki i nie przyjmuje faktur do rozliczenia.",
                kod="faktury.zaliczka_zly_zestaw",
            )
    else:
        if zaliczka is not None or not zaliczki_ids:
            raise FakturyError(
                "Faktura ROZ wymaga listy zaliczek do rozliczenia i nie przyjmuje kwoty zaliczki.",
                kod="faktury.rozliczenie_zly_zestaw",
            )


def _sprawdz_zastepowana_seria(conn: sqlite3.Connection, rodzaj: str, zastepuje_fakture_id: int | None) -> None:
    """ZAL i ROZ zastępują tylko fakturę własnego rodzaju. Odmowa przed kolejką i przed numerem, a nie dopiero
    w workerze: po przyjęciu zlecenia wybór z innej listy byłby już wysłany do KSeF bez skutku."""
    if zastepuje_fakture_id is None or rodzaj not in ("ZAL", "ROZ"):
        return
    wiersz = conn.execute(
        "SELECT seria, numer FROM faktura_sprzedazy WHERE id = ?", (zastepuje_fakture_id,)
    ).fetchone()
    if wiersz is not None and wiersz[0] != rodzaj:
        raise FakturyError(
            f"Faktura {wiersz[1]} jest serii {wiersz[0]}, a wystawiasz dokument {rodzaj}. "
            f"Wybierz fakturę z listy {rodzaj} albo zmień rodzaj dokumentu.",
            kod="faktury.zastepcza_innej_serii",
        )


def _odmow_9a_w_spolce(cfg: Konfiguracja, potwierdzono_9a: bool) -> None:
    """Art. 9a nie dotyczy ksiąg rachunkowych: potwierdzenie z formularza odmawia przed numerem, tak samo
    w oknie, na stronie i w CLI."""
    if potwierdzono_9a and uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        raise FakturyError(
            "Potwierdzenie art. 9a ust. 3 ustawy o PIT dotyczy JDG. Ten podmiot prowadzi księgi "
            "rachunkowe i płaci CIT, więc nie ma czego potwierdzać. CO ZROBIĆ: powtórz bez potwierdzenia.",
            kod="faktury.potwierdzenie_9a_nie_dotyczy",
        )


def _dolacz_zaliczke_lub_rozliczenie(
    conn: sqlite3.Connection,
    rodzaj: str,
    zaliczka: DaneZaliczkiFaktury | None,
    zaliczki_ids: tuple[int, ...],
    zbuduj_dane: Callable[[str], DaneFaktury],
) -> Callable[[str], DaneFaktury]:
    """`zbuduj(numer)` dla ZAL (kwota zaliczki) albo ROZ (zaliczki do rozliczenia). Zapis i podgląd
    składają tę samą `DaneFaktury`, więc zły zestaw odmawia w obu miejscach tak samo."""
    if rodzaj == "ZAL":

        def dolacz(dane: DaneFaktury) -> DaneFaktury:
            return replace(dane, zaliczka=zaliczka)

    else:
        rozliczane = uslugi_faktury.zaliczki_do_rozliczenia(conn, zaliczki_ids)

        def dolacz(dane: DaneFaktury) -> DaneFaktury:
            return replace(dane, rozliczone_zaliczki=rozliczane)

    def zbuduj(numer: str) -> DaneFaktury:
        return dolacz(zbuduj_dane(numer))

    return zbuduj


def wystaw_zaliczke_lub_rozliczenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zbuduj_dane: Callable[[str], DaneFaktury],
    *,
    kontekst: Kontekst,
    rodzaj: Literal["ZAL", "ROZ"],
    rok: int,
    nabywca_nip: str,
    srodowisko: str | None = None,
    zaliczka: DaneZaliczkiFaktury | None = None,
    zaliczki_ids: tuple[int, ...] = (),
    termin: date | None = None,
    zastepuje_fakture_id: int | None = None,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
    forma_zaplaty: str | None = None,
    potwierdzono_9a: bool = False,
    potwierdzono_zmiane_daty: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    tryb: TrybWystawienia = "online",
    offline_przypadek: OfflinePrzypadek | None = None,
    http: httpx.Client | None = None,
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """Faktura zaliczkowa (ZAL) albo rozliczeniowa (ROZ) w podmiocie prowadzącym KPiR
    albo księgi handlowe spółki.

    Jedyne miejsce, przez które okno, strona i CLI wystawiają ZAL i ROZ. Tor wybiera
    `prowadzi_ksiegi_handlowe`: KPiR zapisuje wpis, spółka dekret (wpłata zaliczki, VAT
    od zaliczki, rozliczenie w ROZ). ZAL niesie kwotę zapłaty (`zaliczka`), ROZ listę
    zaliczek (`zaliczki_ids`); dla ROZ w spółce `termin` płatności jest wymagany przed
    numerem. Żadnego z pól nie wolno podać w złym zestawie."""
    # Forma zapłaty wybiera konto wpłaty w księgach spółki PRZED numerem (reguła 8). Pusty napis to brak formy.
    # KPiR nie ma kont wpłat, a ROZ nie wpłaca zaliczki, więc pole dotyczy tylko ZAL w spółce i tam bywa wymagane.
    forma = (forma_zaplaty or "").strip() or None
    konta: dict[str, str] | None = None
    schemat_wplaty = "zaliczka_wplata"
    if rodzaj == "ZAL" and uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        konta, schemat_wplaty = uslugi_ksiegi_dokumenty.konta_i_schemat_wplaty_zaliczki(forma)
    _sprawdz_zestaw_zaliczkowy(rodzaj, termin, zaliczka, zaliczki_ids)
    _sprawdz_zastepowana_seria(conn, rodzaj, zastepuje_fakture_id)
    zbuduj = _dolacz_zaliczke_lub_rozliczenie(conn, rodzaj, zaliczka, zaliczki_ids, zbuduj_dane)

    _odmow_9a_w_spolce(cfg, potwierdzono_9a)
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return uslugi_ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            zbuduj,
            kontekst=kontekst,
            rok=rok,
            nabywca_nip=nabywca_nip,
            termin=termin,
            tryb=tryb,
            srodowisko=srodowisko,
            gtu=gtu,
            tp=tp,
            seria=rodzaj,
            zaliczki_ids=zaliczki_ids,
            zastepuje_fakture_id=zastepuje_fakture_id,
            potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
            konta=konta,
            schemat_wplaty=schemat_wplaty,
            offline_przypadek=offline_przypadek,
            http=http,
        )
    return uslugi_faktury.wystaw_i_zaksieguj(
        cfg,
        conn,
        zbuduj,
        kontekst=kontekst,
        rok=rok,
        nabywca_nip=nabywca_nip,
        potwierdzono_9a=potwierdzono_9a,
        tryb=tryb,
        srodowisko=srodowisko,
        gtu=gtu,
        tp=tp,
        seria=rodzaj,
        zaliczki_ids=zaliczki_ids,
        zastepuje_fakture_id=zastepuje_fakture_id,
        potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
        potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
        offline_przypadek=offline_przypadek,
        http=http,
    )


def _pola_krajowe_zaliczki(pola: dict[str, Any]) -> dict[str, Any]:
    """Pola toru krajowego dla ZAL i ROZ. Pole z innej waluty albo kraju to odmowa przed numerem,
    a nie zamiana (reguła 5)."""
    for _pole, _krajowe in (
        ("waluta", "PLN"),
        ("nabywca_kod_kraju", "PL"),
        ("nabywca_rodzaj_id", "nip"),
    ):
        _podane = pola.get(_pole)
        if _podane is not None and str(_podane) != _krajowe:
            raise BladFormularzaFakturyError(
                _pole,
                f"zaliczka i rozliczenie są tylko krajowe: {_pole}={_podane!r} "
                f"jest sprzeczne z {_krajowe!r}.",
            )
    return {
        **pola,
        "waluta": "PLN",
        "nabywca_kod_kraju": "PL",
        "nabywca_rodzaj_id": "nip",
    }


def _zaliczka_lub_zaliczki_z_formularza(
    conn: sqlite3.Connection,
    rodzaj: str,
    pola: dict[str, Any],
    kwota_zaplaty: str | None,
    stawka: str | None,
    data_otrzymania: str | None,
    zaliczki: str,
) -> tuple[dict[str, Any], DaneZaliczkiFaktury | None, tuple[int, ...]]:
    """ZAL niesie kwotę zapłaty z napisów, ROZ listę numerów zaliczek zamienionych na id.
    Brak danej to odmowa przed numeracją, bez wartości domyślnej. Zwraca też pola z datą sprzedaży:
    w ZAL to data otrzymania zapłaty, w ROZ przy pustym polu data wystawienia."""
    if rodzaj == "ZAL":
        if not kwota_zaplaty or not stawka or not data_otrzymania:
            raise BladFormularzaFakturyError(
                "zaliczka", "faktura ZAL wymaga kwoty zapłaty, stawki i daty otrzymania."
            )
        zaliczka = uslugi_faktury.zaliczka_z_napisow(kwota_zaplaty, stawka, data_otrzymania)
        # Data sprzedaży (P_6) zaliczki to data otrzymania zapłaty, nie wystawienia. Puste pole dostaje tę
        # datę; inna data to sprzeczność i odmowa PRZED numerem, nie cicha zamiana (reguła 5).
        data_zaliczki = zaliczka.data_otrzymania.isoformat()
        podana = pola.get("data_sprzedazy") or ""
        if podana not in ("", data_zaliczki):
            raise BladFormularzaFakturyError(
                "data_sprzedazy",
                f"w zaliczce data sprzedaży to data otrzymania zapłaty ({data_zaliczki}); "
                "zostaw pole puste albo wpisz tę datę.",
            )
        return {**pola, "data_sprzedazy": data_zaliczki}, zaliczka, ()
    numery = [n.strip() for n in zaliczki.split(",") if n.strip()]
    if not numery:
        raise BladFormularzaFakturyError("zaliczki", "faktura ROZ wymaga co najmniej jednej zaliczki.")
    ids: list[int] = []
    for numer in numery:
        id_zaliczki = uslugi_faktury.faktura_po_numerze(conn, numer)
        if id_zaliczki is None:
            raise BladFormularzaFakturyError("zaliczki", f"nie ma faktury zaliczkowej {numer}.")
        ids.append(id_zaliczki)
    # Ta sama zaliczka dwa razy odjęłaby się dwa razy: podgląd pokazałby zaniżoną kwotę do zapłaty,
    # a zapis odmówiłby dopiero w usłudze. Odmowa tu, przed numeracją, obowiązuje podgląd i zapis tak samo.
    if len(set(ids)) != len(ids):
        raise BladFormularzaFakturyError("zaliczki", "ta sama zaliczka jest podana dwa razy; każdy numer podaj raz.")
    # Usługa okresowa (art. 14 ust. 1e PIT) ma przychód na koniec okresu, czyli w dacie sprzedaży. Pustej daty
    # nie wolno zastąpić wystawieniem: to byłaby zgadywana data przychodu (reguła 5).
    if not pola.get("data_sprzedazy") and formularze_faktury.wartosc_logiczna("usluga_okresowa", pola.get("usluga_okresowa", False)):
        raise BladFormularzaFakturyError(
            "data_sprzedazy",
            "rozliczenie usługi okresowej wymaga jawnej daty sprzedaży, czyli końca okresu rozliczeniowego; "
            "program nie zgaduje tej daty.",
        )
    # Puste pole sprzedaży w fakturze rozliczeniowej to data wystawienia, jak w FV.
    if not pola.get("data_sprzedazy"):
        pola = {**pola, "data_sprzedazy": pola.get("data_wystawienia", "")}
    return pola, None, tuple(ids)


@dataclass(frozen=True)
class _ZaliczkaPrzygotowana:
    """Dane ZAL albo ROZ po odmowach z napisów formularza: to, co wystawienie bierze przed rezerwacją numeru."""

    rodzaj: Literal["ZAL", "ROZ"]
    zbuduj_dane: Callable[[str], DaneFaktury]
    zaliczka: DaneZaliczkiFaktury | None
    zaliczki_ids: tuple[int, ...]
    termin: date | None
    gtu: frozenset[str]


def _przygotuj_zaliczke_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    nabywca_nip: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
    kwota_zaplaty: str | None,
    stawka: str | None,
    data_otrzymania: str | None,
    zaliczki: str,
    termin: str,
    gtu: str,
) -> _ZaliczkaPrzygotowana:
    """Napisy formularza ZAL i ROZ na typy domenowe. Każda odmowa danych pada tutaj, PRZED rezerwacją numeru,
    i ta funkcja niczego nie zapisuje ani nie idzie w sieć. Wystawienie i sprawdzenie przed kolejką wołają ją obie."""
    if rodzaj not in ("ZAL", "ROZ"):
        raise BladFormularzaFakturyError("rodzaj", f"musi być ZAL albo ROZ, otrzymano {rodzaj!r}.")
    sprawdz_zaliczke_wobec_art19a(
        rodzaj,
        usluga_art19a_5pkt4=formularze_faktury.wartosc_logiczna("usluga_art19a_5pkt4", pola.get("usluga_art19a_5pkt4", False)),
        usluga_art19a_ust3_4=formularze_faktury.wartosc_logiczna("usluga_art19a_ust3_4", pola.get("usluga_art19a_ust3_4", False)),
    )
    rodzaj_zawezony: Literal["ZAL", "ROZ"] = "ZAL" if rodzaj == "ZAL" else "ROZ"
    # Tor zaliczek w tym programie jest KRAJOWY: kwoty zaliczki są w złotych
    # (art. 106f ustawy o VAT), a waluta obca i nabywca zagraniczny należą do
    # toru sprzedaży z kursami NBP (migracja 0065). Pola nagłówka wymagane od
    # main (`waluta`, `nabywca_kod_kraju`, `nabywca_rodzaj_id`) podaje więc TEN
    # adapter: brak pola w formularzu znaczy krajowa PLN/PL/nip, a wartość
    # sprzeczna to odmowa PRZED rezerwacją numeru, nie cicha zamiana (reguła 5).
    pola = _pola_krajowe_zaliczki(pola)
    kody_gtu = kody_gtu_z_formularza(gtu)
    pola, zaliczka, zaliczki_ids = _zaliczka_lub_zaliczki_z_formularza(
        conn, rodzaj, pola, kwota_zaplaty, stawka, data_otrzymania, zaliczki
    )
    # Termin z formularza idzie RAZEM do XML (`Platnosc/TerminPlatnosci`) i do rozrachunku spółki.
    # Gdy trafi tylko do rozrachunku, faktura ROZ wychodzi do KSeF bez terminu (C139#5).
    termin_dane = formularze_faktury.data_terminu(termin)
    zbuduj_dane, _pozycje = formularze_faktury.przygotuj_dane_z_formularza(
        cfg, nabywca_nip=nabywca_nip, pola=pola, pozycje=pozycje, termin=termin_dane
    )
    return _ZaliczkaPrzygotowana(
        rodzaj=rodzaj_zawezony,
        zbuduj_dane=zbuduj_dane,
        zaliczka=zaliczka,
        zaliczki_ids=zaliczki_ids,
        termin=termin_dane,
        gtu=kody_gtu,
    )


def sprawdz_zaliczke_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    rodzaj: str,
    nabywca_nip: str,
    srodowisko: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
    kwota_zaplaty: str | None = None,
    stawka: str | None = None,
    data_otrzymania: str | None = None,
    zaliczki: str = "",
    termin: str = "",
    gtu: str = "",
    potwierdzono_9a: bool = False,
    zastepuje_fakture_id: int | None = None,
) -> None:
    """Odmowy ZAL i ROZ przed kolejką: to, co `wystaw_zaliczke_lub_rozliczenie` sprawdza PRZED numerem, bez
    zapisu i bez sieci (dane, art. 9a, zaliczki, termin ROZ w spółce). Strona woła to
    przed zleceniem, więc odmowa wraca do formularza i nie zużywa tokenu operacji. Worker sprawdza te same
    warunki ponownie przed numerem."""
    przygotowana = _przygotuj_zaliczke_z_formularza(
        cfg,
        conn,
        rodzaj=rodzaj,
        nabywca_nip=nabywca_nip,
        pola=pola,
        pozycje=pozycje,
        kwota_zaplaty=kwota_zaplaty,
        stawka=stawka,
        data_otrzymania=data_otrzymania,
        zaliczki=zaliczki,
        termin=termin,
        gtu=gtu,
    )
    _sprawdz_zestaw_zaliczkowy(
        przygotowana.rodzaj, przygotowana.termin, przygotowana.zaliczka, przygotowana.zaliczki_ids
    )
    _sprawdz_zastepowana_seria(conn, przygotowana.rodzaj, zastepuje_fakture_id)
    zbuduj = _dolacz_zaliczke_lub_rozliczenie(
        conn, przygotowana.rodzaj, przygotowana.zaliczka, przygotowana.zaliczki_ids, przygotowana.zbuduj_dane
    )
    # Odmowy danych (stawka wobec pozycji, załącznik 15, zaliczki ponad zamówienie) padają w `zbuduj`, a ten sam
    # numer kształtu co `wystaw` daje treść, na której sprawdza się zaliczki i tożsamość nabywcy.
    probe = zbuduj(f"{przygotowana.rodzaj}/{rok}/0")
    _odmow_9a_w_spolce(cfg, potwierdzono_9a)
    stop_9a_sprawdz(nabywca_nip, cfg.nip_pracodawcow, potwierdzono=potwierdzono_9a)
    if przygotowana.rodzaj == "ROZ" and uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        uslugi_ksiegi_dokumenty.wymagaj_terminu_roz(przygotowana.rodzaj, przygotowana.termin)
    uslugi_faktury.sprawdz_zaliczki_przed_numerem(
        conn,
        przygotowana.rodzaj,
        przygotowana.zaliczki_ids,
        nabywca_nip=nabywca_nip,
        probe=probe,
        rok=rok,
    )


def pobierz_odrzucone_faktury(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[uslugi_faktury.FakturaOdrzucona]:
    """Faktury odrzucone przez KSeF, z tym, czy ktoraś już je zastąpiła. Formularze okna i strony biorą z tej listy
    wybór `zastepuje_fakture_id`. Czysty odczyt."""
    return uslugi_faktury.odrzucone(conn)


def wystaw_zaliczke_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    rok: int,
    nabywca_nip: str,
    srodowisko: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
    kwota_zaplaty: str | None = None,
    stawka: str | None = None,
    data_otrzymania: str | None = None,
    zaliczki: str = "",
    termin: str = "",
    gtu: str = "",
    tp: bool = False,
    forma_zaplaty: str | None = None,
    potwierdzono_9a: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    tryb: TrybWystawienia = "online",
    zastepuje_fakture_id: int | None = None,
    potwierdzono_zmiane_daty: bool = False,
    http: httpx.Client | None = None,
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """ZAL albo ROZ z NAPISÓW formularza: droga strony i kolejki (`faktura_zaliczkowa`), tak jak
    `wystaw_fakture_z_formularza` dla FV. Napisy zamienia na typy domenowe PRZED rezerwacją numeru;
    zły format kwoty, daty albo numeru zaliczki to odmowa, nie wartość domyślna (reguła 5).
    Data sprzedaży zaliczki (P_6) to data otrzymania zapłaty, a pusta data sprzedaży ROZ to data wystawienia."""
    przygotowana = _przygotuj_zaliczke_z_formularza(
        cfg,
        conn,
        rodzaj=rodzaj,
        nabywca_nip=nabywca_nip,
        pola=pola,
        pozycje=pozycje,
        kwota_zaplaty=kwota_zaplaty,
        stawka=stawka,
        data_otrzymania=data_otrzymania,
        zaliczki=zaliczki,
        termin=termin,
        gtu=gtu,
    )
    return wystaw_zaliczke_lub_rozliczenie(
        cfg,
        conn,
        przygotowana.zbuduj_dane,
        kontekst=kontekst,
        rodzaj=przygotowana.rodzaj,
        rok=rok,
        nabywca_nip=nabywca_nip,
        srodowisko=srodowisko,
        zaliczka=przygotowana.zaliczka,
        zaliczki_ids=przygotowana.zaliczki_ids,
        termin=przygotowana.termin,
        gtu=przygotowana.gtu,
        tp=tp,
        forma_zaplaty=forma_zaplaty,
        potwierdzono_9a=potwierdzono_9a,
        potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
        tryb=tryb,
        zastepuje_fakture_id=zastepuje_fakture_id,
        potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
        http=http,
    )


def podsumuj_zaliczkowa_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    nabywca_nip: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
    kwota_zaplaty: str | None = None,
    stawka: str | None = None,
    data_otrzymania: str | None = None,
    zaliczki: str = "",
    termin: str = "",
) -> PodgladZaliczki:
    """Kwoty ZAL albo ROZ, które okno pokazuje w potwierdzeniu PRZED zleceniem wystawienia. Sumy
    liczy usługa z tych samych napisów co `wystaw_zaliczke_z_formularza`, więc okno nie liczy i nie
    parsuje kwot. Nic nie zapisuje: numer i zaliczki zostają bez zmian. `kontekst` przychodzi od
    wątku bazy, a podgląd go nie używa."""
    if rodzaj not in ("ZAL", "ROZ"):
        raise BladFormularzaFakturyError("rodzaj", f"musi być ZAL albo ROZ, otrzymano {rodzaj!r}.")
    sprawdz_zaliczke_wobec_art19a(
        rodzaj,
        usluga_art19a_5pkt4=formularze_faktury.wartosc_logiczna("usluga_art19a_5pkt4", pola.get("usluga_art19a_5pkt4", False)),
        usluga_art19a_ust3_4=formularze_faktury.wartosc_logiczna("usluga_art19a_ust3_4", pola.get("usluga_art19a_ust3_4", False)),
    )
    pola = _pola_krajowe_zaliczki(pola)
    pola, zaliczka, zaliczki_ids = _zaliczka_lub_zaliczki_z_formularza(
        conn, rodzaj, pola, kwota_zaplaty, stawka, data_otrzymania, zaliczki
    )
    # Termin podgląd dostaje tak samo jak zapis: bez niego ROZ z art. 19a odmawia, a z nim dochodzi do kwot.
    termin_dane = formularze_faktury.data_terminu(termin)
    _sprawdz_zestaw_zaliczkowy(rodzaj, termin_dane, zaliczka, zaliczki_ids)
    zbuduj_dane, pozycje_faktury = formularze_faktury.przygotuj_dane_z_formularza(
        cfg, nabywca_nip=nabywca_nip, pola=pola, pozycje=pozycje, termin=termin_dane
    )
    # Podgląd przechodzi przez te same sprawdzenia co zapis (tryb VAT, stawka zaliczki wobec zamówienia,
    # zaliczki ponad zamówienie). `DaneFaktury` sprawdza je w konstruktorze, więc zły zestaw to odmowa
    # PRZED zgodą na zapis, a nie kwoty dla dokumentu, którego zapis odrzuci.
    dane_podgladu = _dolacz_zaliczke_lub_rozliczenie(conn, rodzaj, zaliczka, zaliczki_ids, zbuduj_dane)(f"{rodzaj}/0")
    podatnik = dane_podgladu.nabywca.czy_podatnik
    if zaliczka is not None:
        sumy = podsumuj_zaliczke(
            zaliczka,
            pozycje_faktury,
            date.fromisoformat(str(pola["data_sprzedazy"])),
            nabywca_podatnik=podatnik,
        )
    else:
        sumy = podsumuj_rozliczenie(
            pozycje_faktury,
            uslugi_faktury.zaliczki_do_rozliczenia(conn, zaliczki_ids),
            date.fromisoformat(str(pola["data_sprzedazy"])),
            nabywca_podatnik=podatnik,
        )
    return PodgladZaliczki(
        netto=sumy.netto,
        vat=sumy.vat,
        brutto=sumy.brutto,
        mpp_obowiazkowy_opis=sumy.mpp_obowiazkowy_opis,
        ostrzezenie_9a=formularze_faktury.ostrzezenie_9a(cfg, nabywca_nip),
    )


def nowe_netto_z_pozycji(wpisy: Sequence[str]) -> dict[int, Decimal]:
    """`LP:NETTO` (jak `--pozycja` w CLI i wiersze okna) -> {lp: nowa wartość netto}.

    Ten sam numer pozycji dwa razy to sprzeczność, nie nadpisanie: odmowa przed numerem.
    Kwotę czyta `core.kwoty.parsuj_kwote`, więc przecinek i kropka znaczą to samo."""
    wynik: dict[int, Decimal] = {}
    for wpis in wpisy:
        czesci = wpis.split(":")
        if len(czesci) != 2:
            raise BladFormularzaFakturyError("pozycja", f"{wpis!r}: oczekiwano LP:NETTO, np. 1:900.00.")
        try:
            lp = int(czesci[0])
        except ValueError as blad:
            raise BladFormularzaFakturyError("pozycja", f"{wpis!r}: LP musi być liczbą całkowitą.") from blad
        netto = parsuj_kwote(czesci[1])
        if lp in wynik:
            raise BladFormularzaFakturyError("pozycja", f"pozycja {lp} podana dwa razy.")
        wynik[lp] = netto
    return wynik


def koryguj_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_korygowanej: str,
    nowe_netto: dict[int, Decimal] | None = None,
    nowa_kwota_zaplaty: Decimal | None = None,
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None = None,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: date | None = None,
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """WYJĄTEK 9 z dziewięciu od zasady „zero decyzji" tego pliku (lista w nagłówku modułu).

    Korekta FV (`nowe_netto`), ZAL (`nowa_kwota_zaplaty`) albo ROZ (`nowe_netto`) w tym samym
    kształcie co CLI, okno i strona. Tor księgowy wybiera `prowadzi_ksiegi_handlowe`: KPiR
    idzie do `uslugi.faktury.koryguj_i_zaksieguj`, spółka do
    `uslugi.ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr`. Odmowy (także tę, że
    korygowana nie jest przyjęta w KSeF) wykonują usługi PRZED numerem i wysyłką (reguła 8)."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return uslugi_ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=numer_korygowanej,
            nowe_netto=nowe_netto,
            nowa_kwota_zaplaty=nowa_kwota_zaplaty,
            przyczyna=przyczyna,
            typ_korekty=typ_korekty,
            data_wystawienia=data_wystawienia,
            termin_platnosci=termin_platnosci,
            srodowisko=srodowisko,
            http=http,
            przyczyna_od_wystawienia=przyczyna_od_wystawienia,
            data_przyczyny=data_przyczyny,
            dzisiaj=date.today(),
        )
    return uslugi_faktury.koryguj_i_zaksieguj(
        cfg,
        conn,
        kontekst=kontekst,
        numer_korygowanej=numer_korygowanej,
        nowe_netto=nowe_netto,
        nowa_kwota_zaplaty=nowa_kwota_zaplaty,
        przyczyna=przyczyna,
        typ_korekty=typ_korekty,
        data_wystawienia=data_wystawienia,
        termin_platnosci=termin_platnosci,
        srodowisko=srodowisko,
        http=http,
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
        dzisiaj=date.today(),
    )


def koryguj_fakture_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_korygowanej: str,
    srodowisko: str | None = None,
    pozycje: Sequence[str] | None = None,
    kwota_zaplaty: str | None = None,
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: str,
    termin: str | None = None,
    http: httpx.Client | None = None,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: str | None = None,
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """Korekta z NAPISÓW (okno zdalne, strona i kolejka `faktura_korekta`): napisy zamienia na
    typy PRZED rezerwacją numeru, a potem woła `koryguj_fakture` — ta sama droga co CLI.
    Zły zapis pozycji, kwoty albo daty to odmowa, nie wartość domyślna (reguła 5)."""
    nowe_netto = nowe_netto_z_pozycji(pozycje) if pozycje else None
    kwota = parsuj_kwote(kwota_zaplaty) if kwota_zaplaty is not None and kwota_zaplaty.strip() else None
    try:
        data = date.fromisoformat(data_wystawienia.strip())
    except ValueError as blad:
        raise BladFormularzaFakturyError("data_wystawienia", "data ma postać RRRR-MM-DD.") from blad
    przyczyna_data: date | None = None
    if data_przyczyny and data_przyczyny.strip():
        try:
            przyczyna_data = date.fromisoformat(data_przyczyny.strip())
        except ValueError as blad:
            raise BladFormularzaFakturyError("data_przyczyny", "data ma postać RRRR-MM-DD.") from blad
    return koryguj_fakture(
        cfg,
        conn,
        kontekst=kontekst,
        numer_korygowanej=numer_korygowanej.strip(),
        nowe_netto=nowe_netto,
        nowa_kwota_zaplaty=kwota,
        przyczyna=przyczyna,
        typ_korekty=typ_korekty,
        data_wystawienia=data,
        termin_platnosci=formularze_faktury.data_terminu(termin or ""),
        srodowisko=srodowisko,
        http=http,
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=przyczyna_data,
    )


def kody_gtu_z_formularza(tekst: str) -> frozenset[str]:
    """Kody GTU z pola okna (`"12"`, `"01,12"`). Pusty napis daje zbiór pusty, czyli „bez GTU”, więc okno
    woła tę funkcję dopiero po jawnym wyborze. Odmowa przed rezerwacją numeru i wysyłką, ten sam zapis co `--gtu` w CLI."""
    try:
        return rv_model.kody_gtu(tekst or "")
    except ValueError as blad:
        raise BladFormularzaFakturyError("GTU", str(blad)) from blad


def wystaw_fakture_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    # Pusty NIP to nabywca bez NIP (rodzaj `brak_id`). Przy rodzaju `nip` brak NIP odmawia
    # `przygotuj_dane_faktury`, więc pusta wartość nie przechodzi cicho.
    nabywca_nip: str = "",
    srodowisko: str | None = None,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
    potwierdzono_9a: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    tryb: TrybWystawienia = "online",
    offline_przypadek: OfflinePrzypadek | None = None,
    termin: date | None = None,
    gtu: str | None = None,
    tp: bool = False,
    zbycie_srodka_trwalego: bool = False,
    zastepuje_fakture_id: int | None = None,
    potwierdzono_zmiane_daty: bool = False,
    http: httpx.Client | None = None,
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """Wystawienie faktury z NAPISÓW formularza — droga strony i kolejki
    (`faktura_wystaw`). Okno woła `wystaw_fakture` z gotowym
    `zbuduj_dane`; strona nie może go przekazać przez kolejkę (JSON), więc
    zleca napisy, a ten adapter robi to, co okno robi w `_wyslij`:
    `klienci.formularze_faktury` buduje `zbuduj_dane` (cała walidacja PRZED
    rezerwacją numeru), potem `wystaw_fakture` wybiera tor księgowy. Ten
    adapter sam toru nie wybiera.

    `gtu` (kody po przecinku, jak `--gtu` w CLI) i `tp` to decyzje
    księgowe dla rejestru VAT. Kody sprawdza się TU, przed rezerwacją
    numeru i wysyłką — rejestr zasila się dopiero po przyjęciu przez KSeF."""
    try:
        kody_gtu = rv_model.kody_gtu(gtu or "")
    except ValueError as blad:
        raise BladFormularzaFakturyError("GTU", str(blad)) from blad
    zbuduj_dane, _pozycje = formularze_faktury.przygotuj_dane_z_formularza(
        cfg, nabywca_nip=nabywca_nip, pola=pola, pozycje=pozycje, termin=termin
    )
    return wystaw_fakture(
        cfg,
        conn,
        zbuduj_dane,
        kontekst=kontekst,
        rok=rok,
        nabywca_nip=nabywca_nip,
        srodowisko=srodowisko,
        potwierdzono_9a=potwierdzono_9a,
        potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
        tryb=tryb,
        offline_przypadek=offline_przypadek,
        termin=termin,
        gtu=kody_gtu,
        tp=tp,
        zbycie_srodka_trwalego=zbycie_srodka_trwalego,
        zastepuje_fakture_id=zastepuje_fakture_id,
        potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
        http=http,
    )


def wystaw_fakture_z_planu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    plan_id: int,
    srodowisko: str | None = None,
    potwierdzono_9a: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    tryb: TrybWystawienia = "online",
    offline_przypadek: OfflinePrzypadek | None = None,
    data_wystawienia_nadpisana: date | None = None,
    data_sprzedazy_nadpisana: date | None = None,
    okres_od: date | None = None,
    okres_do: date | None = None,
    potwierdzenie_wywozu: bool = False,
    http: httpx.Client | None = None,
) -> WynikWystawieniaIZaksiegowania | WynikWystawieniaIZadekretowania:
    """Zatwierdzenie planu (`plan_faktury`, stan `czeka`) — JEDYNA droga
    z planu do faktury, wspólna dla wiersza poleceń, okna i strony
    (reguła 4). Kolejność jest taka sama jak na stronie przy
    `faktura_wystaw`, a odmowy PRZED rezerwacją numeru i PRZED oznaczeniem
    planu:

    1. plan w stanie innym niż `czeka` — odmowa (`wystawiana` bez wyniku
       blokuje do jawnego rozstrzygnięcia, `wystawiona` już ma numer);
    2. data wystawienia planu inna niż dzisiejsza BEZ jawnego
       `data_wystawienia_nadpisana` (odpowiednik `--data` w `faktury
       wystaw`). Nadpisanie daty wystawienia NIE rusza daty sprzedaży:
       ta zmienia się tylko przez `data_sprzedazy_nadpisana` (art. 14
       ust. 1c PIT liczy przychód z wcześniejszej z tych dat);
    3. zamknięty okres przychodu na OBU torach jednym predykatem
       (`uslugi.kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem`;
       na księgach handlowych pyta `uslugi.zamkniecie_okresu
       .czy_miesiac_zamkniety`, kod `kartoteka.plan_okres_zamkniety`,
       na torze KPiR dochodzi brak remanentu roku przychodu);
    4. okres rozliczeniowy usługi z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 (`okres_od`, `okres_do` przy zatwierdzeniu,
       albo okres z planu cyklicznego): bez niego odmowa przed numerem, z miejscem, gdzie go podać; tak samo
       potwierdzenie wywozu poza UE (`potwierdzenie_wywozu`) przy 0 EX do nabywcy z UE, bo plan go nie niesie;
    5. cały formularz i GTU (`formularze_faktury.przygotuj_dane_z_formularza`), art. 9a
       i rachunek własny — w `wystaw_fakture`.

    Przed numerem biegnie też wspólne sprawdzenie przedstartowe
    `uslugi.faktury.sprawdz_przed_numerem` (art. 9a, rachunek własny, `[faktura]`
    w configu, otwarta próba KSeF), wszystko przed oznaczeniem planu jako
    `wystawiana`, bo blokada po oznaczeniu zostawiałaby plan zablokowany zamiast
    czekającego.

    Termin płatności liczy się TUTAJ: liczba dni planu od daty
    wystawienia, która faktycznie idzie na fakturę. Potem plan przechodzi
    `wystawiana` i biegnie TA SAMA ścieżka co `faktury wystaw` (numer,
    XML, XSD, KSeF, księgowanie); wynik wraca na plan jako `wystawiona`
    (numer) albo `odrzucona` (KSeF odmówił). Każda inna awaria po
    oznaczeniu `wystawiana` zostawia plan zablokowany do jawnego
    rozstrzygnięcia (`faktury plan wznow`, bez ponownej wysyłki), wzorem otwartej próby KSeF —
    nigdy druga taka sama faktura. Awaria PRZED wysyłką, bez zapisanej
    faktury, cofa plan do `czeka` (`cofnij_wystawianie_przed_ksef`)."""
    plan = uslugi_kartoteka.plan_po_id(conn, plan_id)
    if plan.status != "czeka":
        if plan.status == "wystawiana":
            raise FakturyError(
                f"Plan nr {plan_id} ma wystawianie w toku bez wyniku — "
                f"wznów go: `faktury plan wznow --id {plan_id}` (pyta KSeF, nie wysyła "
                "faktury ponownie). Porzucić go nie da się, bo faktura mogła wyjść.",
                kod="kartoteka.plan_w_trakcie",
            )
        if plan.status == "wystawiona":
            raise FakturyError(
                f"Plan nr {plan_id} jest już wystawiony jako {plan.numer} — "
                "druga faktura z tego samego planu nie powstanie.",
                kod="kartoteka.plan_juz_wystawiony",
            )
        raise FakturyError(
            f"Plan nr {plan_id} jest w stanie {plan.status!r} — wystawić "
            "można tylko plan `czeka`.",
            kod="kartoteka.zly_stan_planu",
        )

    pola = dict(plan.pola)
    data_planu = date.fromisoformat(str(pola["data_wystawienia"]))
    if data_wystawienia_nadpisana is not None:
        pola["data_wystawienia"] = data_wystawienia_nadpisana.isoformat()
        data_planu = data_wystawienia_nadpisana
    elif data_planu != date.today():
        raise FakturyError(
            f"Plan nr {plan_id} ma datę wystawienia {data_planu.isoformat()}, "
            f"a dziś jest {date.today().isoformat()}. Zatwierdzenie planu z "
            "datą inną niż dzisiejsza wymaga jawnego --data-wystawienia "
            "lub przygotowania świeżego planu.",
            kod="kartoteka.plan_data_wsteczna",
        )

    if data_sprzedazy_nadpisana is not None:
        pola["data_sprzedazy"] = data_sprzedazy_nadpisana.isoformat()
    if plan.szablon_id is not None:
        # Plan cykliczny bierze odpowiedzi JST i GV z szablonu, gdy plan ich nie ma.
        pola = uslugi_kartoteka.znaczniki_planu(conn, plan.szablon_id, pola)
    brak = [znacznik for znacznik in ("JST", "GV") if pola.get(znacznik.lower()) is None]
    if brak and plan.szablon_id is not None:
        # Brak w obu miejscach to odmowa PRZED numerem, z miejscem, gdzie odpowiedź wpisać (szablon nie zgaduje).
        raise BladFormularzaFakturyError(
            "znaczniki JST i GV",
            f"szablon cykliczny nr {plan.szablon_id} nie ma odpowiedzi na pytanie o {' i '.join(brak)}, "
            "a program tego nie zgaduje. Uzupełnij odpowiedzi w szablonie: `faktury cykliczne znaczniki "
            f"--id {plan.szablon_id} --jst tak|nie --gv tak|nie` (dla „tak” podaj NIP i nazwę podmiotu: "
            "--jst-nip, --jst-nazwa, --gv-nip, --gv-nazwa). W oknie: szablony cykliczne, przycisk „Znaczniki JST i GV…”. "
            "Na stronie: szablon nr "
            f"{plan.szablon_id}, „Znaczniki JST i GV”. Potem wystaw plan ponownie; plan nie zostaje zablokowany.",
        )
    if brak:
        # Plan „podobna” nie ma szablonu, do którego dałoby się wrócić po odpowiedzi: brak JST albo GV w jego
        # nagłówku (plan sprzed zapisu tych odpowiedzi) to odmowa z drogą naprawy: odrzucić i przygotować ponownie.
        raise BladFormularzaFakturyError(
            "znaczniki JST i GV",
            f"plan „podobna” nr {plan_id} nie ma odpowiedzi na pytanie o {' i '.join(brak)}, a program tego nie "
            "zgaduje. Plan nie ma formularza, w którym dałoby się je uzupełnić, więc go odrzuć: "
            f"`faktury plan odrzuc --id {plan_id}`, a potem przygotuj „podobną” ponownie z odpowiedziami na JST "
            f"i GV: `faktury podobna --faktura {plan.numer_zrodlowy} --jst tak|nie --gv tak|nie` (przy „tak” "
            "także --jst-nip i --jst-nazwa albo --gv-nip i --gv-nazwa). W oknie: Plany faktur, „Odrzuć plan”, "
            "potem „Przygotuj plan podobnej” z odpowiedziami JST i GV. Na stronie: Plany faktur, odrzucenie planu, "
            "potem formularz „Przygotuj plan” z odpowiedziami JST i GV. Plan nie zostaje zablokowany.",
        )
    if okres_od is not None:
        pola["okres_od"] = okres_od.isoformat()
    if okres_do is not None:
        pola["okres_do"] = okres_do.isoformat()
    # Potwierdzenie wywozu podaje człowiek przy zatwierdzeniu, nie z planu: plan nowej dostawy go nie niesie, a 0 EX bez
    # niego dla nabywcy z UE odmawia przed numerem.
    pola["potwierdzenie_wywozu"] = potwierdzenie_wywozu
    okresowa = formularze_faktury.wartosc_logiczna("usluga_art19a_5pkt4", pola.get("usluga_art19a_5pkt4", False)) or formularze_faktury.wartosc_logiczna(
        "usluga_art19a_ust3_4", pola.get("usluga_art19a_ust3_4", False)
    )
    if okresowa and not (pola.get("okres_od") and pola.get("okres_do")):
        raise BladFormularzaFakturyError(
            "okres rozliczeniowy",
            f"usługa z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 wymaga okresu rozliczeniowego, a plan nr {plan_id} go nie ma. "
            "Program nie zgaduje okresu z daty sprzedaży. Podaj go przy zatwierdzeniu: "
            f"`faktury wystaw-z-planu --plan {plan_id} --okres-od RRRR-MM-DD --okres-do RRRR-MM-DD` "
            "(koniec okresu równy dacie sprzedaży, także po `--data-sprzedazy`); w oknie: Plany faktur, pola "
            "„Okres od” i „Okres do” przy wystawieniu; na stronie: plan nr "
            f"{plan_id}, pola „Okres od” i „Okres do” przy „Wystaw i wyślij”. Plan nie zostaje zablokowany.",
        )
    termin = uslugi_kartoteka.termin_z_planu(plan, data_planu)
    try:
        kody_gtu = rv_model.kody_gtu(plan.gtu or "")
    except ValueError as blad:
        raise BladFormularzaFakturyError("GTU", str(blad)) from blad
    uslugi_kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem(
        cfg,
        conn,
        data_sprzedazy=date.fromisoformat(str(pola["data_sprzedazy"])),
        data_wystawienia=data_planu,
        okresowa=formularze_faktury.wartosc_logiczna("usluga_okresowa", pola.get("usluga_okresowa", False)),
    )
    zbuduj_dane, _pozycje = formularze_faktury.przygotuj_dane_z_formularza(
        cfg,
        nabywca_nip=plan.nabywca_nip,
        pola=pola,
        pozycje=uslugi_kartoteka.pozycje_planu_jako_tekst_formularza(plan.pozycje),
        termin=termin,
    )
    # Odmowy przed numerem po torze FAKTURY (siódmy wyjątek z nagłówka):
    # owijka toru KPiR (`uslugi.faktury.sprawdz_przed_numerem`) odmawia
    # spółce bramą toru, więc spółka dostaje lustro ze swojego modułu.
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        uslugi_ksiegi_dokumenty.sprawdz_przed_numerem(
            cfg,
            conn,
            rok=data_planu.year,
            nabywca_nip=plan.nabywca_nip,
            potwierdzono_9a=potwierdzono_9a,
            tryb=tryb,
            srodowisko=srodowisko,
        )
    else:
        uslugi_faktury.sprawdz_przed_numerem(
            cfg,
            conn,
            rok=data_planu.year,
            nabywca_nip=plan.nabywca_nip,
            potwierdzono_9a=potwierdzono_9a,
            tryb=tryb,
            srodowisko=srodowisko,
        )
    def zbuduj_dane_planu(numer: str) -> DaneFaktury:
        # `wystaw` woła to PO rezerwacji numeru, a PRZED otwarciem próby KSeF:
        # plan dostaje swoją fakturę, zanim cokolwiek wyjdzie do KSeF.
        # PRZED numerem woła to też próba budowy treści do walidacji serii,
        # XSD i — na torze spółki — waluty, z numerem o właściwym kształcie,
        # dla którego wiersza faktury jeszcze nie ma; `zwiaz_plan_z_faktura`
        # odmawia wtedy kodem `kartoteka.brak_faktury` i ta odmowa nie jest
        # treściowa. Wiązanie następuje przy pierwszym wołaniu z numerem
        # zarezerwowanym i jest idempotentne przy kolejnych.
        try:
            uslugi_kartoteka.zwiaz_plan_z_faktura(conn, plan_id, numer)
        except FakturyError as blad:
            if blad.kod != "kartoteka.brak_faktury":
                raise
        return zbuduj_dane(numer)

    migawka = uslugi_kartoteka.migawka_ksef(conn)
    uslugi_kartoteka.oznacz_wystawiana(conn, plan_id, kontekst=kontekst)
    try:
        wynik = wystaw_fakture(
            cfg,
            conn,
            zbuduj_dane_planu,
            kontekst=kontekst,
            rok=data_planu.year,
            nabywca_nip=plan.nabywca_nip,
            srodowisko=srodowisko,
            potwierdzono_9a=potwierdzono_9a,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
            tryb=tryb,
            offline_przypadek=offline_przypadek,
            termin=termin,
            gtu=kody_gtu,
            tp=plan.tp,
            http=http,
        )
    except FakturaOdrzuconaError:
        uslugi_kartoteka.oznacz_odrzucona(conn, plan_id, kontekst=kontekst)
        raise
    except Exception:
        uslugi_kartoteka.cofnij_wystawianie_przed_ksef(conn, plan_id, migawka, kontekst=kontekst)
        raise
    if uslugi_faktury.zastrzezenie_po_wysylce(wynik) is not None:
        # Faktura JEST w KSeF, a księgi nie są pełne: plan zostaje `wystawiana`, żeby `faktury plan wznow`
        # dopisał KPiR albo dekret, GTU, TP i PDF bez ponownej wysyłki. `wystawiona` ukryłoby ten brak.
        return wynik
    uslugi_kartoteka.oznacz_wystawiona(
        conn,
        plan_id,
        faktura_id=wynik.wystawienie.faktura_id,
        numer=wynik.wystawienie.numer,
        kontekst=kontekst,
    )
    return wynik


def opis_odpowiedzi(tak: bool | None, nip: str | None, nazwa: str | None) -> str:
    """Odpowiedź JST albo GV jednym zdaniem dla człowieka. Okno, strona i CLI biorą je stąd, więc listy
    szablonów i podglądy planów mówią to samo."""
    if tak is None:
        return "brak odpowiedzi"
    if not tak:
        return "nie"
    return f"tak (NIP {nip}, nazwa {nazwa})"


@dataclass(frozen=True)
class ZnacznikPlanu:
    """Odpowiedź JST albo GV planu tak, jak pójdzie na fakturę: wybór i Podmiot3 wyznacza ta sama funkcja co
    wystawienie (`formularze_faktury._znacznik_podmiotu`). `blad` to powód, dla którego ten plan nie da się wystawić."""

    znacznik: str
    tak: bool | None
    nip: str | None = None
    nazwa: str | None = None
    blad: str | None = None

    def opis(self) -> str:
        if self.blad is not None:
            return f"nie do wystawienia: {self.blad}"
        return opis_odpowiedzi(self.tak, self.nip, self.nazwa)


@dataclass(frozen=True)
class PodgladPlanu:
    """Podgląd treści planu (`plan_faktury`) dla okna i strony: treść
    planu plus sumy policzone tym samym licznikiem co XML faktury oraz odpowiedzi JST i GV
    tak, jak pójdą na fakturę. Czysty odczyt."""

    plan: fak_kartoteka.PlanFaktury
    netto: Decimal
    vat: Decimal
    brutto: Decimal
    jst: ZnacznikPlanu
    gv: ZnacznikPlanu
    #: Ostrzeżenie art. 9a dla nabywcy z listy pracodawców; `None`, gdy go nie ma.
    ostrzezenie_9a: str | None = None


@dataclass(frozen=True)
class WynikWznowienia:
    """Wynik `wznow_plan_faktury`: stan planu po rozstrzygnięciu KSeF i księgach."""

    plan_id: int
    #: `czeka` (faktura do KSeF nie doszła, plan wraca do zatwierdzenia),
    #: `wystawiona` (księgi domknięte, faktura ma numer) albo `odrzucona`
    #: (KSeF odmówił faktury).
    stan: str
    faktura_id: int | None
    numer: str | None
    #: Zdanie dla właściciela: co KSeF potwierdził i co zrobiono z księgami.
    opis: str


def _zmieniono_przed_chwila(zaktualizowano_ts: str) -> bool:
    """Czy plan zmieniono w ostatniej karencji rozstrzygania (30 minut). Zapis
    `zaktualizowano_ts` jest w UTC w formacie `...Z`, jak w całej bazie."""
    zmieniono = datetime.fromisoformat(zaktualizowano_ts.replace("Z", "+00:00"))
    return datetime.now(UTC) - zmieniono < ksef_rozstrzygnij.KARENCJA_ROZSTRZYGANIA


def wznow_plan_faktury(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    plan_id: int,
    *,
    kontekst: Kontekst,
    http: httpx.Client | None = None,
) -> WynikWznowienia:
    """Wznowienie planu `wystawiana` po przerwanym wystawieniu. NIGDY nie wysyła
    faktury ponownie: wysyłka dwa razy to duplikat w rejestrze krajowym.

    Rozstrzygnięcie, od najpewniejszego dowodu:
    1. plan bez faktury: przerwanie przed numerem, nic nie wyszło, plan wraca do `czeka`;
    2. otwarta próba KSeF: pytamy KSeF po numerze (`rozstrzygnij`). „doszła” domyka
       księgi, „nierozstrzygnięte” odmawia i zostawia plan. „nie doszła” nie zmienia
       faktury, więc decyduje jej status poniżej: `robocza` z próbą zostaje `wystawiana` (ponowienie wysyłki
       domyka go), a `offline` domyka księgi jak każda wystawiona offline;
    3. faktura `robocza` bez żadnej próby wysyłki: nie wyszła, plan wraca do `czeka`;
    4. faktura `odrzucona`: KSeF odmówił albo szkic zamknięto po próbie (`faktury zamknij-szkic`, wpis
       `faktura_szkic_zamkniety`); plan dostaje `odrzucona`, a komunikat mówi, które z tych dwóch było;
    5. faktura `wyslana` bez numeru: pytamy sesję; numer domyka księgi, brak numeru odmawia;
    6. `przyjeta`, `wyslana` z numerem i `offline`: dokańczamy księgi (jeśli brakuje),
       bez wysyłki, i plan dostaje `wystawiona`."""
    plan = uslugi_kartoteka.plan_po_id(conn, plan_id)
    if plan.status != "wystawiana":
        raise FakturyError(
            f"Plan nr {plan_id} jest w stanie {plan.status!r} — wznowić można tylko plan "
            "`wystawiana`, czyli wystawianie przerwane bez wyniku.",
            kod="kartoteka.zly_stan_planu",
        )
    if plan.faktura_id is None:
        uslugi_kartoteka.cofnij_plan_do_czeka(
            conn, plan_id, powod="przerwanie przed numerem", kontekst=kontekst
        )
        return WynikWznowienia(
            plan_id,
            "czeka",
            None,
            None,
            "Przerwanie nastąpiło przed numerem faktury: nic nie wyszło. Plan wraca do `czeka`.",
        )
    faktura_id = plan.faktura_id

    # `nie_doszla` nie zmienia statusu faktury: zostaje taki, jaki był przed próbą,
    # czyli `robocza` (wysyłka online) albo `offline` (dosyłka). Dlatego poniżej
    # o cofnięciu planu decyduje status faktury, a nie sam wynik KSeF. Faktura `offline`
    # jest wystawiona: plan nie wraca do `czeka`, bo następne wystawienie dałoby drugą
    # sprzedaż pod nowym numerem.
    nie_doszla = False
    proba = ksef_proba.otwarta_proba(conn, faktura_id)
    if proba is None:
        # Bez otwartej próby wystawienie może wciąż trwać: między `oznacz_wystawiana`
        # a `otworz_probe` biegnie numer, biała lista i budowa XML. Plan zmieniony
        # w ostatniej karencji nie jest przerwany, więc wznowienie się wstrzymuje.
        zmieniono = conn.execute(
            "SELECT zaktualizowano_ts FROM plan_faktury WHERE id = ?", (plan_id,)
        ).fetchone()[0]
        if _zmieniono_przed_chwila(zmieniono):
            raise FakturyError(
                f"Plan nr {plan_id} zmieniono przed chwilą: wystawienie może wciąż trwać. "
                "Wznów plan po upływie karencji (30 minut), gdy wystawienie przerwie się "
                "albo dokończy. Faktury nie wysyłam ponownie.",
                kod="kartoteka.wznow_wystawienie_trwa",
            )
    if proba is not None:
        rozstrzygniecie = uslugi_ksef.rozstrzygnij_probe(
            cfg, conn, int(proba["id"]), kontekst=kontekst, http=http
        ).rozstrzygniecie
        if rozstrzygniecie.wynik == "nierozstrzygniete":
            raise FakturyError(
                f"KSeF nie rozstrzygnął faktury {rozstrzygniecie.numer}: {rozstrzygniecie.powod} "
                f"Plan nr {plan_id} zostaje `wystawiana`. Faktury nie wysyłam ponownie; "
                "wznów plan, gdy KSeF odpowie.",
                kod="kartoteka.wznow_nierozstrzygniete",
            )
        nie_doszla = rozstrzygniecie.wynik == "nie_doszla"

    wiersz = conn.execute(
        "SELECT numer, status, nr_ksef, data_wystawienia "
        "FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    numer, status, nr_ksef = wiersz[0], wiersz[1], wiersz[2]
    # Data wystawienia FAKTURY, nie pola planu: nadpisana przy zatwierdzeniu
    # `--data-wystawienia` idzie na fakturę, a termin dekretu liczy się od niej.
    data_wystawienia = (
        date.fromisoformat(wiersz[3]) if wiersz[3] is not None else None
    )
    if status == "robocza" and ksef_proba.ma_probe(conn, faktura_id):
        # Próba wysyłki była (i jest zamknięta jako „nie doszła”), więc plan nie wraca do `czeka`: powrót
        # czyściłby powiązanie z fakturą, a jej treść wolno wysłać ponownie. Plan zostaje `wystawiana`,
        # domyka go ponowienie, a potem to wznowienie bez wysyłki.
        return WynikWznowienia(
            plan_id,
            "wystawiana",
            faktura_id,
            numer,
            f"Faktura {numer} ma próbę wysyłki, która nie doszła do KSeF, więc plan zostaje `wystawiana` i powiązany z tym "
            "szkicem. Nie wraca do `czeka`: druga faktura z tego planu byłaby drugą sprzedażą.\n"
            f"CO ZROBIĆ: ponów wysyłkę `python -m eliczydlo faktury ponow-wysylke --id {faktura_id}`, "
            f"a potem wznów plan `python -m eliczydlo faktury plan wznow --id {plan_id}`.",
        )
    if status == "robocza":
        # Szkic z tym numerem zostaje w bazie: numer jest przydzielony trwale, a
        # `wystaw` podejmie ten sam szkic, nie założy nowego numeru.
        uslugi_kartoteka.cofnij_plan_do_czeka(
            conn, plan_id, powod="faktura nie wysłana", kontekst=kontekst
        )
        return WynikWznowienia(
            plan_id,
            "czeka",
            None,
            None,
            f"Faktura {numer} nie dotarła do KSeF (szkic z tym numerem zostaje). Plan wraca "
            "do `czeka`; wystawienie weźmie ten sam numer.",
        )
    if status == "odrzucona":
        zamknieto_szkic = ksef_rozstrzygnij.zamknieto_szkic(conn, faktura_id)
        uslugi_kartoteka.oznacz_odrzucona(conn, plan_id, kontekst=kontekst)
        if zamknieto_szkic:
            # Szkic zamknięty poleceniem `faktury zamknij-szkic` nie był odrzucony przez KSeF: próba nie doszła,
            # a program zamknął szkic po sprawdzeniu w KSeF. Plan dostaje ten sam stan co po odrzuceniu przez KSeF,
            # bo szkic z próbą wysyłki nie wraca do `czeka` (`cofnij_plan_do_czeka`), stan `odrzucona` nie ma wyjścia.
            po_probie = ksef_proba.ma_probe(conn, faktura_id)
            if po_probie:
                poczatek = (
                    f"Szkic {numer} zamknięto po próbie wysyłki, która nie doszła do KSeF (`faktury zamknij-szkic`)."
                )
            else:
                poczatek = f"Szkic {numer} zamknięto bez wysyłki do KSeF (`faktury zamknij-szkic`)."
            zastepstwo = polecenie_zamiast_zamknietego_szkicu(conn, faktura_id, po_probie=po_probie)
            return WynikWznowienia(
                plan_id,
                "odrzucona",
                faktura_id,
                numer,
                f"{poczatek} "
                f"Plan nr {plan_id} oznaczono `odrzucona` i nie wraca do `czeka`, więc ten plan nie wystawi drugiej "
                f"faktury. {zastepstwo}",
            )
        return WynikWznowienia(
            plan_id,
            "odrzucona",
            faktura_id,
            numer,
            f"KSeF odrzucił fakturę {numer}. Plan oznaczony `odrzucona`.",
        )
    if status == "wyslana" and nr_ksef is None:
        nr_ksef = uslugi_ksef.uzupelnij_nr_ksef_z_sesji(
            cfg, conn, faktura_id, kontekst=kontekst, http=http
        )
        if nr_ksef is None:
            raise FakturyError(
                f"KSeF nie podał numeru faktury {numer} w jej sesji. Faktura jest wysłana, "
                f"więc nie wysyłam jej ponownie; plan nr {plan_id} zostaje `wystawiana`. "
                "Wznów plan, gdy KSeF odpowie.",
                kod="kartoteka.wznow_nierozstrzygniete",
            )
    elif status not in ("wyslana", "przyjeta", "offline"):
        raise FakturyError(
            f"Faktura {numer} jest w stanie {status!r}, którego wznowienie planu nie obsługuje.",
            kod="kartoteka.wznow_stan_faktury",
        )

    # Numer KSeF z sesji zostaje zapisany, ale kolumna 3 KPiR i PDF nie zawsze są za nim: wpis KPiR już istnieje,
    # więc `dokoncz_ksiegowanie` niżej go nie uzupełni. Domykamy tu. Błąd zatrzymuje wznowienie, a kolejne wznowienie
    # ponawia domknięcie (jest idempotentne).
    domkniecie = uslugi_ksef.domknij_ksiegi_po_numerze(cfg, conn, faktura_id, kontekst=kontekst)
    if domkniecie.blad is not None:
        raise FakturyError(
            f"Faktura {numer} ma numer KSeF, ale księga nie jest domknięta: {domkniecie.blad}. "
            "Wznów plan ponownie, żeby ponowić domknięcie.",
            kod="kartoteka.wznow_ksiegi_niedomkniete",
        )

    # Domknięcie księgowania TORU FAKTURY: wpisu KPiR dokonuje
    # `uslugi.faktury.dokoncz_ksiegowanie`, dekretu z rozrachunkiem
    # `uslugi.ksiegi_dokumenty.dokoncz_dekretacje` (jej `termin` jest
    # obowiązkowy, reguła 5 — program go nie zgaduje). To szóste rozgałęzienie
    # po torze w tym pliku (nagłówek, punkt 6). Termin dekretu liczy
    # `termin_z_planu` od daty wystawienia FAKTURY — ta sama formuła co przy
    # zatwierdzaniu planu — rozrachunek dostaje ten termin, o którym
    # zdecydował właściciel.
    ksiegi_handlowe = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    nieukonczone = (
        uslugi_ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)
        if ksiegi_handlowe
        else uslugi_faktury.niezaksiegowane(cfg, conn)
    )
    # Błąd PDF-u albo eksportu po zatwierdzeniu też jest niedokończonym księgowaniem: wznowienie go domyka.
    po_zatwierdzeniu = uslugi_faktury.faktura_do_domkniecia_po_zatwierdzeniu(cfg, conn, faktura_id) is not None
    if po_zatwierdzeniu or any(f.faktura_id == faktura_id for f in nieukonczone):
        if ksiegi_handlowe:
            termin = (
                uslugi_kartoteka.termin_z_planu(plan, data_wystawienia)
                if data_wystawienia is not None
                else None
            )
            if termin is None:
                raise FakturyError(
                    f"Plan nr {plan_id} nie ma liczby dni terminu płatności albo "
                    f"faktura {numer} nie ma daty wystawienia, a dokończenie "
                    "dekretacji wymaga terminu rozrachunku. Zadekretuj poleceniem "
                    f"`faktury dokoncz-ksiegowanie --faktura {faktura_id} --termin "
                    "RRRR-MM-DD`, a potem wznów plan.",
                    kod="kartoteka.wznow_brak_terminu",
                )
            # Faktura offline nie jest w KSeF, więc ani słowo „w KSeF”, ani numer KSeF nie pasują.
            wyslanie = "jest wystawiona offline" if status == "offline" else f"jest w KSeF (numer {nr_ksef})"
            try:
                wynik_dekretacji = uslugi_ksiegi_dokumenty.dokoncz_dekretacje(
                    cfg,
                    conn,
                    faktura_id,
                    kontekst=kontekst,
                    termin=termin,
                )
            except KsiegiError as odmowa:
                # Faktura JEST w KSeF, więc odmowa dekretacji nie cofa planu
                # ani nie wysyła drugi raz. Plan zostaje `wystawiana`, a wynik
                # podaje polecenie, którym księgowanie zrobi się po usunięciu
                # przyczyny — jak w torze KPiR niżej (reguła 6: wynik, nie wyjątek).
                if odmowa.kod != "ksiegi.okres_zamkniety":
                    raise
                return WynikWznowienia(
                    plan_id,
                    "wystawiana",
                    faktura_id,
                    numer,
                    f"Faktura {numer} {wyslanie}, ale dekretacji nie da się zrobić:\n"
                    f"{odmowa}\n"
                    "Plan zostaje `wystawiana` i nie wysyłam faktury ponownie. Dekret i wiersz rejestru VAT "
                    "dostają datę sprzedaży, więc `faktury dokoncz-ksiegowanie` (także z terminem) "
                    "w tym samym zamkniętym okresie odmówi. Program nie przenosi operacji do innego okresu.",
                )
            # Dekret jest zatwierdzony: błąd eksportu po nim wraca w wyniku jak w torze KPiR, a nie jako wyjątek.
            zastrzezenie = uslugi_faktury.zastrzezenie_po_wysylce(wynik_dekretacji)
            if zastrzezenie is not None:
                return WynikWznowienia(
                    plan_id,
                    "wystawiana",
                    faktura_id,
                    numer,
                    f"Faktura {numer} {wyslanie}, ale zapis nie jest pełny. "
                    "Plan zostaje `wystawiana` i nie wysyłam faktury ponownie.\n"
                    f"{zastrzezenie}\n"
                    f"Gdy przyczyna zniknie, wznów plan poleceniem `faktury plan wznow --id {plan_id}`.",
                )
        else:
            wynik_domkniecia = uslugi_faktury.dokoncz_ksiegowanie(
                cfg, conn, faktura_id, kontekst=kontekst
            )
            zastrzezenie = uslugi_faktury.zastrzezenie_po_wysylce(wynik_domkniecia)
            if zastrzezenie is not None:
                # Faktura JEST w KSeF, więc zapis niedokończony (odmowa KPiR albo błąd eksportu) nie cofa planu
                # ani nie wysyła drugi raz. Plan zostaje `wystawiana`, a wynik niesie komendę, którą księgowanie
                # zrobi się po usunięciu przyczyny (reguła 6: wynik, nie wyjątek). Faktura offline nie jest w KSeF,
                # więc numer KSeF (None) i zdanie o ponownej wysyłce nie pasują: czeka na dosyłkę osobnym poleceniem.
                if status == "offline":
                    stan_faktury = (
                        f"Faktura {numer} jest wystawiona offline, ale zapis nie jest pełny. Plan zostaje "
                        "`wystawiana`. Do KSeF idzie osobną dosyłką (`ksef dosylka`), nie z tego polecenia."
                    )
                else:
                    stan_faktury = (
                        f"Faktura {numer} jest w KSeF (numer {nr_ksef}), ale zapis nie jest pełny. "
                        "Plan zostaje `wystawiana` i nie wysyłam faktury ponownie."
                    )
                return WynikWznowienia(
                    plan_id,
                    "wystawiana",
                    faktura_id,
                    numer,
                    f"{stan_faktury}\n"
                    f"{zastrzezenie}\n"
                    f"Gdy przyczyna zniknie, wznów plan poleceniem `faktury plan wznow --id {plan_id}`.",
                )
    uslugi_kartoteka.oznacz_wystawiona(
        conn, plan_id, faktura_id=faktura_id, numer=numer, kontekst=kontekst
    )
    if status == "offline":
        opis = (
            f"Faktura {numer} wystawiona offline: księgi domknięte. Do KSeF idzie "
            "osobną dosyłką (`ksef dosylka`), nie z tego polecenia."
        )
        if nie_doszla:
            opis += " KSeF nie zna faktury po przerwanej dosyłce, więc dosyłka jest do zrobienia."
    else:
        opis = (
            f"Faktura {numer} jest w KSeF (numer {nr_ksef}); księgi domknięte bez "
            "ponownej wysyłki."
        )
    return WynikWznowienia(plan_id, "wystawiona", faktura_id, numer, opis)


def pobierz_plany_faktur(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wszystkie: bool = False,
) -> tuple[fak_kartoteka.PlanFaktury, ...]:
    """Plany faktur do listy zatwierdzania (okno i strona wołają ten
    sam odczyt co CLI). Plany są wierszami bazy, więc czyta je
    lokalna kopia okna zdalnego tak samo jak baza lokalna. Domyślnie
    tylko `czeka`: wystawione i odrzucone nie wracają na listę."""
    return uslugi_kartoteka.lista_planow(conn, tylko_czekajace=not wszystkie)


def pobierz_plan_faktury(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    plan_id: int,
    *,
    kontekst: Kontekst,
) -> PodgladPlanu:
    """Podgląd JEDNEGO planu z sumami (okno i strona); brak planu to
    odmowa usługi, nie pusty ekran."""
    plan = uslugi_kartoteka.plan_po_id(conn, plan_id)
    netto, vat, brutto = uslugi_kartoteka.suma_planu(
        plan.pozycje, date.fromisoformat(str(plan.pola["data_sprzedazy"]))
    )
    pola = plan.pola
    if plan.szablon_id is not None:
        # Te same odpowiedzi co przy wystawieniu: gdy plan ich nie niesie, biorą się z szablonu.
        pola = uslugi_kartoteka.znaczniki_planu(conn, plan.szablon_id, pola)

    return PodgladPlanu(
        plan=plan,
        netto=netto,
        vat=vat,
        brutto=brutto,
        jst=_znacznik_planu("JST", pola, ROLA_PODMIOT3_JST, "jednostki podrzędnej JST", plan.nabywca_nip),
        gv=_znacznik_planu("GV", pola, ROLA_PODMIOT3_GV, "członka grupy VAT", plan.nabywca_nip),
        ostrzezenie_9a=formularze_faktury.ostrzezenie_9a(cfg, plan.nabywca_nip),
    )


def pobierz_stalych_klientow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, szukaj: str = ""
) -> tuple[uslugi_formularz.StalyKlient, ...]:
    """Lista stałych klientów do wyboru w kreatorze faktury (okno, strona i CLI): czysty odczyt."""
    return uslugi_formularz.stali_klienci(conn, szukaj=szukaj)


def pobierz_propozycje_faktury(
    cfg: Konfiguracja, conn: sqlite3.Connection, nip: str, dzien: date, *, kontekst: Kontekst
) -> uslugi_formularz.PropozycjaFaktury | None:
    """Propozycja faktury dla nabywcy z jego ostatniej faktury (`faktury propozycja`, okno i strona).
    Czyta XML tej faktury pod ścieżką serwera. `None`, gdy nabywca nie ma wystawionej faktury."""
    return uslugi_formularz.propozycja_dla_nabywcy(conn, nip, dzien)


def pobierz_stan_formularza_faktury(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nabywca_nip: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
) -> formularze_faktury.StanFormularza:
    """Stan formularza faktury przed zapisem (okno i strona): odmowy, sumy i ostrzeżenia z tej samej
    funkcji co podgląd przed wysyłką."""
    return formularze_faktury.stan_formularza(cfg, conn, nabywca_nip=nabywca_nip, pola=pola, pozycje=pozycje)


def _znacznik_planu(
    znacznik: str, pola: dict[str, Any], rola: int, opis: str, nabywca_nip: str
) -> ZnacznikPlanu:
    """Odpowiedź z nagłówka planu przez taką samą regułę co wystawienie (`formularze_faktury.przygotuj_dane_z_formularza` idzie
    przez `formularze_faktury._znacznik_podmiotu`). Brak odpowiedzi albo podmiotu zapisuje się jako `blad`, nie jako „nie”."""
    klucz = znacznik.lower()
    try:
        tak, podmioty = formularze_faktury._znacznik_podmiotu(
            znacznik, pola.get(klucz), pola.get(f"{klucz}_nip"), pola.get(f"{klucz}_nazwa"), rola, opis
        )
    except BladFormularzaFakturyError as blad:
        return ZnacznikPlanu(znacznik=znacznik, tak=None, blad=str(blad))
    if not podmioty:
        return ZnacznikPlanu(znacznik=znacznik, tak=False)
    if rola == ROLA_PODMIOT3_GV and podmioty[0].nip == nabywca_nip:
        # Ta sama reguła co `DaneFaktury`: przy GV nabywcą jest grupa VAT, więc jej członek nie ma NIP nabywcy.
        return ZnacznikPlanu(
            znacznik=znacznik,
            tak=None,
            blad="przy GV nabywcą jest grupa VAT, a członek nie może mieć NIP nabywcy.",
        )
    return ZnacznikPlanu(znacznik=znacznik, tak=True, nip=podmioty[0].nip, nazwa=podmioty[0].nazwa)


def opis_zapisu_znacznikow(wynik: uslugi_kartoteka.WynikZnacznikow) -> str:
    """Zdanie o zapisie odpowiedzi JST i GV szablonu z listą planów, które je dostały. CLI, okno i strona wypisują
    to samo, a plany wystawione, w toku wystawiania i odrzucone wprost zostają bez zmian."""
    szablon = wynik.szablon
    zdanie = (
        f"Zapisano odpowiedzi JST i GV szablonu nr {szablon.id} ({szablon.nazwa}): "
        f"JST {opis_odpowiedzi(szablon.jst, szablon.jst_nip, szablon.jst_nazwa)}, "
        f"GV {opis_odpowiedzi(szablon.gv, szablon.gv_nip, szablon.gv_nazwa)}."
    )
    if wynik.plany:
        numery = ", ".join(str(plan_id) for plan_id in wynik.plany)
        return (
            f"{zdanie} Plany czekające z tego szablonu dostały te odpowiedzi: nr {numery}. "
            "Plany w toku wystawiania, wystawione i odrzucone nie zmieniły się."
        )
    return (
        f"{zdanie} Nie ma planu czekającego z tego szablonu; plany w toku wystawiania, wystawione "
        "i odrzucone nie zmieniły się."
    )


def porzuc_plan(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    plan_id: int,
    *,
    kontekst: Kontekst,
) -> fak_kartoteka.PlanFaktury:
    """Odrzucenie planu przez właściciela (okno i strona) — to samo
    przejście stanu co `faktury plan odrzuc` w wierszu poleceń."""
    return uslugi_kartoteka.porzuc_plan(conn, plan_id, kontekst=kontekst)


def zaplanuj_podobna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    numer_zrodlowy: str,
    data_wystawienia: date,
    data_sprzedazy: date,
    gtu: str,
    tp: bool,
    jst: str | bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: str | bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
    kontekst: Kontekst,
) -> int:
    """Plan „wystaw podobną” z faktury źródłowej (okno, strona i CLI wołają ten
    sam zapis). Nic nie wysyła i nie rezerwuje numeru. Odpowiedzi JST i GV (tak/nie, przy tak NIP i nazwa
    podmiotu) podaje człowiek: stara faktura ich nie przenosi, a brak odpowiedzi to odmowa przed planem."""
    return uslugi_kartoteka.plan_podobnej(
        conn,
        numer_zrodlowy=numer_zrodlowy,
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        gtu=gtu,
        tp=tp,
        jst=formularze_faktury._tak_nie("znacznik JST", jst),
        jst_nip=jst_nip,
        jst_nazwa=jst_nazwa,
        gv=formularze_faktury._tak_nie("znacznik GV", gv),
        gv_nip=gv_nip,
        gv_nazwa=gv_nazwa,
        kontekst=kontekst,
    )


def przygotuj_plany_cykliczne(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    do_dnia: date,
    kontekst: Kontekst,
) -> tuple[uslugi_kartoteka.WynikPlanow, ...]:
    """Plany szablonów cyklicznych do dnia włącznie (okno, strona i CLI wołają
    ten sam zapis). Szkice do zatwierdzenia: nic nie wysyła i nie rezerwuje
    numeru."""
    return uslugi_kartoteka.przygotuj_plany_cykliczne(conn, do_dnia=do_dnia, kontekst=kontekst)


def pobierz_zalegle_terminy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    do_dnia: date,
    kontekst: Kontekst,
) -> tuple[uslugi_kartoteka.ZalegleTerminy, ...]:
    """Zaległe terminy szablonów sprzed miesiąca `do_dnia`, bez planów. Czysty
    odczyt: okno i strona pokazują je przed `przygotuj_plany_cykliczne`, bo
    ten zapis generuje wszystkie terminy, tak samo jak CLI."""
    return uslugi_kartoteka.zalegle_terminy(conn, do_dnia=do_dnia)


def podsumuj_fakture_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nabywca_nip: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
    termin: date | None = None,
) -> formularze_faktury.PodsumowanieFaktury:
    """To, co pokazuje okno przed wysyłką (`PotwierdzenieWysylkiDialog` i
    `Modal9aDialog`): sumy z `faktury.model.podsumuj_pozycje` (strona nie
    liczy) i sprawdzenie art. 9a (`core.stop_9a`). Walidacja formularza
    (`BladFormularzaFakturyError`) wychodzi tu, zanim cokolwiek trafi do
    kolejki, a numer faktury nie jest rezerwowany."""
    zbuduj_dane, pozycje_faktury = formularze_faktury.przygotuj_dane_z_formularza(
        cfg, nabywca_nip=nabywca_nip, pola=pola, pozycje=pozycje, termin=termin
    )
    return formularze_faktury.policz_podsumowanie(
        cfg,
        conn,
        nabywca_nip=nabywca_nip,
        pola=pola,
        zbuduj_dane=zbuduj_dane,
        pozycje_faktury=pozycje_faktury,
    )


def zadekretuj_fakture_sprzedazy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    konto_przychodu: str,
    termin: date,
    forma_zaplaty: str | None = None,
) -> WynikDekretacjiFaktury:
    """Ta sama funkcja usługowa, którą woła `ksiegi dekret sprzedaz`
    w wierszu poleceń (reguła 4) — tor ksiąg handlowych, sklejka faktury
    sprzedaży z dziennikiem (`uslugi.ksiegi_dokumenty
    .zadekretuj_fakture_sprzedazy`,)."""
    return uslugi_ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_id=faktura_id,
        termin=termin,
        konta={"przychod": konto_przychodu},
        forma_zaplaty=(forma_zaplaty or "").strip() or None,
    )


# --- KSeF: rozstrzyganie przerwanych wysyłek ---


def pobierz_otwarte_proby_ksef(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[sqlite3.Row]:
    return uslugi_ksef.otwarte_proby(conn)


def rozstrzygnij_probe_ksef(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> uslugi_ksef.WynikRozstrzygnieciaProby:
    return uslugi_ksef.rozstrzygnij_probe(cfg, conn, proba_id, kontekst=kontekst, http=client)


def rozstrzygnij_probe_ksef_recznie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    doszla: bool,
    uzasadnienie: str,
    nr_ksef: str | None = None,
) -> uslugi_ksef.WynikRozstrzygnieciaProby:
    """`potwierdzono=True` na sztywno: świadome potwierdzenie już się
    odbyło w oknie `gui.dialogi_proby_ksef.ZapiszStanRecznieDialog`
    (ostrzeżenie widoczne cały czas + osobny, jednoznacznie nazwany
    przycisk) — w odróżnieniu od CLI (`ksef rozstrzygnij-recznie
    --potwierdzam`), które przekazuje flagę zebraną z argumentów
    wiersza poleceń."""
    return uslugi_ksef.rozstrzygnij_probe_recznie(
        cfg,
        conn,
        proba_id,
        kontekst=kontekst,
        doszla=doszla,
        uzasadnienie=uzasadnienie,
        nr_ksef=nr_ksef,
        potwierdzono=True,
    )


def fraza_zamkniecia_szkicu(srodowisko: str | None, numer: str) -> str:
    """Pisemne potwierdzenie zamknięcia szkicu: okno, strona i CLI budują ten sam napis. Nazywa środowisko próby,
    bo dla `prod` to decyzja o produkcyjnym numerze faktury. Szkic bez próby nie ma środowiska, więc fraza go nie nazywa."""
    if not srodowisko:
        return f"ZAMKNIJ SZKIC {numer}"
    return f"ZAMKNIJ SZKIC {srodowisko.upper()} {numer}"


def zamknij_szkic_nie_do_ponowienia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    uzasadnienie: str,
    potwierdzono: bool,
    client: httpx.Client | None = None,
) -> uslugi_ksef.WynikRozstrzygnieciaProby:
    """Zamknięcie szkicu po próbie, której nie da się ponowić: ta sama usługa co `faktury zamknij-szkic`, okno i strona.
    `potwierdzono` zbiera klient (CLI flagą `--potwierdzam`, okno i strona własnym dialogiem), a usługa odmawia bez niego."""
    return uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst,
        uzasadnienie=uzasadnienie,
        potwierdzono=potwierdzono,
        http=client,
    )


def odrzuc_numer_zajety(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    uzasadnienie: str,
) -> ksef_rozstrzygnij.WynikRozstrzygniecia:
    """Próba z 440, pod numerem faktury jest INNY dokument: ta sama funkcja co `ksef odrzuc-numer-zajety`.
    `potwierdzono=True` na sztywno z tego samego powodu co `rozstrzygnij_probe_ksef_recznie`: okno i strona
    zbierają potwierdzenie w swoim dialogu, a `zdalne.WYMAGAJA_POTWIERDZENIA` pilnuje go w trybie zdalnym."""
    return uslugi_ksef.odrzuc_numer_zajety(
        conn, kontekst=kontekst, proba_id=proba_id, uzasadnienie=uzasadnienie, potwierdzono=True
    )


def zadeklaruj_przypadek_offline(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    offline_przypadek: str | None = None,
    zakonczono: date | None = None,
    poczatek: date | None = None,
) -> uslugi_ksef.ZadeklarowanyPrzypadek:
    """Przypadek trybu offline i data zakończenia przyczyny wystawionej faktury
    (art. 106nha ustawy o VAT): ta sama funkcja co `ksef przypadek` w wierszu
    poleceń. Brak przypadku i brak daty to odmowa usługi, a nie wartość domyślna."""
    return uslugi_ksef.zadeklaruj_przypadek_offline(
        conn,
        kontekst=kontekst,
        faktura_id=faktura_id,
        offline_przypadek=offline_przypadek,
        zakonczono=zakonczono,
        poczatek=poczatek,
        dzisiaj=date.today(),
    )


def ustaw_rodzaj_zal15_faktury(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    lp: int,
    rodzaj: str,
) -> None:
    """Oznaczenie pozycji wystawionej faktury z załącznika nr 15 jako towar albo usługa: ta sama usluga co
    `faktury rodzaj-zal15`, okno i strona. Program nie zgaduje rodzaju; odmowy zostają w `uslugi.faktury`."""
    del cfg
    uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=faktura_id, lp=lp, rodzaj=rodzaj)


def ustaw_srodowisko_offline(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    srodowisko: str,
    potwierdzono_zmiane: bool = False,
) -> str:
    """Środowisko KSeF faktury offline (wiersz sprzed migracji 0277 albo zapisany wcześniej): ta sama funkcja co
    `ksef srodowisko-offline` w wierszu poleceń. Program nie zgaduje środowiska, więc podaje je człowiek.
    Zmiana zapisanego środowiska wymaga `potwierdzono_zmiane=True`, czyli potwierdzenia pokazanego starego i nowego
    środowiska."""
    return uslugi_ksef.ustaw_srodowisko_offline(
        conn,
        kontekst=kontekst,
        faktura_id=faktura_id,
        srodowisko=srodowisko,
        potwierdzono_zmiane=potwierdzono_zmiane,
    )


# --- KSeF: wniosek o certyfikat (wejście bez pliku .p12 z aplikacji web) ---


def wniosek_certyfikat_ksef(
    cfg: Konfiguracja,
    conn: sqlite3.Connection | None,
    *,
    kontekst: Kontekst | None,
    srodowisko: str,
    typ: str,
    nazwa: str = "",
    referencja: str | None = None,
    client: httpx.Client | None = None,
) -> ksef_certyfikaty.WynikWniosku:
    """Wniosek o certyfikat KSeF przez API (`ksef.certyfikaty.zloz_i_zapisz`):
    uwierzytelnienie XAdES, CSR z danych DN podmiotu, zapis pary
    certyfikat+klucz do katalogu sekretów. Okno woła go w wątku bazy,
    strona przez kolejkę (rodzaj `ksef_wniosek_certyfikat`), CLI wprost.
    `kontekst` wstrzykuje worker albo powłoka okna, ale wniosek sam nie
    pisze dziennika zdarzeń: dowodem złożenia jest plik w sekretach i
    stan zadania kolejki, nie wpis."""
    return uslugi_ksef.zloz_wniosek_certyfikatu(
        cfg,
        srodowisko,
        typ,
        nazwa,
        numer_referencyjny=referencja,
        conn=conn,
        client=client,
    )


# --- Faktury zakupu / KSeF pull ---


def pobierz_faktury_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[WierszFakturyZakupu, ...]:
    return faktury_zakupu_roku(conn, rok)


def wykonaj_ksef_pull(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str,
    od_daty: date | None = None,
    client: httpx.Client | None = None,
) -> WynikPull:
    """Pobranie faktur zakupowych z KSeF na połączeniu wątku bazy:
    `ksef.pull.pull` nie otwiera już własnego
    połączenia, tylko dostaje `conn` od klienta, który otworzył bazę
    przez `klienci.sesja.otworz_baze`)."""
    return uslugi_ksef.pull_i_zapisz(
        cfg, conn, kontekst=kontekst, srodowisko=srodowisko, od_daty=od_daty, http=client
    )


def wykonaj_ksef_zbiorcze(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    client: httpx.Client | None = None,
) -> WynikZbiorczych:
    """Sprawdzenie identyfikatorów zbiorczych faktur zakupu po pobraniu: ta sama usługa co
    `uslugi.ksef.uzupelnij_zbiorcze`, osobne zadanie kolejki."""
    return uslugi_ksef.uzupelnij_zbiorcze(cfg, conn, kontekst=kontekst, srodowisko=srodowisko, http=client)


def wykonaj_ksef_identyfikator_zbiorczy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktury_zakupu_ids: tuple[int, ...],
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> WygenerowanyIdentyfikator:
    """Identyfikator zbiorczy KSeF dla faktur zakupu jednego dostawcy: ta sama usługa co
    `ksef identyfikator-zbiorczy`, okno i strona. `None` znaczy środowisko domyślne z configu."""
    return uslugi_ksef.generuj_identyfikator_zbiorczy(
        cfg,
        conn,
        kontekst=kontekst,
        faktury_zakupu_ids=faktury_zakupu_ids,
        srodowisko=srodowisko,
        http=http,
    )


def wykonaj_ksef_dosylke(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
    faktury: list[int] | None = None,
) -> list[uslugi_ksef.WynikDosylkiPozycji]:
    """Dosłanie do KSeF wszystkich faktur offline czekających na dosyłkę:
    ta sama funkcja co `ksef dosylka` w wierszu poleceń. Środowisko podaje
    wołający; okno i strona biorą je z ustawień, tak jak pobranie i wystawienie.
    `None` znaczy środowisko domyślne z configu."""
    return uslugi_ksef.dosylka_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        srodowisko=srodowisko,
        http=http,
        faktury=None if faktury is None else tuple(faktury),
    )


def zaksieguj_fakture_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
    miesiac: str,
    kolumna_kosztu: str,
    odliczenie: PrawoDoOdliczenia | None = None,
    # `Decimal` gotowy z wyniku usługi (ekran go nie liczy); typ tylko
    # w adnotacji — patrz blok `TYPE_CHECKING` na górze modułu.
    proporcja: Decimal | None = None,
    podstawa_czesciowego: PodstawaCzesciowego | None = None,
    srodek_trwaly: bool = False,
    # Oryginał korekty spoza programu: potwierdzenie, że jego koszt był ujęty w KPiR.
    oryginal_spoza_programu: bool = False,
    # Limit z art. 23 ust. 1 pkt 47a: wszystkie trzy pola albo żadne (`uslugi.kpir.leasing_samochodu_z_pol`).
    leasing_wartosc_samochodu: Decimal | None = None,
    leasing_kategoria: str | None = None,
    leasing_czesc_objeta_limitem: Decimal | None = None,
    # Limit z art. 23 ust. 1 pkt 46, 46a i 47: rodzaj zakupu samochodu i, przy składce, wartość samochodu do ubezpieczenia.
    samochod_rodzaj: str | None = None,
    samochod_wartosc_ubezpieczenia: Decimal | None = None,
    # Korekta zakupu z KSeF: `blad_rachunkowy` albo `pozostale` (`kpir.model.PRZYCZYNY_KOREKTY_ZAKUPU`).
    przyczyna_korekty: str | None = None,
) -> WynikZaksiegowaniaZakupu:
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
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
        oryginal_spoza_programu=oryginal_spoza_programu,
        leasing_samochodu=uslugi_kpir.leasing_samochodu_z_pol(
            leasing_wartosc_samochodu, leasing_kategoria, leasing_czesc_objeta_limitem
        ),
        samochod=uslugi_kpir.samochod_zakupu_z_pol(samochod_rodzaj, samochod_wartosc_ubezpieczenia),
        przyczyna_korekty=przyczyna_korekty,
    )


# --- Reguły księgowania zakupu według NIP sprzedawcy (migracja 0061) ---
#
# Okno, strona i CLI wołają te same funkcje `uslugi.kpir`, co księgowanie
# wyżej: reguły, podpowiedź i propozycje są czystymi odczytami
# (`kpir.reguly`), decyzje użytkownika idą przez `dodaj_regule_zakupu`,
# `usun_regule_zakupu` i `odrzuc_propozycje_reguly` w kopercie
# `operacja`/`transakcja`/`dziennik`. Sieci tu nie ma — kolejka
# `uslugi.kolejka.zlec` nie jest potrzebna. Reguła podpowiada przy
# księgowaniu i nigdy nie księguje sama.


def pobierz_reguly_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[RegulaZakupu, ...]:
    """Czysty odczyt reguł księgowania zakupu (`uslugi.kpir.reguly_
    zakupow`), sygnatura jednolita z resztą wątku roboczego."""
    del cfg, kontekst
    return uslugi_kpir.reguly_zakupow(conn)


def pobierz_podpowiedz_reguly_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, sprzedawca_nip: str | None, *, kontekst: Kontekst
) -> RegulaZakupu | None:
    """Czysty odczyt podpowiedzi przy księgowaniu (`uslugi.kpir
    .podpowiedz_reguly_zakupu`): reguła dla NIP sprzedawcy albo `None`."""
    del cfg, kontekst
    return uslugi_kpir.podpowiedz_reguly_zakupu(conn, sprzedawca_nip)


def pobierz_propozycje_regul_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[PropozycjaReguly, ...]:
    """Czysty odczyt propozycji reguł (`uslugi.kpir.propozycje_regul_
    zakupu`): sprzedawcy po N jednakowych decyzjach; bez progu w configu
    lista jest zawsze pusta."""
    return uslugi_kpir.propozycje_regul_zakupu(cfg, conn)


def dodaj_regule_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    sprzedawca_nip: str,
    kolumna_kosztu: str,
    prawo_do_odliczenia: str,
    proporcja: Decimal | None = None,
    podstawa_czesciowego: str | None = None,
    srodek_trwaly: bool = False,
) -> int:
    """Mutacja — okno/strona/CLI: `uslugi.kpir.dodaj_regule_zakupu` z
    wpisem w dzienniku. Odmowy złego NIP, kolumny, odliczenia i proporcji
    przechodzą jak każdy błąd domenowy (`router_bledow`); reguła po
    zapisie tylko PODPOWIEDZA, nigdy nie księguje sama."""
    return uslugi_kpir.dodaj_regule_zakupu(
        cfg,
        conn,
        kontekst=kontekst,
        sprzedawca_nip=sprzedawca_nip,
        kolumna_kosztu=kolumna_kosztu,
        prawo_do_odliczenia=prawo_do_odliczenia,
        proporcja=proporcja,
        podstawa_czesciowego=cast(PodstawaCzesciowego | None, podstawa_czesciowego),
        srodek_trwaly=srodek_trwaly,
    )


def usun_regule_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, regula_id: int, *, kontekst: Kontekst
) -> None:
    """Mutacja — `uslugi.kpir.usun_regule_zakupu`; nieznane id to odmowa
    `kpir.regula_nieznana`, nie ciche nicnierobienie."""
    uslugi_kpir.usun_regule_zakupu(cfg, conn, regula_id, kontekst=kontekst)


def dodaj_regule_konta(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    sprzedawca_nip: str,
    konto_numer: str,
    odliczenie: str,
    proporcja: Decimal | None = None,
    podstawa_czesciowego: str | None = None,
) -> int:
    """Mutacja — `uslugi.ksiegi.dodaj_regule_konta`; ten sam zapis co `ksiegi reguly-konta dodaj`.

    Prawo do odliczenia jest wyborem z listy: wartość spoza niej to odmowa przed zapisem.
    Proporcję i źródło proporcji sprawdza domena, a nie klient."""
    return uslugi_ksiegi.dodaj_regule_konta(
        cfg,
        conn,
        kontekst=kontekst,
        sprzedawca_nip=sprzedawca_nip,
        konto_numer=_wymagany(konto_numer, "konto"),
        prawo=cast(
            PrawoDoOdliczenia,
            _wybor_z_listy("odliczenie", odliczenie, ("pelne", "czesciowe", "brak")),
        ),
        proporcja=proporcja,
        podstawa=cast(PodstawaCzesciowego | None, podstawa_czesciowego),
    )


def usun_regule_konta(
    cfg: Konfiguracja, conn: sqlite3.Connection, regula_id: int, *, kontekst: Kontekst
) -> None:
    """Mutacja — `uslugi.ksiegi.usun_regule_konta`; nieznane id to odmowa, nie ciche nicnierobienie."""
    uslugi_ksiegi.usun_regule_konta(cfg, conn, kontekst=kontekst, regula_id=regula_id)


def pobierz_reguly_konta(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[ksiegi_reguly_konta.RegulaKonta]:
    """Czysty odczyt reguł konta kosztu zakupu spółki (`uslugi.ksiegi.pobierz_reguly_konta`);
    sygnatura jednolita z resztą wątku roboczego, więc `kontekst` jest tu nieużywany."""
    del kontekst
    return uslugi_ksiegi.pobierz_reguly_konta(cfg, conn)


def odrzuc_propozycje_reguly(
    cfg: Konfiguracja, conn: sqlite3.Connection, sprzedawca_nip: str, *, kontekst: Kontekst
) -> None:
    """Mutacja — `uslugi.kpir.odrzuc_propozycje_reguly`: dopóki decyzja
    zostaje w bazie, ta sama propozycja nie wraca na listę. Brak
    propozycji dla NIP to odmowa `kpir.propozycja_brak`."""
    uslugi_kpir.odrzuc_propozycje_reguly(cfg, conn, sprzedawca_nip, kontekst=kontekst)


def dzien_obowiazku_importu(data_wykonania: str, data_wystawienia: str, data_zaplaty: str) -> date:
    """Dzień obowiązku podatkowego importu usług: od niego kurs VAT bierze się z
    ostatniego dnia roboczego przed tym dniem. Okno i strona pobierają kurs VAT dla
    tego dnia (ta sama funkcja usługowa co CLI, reguła 4)."""
    return uslugi_zakupy_zagraniczne.dzien_obowiazku(data_wykonania, data_wystawienia, data_zaplaty)


def zaplata_zakupu_zagranicznego(data_zaplaty: str, *, niezaplacona: bool) -> str:
    """Data zapłaty faktury spoza KSeF z formularza albo "" przy jawnym znaczniku „niezapłacona”.

    Pusta data bez znacznika i data razem ze znacznikiem to odmowa: od tego wyboru zależy dzień obowiązku
    VAT (art. 19a ust. 1 i 8 ustawy o VAT), a program nie zgaduje. Zapis faktury i kurs VAT ze strony idą
    tą samą kontrolą."""
    zaplata = data_zaplaty.strip()
    if zaplata and niezaplacona:
        raise NieprawidloweDaneError(
            "Podaj albo datę zapłaty, albo „niezapłacona”, nie oba naraz.", kod="rejestr_vat.zakup_poza_ksef"
        )
    if not zaplata and not niezaplacona:
        raise NieprawidloweDaneError(
            "Podaj datę zapłaty albo zaznacz, że faktura jest niezapłacona (obowiązek VAT zależy od tej decyzji).",
            kod="rejestr_vat.zakup_poza_ksef",
        )
    return "" if niezaplacona else zaplata


def uzupelnij_adres_dostawcy_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, faktura_id: int, adres: str
) -> None:
    """Adres dostawcy (K_5B) faktury spoza KSeF: ta sama funkcja, którą woła `kpir zaksieguj adres-dostawcy`
    (reguła 4). Bez tego adresu JPK_PKPiR odmawia wiersza. Sygnatura `(cfg, conn, ...)` jak u każdego
    zapisu, bo wątek bazy i tryb zdalny wołają polecenie tak samo."""
    uslugi_zakupy_zagraniczne.uzupelnij_adres_dostawcy(conn, kontekst=kontekst, faktura_id=faktura_id, adres=adres)


def dodaj_zakup_zagraniczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_wykonania: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: str,
    kwota_vat: str | None = None,
    kurs_nbp: str | None = None,
    tabela_nbp: str | None = None,
    kurs_vat: str | None = None,
    tabela_vat: str | None = None,
    usluga_zwolniona: bool | None = None,
    vat_do_kosztow: bool | None = None,
    opis: str | None = None,
    kolumna_kosztu: str | None = None,
    srodek_trwaly: bool = False,
    odliczenie: str | None = None,
    towar_art17: bool = False,
    proporcja_szacunkowa: str | None = None,
    stawka_vat: str | None = None,
    oswiadczenie_art17: bool | None = None,
    zaplata_calosc: bool | None = None,
    adres_dostawcy: str | None = None,
    potwierdzam_art_28b: bool = False,
    samochod_rodzaj: str | None = None,
    samochod_wartosc_ubezpieczenia: Decimal | None = None,
) -> uslugi_zakupy_zagraniczne.WynikZakupuZagranicznego:
    """Faktura zakupu spoza KSeF od zagranicznego usługodawcy: ta sama
    funkcja usługowa, którą woła `kpir zaksieguj zakup-zagraniczny` (reguła 4).
    Kwoty i kurs idą jako napisy z formularza — parsuje je usługa.
    `srodek_trwaly`: zakup dotyczy środka (K_40/K_41, próg art. 22d), jak przy KSeF.
    `odliczenie`: prawo do odliczenia VAT z importu (pelne, pojazd-50, proporcja-art90, brak).
    `towar_art17`: dostawa towaru od podatnika bez siedziby w Polsce, nabywca rozlicza VAT
    (art. 17 ust. 1 pkt 5); wtedy `stawka_vat` i `oswiadczenie_art17` są wymagane.
    `samochod_rodzaj`: limit samochodu (pkt 46, 46a, 47), wymagany przy `pojazd-50` bez leasingu; `bez_limitu` to zakup,
    którego limit nie dotyczy."""
    return uslugi_zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg,
        conn,
        kontekst=kontekst,
        numer_faktury=numer_faktury,
        nazwa_dostawcy=nazwa_dostawcy,
        kraj_dostawcy=kraj_dostawcy,
        nr_vat_dostawcy=nr_vat_dostawcy,
        adres_dostawcy=adres_dostawcy,
        data_wystawienia=data_wystawienia,
        data_wykonania=data_wykonania,
        data_zaplaty=data_zaplaty,
        waluta=waluta,
        kwota_netto=kwota_netto,
        kwota_vat=kwota_vat,
        kurs_nbp=kurs_nbp,
        tabela_nbp=tabela_nbp,
        kurs_vat=kurs_vat,
        tabela_vat=tabela_vat,
        usluga_zwolniona=usluga_zwolniona,
        vat_do_kosztow=vat_do_kosztow,
        opis=opis,
        kolumna_kosztu=kolumna_kosztu,
        srodek_trwaly=srodek_trwaly,
        odliczenie=odliczenie,
        towar_art17=towar_art17,
        proporcja_szacunkowa=proporcja_szacunkowa,
        stawka_vat=stawka_vat,
        oswiadczenie_art17=oswiadczenie_art17,
        zaplata_calosc=zaplata_calosc,
        potwierdzam_art_28b=potwierdzam_art_28b,
        samochod=uslugi_kpir.samochod_zakupu_z_pol(samochod_rodzaj, samochod_wartosc_ubezpieczenia),
    )


def ustaw_odliczenie_zakupu_zagranicznego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    odliczenie: str | None,
    *,
    kontekst: Kontekst,
    rodzaj_zmiany: str | None = None,
    vat_zaksiegowany: str | None = None,
    proporcja_szacunkowa: str | None = None,
    data_zaplaty: str | None = None,
    koszt_poza_programem: bool = False,
) -> str:
    """Prawo do odliczenia importu usług dla faktury spoza KSeF zapisanej bez niego (sprzed migracji 0216)
    albo jego zmiana. Ta sama funkcja co `rejestr-vat import-uslug-odliczenie`, okno i strona.
    `koszt_poza_programem` potwierdza, że korektę kosztu za zamknięty miesiąc KPiR rozliczy się poza programem.
    `rodzaj_zmiany` (`poprawa_bledu` albo `zmiana_przeznaczenia`) wybiera użytkownik, gdy zmiana jest
    w innym miesiącu niż import; bez niego usługa pyta odmową. `vat_zaksiegowany` to kwota VAT w koszcie
    KPiR przy księgowaniu, o którą usługa prosi, gdy wpis sprzed zapisu tej kwoty nie daje się odtworzyć.
    `data_zaplaty` dopisuje zapłatę zakupu zapisanego bez niej. Zwraca zdanie o złożonym JPK albo pusty tekst."""
    return uslugi_zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_zakupu_id=faktura_zakupu_id,
        odliczenie=odliczenie,
        rodzaj_zmiany=rodzaj_zmiany,
        vat_zaksiegowany=vat_zaksiegowany,
        proporcja_szacunkowa=proporcja_szacunkowa,
        data_zaplaty=data_zaplaty,
        koszt_poza_programem=koszt_poza_programem,
    )


def zapisz_dokument_wewnetrzny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data_zdarzenia: str,
    nazwa_odbiorcy: str,
    wartosc: str,
    stawka: str,
    ilosc: str | None = None,
    odliczenie: str | None = None,
    ewidencja: str | None = None,
) -> uslugi_rejestr_vat.WynikDokumentuWewnetrznego:
    """Dokument wewnętrzny VAT (art. 7 ust. 2, art. 8 ust. 2): ta sama funkcja co
    `rejestr-vat dokument-wewnetrzny` i strona. `cfg` stoi pierwszy, bo wątek roboczy
    okna woła każde zlecenie jako `(cfg, conn, ...)`; sama usługa go nie potrzebuje.
    Pola przychodzą jako napisy z formularza (pusty wybór to brak odpowiedzi)."""
    return uslugi_rejestr_vat.zapisz_dokument_wewnetrzny(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj=rodzaj,
        data_zdarzenia=data_zdarzenia,
        nazwa_odbiorcy=nazwa_odbiorcy,
        wartosc=wartosc,
        stawka=stawka,
        ilosc=ilosc,
        odliczenie=odliczenie,
        ewidencja=ewidencja,
    )


def anuluj_dokument_wewnetrzny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dowod: str,
    powod: str,
) -> str:
    """Anulowanie dokumentu wewnętrznego VAT po numerze `WEW/RRRR/NNNN`: ta sama funkcja co
    `rejestr-vat dokument-wewnetrzny-anuluj`, okno i strona. `cfg` stoi pierwszy z tego samego powodu co
    w `zapisz_dokument_wewnetrzny`. Odmowa (brak numeru, brak powodu, już anulowany) zostaje bez zmian w bazie."""
    return uslugi_rejestr_vat.anuluj_dokument_wewnetrzny(cfg, conn, kontekst=kontekst, dowod=dowod, powod=powod)


def zapisz_raport_kasy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_raportu: str,
    brutto: str,
    stawka: str,
    potwierdz_druga_kase: bool = False,
) -> uslugi_rejestr_vat.WynikRaportuKasy:
    """Raport dobowy z kasy (RO): ta sama funkcja co `rejestr-vat raport-kasy`, okno i strona.
    `cfg` stoi pierwszy jak przy pozostałych zleceniach okna; usluga go potrzebuje, bo od rodzaju ksiąg
    zależy, czy miesiąc jest zamknięty. Pola przychodzą jako napisy z formularza (pusty wybór to brak odpowiedzi)."""
    return uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg,
        conn,
        kontekst=kontekst,
        data_raportu=data_raportu,
        brutto=brutto,
        stawka=stawka,
        potwierdz_druga_kase=potwierdz_druga_kase,
    )


def usun_raport_kasy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str
) -> str:
    """Usunięcie błędnego raportu kasy (RO): ta sama funkcja co `rejestr-vat raport-kasy-usun`, okno i strona.
    Zwraca komunikat z numerem usuniętego raportu (i zdaniem o korekcie, gdy JPK za miesiąc jest złożony)."""
    return uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=kontekst, dowod=dowod)


def storno_raportu_kasy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, data_storna: str
) -> str:
    """Storno błędnego raportu kasy (RO), także z zamkniętego miesiąca: ta sama funkcja co
    `rejestr-vat raport-kasy-storno`, okno i strona. Okno i tryb zdalny podają `cfg` i `conn` jako dwa
    pierwsze argumenty każdego zlecenia. Zwraca komunikat z numerem storna."""
    return uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=kontekst, dowod=dowod, data_storna=data_storna
    )


def pomin_fakture_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
    powod: str,
) -> Path:
    """Ta sama funkcja usługowa, którą woła `ksef pomin` w wierszu
    poleceń (reguła 4) — okno nie ma tu ani jednej reguły własnej."""
    return uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_zakupu_id, powod=powod, kontekst=kontekst
    )


def cofnij_pominiecie_faktury_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
) -> Path:
    """Odpowiednik `ksef cofnij-pominiecie`. Droga powrotna MUSI istnieć
    w oknie: ekran, który wchodzi w stan i sam z niego nie wychodzi,
    zmusza właściciela do otwarcia konsoli po pomyłkowym kliknięciu."""
    return uslugi_ksef.cofnij_pominiecie(
        cfg, conn, faktura_zakupu_id, kontekst=kontekst
    )


def zadekretuj_fakture_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
    konto_kosztu: str | None,
    termin: date,
    odliczenie: PrawoDoOdliczenia,
    # BEZ wartości domyślnej.
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    # Źródło proporcji przy `czesciowe`; przy innym prawie `None`. Brak przy `czesciowe` odmawia usługa.
    podstawa_czesciowego: PodstawaCzesciowego | None = None,
    konto_zaliczek: str | None = None,
    zaliczki: tuple[int, ...] = (),
    nie_rozlicza_zaliczek: bool = False,
    w_biezacym_okresie: bool = False,
) -> WynikDekretacjiZakupu:
    """Ta sama funkcja usługowa, którą woła `ksiegi dekret zakup` w
    wierszu poleceń (reguła 4) — tor ksiąg handlowych, dekret I zasilenie
    rejestru VAT zakupu jednym wywołaniem (`uslugi.ksiegi_dokumenty
    .zadekretuj_fakture_zakupu`,). `odliczenie`,
    `proporcja` i `srodek_trwaly` są OBOWIĄZKOWE, bez wartości domyślnej
    w żadnej warstwie — dialog w oknie zbiera je bez pól wstępnie
    wypełnionych, ten adapter niczego tu nie podstawia."""
    return uslugi_ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_id=faktura_zakupu_id,
        konto_kosztu=konto_kosztu,
        termin=termin,
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego=podstawa_czesciowego,
        srodek_trwaly=srodek_trwaly,
        konto_zaliczek=konto_zaliczek,
        zaliczki=zaliczki,
        nie_rozlicza_zaliczek=nie_rozlicza_zaliczek,
        w_biezacym_okresie=w_biezacym_okresie,
    )


def zadekretuj_fakture_zakupu_z_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    konto_kosztu: str | None = None,
    termin: date,
    odliczenie: str,
    proporcja: str | None = None,
    podstawa_czesciowego: str | None = None,
    srodek_trwaly: bool,
    konto_zaliczek: str | None = None,
    zaliczki: tuple[int, ...] = (),
    nie_rozlicza_zaliczek: bool = False,
    w_biezacym_okresie: bool = False,
) -> WynikDekretacjiZakupu:
    """Zadekretowanie zlecane z kolejki: te same wybory co `zadekretuj_fakture_zakupu`, a
    prawo do odliczenia i proporcja przychodzą napisami z formularza. Kurs NBP dnia operacji idzie przez
    sieć, więc strona nie zadekretuje sama: zleca rodzaj `faktura_zakup_zadekretuj`.
    Proporcja to napis `0,5` albo `50%` (ułamek z przedziału (0, 1), jak w `rejestr_vat.model`), `None` gdy
    odliczenie nie jest częściowe. Brak tych wyborów odmawia usługa, nie wartość domyślna."""
    if odliczenie not in ("pelne", "czesciowe", "brak"):
        raise NieprawidloweDaneError(
            f"Prawo do odliczenia „{odliczenie}” nie jest jednym z: pelne, czesciowe, brak.",
            kod="ksiegi.odliczenie",
        )
    return zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_zakupu_id=faktura_zakupu_id,
        konto_kosztu=konto_kosztu,
        termin=termin,
        odliczenie=cast(PrawoDoOdliczenia, odliczenie),
        proporcja=None if proporcja is None else parsuj_proporcje_ulamek(proporcja),
        podstawa_czesciowego=cast(PodstawaCzesciowego | None, podstawa_czesciowego),
        srodek_trwaly=srodek_trwaly,
        konto_zaliczek=konto_zaliczek,
        zaliczki=zaliczki,
        nie_rozlicza_zaliczek=nie_rozlicza_zaliczek,
        w_biezacym_okresie=w_biezacym_okresie,
    )


# --- Kontrahenci ---


def pobierz_kontrahentow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[KontrahentCache, ...]:
    return kontrahenci_wszyscy(conn)


def pobierz_do_zaplaty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, data_platnosci: date, kontekst: Kontekst
) -> tuple[uslugi_kontrahenci.PlatnoscDoZaplaty, ...]:
    """Lista „Do zapłaty” z tytułem przelewu i komunikatem MPP na `data_platnosci`:
    ta sama funkcja co CLI `kontrahenci do-zaplaty`, okno i strona."""
    return uslugi_kontrahenci.do_zaplaty(conn, data_platnosci)


def pobierz_faktura_do_zaplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    data_platnosci: date,
    kontekst: Kontekst,
) -> uslugi_kontrahenci.PlatnoscDoZaplaty | None:
    """Pozycja jednej faktury z listy „Do zapłaty”: ta sama funkcja co `do_zaplaty`, ale bez budowania całej listy."""
    return uslugi_kontrahenci.faktura_do_zaplaty(conn, faktura_zakupu_id, data_platnosci)


def pobierz_faktury_do_sprawdzenia_rachunku(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[FakturaDoSprawdzenia]:
    return uslugi_kontrahenci.faktury_do_sprawdzenia_rachunku(conn)


def pobierz_faktury_z_zaplata_bez_rachunku(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_kontrahenci.FakturaZZaplataBezRachunku, ...]:
    """Faktury z zapłatą bez rachunku, które można cofnąć: ta sama funkcja co CLI, okno i strona."""
    return uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn)


def sprawdz_rachunek_dostawcy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nip: str,
    rachunek: str,
    *,
    kontekst: Kontekst,
    na_dzien: date | None = None,
    faktura_zakupu_id: int | None = None,
    kwota: Decimal | None = None,
    client: httpx.Client | None = None,
) -> WynikRachunku:
    """`kwota` przychodzi tu jako `Decimal` WZIĘTY Z WYNIKU usługi
    (`FakturaDoSprawdzenia.brutto`), nie zbudowany w oknie — ekran
    przekazuje obiekt dalej, nie tworzy go i nie liczy na nim, więc
    zakaz importu `decimal` w `gui/**` zostaje nienaruszony.

    Typ `Decimal` jest tu tylko w adnotacji (blok `TYPE_CHECKING` na górze
    modułu)."""
    return uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
        cfg,
        conn,
        nip,
        rachunek,
        kontekst=kontekst,
        na_dzien=na_dzien,
        faktura_zakupu_id=faktura_zakupu_id,
        kwota=kwota,
        client=client,
    )


def zapisz_zawiadomienie_zaw_nr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nip: str,
    rachunek: str,
    data_zlozenia: date,
    *,
    kontekst: Kontekst,
) -> None:
    """Ta sama funkcja usługowa co `kontrahenci zaw-nr` w wierszu poleceń."""
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=nip,
        rachunek=rachunek,
        data_zlozenia=data_zlozenia,
        kontekst=kontekst,
    )


def pobierz_zawiadomienia_zaw_nr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_kontrahenci.ZawiadomienieZawNr, ...]:
    """Ta sama funkcja usługowa co `kontrahenci zaw-nr-lista` w wierszu poleceń."""
    return uslugi_kontrahenci.lista_zawiadomien_zaw_nr(conn)


def usun_zawiadomienie_zaw_nr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zawiadomienie_id: int,
    powod: str,
    *,
    kontekst: Kontekst,
) -> None:
    """Ta sama funkcja usługowa co `kontrahenci zaw-nr-usun` w wierszu poleceń. Powód jest obowiązkowy."""
    uslugi_kontrahenci.usun_zawiadomienie_zaw_nr(
        conn,
        zawiadomienie_id=zawiadomienie_id,
        powod=powod,
        kontekst=kontekst,
    )


def zapisz_zaplate_bez_rachunku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    data: date,
    kwota_tekst: str,
    *,
    kontekst: Kontekst,
) -> Decimal:
    """Kwota idzie napisem z formularza; parsuje ją usługa, bo `klienci/**`
    nie importuje `decimal`. Zwraca kwotę zapisaną w bazie."""
    return uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura_zakupu_id,
        data=data,
        kwota_tekst=kwota_tekst,
        kontekst=kontekst,
    )


def cofnij_zaplate_bez_rachunku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    wpis_id: int,
    powod: str,
    *,
    kontekst: Kontekst,
) -> uslugi_kontrahenci.CofnietaZaplata:
    """Cofa zapłatę gotówką `wpis_id` tej faktury, pokazaną użytkownikowi; usługa odmawia, gdy nie jest to ostatni wpis
    faktury. Powód zostaje w dzienniku. Zwraca cofniętą kwotę."""
    return uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
        cfg,
        conn,
        faktura_zakupu_id=faktura_zakupu_id,
        wpis_id=wpis_id,
        powod=powod,
        kontekst=kontekst,
    )


def uzupelnij_kurs_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
    kurs: str | None = None,
    tabela: str | None = None,
    kurs_vat: str | None = None,
    tabela_vat: str | None = None,
    z_nbp: bool = False,
    client: "httpx.Client | None" = None,
) -> uslugi_kursy.WynikUzupelnieniaKursu:
    """Kurs idzie napisem z formularza albo z wiersza poleceń (`core.kwoty` czyta
    przecinek i kropkę), a odczyt z NBP idzie przez usługę. CLI `kurs uzupelnij`,
    okno i strona (kolejka `faktura_kurs_uzupelnij`) wołają tę samą funkcję. Kurs VAT wpisany
    ręcznie (`kurs_vat`, `tabela_vat`) ma te same zasady co kurs PIT."""
    return uslugi_kursy.uzupelnij_kurs_zakupu(
        cfg,
        conn,
        faktura_zakupu_id,
        kontekst=kontekst,
        kurs=None if kurs is None else parsuj_kwote(kurs),
        tabela=tabela,
        kurs_vat_reczny=None if kurs_vat is None else parsuj_kwote(kurs_vat),
        tabela_vat_reczna=tabela_vat,
        z_nbp=z_nbp,
        client=client,
    )


def zapisz_kurs_oryginalu_korekty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
    kurs_pit: str,
    tabela_pit: str,
    kurs_vat: str,
    tabela_vat: str,
    data_kursu: str,
) -> uslugi_kursy.WynikKursuOryginalu:
    """Kurs NBP faktury pierwotnej spoza programu dla korekty w walucie (CLI `kurs oryginal-korekty`; okno i strona
    wołają tę samą funkcję). Wszystkie pięć pól wpisuje człowiek, bez wartości domyślnych: program nie zgaduje kursu
    i nie pobiera go z sieci. Kursy przyjmują przecinek albo kropkę."""
    try:
        data = date.fromisoformat(data_kursu.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Data kursu {data_kursu!r} nie ma postaci RRRR-MM-DD. Nic nie zostało zapisane.",
            kod="kurs.data_kursu",
        ) from blad
    return uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn,
        faktura_zakupu_id,
        kontekst=kontekst,
        kurs_pit=liczba_dziesietna(kurs_pit, "kurs PIT"),
        tabela_pit=tabela_pit,
        kurs_vat=liczba_dziesietna(kurs_vat, "kurs VAT"),
        tabela_vat=tabela_vat,
        data_kursu=data,
    )


def formularz_kursu_oryginalu(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> uslugi_kursy.FormularzKursuOryginalu | None:
    """Formularz kursu faktury pierwotnej dla korekty albo `None` (odczyt, nic nie zapisuje). Strona pokazuje go razem
    z bieżącym wpisem."""
    return uslugi_kursy.formularz_kursu_oryginalu(conn, faktura_zakupu_id)


def uzupelnij_kurs_sprzedazy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    z_nbp: bool = False,
    client: "httpx.Client | None" = None,
) -> uslugi_kursy.WynikUzupelnieniaKursuSprzedazy:
    """Kurs KPiR faktury sprzedaży w walucie wystawionej bez niego (usługa okresowa przed końcem okresu).
    CLI `kurs uzupelnij --sprzedaz`, okno i strona (kolejka `faktura_sprzedazy_kurs_uzupelnij`) wołają tę
    samą funkcję."""
    return uslugi_kursy.uzupelnij_kurs_sprzedazy(
        cfg, conn, faktura_id, kontekst=kontekst, z_nbp=z_nbp, client=client
    )


def komunikat_kosztu_faktury(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    kontekst: Kontekst,
) -> KomunikatKosztu:
    """Odczyt z bazy: liczy usługa, okno i strona tylko pokazują `tekst`."""
    return uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_zakupu_id, rodzaj_ksiegi=cfg.rodzaj_ksiegi)


def sprawdz_kontrahenta_gus(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nip: str,
    *,
    srodowisko: str = "test",
    kontekst: Kontekst,
    client: "httpx.Client | None" = None,
) -> WynikGus:
    return uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
        cfg,
        conn,
        nip,
        srodowisko=srodowisko,
        kontekst=kontekst,
        client=client,
    )


def sprawdz_vies_kontrahenta(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kod_vat: str,
    *,
    kontekst: Kontekst,
    client: "httpx.Client | None" = None,
) -> WynikVies:
    return uslugi_kontrahenci.sprawdz_vies(
        cfg,
        conn,
        kod_vat,
        kontekst=kontekst,
        client=client,
    )


def pobierz_wiersze_kontrahentow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszKontrahenta, ...]:
    """Kartoteka Kontrahenci — panel „Rachunki i biała lista VAT":
    `uslugi.kontrahenci.wiersze_kontrahentow`
    miała do dziś wyłącznie wołających testowych — jest to dosłownie
    „podłoga pod ten ekran" według własnego docstringu funkcji, nigdy
    osiągnięta z GUI."""
    return uslugi_kontrahenci.wiersze_kontrahentow(conn)


def pobierz_historie_weryfikacji_rachunku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nip: str,
    rachunek: str,
) -> tuple[WpisWeryfikacji, ...]:
    """„Pokaż historię weryfikacji…" — jedyne miejsce w
    programie, które odpowiada na pytanie sporne przy kontroli: czy TEN
    rachunek był na białej liście W DNIU ZAPŁATY, nie dziś. Czysty
    odczyt z `weryfikacja_rachunku`, nic nie mutuje."""
    return uslugi_kontrahenci.historia_weryfikacji_rachunku(conn, nip=nip, rachunek=rachunek)


def pobierz_liczniki_bialej_listy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres: str
) -> tuple[int, int, int]:
    """Pasek „Biała lista VAT (okres)" nad sekcją „Do zapłaty" —
    zbiorczy licznik roboczy tego ekranu, uzupełniający
    pojedyncze wiersze worklisty poniżej. `uslugi.kontrahenci.liczniki_
    bialej_listy` jest udokumentowana jako przeznaczona PRZEDE WSZYSTKIM
    dla kafla „Biała lista VAT" ekranu „VAT i JPK" — TEN adapter
    i to wywołanie nie obsługują tamtego kafla (ma własne, szersze
    dziewięć stanów, w tym awarię usługi zewnętrznej).
    """
    return uslugi_kontrahenci.liczniki_bialej_listy(conn, okres=okres)


# --- Środki trwałe ---


def pobierz_srodki_trwale(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszSrodkaTrwalego, ...]:
    return kpir_wszystkie_srodki_trwale(conn)


def pobierz_wpisy_faktur_do_zbycia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[kpir_srodki_trwale.WpisFakturyDoZbycia, ...]:
    return kpir_srodki_trwale.wpisy_faktur_do_zbycia(conn)


def pobierz_plan_odpisow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    *,
    kontekst: Kontekst,
) -> tuple[PozycjaPlanuOdpisow, ...]:
    """Plan odpisów dla okna i strony. Spółka księguje odpis w księgach handlowych (kwota bilansowa,
    `uslugi.ksiegi.zaksieguj_odpis_amortyzacyjny`), więc jej plan niesie raty bilansowe. KPiR liczy plan ze
    stawki podatkowej. Tor wybiera forma podmiotu, nie ekran."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return tuple(
            PozycjaPlanuOdpisow(
                miesiac=rata.miesiac,
                kwota=rata.kwota_bilansowa,
                zaksiegowany=rata.zaksiegowany,
                kpir_wpis_id=None,
            )
            for rata in uslugi_ksiegi.plan_amortyzacji(conn, srodek_trwaly_id)
            if rata.kwota_bilansowa > 0 or rata.zaksiegowany
        )
    return kpir_plan_odpisow(conn, srodek_trwaly_id)


def przyjmij_srodek_trwaly(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    kst: str,
    data_przyjecia: date,
    # Kwoty gotowe z ekranu (`core.kwoty`), tu tylko przekazywane.
    wartosc_poczatkowa: Decimal,
    stawka_amortyzacji_roczna: Decimal | None = None,
    faktura_zakupu_id: int | None = None,
    metoda: str = "liniowa",
    kategoria_samochodu: str | None = None,
    uzywany: bool = False,
    uprawnienie_jednorazowe: bool = False,
    rodzaj_stawki: str | None = None,
    potwierdzam_niemieszkalny: bool = False,
    potwierdzam_placowke: bool = False,
    rodzaj_skladnika: str | None = None,
    rodzaj_wnip: str | None = None,
) -> int:
    return uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        nazwa=nazwa,
        kst=kst,
        data_przyjecia=data_przyjecia,
        wartosc_poczatkowa=wartosc_poczatkowa,
        stawka_amortyzacji_roczna=stawka_amortyzacji_roczna,
        faktura_zakupu_id=faktura_zakupu_id,
        metoda=metoda,
        kategoria_samochodu=kategoria_samochodu,
        uzywany=uzywany,
        uprawnienie_jednorazowe=uprawnienie_jednorazowe,
        rodzaj_stawki=rodzaj_stawki,
        potwierdzam_niemieszkalny=potwierdzam_niemieszkalny,
        potwierdzam_placowke=potwierdzam_placowke,
        rodzaj_skladnika=rodzaj_skladnika,
        rodzaj_wnip=rodzaj_wnip,
    ).srodek_trwaly_id


def faktury_zakupu_do_przyjecia_srodka(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[tuple[int, str]]:
    """Faktury zakupu, których kosztem może być nowy środek: oznaczone jako
    środek, bez przyjętego środka i bez decyzji „to nie środek”. Lista do
    wyboru w oknie i na stronie (`uslugi.kpir.zakupy_bez_przyjetego_srodka`)."""
    return [
        (z.faktura_zakupu_id, f"{z.numer_faktury}, {z.sprzedawca_nazwa or 'bez nazwy'}, "
                              f"z {z.data_wystawienia}, netto+VAT nieodl. {z.wartosc:.2f} zł")
        for z in uslugi_kpir.zakupy_bez_przyjetego_srodka(conn)
    ]


def oznacz_zakup_jako_nie_srodek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    uzasadnienie: str,
) -> None:
    uslugi_kpir.oznacz_zakup_jako_nie_srodek(
        conn,
        kontekst=kontekst,
        faktura_zakupu_id=faktura_zakupu_id,
        uzasadnienie=uzasadnienie,
    )


def zakupy_do_ksiegowania(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> tuple[uslugi_kpir.ZakupDoKsiegowania, ...]:
    return uslugi_kpir.zakupy_do_ksiegowania(conn)


def korekta_vat_po_utracie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
) -> uslugi_kpir.WynikKorektyVatPoUtracie:
    return uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst, rok=rok
    )


def oznacz_zakup_jako_reprezentacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    reprezentacja: bool,
) -> None:
    uslugi_kpir.oznacz_zakup_jako_reprezentacje(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_zakupu_id=faktura_zakupu_id,
        reprezentacja=reprezentacja,
    )


def zaksieguj_odpis(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    miesiac: str,
    *,
    kontekst: Kontekst,
) -> WynikOdpisu | uslugi_ksiegi.WynikOdpisu:
    """WYJĄTEK 4 z pięciu od zasady „zero decyzji" tego pliku (lista
    w nagłówku modułu;) — ten sam kształt co
    `wystaw_fakture` wyżej.

    Odpis amortyzacyjny to JEDNA czynność właściciela o dwóch różnych
    skutkach księgowych: w KPiR wpis w kolumnie 15
    (`uslugi.kpir.zaksieguj_odpis_i_eksportuj`), w księgach rachunkowych
    dekret Wn 400 / Ma 070 albo 075
    (`uslugi.ksiegi.zaksieguj_odpis_amortyzacyjny_i_eksportuj`). Wcześniej
    adapter wołał BEZWARUNKOWO gałąź KPiR-ową, więc przycisk „Zaksięguj
    odpis" na ekranie spółki dopisywał jej wiersz do `kpir_wpis` — to
    jest cała i cały powód tego rozgałęzienia.

    Pytanie idzie przez `prowadzi_ksiegi_handlowe`, nie przez
    `cfg.rodzaj_ksiegi`, dokładnie tak jak w wierszu poleceń
    (`__main__._polecenie_srodek_odpis`): konfiguracja SPRZED pola
    `forma_prawna` ma zachować się tak, jak zachowywała się wcześniej,
    a nie odmówić."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            srodek_trwaly_id=srodek_trwaly_id,
            miesiac=miesiac,
        )
    return uslugi_kpir.zaksieguj_odpis_i_eksportuj(
        cfg, conn, srodek_trwaly_id, miesiac, kontekst=kontekst
    )


def stornuj_odpis(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    miesiac: str,
    *,
    kontekst: Kontekst,
) -> uslugi_kpir.WynikOdpisu:
    """Storno odpisu KPiR za `miesiac`: ten sam adapter w oknie, na stronie i w CLI (`srodki-trwale odpis-storno`).

    Spółka z księgami handlowymi nie ma odpisu w KPiR, więc storno jej odpisu idzie przez storno dekretu.
    Program nie zgaduje numeru dekretu i odmawia z drogą."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        raise NieprawidloweDaneError(
            "Odpis spółki jest dekretem w księgach, a nie wpisem KPiR, więc nie stornuje go ta droga.\n"
            "CO ZROBIĆ: storno dekretu odpisu poleceniem `ksiegi dekret storno` (numer dekretu jest w dzienniku).",
            kod="ksiegi.odpis_storno_przez_dekret",
        )
    return uslugi_kpir.stornuj_odpis_i_eksportuj(cfg, conn, srodek_trwaly_id, miesiac, kontekst=kontekst)


@dataclass(frozen=True)
class PrzypadekStawki:
    """Przypadek podwyższenia z art. 22i ust. 2 dla okna i strony: kod do zapisu i opis."""

    kod: str
    opis: str


def przypadki_podwyzszenia_stawki() -> tuple[PrzypadekStawki, ...]:
    """Przypadki podwyższenia stawki z art. 22i ust. 2 (CIT: art. 16i ust. 2), w kolejności reguły."""
    from eliczydlo.podatki.amortyzacja_stawki import PODSTAWY_PODWYZSZENIA

    return tuple(
        PrzypadekStawki(kod=kod, opis=przypadek.opis)
        for kod, przypadek in PODSTAWY_PODWYZSZENIA.items()
    )


def zmien_stawke_roku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    rok: int,
    stawka: Decimal,
    *,
    podstawa: str | None = None,
    kontekst: Kontekst,
) -> None:
    """Stawka amortyzacyjna składnika na rok podatkowy (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT).

    Tor KPiR albo ksiąg wybiera `uslugi.kpir.zmien_stawke_roku` po formie prawnej; okno i
    strona tylko zbierają dane, termin i granice stawki sprawdza usługa."""
    uslugi_kpir.zmien_stawke_roku(
        cfg,
        conn,
        kontekst=kontekst,
        srodek_trwaly_id=srodek_trwaly_id,
        rok=rok,
        stawka=stawka,
        podstawa=podstawa,
    )


def zbadz_skladnik(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    *,
    kontekst: Kontekst,
    data_zbycia: date,
    przyczyna: str,
    dokument: str,
    przychod: Decimal,  # jak `wartosc_poczatkowa` wyżej
    przychod_z_kpir_wpisu_id: int | None = None,
    powod_innego: str | None = None,
    ubezpieczony_dobrowolnie: bool | None = None,
) -> uslugi_kpir.WynikZbyciaSkladnika:
    return uslugi_kpir.zbadz_skladnik_i_eksportuj(
        cfg,
        conn,
        srodek_trwaly_id,
        kontekst=kontekst,
        data_zbycia=data_zbycia,
        przyczyna=przyczyna,
        dokument=dokument,
        przychod=przychod,
        przychod_z_kpir_wpisu_id=przychod_z_kpir_wpisu_id,
        powod_innego=powod_innego,
        ubezpieczony_dobrowolnie=ubezpieczony_dobrowolnie,
    )


def ustaw_wynagrodzenie_natura(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    wpis_id: int,
    kwota: str,
    kontekst: Kontekst,
) -> None:
    """Okno, strona i CLI zapisują wynagrodzenie w naturze tą samą funkcją `uslugi`."""
    uslugi_kpir.ustaw_wynagrodzenie_natura(cfg, conn, wpis_id=wpis_id, kwota=kwota, kontekst=kontekst)


def uzupelnij_dane_jpk_st(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    rok_eksportu: int,
    *,
    kontekst: Kontekst,
    rodzaj_skladnika: str | None = None,
    data_nabycia: date | None = None,
    sposob_nabycia: str | None = None,
    dokument_przyjecia: str | None = None,
    wydatki_nabycia: Decimal | None = None,
    kategoria_samochodu: str | None = None,
    potwierdzam_placowke: bool = False,
) -> list[Path]:
    return uslugi_kpir.uzupelnij_dane_jpk_st_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        srodek_trwaly_id=srodek_trwaly_id,
        rok_eksportu=rok_eksportu,
        rodzaj_skladnika=rodzaj_skladnika,
        data_nabycia=data_nabycia,
        sposob_nabycia=sposob_nabycia,
        dokument_przyjecia=dokument_przyjecia,
        wydatki_nabycia=wydatki_nabycia,
        kategoria_samochodu=kategoria_samochodu,
        potwierdzam_placowke=potwierdzam_placowke,
    )


# --- Podatki ---


def pobierz_dane_zaliczki(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, *, kontekst: Kontekst
) -> DaneZaliczki:
    return uslugi_podatki.dane_zaliczki(cfg, conn, miesiac)


def pobierz_ewidencje_wplat(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> DaneEwidencjiWplat:
    return uslugi_podatki.dane_ewidencji_wplat(cfg, conn, rok)


def zapisz_wplate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rodzaj: str,
    data_tekst: str,
    okres: str,
    kwota_tekst: str,
    uwagi: str,
    *,
    kontekst: Kontekst,
    okres_obrotowy_id: int | None = None,
    zlozone_bez_tej_wplaty: bool = False,
) -> uslugi_podatki.WynikZapisuWplaty:
    """Napisy wpisane w oknie idą PROSTO do warstwy usług — parsowanie
    kwoty i daty siedzi tam, po stronie domeny (`uslugi.podatki
    .zapisz_wplate`), bo `gui/**` nie wolno importować `decimal`
    (test architektury, reguła 3). `okres_obrotowy_id` wskazuje okres zaliczki CIT za
    miesiąc dzielący granicę okresów."""
    return uslugi_podatki.zapisz_wplate_i_tytul(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj=rodzaj,
        data_tekst=data_tekst,
        okres=okres,
        kwota_tekst=kwota_tekst,
        uwagi=uwagi,
        okres_obrotowy_id=okres_obrotowy_id,
        zlozone_bez_tej_wplaty=zlozone_bez_tej_wplaty,
    )


def zaliczki_cit_bez_okresu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_podatki.ZaliczkaCitBezOkresu, ...]:
    return uslugi_podatki.zaliczki_cit_bez_okresu(conn)


def ustal_okres_wplaty_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    id_wplaty: int,
    okres_obrotowy_id: int,
    *,
    kontekst: Kontekst,
) -> None:
    """Uzupełnienie okresu zaliczki CIT zapisanej przed podziałem okresów. Okno, strona i
    `podatki wplata uzupelnij-okres` wołają tę samą funkcję z `uslugi.podatki`."""
    uslugi_podatki.ustal_okres_wplaty_cit(
        cfg,
        conn,
        kontekst=kontekst,
        id_wplaty=id_wplaty,
        okres_obrotowy_id=okres_obrotowy_id,
    )


def usun_wplate(
    cfg: Konfiguracja, conn: sqlite3.Connection, id_wplaty: int, *, kontekst: Kontekst
) -> str | None:
    """Usunięcie wpłaty: CLI, okno i strona wołają tę samą funkcję. Zwraca zdanie o nkup, jeśli usunięcie je ma."""
    return uslugi_podatki.usun_wplate(cfg, conn, id_wplaty, kontekst=kontekst)


def zapisz_zwrot_nadplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    okres: str,
    data_tekst: str,
    kwota_tekst: str,
    sposob: str,
    kontekst: Kontekst,
) -> str:
    """Odnotowanie zwrotu nadpłaty VAT: CLI, okno i strona wołają tę samą funkcję z `uslugi.nadplaty`.
    Zwraca zdanie po zapisie, to samo na każdym wejściu."""
    komunikat = uslugi_nadplaty.odnotuj_zwrot_z_napisow(
        conn,
        kontekst,
        rodzaj=rodzaj,
        okres=okres,
        data_tekst=data_tekst,
        kwota_tekst=kwota_tekst,
        sposob=sposob,
    )
    return uslugi_nadplaty.opis_zapisu_zwrotu(rodzaj, okres, sposob, komunikat)


def usun_zwrot_nadplaty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, id_zwrotu: int, kontekst: Kontekst
) -> str:
    """Usunięcie odnotowanego zwrotu nadpłaty: CLI, okno i strona wołają tę samą funkcję i dostają to samo zdanie."""
    return uslugi_nadplaty.usun_zwrot(conn, kontekst, id_zwrotu=id_zwrotu)


def lista_zwrotow_nadplat(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_nadplaty.ZwrotNadplaty, ...]:
    """Odnotowane zwroty nadpłat VAT, po dacie: CLI, okno i strona czytają tę samą listę."""
    return tuple(uslugi_nadplaty.lista_zwrotow(conn))


def przeklasyfikuj_zaliczke_na_ryczalt(
    cfg: Konfiguracja, conn: sqlite3.Connection, id_wplaty: int, *, kontekst: Kontekst, potwierdzono: bool
) -> str:
    """Okno i strona zmieniają zaliczkę PIT za miesiąc na ryczałcie na zaliczkę ryczałtu. Zwraca zdanie po
    zmianie, to samo co CLI `podatki wplata przeklasyfikuj`."""
    return uslugi_podatki.przeklasyfikuj_zaliczke_na_ryczalt(
        cfg, conn, id_wplaty, kontekst=kontekst, potwierdzono=potwierdzono
    ).zdanie


def zapisz_wydruk_zaliczki(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, *, kontekst: Kontekst
) -> Path:
    """Ten sam wydruk (`podatki.deklaracja.generuj_wydruk`), zapisany w
    to samo miejsce, co `eliczydlo.__main__._polecenie_podatki_zaliczka`
    (CLI `podatki zaliczka --miesiac`) — jedna ścieżka pliku dla obu
    powłok, żeby powtórne uruchomienie z GUI nadpisało dokładnie ten sam
    plik, a nie stworzyło drugi obok."""
    tresc = podatki_deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy=cfg.data_rozpoczecia.strftime("%Y-%m"),
        miesiac_docelowy=miesiac,
        od_dzialalnosci=cfg.data_rozpoczecia,
        nip_firmy=cfg.firma_nip,
        koniec_dzialalnosci=kpir_zamkniecie_roku.koniec_dzialalnosci(conn, cfg.data_zakonczenia),
        dzisiaj=date.today(),
    )
    rok = int(miesiac[:4])
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka_pliku = katalog / f"{miesiac}-zaliczka.md"
    sciezka_pliku.write_text(tresc, encoding="utf-8", newline="\n")
    return sciezka_pliku


def pobierz_status_vat_biezacy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> str:
    """Status VAT na dziś do ekranu i strony: `uslugi.zwolnienie_vat.status_vat_na_dzien`.

    Wynik to `czynny`, `zwolniony`, `niezarejestrowany` z profilu, a przy utracie
    zwolnienia także `utrata` (bez VAT-R przed dniem utraty) i `nieustalony` (brak
    profilu obejmującego dzień). Status z profilu idzie przez `status_vat_biezacy`,
    który bez profilu spada na `config.toml`."""
    return uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, dzisiaj or date.today())


def pobierz_kartoteke_vat_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> uslugi_vat_spolki.DaneKartoteki:
    """Kartoteka statusu VAT spółki dla okna i strony: ta sama usługa co CLI
    `vat-spolki lista`. Odmawia JDG przed odczytem."""
    return uslugi_vat_spolki.dane(cfg, conn, dzisiaj=dzisiaj or date.today())


def rada_braku_metody_spolki(cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str, kwartalna: bool) -> str:
    """Rada „CO UZUPEŁNIĆ” spółki za `okres` dla strony: ta sama usługa co odmowa JPK w generatorze,
    więc strona i plik mówią to samo. Okno tej rady nie czyta, ma własny tekst o kartotece. `kwartalna` wybiera
    zakres: kwartał dla JPK_V7K, miesiąc dla JPK_V7M."""
    pierwszy, ostatni = uslugi_vat_spolki.zakres_jpk(okres, kwartalna=kwartalna, od_dzialalnosci=cfg.data_rozpoczecia)
    return uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy, ostatni=ostatni)


def ustal_kartoteke_vat_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    status_vat: str,
    podstawa: str,
    czestotliwosc_jpk: str | None,
    metoda_kasowa: bool | None,
) -> int:
    """„Zapisz status VAT spółki” z okna i strony: ta sama usługa co CLI
    `vat-spolki ustal`. Data przychodzi jako napis RRRR-MM-DD z formularza, a odpowiedzi
    o częstotliwość i metodę kasową jako wartości (`None` to brak odpowiedzi)."""
    try:
        obowiazuje_od = date.fromisoformat(obowiazuje_od_tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            "Data obowiązywania kartoteki musi mieć postać RRRR-MM-DD.",
            kod="podatki.status_vat_spolki",
        ) from None
    return uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od=obowiazuje_od,
        status_vat=status_vat,
        podstawa=podstawa,
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=metoda_kasowa,
    )


def popraw_kartoteke_vat_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    status_vat: str,
    podstawa: str,
    czestotliwosc_jpk: str | None,
    metoda_kasowa: bool | None,
    powod: str,
    nowy_od_tekst: str = "",
) -> int:
    """„Popraw wpis” z okna i strony: ta sama usługa co CLI `vat-spolki popraw`. Wpis wskazuje
    dzień początku okresu (RRRR-MM-DD) z formularza. Pusty `nowy_od_tekst` zostawia datę bez zmian."""
    try:
        obowiazuje_od = date.fromisoformat(obowiazuje_od_tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            "Data początku okresu musi mieć postać RRRR-MM-DD.",
            kod="podatki.status_vat_spolki",
        ) from None
    nowy_od: date | None = None
    if nowy_od_tekst.strip():
        try:
            nowy_od = date.fromisoformat(nowy_od_tekst.strip())
        except ValueError:
            raise NieprawidloweDaneError(
                "Nowy początek okresu musi mieć postać RRRR-MM-DD.",
                kod="podatki.status_vat_spolki",
            ) from None
    return uslugi_vat_spolki.popraw(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od=obowiazuje_od,
        status_vat=status_vat,
        podstawa=podstawa,
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=metoda_kasowa,
        powod=powod,
        nowy_od=nowy_od,
    )


def pobierz_dane_profili_podatkowych(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    na_dzien: date | None = None,
) -> DaneProfiliPodatkowych:
    """Kartoteka „Profile podatkowe" — czysty odczyt,
    ta sama funkcja co CLI `podatki profil pokaz`: `dane_profili_
    podatkowych` zwraca całą listę okresów PLUS `biezacy_id` i `ostrzezenie_
    silnika` (ten drugi ekran ma pokazywać ZAWSZE, nie tylko przy pustej
    liście — silnik podatkowy dziś nie czyta `forma_opodatkowania` z
    profilu, ). `na_dzien`
    domyślnie dzisiaj, tak samo jak w CLI."""
    return uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=na_dzien or date.today())


def zapisz_profil_podatkowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    forma_opodatkowania: str,
    status_vat: str,
    czestotliwosc_jpk: str,
    kod_urzedu_skarbowego: str,
    nazwa_urzedu: str,
    adres_urzedu: str,
    nip_urzedu: str | None = None,
    wylaczenia_art113: tuple[str, ...] | None = None,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str = "miesieczna",
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
) -> WynikZapisuProfilu:
    """„+ Dodaj profil" — zakłada profil OTWARTY;
    baza odmówi (`podatki.nakladanie_okresow_profilu`), gdy
    profil otwarty już jest. Wyjątek przechodzi przez ten wrapper BEZ
    ZMIAN — tak samo jak `zatwierdz_dopasowanie`/`oznacz_bez_dopasowania`
     i `powiaz_dokument_z_encja`: łapie go `router_bledow`
    ekranu, nie ten plik."""
    return uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
        nip_urzedu=nip_urzedu,
        wylaczenia_art113=wylaczenia_art113,
        metoda_kasowa=metoda_kasowa,
        wplaty_ryczaltu=wplaty_ryczaltu,
        zaliczki_sposob=zaliczki_sposob,
        posrednik_art2pkt25b=posrednik_art2pkt25b,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
    )


def zaplanuj_zmiane_profilu_podatkowego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
) -> WynikZapisuProfilu:
    """„Zaplanuj zmianę profilu" — CZYNNOŚĆ ODDZIELNA
    od `zapisz_profil_podatkowy`, nie tryb edycji istniejącego wiersza:
    domyka bieżący otwarty profil dniem POPRZEDZAJĄCYM `obowiazuje_od_
    tekst` i zakłada nowy. Ekran woła TĘ funkcję wyłącznie z osobnego
    przycisku „Zaplanuj zmianę profilu…" — nigdy jako efekt uboczny
    edycji zaznaczonego wiersza."""
    return uslugi_podatki.zaplanuj_zmiane_profilu(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
        nip_urzedu=nip_urzedu,
        wyczysc_nip=wyczysc_nip,
        wylaczenia_art113=wylaczenia_art113,
        wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113,
        metoda_kasowa=metoda_kasowa,
        wplaty_ryczaltu=wplaty_ryczaltu,
        zaliczki_sposob=zaliczki_sposob,
        posrednik_art2pkt25b=posrednik_art2pkt25b,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
        podstawa_przejscia=podstawa_przejscia,
    )


def potwierdz_kurs_malego_podatnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    client: "httpx.Client | None" = None,
) -> KursMalego:
    """Kurs euro do limitu małego podatnika z NBP, potwierdzany przez człowieka na ekranie i stronie.

    To ta sama funkcja co `maly-podatnik kurs zapisz` w CLI: sieć tylko na polecenie, zapis
    przez dziennik. Strona nie ma sieci, więc zleca ją kolejką (rodzaj `maly_podatnik_kurs`),
    a okno zdalne przesyła tylko rok, klienta HTTP dokłada serwer.
    `cfg` jest pierwszy, jak u każdego adaptera: okno, kolejka i worker wołają go tak samo."""
    return uslugi_maly_podatnik.potwierdz_kurs(conn, kontekst=kontekst, rok=rok, client=client)


def kurs_malego_podatnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> KursMalego | None:
    """Ostatni potwierdzony kurs roku `rok` albo `None`. Czysty odczyt."""
    return uslugi_maly_podatnik.kurs_potwierdzony(conn, rok=rok)


def potwierdz_zerowa_sprzedaz_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> None:
    """Mutacja: zapisuje, że sprzedaż VAT za `rok` była zerowa (`uslugi.maly_podatnik.potwierdz_zerowa_sprzedaz`).
    To ta sama funkcja co `maly-podatnik zerowa-sprzedaz potwierdz` w CLI, z ekranu profilu i ze strony.
    `cfg` jest pierwszy, jak u każdego adaptera."""
    uslugi_maly_podatnik.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst, rok=rok)


def cofnij_zerowa_sprzedaz_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> None:
    """Mutacja: cofa potwierdzenie zerowej sprzedaży VAT za `rok` (`uslugi.maly_podatnik.cofnij_zerowa_sprzedaz`).
    Ta sama funkcja co `maly-podatnik zerowa-sprzedaz cofnij` w CLI, z ekranu profilu i ze strony."""
    uslugi_maly_podatnik.cofnij_zerowa_sprzedaz(conn, kontekst=kontekst, rok=rok)


def zapisz_podstawe_zaliczek_uproszczonych(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    dochod_r1: str | None,
    dochod_r2: str | None,
) -> PodstawaUproszczona:
    """Dochód z zeznań za `rok - 1` i `rok - 2` wpisany przez podatnika dla zaliczek uproszczonych.
    Ten sam zapis co `podatki zaliczka-uproszczona zapisz` w CLI. `cfg` jest pierwszy, jak u każdego
    adaptera: wątek bazy i worker wołają wszystkie adaptery tak samo."""
    return uslugi_zaliczki_sposob.zapisz_podstawe_uproszczona(
        conn,
        kontekst=kontekst,
        rok=rok,
        dochod_r1=dochod_r1,
        dochod_r2=dochod_r2,
    )


def podstawa_zaliczek_uproszczonych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> PodstawaUproszczona | None:
    """Wpisana podstawa zaliczek uproszczonych roku `rok` albo `None`. Czysty odczyt."""
    return uslugi_zaliczki_sposob.podstawa_uproszczona(conn, rok=rok)


def zapisz_przychod_roku_malego_podatnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    kwota: str | None,
) -> Decimal:
    """Przychód roku `rok` wraz z należnym VAT, wpisany przez podatnika, gdy program nie zna go z ewidencji
    (art. 5a pkt 20 PIT). Ten sam zapis co `maly-podatnik przychod zapisz` w CLI. `cfg` jest pierwszy, jak u każdego
    adaptera: okno, strona i CLI wołają go tak samo."""
    return uslugi_maly_podatnik.zapisz_przychod(conn, kontekst=kontekst, rok=rok, kwota=kwota)


def przychod_malego_podatnika_zdaniem(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> str:
    """Przychód roku `rok` do limitu zdaniem: kwota, jej źródło i obie wartości. Ten sam odczyt co
    `maly-podatnik przychod pokaz` w CLI, okno i strona. Czysty odczyt."""
    return uslugi_maly_podatnik.przychod_zdaniem(conn, rok=rok)


def zaplac_fakture_kasowo(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    data_zaplaty: date,
    kwota: str,
) -> None:
    """Zapłata spoza wyciągu za fakturę na metodzie kasowej (art. 21 ust. 1 ustawy o VAT). Okno,
    strona i CLI `podatki vat-kasowy zaplata` wołają tę samą funkcję; walidacja w uslugi.vat_kasowy."""
    return uslugi_vat_kasowy.zaplac_fakture(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_id=faktura_id,
        data_zaplaty=data_zaplaty,
        kwota=kwota,
    )


def zaplac_zakup_kasowo(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    data_zaplaty: date,
    kwota: str,
) -> None:
    """Zapłata spoza wyciągu za zakup na metodzie kasowej nabywcy (art. 86 ust. 10e ustawy o VAT). Okno,
    strona i CLI `podatki vat-kasowy zaplata-zakup` wołają tę samą funkcję; walidacja w uslugi.vat_kasowy."""
    return uslugi_vat_kasowy.zaplac_zakup(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_zakupu_id=faktura_zakupu_id,
        data_zaplaty=data_zaplaty,
        kwota=kwota,
    )


def podziel_korekte_zakupu_kasowo(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    korekta_id: int,
    czesci: str,
) -> None:
    """Podział zbiorczej korekty zakupu między faktury pierwotne (art. 86 ust. 19a ustawy o VAT, metoda kasowa).
    Strona i CLI `podatki vat-kasowy podziel-korekte` wołają tę samą funkcję; walidacja w uslugi.vat_kasowy."""
    return uslugi_vat_kasowy.podziel_korekte_zakupu(
        cfg,
        conn,
        kontekst=kontekst,
        korekta_id=korekta_id,
        czesci=czesci,
    )


def lista_zaplat_kasowych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_vat_kasowy.ZaplataReczna, ...]:
    """Zapłaty spoza wyciągu wpisane ręcznie, sprzedaż i zakup: ta sama lista co `podatki vat-kasowy lista`,
    okno i strona. Czysty odczyt."""
    return uslugi_vat_kasowy.lista_zaplat(conn)


def cofnij_zaplate_kasowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    zaplata_id: int,
) -> uslugi_vat_kasowy.ZaplataReczna:
    """Usuwa błędnie wpisaną zapłatę spoza wyciągu: ta sama usługa co `podatki vat-kasowy cofnij`, okno i strona.
    Rodzaj to `sprzedaz`, `zakup` albo `bez_rachunku` (zapłata gotówką za zakup); inny napis to odmowa przed szukaniem zapłaty."""
    if rodzaj == "sprzedaz":
        return uslugi_vat_kasowy.cofnij_zaplate(
            cfg, conn, kontekst=kontekst, rodzaj="sprzedaz", zaplata_id=zaplata_id
        )
    if rodzaj == "zakup":
        return uslugi_vat_kasowy.cofnij_zaplate(cfg, conn, kontekst=kontekst, rodzaj="zakup", zaplata_id=zaplata_id)
    if rodzaj == "bez_rachunku":
        return uslugi_vat_kasowy.cofnij_zaplate(
            cfg, conn, kontekst=kontekst, rodzaj="bez_rachunku", zaplata_id=zaplata_id
        )
    raise NieprawidloweDaneError(
        f"Rodzaj zapłaty {rodzaj!r}: podaj sprzedaz, zakup albo bez_rachunku.", kod="podatki.vat_kasowy_rodzaj"
    )




def popraw_profil_podatkowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    profil_id: int,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
) -> WynikZapisuProfilu:
    """„Popraw profil” — korekta błędnie wpisanego profilu w miejscu. Osobna czynność od
    „Zaplanuj zmianę profilu”: nie zamyka okresu i nie zakłada nowego wiersza. Okno, strona i CLI
    wołają TĘ funkcję (reguła 4 z AGENTS.md)."""
    return uslugi_podatki.popraw_profil(
        cfg,
        conn,
        kontekst=kontekst,
        profil_id=profil_id,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
        nip_urzedu=nip_urzedu,
        wyczysc_nip=wyczysc_nip,
        wylaczenia_art113=wylaczenia_art113,
        wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113,
        metoda_kasowa=metoda_kasowa,
        wplaty_ryczaltu=wplaty_ryczaltu,
        zaliczki_sposob=zaliczki_sposob,
        posrednik_art2pkt25b=posrednik_art2pkt25b,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
        podstawa_przejscia=podstawa_przejscia,
    )


def ustaw_metode_kasowa_profilu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    profil_id: int,
    metoda_kasowa: bool,
) -> None:
    """Wpis odpowiedzi „metoda kasowa tak/nie” w istniejącym profilu. Okno, strona i CLI
    wołają tę samą funkcję (reguła 4); odmowa dla profilu bez czynnego VAT pada tu."""
    return uslugi_podatki.ustaw_metode_kasowa(
        cfg,
        conn,
        kontekst=kontekst,
        profil_id=profil_id,
        metoda_kasowa=metoda_kasowa,
    )


def zapisz_zawieszenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    od_tekst: str,
    do_tekst: str | None,
    podstawa: str,
    urlopy_tekst: str = "",
) -> int:
    """„+ Zawieszenie działalności” (okno Skrzynka, strona): ta sama funkcja co CLI
    `podatki zawieszenie dodaj`, `uslugi.zawieszenie.dodaj`. Zwraca id nowego okresu;
    odmowa przychodzi jako wyjątek z komunikatem dla użytkownika."""
    return uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst,
        od_tekst=od_tekst,
        do_tekst=do_tekst,
        podstawa=podstawa,
        urlopy_tekst=urlopy_tekst,
    )


def usun_zawieszenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, zawieszenie_id: int
) -> None:
    """„Usuń okres zawieszenia” (ekran profili podatkowych, strona): ta sama funkcja co
    CLI `podatki zawieszenie usun`, `uslugi.zawieszenie.usun`. Odmowa (brak okresu o tym
    numerze) przychodzi jako wyjątek z komunikatem dla użytkownika."""
    uslugi_zawieszenie.usun(cfg, conn, kontekst, zawieszenie_id)


def wznow_zawieszenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    zawieszenie_id: int,
    data_wznowienia_tekst: str,
) -> None:
    """„Wznów działalność” (okno Skrzynka i profili, strona): ta sama funkcja co CLI
    `podatki zawieszenie wznow`, `uslugi.zawieszenie.wznow`. Okres kończy się dzień przed wznowieniem.
    Odmowa (wznowienie przed początkiem, po końcu albo za krótki okres) przychodzi jako wyjątek z komunikatem."""
    uslugi_zawieszenie.wznow(
        cfg, conn, kontekst, zawieszenie_id, data_wznowienia_tekst=data_wznowienia_tekst
    )


def otworz_likwidacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_tekst: str,
    podstawa: str,
    koniec_roku_tekst: str | None = None,
) -> uslugi_likwidacja.WynikOtwarcia:
    """„Otwórz likwidację” (skrzynka, strona, okno): ta sama funkcja co CLI
    `ksiegi likwidacja otworz`, `uslugi.likwidacja.otworz`. Odmowa przychodzi jako wyjątek
    z komunikatem dla użytkownika, bez zapisu."""
    return uslugi_likwidacja.otworz(
        cfg, conn, kontekst, data_tekst=data_tekst, podstawa=podstawa, koniec_roku_tekst=koniec_roku_tekst
    )


def wpisz_ogloszenie_likwidacji(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, data_tekst: str
) -> uslugi_likwidacja.WynikOgloszenia:
    """„Wpisz datę ogłoszenia” (skrzynka, strona, okno): ta sama funkcja co CLI
    `ksiegi likwidacja ogloszenie`, `uslugi.likwidacja.wpisz_ogloszenie`. Odmowa przychodzi jako wyjątek
    z komunikatem dla użytkownika, bez zapisu."""
    return uslugi_likwidacja.wpisz_ogloszenie(cfg, conn, kontekst, data_tekst=data_tekst)


def lista_zawieszen(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_zawieszenie.Zawieszenie, ...]:
    """Wpisane okresy zawieszenia z CEIDG i KRS, od najwcześniejszego: ta sama lista co CLI
    `podatki zawieszenie lista`, okno Skrzynka i strona. Czysty odczyt."""
    return tuple(uslugi_zawieszenie.lista(conn))


def ustaw_przychody_kasowe_zawieszenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    zawieszenie_id: int,
    kasowe: bool,
) -> None:
    """„Metoda kasowa w okresie zawieszenia” (ekran profili podatkowych, strona): ta sama
    funkcja co CLI `podatki zawieszenie ustaw-kasowe`, `uslugi.zawieszenie.ustaw_przychody_kasowe`.
    Odpowiedź decyduje, czy przychody i koszty tego okresu zostają w podstawie rocznej składki."""
    uslugi_zawieszenie.ustaw_przychody_kasowe(
        cfg, conn, kontekst, zawieszenie_id, kasowe=kasowe
    )


def ustaw_podmiot_powiazany_kontrahenta(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    identyfikator: str,
    podmiot_powiazany: bool,
) -> None:
    """„Podmiot powiązany” przy kontrahencie (ekran profili podatkowych, strona): ta sama funkcja
    co CLI `podatki zawieszenie kontrahent-powiazany`, `uslugi.zawieszenie.ustaw_podmiot_powiazany`.
    Odpowiedź decyduje, czy przychód od tego kontrahenta z metody kasowej zostaje w podstawie."""
    uslugi_zawieszenie.ustaw_podmiot_powiazany(
        cfg,
        conn,
        kontekst,
        identyfikator=identyfikator,
        podmiot_powiazany=podmiot_powiazany,
    )


def zapisz_postepowanie_podatkowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    organ: str,
    podatek: str,
    okres_od: str,
    okres_do: str,
    data_wszczecia: str,
) -> int:
    """„Dodaj kontrolę albo postępowanie” (ekran „Postępowania podatkowe”, strona): ta sama funkcja co
    CLI `podatki postepowanie dodaj`, `uslugi.postepowania.dodaj`. Zwraca id wpisu; odmowa
    przychodzi jako wyjątek z komunikatem dla użytkownika."""
    return uslugi_postepowania.dodaj(
        conn,
        kontekst,
        rodzaj=rodzaj,
        organ=organ,
        podatek=podatek,
        okres_od=okres_od,
        okres_do=okres_do,
        data_wszczecia=data_wszczecia,
    )


def zakoncz_postepowanie_podatkowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
    data_zakonczenia: str,
    decyzja: bool,
) -> None:
    """„Zakończ kontrolę albo postępowanie” (ekran „Postępowania podatkowe”, strona): ta sama funkcja
    co CLI `podatki postepowanie zakoncz`, `uslugi.postepowania.zakoncz`."""
    uslugi_postepowania.zakoncz(
        conn,
        kontekst,
        wpis_id=wpis_id,
        data_zakonczenia=data_zakonczenia,
        decyzja=decyzja,
    )


def anuluj_zakonczenie_postepowania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
    powod: str,
) -> None:
    """„Anuluj zakończenie” (ekran profili podatkowych, strona): ta sama funkcja co CLI
    `podatki postepowanie anuluj-zakonczenie`, `uslugi.postepowania.anuluj_zakonczenie`."""
    uslugi_postepowania.anuluj_zakonczenie(
        conn,
        kontekst,
        wpis_id=wpis_id,
        powod=powod,
    )


def zapisz_doreczenie_postepowania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
    data_doreczenia: str,
) -> None:
    """„Wpisz doręczenie zawiadomienia” (ekran „Postępowania podatkowe”, strona): ta sama funkcja co
    CLI `podatki postepowanie doreczenie`, `uslugi.postepowania.zapisz_doreczenie`."""
    uslugi_postepowania.zapisz_doreczenie(
        conn,
        kontekst,
        wpis_id=wpis_id,
        data_doreczenia=data_doreczenia,
    )


def lista_postepowan_podatkowych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[podatki_postepowania.Wpis, ...]:
    """Rejestr kontroli i postępowań (ekran, strona i CLI `podatki postepowanie lista`): ta sama
    usługa, czysty odczyt. `kontekst` przychodzi od wątku roboczego razem z każdym poleceniem."""
    return tuple(uslugi_postepowania.lista(conn))


def pobierz_historie_profilu_podatkowego(
    cfg: Konfiguracja, conn: sqlite3.Connection, profil_id: int, *, kontekst: Kontekst
) -> tuple[WpisHistorii, ...]:
    """„Pokaż pełną historię zmian"."""
    return uslugi_podatki.pobierz_historie_profili(cfg, conn, profil_id)


# --- Profile ubezpieczeniowe ---


def pobierz_dane_profili_ubezpieczeniowych(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    na_dzien: date | None = None,
) -> tuple[ProfilUbezpieczonego, ...]:
    """Kartoteka „Profile ubezpieczeniowe" — czysty
    odczyt. Inaczej niż `pobierz_dane_profili_podatkowych` (ekran 21),
    `uslugi.podatki.dane_profili_ubezpieczeniowych` zwraca krotkę
    WPROST, bez opakowania w dataclass — nie ma tu ani `biezacy_id`
    (bieżący status jest polem KAŻDEGO okresu, `OkresUbezpieczenia.
    biezacy`, bo jedna osoba może mieć kilka okresów naraz w innych
    tytułach), ani `ostrzezenie_silnika` (nie
    przewiduje go, i bieżący kod też nie — inaczej niż w,
    zgłoszenie takiej różnicy nie miałoby tu czego dotyczyć)."""
    return uslugi_podatki.dane_profili_ubezpieczeniowych(
        cfg, conn, na_dzien=na_dzien or date.today()
    )


def zapisz_profil_ubezpieczonego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    imie: str,
    nazwisko: str,
    pesel: str,
    rola: str,
) -> int:
    """„+ Dodaj profil ubezpieczonego" — wprowadza
    PESEL do bazy; `uslugi.podatki.zapisz_profil_ubezpieczonego` sam
    nigdy nie zwraca pełnego numeru z powrotem (`ProfilUbezpieczonego.
    pesel_zamaskowany` jedyną drogą odczytu), więc ten wrapper nie ma
    czego dodatkowo maskować. Wyjątki (`podatki.ubezpieczony`,
    `podatki.zdublowany_pesel`) przechodzą bez zmian — łapie je
    `router_bledow`, ten sam wzorzec co //."""
    return uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie=imie, nazwisko=nazwisko, pesel=pesel, rola=rola
    )


def zapisz_okres_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    kod_tytulu: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    zakres_skladek: tuple[str, ...],
    podstawa_zdrowotnej: str,
    podstawa_deklarowana: str | None = None,
) -> int:
    """„+ Dodaj okres ubezpieczenia" — CZYNNOŚĆ
    ODDZIELNĄ od „+ Dodaj profil ubezpieczonego": zakłada okres dla JUŻ
    ISTNIEJĄCEJ osoby (`ubezpieczony_id`), nigdy nie tworzy osoby przy
    okazji. `podstawa_deklarowana` to kwota deklaracji podstawy
    (art. 18 ust. 8, 18a, 18c u.s.u.s.) albo `None`. Podstawę z etatu
    zapisuje `zapisz_podstawe_etatu`. `podatki.nakladanie_okresow_ubezpieczenia`/
    `podatki.okres_ubezpieczenia` przechodzą bez zmian."""
    return uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=ubezpieczony_id,
        kod_tytulu=kod_tytulu,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        zakres_skladek=zakres_skladek,
        podstawa_zdrowotnej=podstawa_zdrowotnej,
        podstawa_deklarowana=podstawa_deklarowana,
    )


def dezaktywuj_osobe_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
) -> str:
    """Dezaktywacja osoby ubezpieczonej (CLI `podatki osoba-dezaktywuj`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.dezaktywuj_osobe_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=ubezpieczony_id,
    )


def popraw_osobe_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    imie: str,
    nazwisko: str,
) -> str:
    """Poprawka imienia i nazwiska osoby (CLI `podatki osoba-popraw`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.popraw_osobe_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=ubezpieczony_id,
        imie=imie,
        nazwisko=nazwisko,
    )


def przywroc_osobe_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
) -> str:
    """Przywrócenie dezaktywowanej osoby (CLI `podatki osoba-przywroc`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.przywroc_osobe_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=ubezpieczony_id,
    )


def zamknij_okres_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    obowiazuje_do_tekst: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Zamknięcie okresu ubezpieczenia, który trwa (CLI `podatki okres-zamknij`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.zamknij_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def popraw_podstawe_okresu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    podstawa_tekst: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Poprawa zadeklarowanej podstawy okresu (CLI `podatki okres-podstawa`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.popraw_podstawe_okresu(
        cfg,
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        podstawa_tekst=podstawa_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def usun_okres_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Usunięcie okresu ubezpieczenia wpisanego przez pomyłkę (CLI `podatki okres-usun`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.usun_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def usun_ulge_skladkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ulga_id: int,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Usuwa błędnie zapisaną ulgę składkową (CLI `podatki ulga-usun`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.usun_ulge_skladkowa(
        cfg,
        conn,
        kontekst=kontekst,
        ulga_id=ulga_id,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def zapisz_podstawe_mzp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    rok: int,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Podstawa Małego ZUS Plus na rok (CLI `podatki mzp-zapisz`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.zapisz_podstawe_mzp(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=ubezpieczony_id,
        rok=rok,
        kwota_tekst=kwota_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def zapisz_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    miesiac_od: str,
    miesiac_do: str | None,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """Podstawa emerytalna i rentowa z etatu za miesiące: okno profilu, strona i
    CLI `podatki podstawa-etatu` przechodzą przez ten adapter. Kartoteka podstaw
    jest niezależna od okresów ubezpieczenia, bo kwota zmienia się co rok. Zwraca
    komunikat z miesiącami do korekty DRA."""
    return uslugi_podatki.zapisz_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=ubezpieczony_id,
        miesiac_od=miesiac_od,
        miesiac_do=miesiac_do,
        kwota_tekst=kwota_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def popraw_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okno_id: int,
    miesiac_od: str,
    miesiac_do: str | None,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """Poprawka okna podstawy z etatu: miesiące i kwota (CLI `podatki podstawa-etatu-popraw`, okno, strona). Zwraca komunikat."""
    return uslugi_podatki.popraw_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst,
        okno_id=okno_id,
        miesiac_od=miesiac_od,
        miesiac_do=miesiac_do,
        kwota_tekst=kwota_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def usun_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okno_id: int,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """Usunięcie okna podstawy z etatu wpisanego przez pomyłkę (CLI `podatki podstawa-etatu-usun`, okno, strona).
    Zwraca komunikat."""
    return uslugi_podatki.usun_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst,
        okno_id=okno_id,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def zamknij_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    miesiac_do: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Zamknięcie otwartej podstawy z etatu: okno profilu, strona i CLI `podatki podstawa-etatu-zamknij`
    przechodzą przez ten adapter. Rozliczone miesiące po końcu okna zmienia tylko z `potwierdzam_korekte_dra`."""
    return uslugi_podatki.zamknij_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=ubezpieczony_id,
        miesiac_do=miesiac_do,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def lista_podstaw_etatu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, ubezpieczony_id: int
) -> tuple[uslugi_podatki.PodstawaEtatu, ...]:
    """Okna podstawy z etatu osoby, od najnowszego (CLI `podatki podstawa-etatu --lista`)."""
    del kontekst
    return uslugi_podatki.lista_podstaw_etatu(cfg, conn, ubezpieczony_id=ubezpieczony_id)


def zapisz_skladke_reczna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    miesiac: str,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """Składka za pierwszy niepełny miesiąc wpisana ręcznie: okno, strona i
    CLI `podatki skladka-reczna` przechodzą przez ten adapter. Zwraca komunikat z korektą DRA."""
    return uslugi_podatki.zapisz_skladke_reczna(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac=miesiac,
        kwota_tekst=kwota_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def zapisz_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None = None,
    tytul_skladek_tekst: str = "",
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """Okno i strona: wpis do KRS jedynego wspólnika (`uslugi.podatki.zapisz_okres_wspolnika`), ta sama
    usługa co CLI `podatki wspolnik-okres`. Zwraca id okresu i zdania o korekcie DRA do pokazania przy zapisie."""
    return uslugi_podatki.zapisz_okres_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst or None,
        tytul_skladek_tekst=tytul_skladek_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def ustaw_tytul_skladek_wspolnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, tytul_skladek_tekst: str
) -> int:
    """Okno i strona: wybór tytułu składek przy zbiegu JDG i wspólnictwa (`uslugi.podatki.ustaw_tytul_skladek_wspolnika`),
    ta sama usługa co CLI `podatki wspolnik-okres --tytul-skladek`."""
    return uslugi_podatki.ustaw_tytul_skladek_wspolnika(
        cfg, conn, kontekst=kontekst, tytul_skladek_tekst=tytul_skladek_tekst
    )


def zamknij_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_do_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """Okno i strona: wykreślenie z KRS w otwartym okresie wspólnika (`uslugi.podatki.zamknij_okres_wspolnika`)."""
    return uslugi_podatki.zamknij_okres_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def popraw_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """Okno i strona: poprawa dat okresu wspólnika (`uslugi.podatki.popraw_okres_wspolnika`), ta sama usluga co CLI
    `podatki wspolnik-popraw`."""
    return uslugi_podatki.popraw_okres_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def usun_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """Okno i strona: usunięcie okresu wspólnika wpisanego przez pomyłkę (`uslugi.podatki.usun_okres_wspolnika`),
    ta sama usługa co CLI `podatki wspolnik-usun`."""
    return uslugi_podatki.usun_okres_wspolnika(
        cfg, conn, kontekst=kontekst, okres_id=okres_id, potwierdzam_korekte_dra=potwierdzam_korekte_dra
    )


def lista_okresow_wspolnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[OkresWspolnika, ...]:
    """Okno i strona: okresy wspólnika z numerami do wyboru przy poprawce i usunięciu. Czysty odczyt."""
    del kontekst
    return uslugi_podatki.lista_okresow_wspolnika(cfg, conn)


def oznacz_wynagrodzenie_ujete_recznie(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres: str) -> str:
    """Okno i strona: wynagrodzenie płatnika bez ujęcia w księgach oznaczone jako ujęte ręcznie
    (`uslugi.wynagrodzenie_platnika.oznacz_ujete_recznie`), ta sama usługa co CLI `zus dra-rca-kedu-ujeto-recznie`."""
    del cfg
    return uslugi_wynagrodzenie.oznacz_ujete_recznie(conn, kontekst=kontekst, okres=okres)


def pobierz_skladke_zdrowotnej_wspolnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, *, kontekst: Kontekst
) -> str:
    """Okno i strona: składka zdrowotna wspólnika za miesiąc jako jedno zdanie (`uslugi.podatki
    .opis_skladki_zdrowotnej_wspolnika`); bez okresu wspólnika w tym miesiącu wynik to tekst o braku."""
    wynik = uslugi_podatki.skladka_zdrowotna_wspolnika(cfg, conn, miesiac=miesiac)
    if wynik is None:
        return f"Wspólnik nie podlega składce zdrowotnej w miesiącu {miesiac}: brak okresu wspólnika."
    return uslugi_podatki.opis_skladki_zdrowotnej_wspolnika(wynik)


def ustaw_chorobowa_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    chorobowa_tekst: str,
    od_miesiaca_tekst: str | None = None,
    potwierdzam_korekte_dra: bool = False,
    potwierdzam_date_z_wniosku: bool = False,
) -> str:
    """Okno, strona i tryb zdalny: odpowiedź o dobrowolną chorobową wspólnika
    (`uslugi.podatki.ustaw_chorobowa_wspolnika`), ta sama usługa co CLI `podatki wspolnik-okres --chorobowa`.
    Zwraca komunikat z miesiącami do korekty DRA."""
    return uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        chorobowa_tekst=chorobowa_tekst,
        od_miesiaca_tekst=od_miesiaca_tekst,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        potwierdzam_date_z_wniosku=potwierdzam_date_z_wniosku,
    )


def zapisz_ulge_skladkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_ubezpieczenia_id: int,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    podstawa_prawna: str,
    byly_pracodawca: bool | None,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """„+ Dodaj ulgę" — TRZECIA i ostatnia z osobnych
    czynności właściciela w tej kartotece: osoba -> okres -> ulga, każda
    swoim przyciskiem, nigdy jedna pod etykietą innej (ten sam test
    uczciwości, którym rozstrzygnęło „Dodaj profil" vs „Zaplanuj
    zmianę"). `podatki.ulga`/`podatki.ulga_przekracza_limit`/
    `podatki.brak_reguly` przechodzą bez zmian. Zwraca komunikat z miesiącami do korekty DRA."""
    return uslugi_podatki.zapisz_ulge_skladkowa(
        cfg,
        conn,
        kontekst=kontekst,
        okres_ubezpieczenia_id=okres_ubezpieczenia_id,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        podstawa_prawna=podstawa_prawna,
        byly_pracodawca=byly_pracodawca,
        potwierdzam_korekte_dra=potwierdzam_korekte_dra,
    )


def pobierz_historie_ubezpieczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, ubezpieczony_id: int, *, kontekst: Kontekst
) -> tuple[WpisHistorii, ...]:
    """„Pokaż pełną historię" — historia jednej osoby
    ubezpieczonej (`core.dziennik`, `encja='ubezpieczony'`)."""
    return uslugi_podatki.pobierz_historie_ubezpieczenia(cfg, conn, ubezpieczony_id)


def pobierz_dane_pit36l_roczny(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> DaneRoczneP36L:
    return pit36l_roczny.wylicz(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )


def zapisz_wydruk_pit36l(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> Path:
    """Ten sam wydruk i to samo miejsce co `eliczydlo.__main__
    ._polecenie_podatki_pit36l` (CLI `podatki pit36l --rok`)."""
    dane = pit36l_roczny.wylicz(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )
    tresc = pit36l_roczny.formatuj_wydruk(dane)
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka_pliku = katalog / f"{rok}-pit36l.md"
    sciezka_pliku.write_text(tresc, encoding="utf-8", newline="\n")
    return sciezka_pliku


def zapisz_wydruk_pit36(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> Path:
    """Wydruk PIT-36 (skala) za `rok` w katalogu deklaracji roku: ta sama funkcja co CLI
    `podatki pit36 --rok`, okno i strona."""
    return uslugi_podatki.zapisz_wydruk_pit36(cfg, conn, rok)


# --- Podatki > Oś progów roku -----------------------


def pobierz_os_podatkow(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> uslugi_os_podatkow.DaneOsiPodatkow:
    """Oś podatków i progów do końca roku (`rok`): cztery progi z rejestru
    reguł i stawek obok dotychczasowego zużycia, z prognozą przy równym
    tempie, oraz terminy podatkowe do 31 grudnia z terminarza. Czysty
    odczyt; ta sama funkcja domenowa co CLI `podatki os-progi`.
    `dzis=date.today` liczone tutaj z tego samego powodu co w
    `pobierz_dane_rozliczenia_rocznego` — fakt czasu wykonania, nie dana
    z formularza."""
    return uslugi_os_podatkow.os_podatkow(cfg, conn, rok, dzisiaj=date.today())

# --- PIT-11 (informacje od płatnika) i danina solidarnościowa ---

#: Wybór w formularzu informacji od płatnika: rodzaje dokumentu i źródła
#: przychodu z ich napisami. Okno i strona czytają je stąd, nie z modułu podatków.
RODZAJE_INFORMACJI_PIT11: tuple[str, ...] = podatki_pit37.RODZAJE_INFORMACJI
ZRODLA_PIT11: tuple[str, ...] = podatki_pit37.ZRODLA
NAZWY_ZRODEL_PIT11: dict[str, str] = podatki_pit37.NAZWY_ZRODEL

#: Stan roku bez informacji od płatnika. Okno i strona pokazują ten sam tekst;
#: `{rok}` wypełnia wołający. Zbieg tytułów to PIT-11 z umowy o pracę, nie zgadywanie.
KOMUNIKAT_BRAK_PIT11 = (
    "Za rok {rok} nie ma informacji od płatnika. Przy zbiegu tytułów (umowa o pracę i działalność) "
    "program wymaga PIT-11 z umowy o pracę i bez niego odmówi daniny."
)


#: Odmowa programu, którą ekran PIT-11 pokazuje POD wynikiem daniny (stan roku),
#: a nie w oknie błędu. Okno i strona łapią tę samą krotkę. Błąd bazy, połączenia
#: i błąd programu nie są odmową: idą dalej jak zwykle.
KLASY_ODMOWY_DANINY: tuple[type[BaseException], ...] = (
    KonfiguracjaError,
    KpirError,
    NieprawidloweDaneError,
    PodatkiError,
)


@dataclass(frozen=True)
class OpisDaniny:
    """Wynik daniny w napisach dla ekranów. Okno i strona tylko układają te
    pola, nic nie liczą i nie przepisują zastrzeżeń."""

    #: Pary (etykieta, napis) w kolejności wyświetlania; bez zdania wyniku.
    pary: tuple[tuple[str, str], ...]
    #: Zdanie wyniku: „Danina należna: N zł.” albo „Danina się nie należy: …”.
    rozstrzygniecie: str
    #: Czego liczba nie obejmuje; ten sam tekst w wydruku.
    zastrzezenia: tuple[str, ...]


def opisz_danine(dane: DaninaSolidarnosciowa) -> OpisDaniny:
    """Napisy wyniku daniny z domeny: kwoty przez `formatuj_kwote`, zdanie i
    zastrzeżenia z `podatki.danina_solidarnosciowa`. Ten sam tekst co wydruk."""
    pary = (
        ("Forma opodatkowania działalności", dane.forma),
        ("Dochód z działalności (przed zaokrągleniem)", f"{formatuj_kwote(dane.podstawa_dzialalnosci)} zł"),
        ("Dochód z PIT-11 po składkach społecznych", f"{formatuj_kwote(dane.podstawa_pit11)} zł"),
        ("Podstawa (suma zaokrąglona do pełnych złotych)", f"{formatuj_kwote(dane.podstawa_zrodlowa)} zł"),
        ("Próg", f"{formatuj_kwote(dane.prog)} zł"),
        ("Nadwyżka ponad próg", f"{formatuj_kwote(dane.nadwyzka)} zł"),
    )
    return OpisDaniny(
        pary=pary,
        rozstrzygniecie=danina_solidarnosciowa.rozstrzygniecie(dane),
        zastrzezenia=danina_solidarnosciowa.zastrzezenia(dane),
    )


def pobierz_informacje_pit11(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[uslugi_pit37.InformacjaPit, ...]:
    """Informacje od płatników za `rok`. Rok bez wpisów to pusta krotka:
    brak PIT-11 jest stanem ewidencji, a nie odmową."""
    return tuple(uslugi_pit37.lista_informacji(cfg, conn, rok=rok))


def zapisz_informacje_pit11(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    rodzaj_informacji: str,
    platnik_nazwa: str,
    platnik_nip: str,
    zrodlo: str,
    przychod_tekst: str,
    koszty_tekst: str,
    dochod_tekst: str,
    zaliczka_tekst: str,
    skladki_tekst: str,
    uwagi: str | None = None,
    osobna_za_inny_okres: bool = False,
) -> int:
    """Zapisuje informację od płatnika przepisaną z dokumentu. Kwoty idą
    napisami, bo parsuje je usługa: każdy klient odmawia tym samym
    komunikatem (ta sama funkcja co CLI `pit37 informacja-dodaj`)."""
    return uslugi_pit37.zapisz_informacje(
        cfg,
        conn,
        kontekst=kontekst,
        rok=rok,
        rodzaj_informacji=rodzaj_informacji,
        platnik_nazwa=platnik_nazwa,
        platnik_nip=platnik_nip,
        zrodlo=zrodlo,
        przychod_tekst=przychod_tekst,
        koszty_tekst=koszty_tekst,
        dochod_tekst=dochod_tekst,
        zaliczka_tekst=zaliczka_tekst,
        skladki_tekst=skladki_tekst,
        uwagi=uwagi,
        osobna_za_inny_okres=osobna_za_inny_okres,
    )


def usun_informacje_pit11(
    cfg: Konfiguracja, conn: sqlite3.Connection, id_informacji: int, *, kontekst: Kontekst
) -> None:
    """Usuwa błędnie przepisaną informację. Jej treść zostaje w dzienniku
    zdarzeń (`dane_przed`), więc pomyłkę widać po fakcie."""
    uslugi_pit37.usun_informacje(cfg, conn, id_informacji, kontekst=kontekst)


def pobierz_dane_danina_solidarnosciowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> DaninaSolidarnosciowa:
    """Danina za `rok`. Odmowy (brak PIT-11 przy zbiegu, strata, forma
    niejednolita) wychodzą wyjątkiem z kodem, bez kwoty zastępczej."""
    return uslugi_podatki.pobierz_dane_danina_solidarnosciowa(cfg, conn, rok)


def zapisz_wydruk_danina_solidarnosciowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> Path:
    """Wydruk daniny za `rok` w katalogu deklaracji roku. Ta sama funkcja co
    CLI `podatki danina-solidarnosciowa --rok`."""
    return uslugi_podatki.zapisz_wydruk_danina_solidarnosciowa(cfg, conn, rok)


# --- VAT i JPK ---


def pobierz_dane_okresu_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> DaneOkresuJPK:
    """Rejestry VAT sprzedaży/zakupu + sumy P_37-P_62 za `okres` — czyta
    `jpk.dane.zbierz`, ten sam wywoływany
    wewnątrz `jpk.v7m.generuj`, więc to, co ekran pokazuje jako
    "rejestr", jest DOKŁADNIE tym, co pójdzie do wygenerowanego JPK_V7M.
    Zwrot idzie z zapisanej deklaracji, nie z ekranu: potwierdzenie pokazuje P_54 tam, gdzie plik go niesie (C119#1)."""
    return jpk_zbierz(
        conn,
        okres,
        cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres),
        zwrot_termin=uslugi_jpk.zwrot_zapisany_v7m(conn, okres),
    )


def pobierz_dane_kwartalu_v7k(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> DaneKwartaluV7K:
    """Rejestry miesiąca PLUS kwoty kwartału P_37-P_62 za `okres` — czyta
    `jpk.dane.zbierz_kwartal`, ten sam, który karmi `jpk.v7k.generuj`, więc
    potwierdzenie wysyłki JPK_V7K pokazuje DOKŁADNIE te kwoty, które idą
    w deklaracji kwartalnej (miesięczne P_51 z `pobierz_dane_okresu_jpk`
    kłamałyby o treści pliku za miesiąc 3 kwartału). Odczyt, niczego nie
    zapisuje."""
    # Zwrot z zapisanej deklaracji, nie z ekranu: potwierdzenie pokazuje to, co poszło do pliku.
    return jpk_zbierz_kwartal(
        conn,
        okres,
        cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres),
        zwrot_termin=uslugi_jpk.zwrot_zapisany_v7k(conn, okres),
    )


def pobierz_zakupy_przed_utrata(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[uslugi_zwolnienie_vat.NaliczonyPrzedUtrata, ...]:
    """Zakupy `rok` z VAT naliczonym przed dniem utraty zwolnienia, z decyzją albo bez
    (art. 91 ust. 7d). Ekran VAT i JPK, strona i CLI czytają ten sam zbiór. Odczyt."""
    return uslugi_zwolnienie_vat.naliczony_przed_utrata(cfg, conn, rok)


def ustaw_zwiazek_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int, *, kontekst: Kontekst
) -> str | None:
    """Decyzja właściciela: zakup sprzed utraty jest związany ze sprzedażą opodatkowaną.
    Ta sama usługa co CLI (`podatki zwiazek-zakupu ustaw`) i strona. Zwraca zdanie o korekcie JPK, gdy trzeba."""
    return uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, faktura_zakupu_id, kontekst=kontekst)


def cofnij_zwiazek_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int, *, kontekst: Kontekst
) -> str | None:
    """Cofnięcie decyzji z `ustaw_zwiazek_zakupu`. Ta sama usługa co CLI i strona. Zwraca zdanie o korekcie JPK, gdy trzeba."""
    return uslugi_zwolnienie_vat.cofnij_zwiazek_zakupu(cfg, conn, faktura_zakupu_id, kontekst=kontekst)


def generuj_jpk_v7m(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
    data_wytworzenia: str | None = None,
    oczekiwany_sha256: str | None = None,
) -> WynikGeneracji:
    """JPK_V7M za `okres`. `zwrot_termin` (`rozliczeniowy-40`, `rozliczeniowy-25`, `vat-25`, `rozliczeniowy-180`)
    wybiera, gdzie idzie nadwyżka z P_53: zwrot na rachunek zamiast przeniesienia (P_62).
    `uzasadnienie` jest wymagane przy nadpłacie ponad próg z art. 81 § 2b OP, gdy JPK za
    okres jest już złożony. `data_wytworzenia` i `oczekiwany_sha256` idą z podglądu (`podglad_przed_jpk_v7m`):
    zapis odmawia, gdy dane zmieniły się od podglądu. Okno, strona i CLI `jpk v7m` wołają tę samą funkcję."""
    data, skrot = uslugi_jpk.zapis_z_podgladu(data_wytworzenia, oczekiwany_sha256)
    return uslugi_jpk.generuj_v7m(
        cfg,
        conn,
        okres,
        kontekst=kontekst,
        zwrot_termin=zwrot_termin,
        uzasadnienie=uzasadnienie,
        data_wytworzenia=data,
        oczekiwany_sha256=skrot,
    )


def podglad_przed_jpk_v7m(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
) -> uslugi_jpk.PodgladV7:
    """Podgląd JPK_V7M przed zapisem: kwoty P_38-P_53, uwagi, data wytworzenia i SHA-256 pliku. Nic nie zapisuje.
    Okno, strona i CLI `jpk v7m --podglad` wołają tę samą funkcję."""
    return uslugi_jpk.przygotuj_v7m(cfg, conn, okres, zwrot_termin=zwrot_termin, uzasadnienie=uzasadnienie)


def wpisz_pojazd_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int | str,
    numer_pojazdu: str,
    udzial_procent: int,
    ewidencja_przebiegu: bool,
    przewoz_10_osob: bool,
    srodek_trwaly: bool,
    rodzaj_wiersza: str,
    kontekst: Kontekst,
    konstrukcja_wyklucza_prywatne: bool = False,
    odprzedaz_najem_bez_ewidencji: bool = False,
    proporcja_szacunkowa_tekst: str = "",
) -> str:
    """Pojazd z zakupu i udział VAT do odliczenia (art. 86a): ta sama usługa co CLI `korekty-vat pojazd`, okno
    i strona. Szacunek z art. 90 ust. 8 podaje się tylko bez obrotu roku poprzedniego (program go nie zgaduje).
    Zwraca zdanie o zapisanym pojeździe z jego źródłem proporcji, z wiersza rejestru."""
    faktura = uslugi_korekty_vat.wskaz_fakture(conn, "zakup", faktura_zakupu_id)
    szacunek = parsuj_proporcje_ulamek(proporcja_szacunkowa_tekst) if proporcja_szacunkowa_tekst.strip() else None
    zdanie_rozbieznosci = uslugi_korekty_vat.wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu=numer_pojazdu,
        udzial_procent=udzial_procent,
        ewidencja_przebiegu=ewidencja_przebiegu,
        przewoz_10_osob=przewoz_10_osob,
        srodek_trwaly=srodek_trwaly,
        rodzaj_wiersza=rodzaj_wiersza,
        kontekst=kontekst,
        konstrukcja_wyklucza_prywatne=konstrukcja_wyklucza_prywatne,
        odprzedaz_najem_bez_ewidencji=odprzedaz_najem_bez_ewidencji,
        proporcja_szacunkowa=szacunek,
    )
    zdanie = uslugi_korekty_vat.zdanie_pojazdu_vat(conn, faktura)
    return zdanie if zdanie_rozbieznosci is None else f"{zdanie} {zdanie_rozbieznosci}"


#: Źródła proporcji zakupu z częściowym odliczeniem i ich opisy. Jedno miejsce to `rejestr_vat.model`; okno, strona
#: i CLI czytają je stamtąd, a strona nie importuje modułów z sqlite3.
OPISY_ZRODEL_PROPORCJI: dict[str, str] = rv_model.OPISY_PODSTAW_CZESCIOWEGO


def zdania_zakupow_bez_zrodla_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[str, ...]:
    """Zakupy z częściowym odliczeniem bez źródła proporcji, jako zdania. Odczyt, ta sama usługa co CLI
    `korekty-vat zrodlo lista`, okno i strona."""
    return uslugi_korekty_vat.zdania_zakupow_bez_zrodla(conn)


def uzupelnij_zrodlo_proporcji_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int | str,
    podstawa: str,
    kontekst: Kontekst,
) -> str:
    """Źródło proporcji (art. 90 ust. 4 albo 8) zakupowi z częściowym odliczeniem sprzed migracji 0407: ta sama
    usługa co CLI `korekty-vat zrodlo uzupelnij`, okno i strona. Napis z formularza to numer z faktury albo numer
    w programie, tak jak w `zapisz_dane_srodka_vat`; liczba (CLI, strona) to numer w programie. Zwraca zdanie o zapisie."""
    return uslugi_korekty_vat.uzupelnij_zrodlo_proporcji(
        conn,
        faktura_zakupu_id=uslugi_korekty_vat.wskaz_fakture(conn, "zakup", faktura_zakupu_id),
        podstawa=podstawa,
        kontekst=kontekst,
    )


def zdania_zakupow_bez_mk_vat(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> tuple[str, ...]:
    """Zakupy od dostawców na metodzie kasowej bez DokumentZakupu MK, jako zdania. Odczyt, ta sama usługa co CLI
    `korekty-vat mk uzupelnij` bez `--faktura-zakup`, okno i strona. Czyta XML zakupów, więc idzie przez serwer."""
    return uslugi_vat_kasowy.zdania_zakupow_bez_mk(conn)


def uzupelnij_mk_zakupu_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int | str,
    kontekst: Kontekst,
) -> str:
    """Dopisuje DokumentZakupu MK i metodę kasową zakupowi od dostawcy na metodzie kasowej (P_16 = 1 w XML), którego
    wiersz tego nie niesie. Ta sama usługa co CLI `korekty-vat mk uzupelnij`, okno i strona. Napis z formularza to
    numer z faktury albo numer w programie; liczba (CLI, strona) to numer w programie. Zwraca zdanie o zapisie."""
    return uslugi_vat_kasowy.uzupelnij_mk_zakupu(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_zakupu_id=uslugi_korekty_vat.wskaz_fakture(conn, "zakup", faktura_zakupu_id),
    )


def _rok_oddania_z_tekstu(tekst: str) -> int | None:
    """Rok oddania z formularza: pusty to None (rok bierze się z ewidencji), liczba przechodzi, reszta to odmowa."""
    if not tekst.strip():
        return None
    try:
        return int(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Rok oddania musi być liczbą, jest {tekst!r}.", kod="korekty.rok_oddania_zly"
        ) from blad


def _miesiac_oddania_z_tekstu(tekst: str) -> int | None:
    """Miesiąc oddania z formularza: pusty to None, liczba 1-12 przechodzi (zakres sprawdza usługa)."""
    if not tekst.strip():
        return None
    try:
        return int(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Miesiąc oddania musi być liczbą od 1 do 12, jest {tekst!r}.", kod="korekty.miesiac_oddania_zly"
        ) from blad


def _nieruchomosc_z_tekstu(tekst: str) -> bool | None:
    """Rodzaj środka z formularza: pusty to None, `tak` albo `nie` to wartości, reszta to odmowa."""
    rodzaj = tekst.strip()
    if rodzaj not in ("", "tak", "nie"):
        raise NieprawidloweDaneError(
            f"Nieruchomość podaj jako tak albo nie, jest {tekst!r}.", kod="korekty.nieruchomosc_zla"
        )
    return None if not rodzaj else rodzaj == "tak"


def zapisz_dane_srodka_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int | str,
    rok_oddania_tekst: str,
    miesiac_oddania_tekst: str,
    nieruchomosc_tekst: str,
    kontekst: Kontekst,
) -> None:
    """Rok oddania, miesiąc i rodzaj środka tej faktury zakupu (art. 91 ust. 1-3 i ust. 7a). Okno, strona i CLI
    `korekty-vat dane-srodka` podają napisy z formularza i wołają tę funkcję. Rok i miesiąc są potrzebne, gdy
    środka nie ma w ewidencji; rodzaj przy wartości powyżej 15 000 zł."""
    uslugi_korekty_vat.zapisz_dane_srodka(
        conn,
        faktura_zakupu_id=uslugi_korekty_vat.wskaz_fakture(conn, "zakup", faktura_zakupu_id),
        rok_oddania=_rok_oddania_z_tekstu(rok_oddania_tekst),
        miesiac_oddania=_miesiac_oddania_z_tekstu(miesiac_oddania_tekst),
        nieruchomosc=_nieruchomosc_z_tekstu(nieruchomosc_tekst),
        kontekst=kontekst,
    )


def zapisz_dane_srodka_nabycia_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    nabycie_id: int | str,
    rok_oddania_tekst: str,
    miesiac_oddania_tekst: str,
    nieruchomosc_tekst: str,
    kontekst: Kontekst,
) -> None:
    """Rok oddania, miesiąc i rodzaj środka z WNT albo importu towarów (art. 91 ust. 1-3). Okno, strona i CLI
    `korekty-vat dane-srodka-nabycia` podają napisy z formularza i wołają tę funkcję, tak jak przy zakupie."""
    uslugi_korekty_vat.zapisz_dane_srodka_nabycia(
        conn,
        nabycie_id=_id_nabycia_z_wartosci(nabycie_id),
        rok_oddania=_rok_oddania_z_tekstu(rok_oddania_tekst),
        miesiac_oddania=_miesiac_oddania_z_tekstu(miesiac_oddania_tekst),
        nieruchomosc=_nieruchomosc_z_tekstu(nieruchomosc_tekst),
        kontekst=kontekst,
    )


def _id_nabycia_z_wartosci(wartosc: int | str) -> int:
    """Id wiersza nabycia (`rejestr_vat_nabycie_towarow.id`) z liczby albo z napisu z formularza. Inny napis to odmowa."""
    tekst = str(wartosc).strip()
    if not tekst.isdigit():
        raise NieprawidloweDaneError(
            f"Numer nabycia {tekst!r} musi być liczbą: id wiersza WNT albo importu towarów z rejestru VAT.",
            kod="korekty.nabycie_numer",
        )
    return int(tekst)


def zmiana_przeznaczenia_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int | str,
    data_zmiany_tekst: str,
    prawo_do_odliczenia: str,
    proporcja_tekst: str,
    rok_oddania_tekst: str,
    miesiac_oddania_tekst: str,
    nieruchomosc_tekst: str,
    podstawa_pelnego_tekst: str = "",
    data_vat26_tekst: str = "",
    kontekst: Kontekst,
) -> int:
    """Zmiana prawa do odliczenia środka trwałego (art. 91 ust. 7a i 7b). Zwraca id wpisu zmiany.
    Data w formacie RRRR-MM-DD, proporcja jako procent (pusta przy `pelne` i `brak`). Rok oddania
    jest potrzebny tylko, gdy środka nie ma w ewidencji (pusty przy ewidencji). Miesiąc oddania (1-12)
    potrzebny jest przy wartości do 15 000 zł, a nieruchomość (`tak` albo `nie`) przy wyższej.
    Okno i strona podają napisy z formularza, a CLI `korekty-vat zmiana-przeznaczenia` te same
    napisy; każdy z nich woła tę funkcję. Podstawa pełnego odliczenia z pojazdu (`ewidencja`, `konstrukcja`,
    `przewoz10`, `odprzedaz`) jest wymagana przy `pelne` dla pojazdu i nie dotyczy innych zmian. Przy `ewidencja`
    wymagana jest też data złożenia aktualizacji VAT-26 (`data_vat26_tekst`, RRRR-MM-DD), od której zależy skutek zmiany."""
    miesiac_oddania = _miesiac_oddania_z_tekstu(miesiac_oddania_tekst)
    try:
        data_zmiany = date.fromisoformat(data_zmiany_tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Data zmiany musi mieć postać RRRR-MM-DD, jest {data_zmiany_tekst!r}.",
            kod="korekty.data_zmiany_zla",
        ) from blad
    proporcja = parsuj_proporcje_procent(proporcja_tekst) if proporcja_tekst.strip() else None
    rok_oddania = _rok_oddania_z_tekstu(rok_oddania_tekst)
    nieruchomosc = _nieruchomosc_z_tekstu(nieruchomosc_tekst)
    data_vat26: date | None = None
    if data_vat26_tekst.strip():
        try:
            data_vat26 = date.fromisoformat(data_vat26_tekst.strip())
        except ValueError as blad:
            raise NieprawidloweDaneError(
                f"Data złożenia VAT-26 musi mieć postać RRRR-MM-DD, jest {data_vat26_tekst!r}.",
                kod="korekty.data_vat26_zla",
            ) from blad
    return uslugi_korekty_vat.zmiana_przeznaczenia(
        conn,
        faktura_zakupu_id=uslugi_korekty_vat.wskaz_fakture(conn, "zakup", faktura_zakupu_id),
        data_zmiany=data_zmiany,
        prawo_do_odliczenia=prawo_do_odliczenia,
        proporcja=proporcja,
        rok_oddania=rok_oddania,
        miesiac_oddania=miesiac_oddania,
        nieruchomosc=nieruchomosc,
        podstawa_pelnego=podstawa_pelnego_tekst.strip() or None,
        data_zlozenia_vat26=data_vat26,
        kontekst=kontekst,
    )


def popraw_oddanie_korekty_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int | str,
    rok_oddania_tekst: str,
    miesiac_oddania_tekst: str,
    kontekst: Kontekst,
) -> None:
    """Poprawia oddanie środka zapisane przy zmianie przeznaczenia, żeby zgadzało się z ewidencją (art. 91 ust. 2).
    Ta sama usługa co CLI `korekty-vat oddanie-popraw`, okno i strona. Rok i miesiąc to napisy z formularza."""
    rok = _rok_oddania_z_tekstu(rok_oddania_tekst)
    if rok is None:
        raise NieprawidloweDaneError(
            "Podaj rok oddania do użytkowania, z którym ma zgadzać się korekta.", kod="korekty.brak_roku_oddania"
        )
    miesiac = _miesiac_oddania_z_tekstu(miesiac_oddania_tekst)
    uslugi_korekty_vat.popraw_oddanie_korekty(
        conn,
        faktura_zakupu_id=uslugi_korekty_vat.wskaz_fakture(conn, "zakup", faktura_zakupu_id),
        rok_oddania=rok,
        miesiac_oddania=miesiac,
        kontekst=kontekst,
    )


def zastosuj_ulge_zle_dlugi_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_sprzedazy_id: int | str,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> str:
    """Ulga na złe długi (art. 89a) dla faktury sprzedaży. Zwraca okres `RRRR-MM` JPK, w którym
    korekta wejdzie. Ta sama usługa co CLI `korekty-vat ulga-zle-dlugi`, okno i strona."""
    return uslugi_korekty_vat.zastosuj_ulge_zle_dlugi(
        conn,
        faktura_sprzedazy_id=uslugi_korekty_vat.wskaz_fakture(conn, "sprzedaz", faktura_sprzedazy_id),
        dzisiaj=dzisiaj or date.today(),
        kontekst=kontekst,
    )


def zdania_harmonogramu_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int | str, *, kontekst: Kontekst
) -> tuple[str, ...]:
    """Harmonogram K_44 zmiany przeznaczenia faktury zakupu, jako zdania (rozkład na pięć lat,
    art. 91 ust. 3). Odczyt, ta sama usługa co CLI, okno i strona."""
    return uslugi_korekty_vat.zdania_harmonogramu(
        uslugi_korekty_vat.korekty_zmiany_przeznaczenia(
            conn, uslugi_korekty_vat.wskaz_fakture(conn, "zakup", faktura_zakupu_id)
        )
    )


def terminy_vat26_pojazdow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_korekty_vat.TerminVat26, ...]:
    """Terminy VAT-26 wpisanych pojazdów. Odczyt, ta sama usługa co CLI `korekty-vat vat26`, okno i strona."""
    del cfg, kontekst
    return uslugi_korekty_vat.terminy_vat26(conn)


def zdania_proporcji_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[str, ...]:
    """Proporcja art. 90 za `rok` z obrotu roku poprzedniego, jako zdania. Odczyt, ta sama
    usługa co CLI `korekty-vat proporcja`, okno i strona."""
    return uslugi_korekty_vat.zdania_proporcji(uslugi_korekty_vat.proporcja_roku(conn, rok))


def stan_metody_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> str:
    """Stan VAT i JPK podatnika za `okres`, jedno miejsce dla okna i strony:
    `"kwartalna"` (JPK_V7K), `"miesieczna"` (JPK_V7M), `"nieznana"` (profil nie
    rozstrzyga metody: okno i strona ODMAWIAJĄ wyboru formularza z komunikatem,
    co uzupełnić) albo `"nie_dotyczy"` (profil zwolniony albo niezarejestrowany:
    nie ma JPK ani wpłaty VAT i ekran mówi to wprost, bez prośby o profil).
    Czyta `podatki.profil.jpk_dotyczy_okresu` i `jpk_kwartalny`. Odczyt, niczego
    nie zapisuje."""
    if podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False:
        return "nie_dotyczy"
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is None:
        return "nieznana"
    return "kwartalna" if metoda else "miesieczna"


def ustaw_nadwyzke_otwarcia_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres: str, kwota: str
) -> Decimal | None:
    """Nadwyżka z deklaracji złożonej poza programem (P_39) za `okres`: ta sama funkcja usługi co CLI
    `jpk nadwyzka-otwarcia`, okno i strona. Zwraca poprzednio wpisaną kwotę albo None."""
    return uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, okres, kwota, kontekst=kontekst)


def zamknij_probe_jpk(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    srodowisko: str,
    numer_referencyjny: str,
    rodzaj: str | None = None,
) -> int:
    """Zamknięcie nierozstrzygniętej próby wysyłki JPK za `okres`: ta sama funkcja co CLI
    `jpk zamknij-probe`, okno i strona. `numer_referencyjny` niepusty znaczy, że urząd przyjął deklarację,
    pusty, że deklaracji nie ma w urzędzie. Wolno po sprawdzeniu w e-Urzędzie Skarbowym; okno i strona pytają
    o to przed wywołaniem. Zwraca id zamkniętej próby."""
    return uslugi_jpk.zamknij_probe(
        conn, okres, srodowisko, numer_referencyjny=numer_referencyjny, kontekst=kontekst, rodzaj=rodzaj
    )


def dopytaj_status_jpk(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    srodowisko: str,
    client: httpx.Client | None = None,
) -> WynikWysylkiIZapisu:
    """Dopytanie bramki o wynik nierozstrzygniętej wysyłki JPK za `okres` (V7M albo V7K): ta sama
    funkcja co CLI `jpk dopytaj-status`, okno i strona (kolejka workera). Zapisuje wynik i UPO albo
    odmowę, a gdy bramka jeszcze nie rozstrzygnęła, zostawia próbę otwartą. Niczego nie składa ponownie."""
    return uslugi_jpk.dopytaj_status_wysylki(
        cfg, conn, okres, kontekst=kontekst, srodowisko=srodowisko, client=client
    )


def otwarte_proby_wysylki_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> tuple[str, ...]:
    """Rodzaje JPK z nierozstrzygniętą próbą wysyłki za `okres` na bramkę z configu. Okno czyta to
    przy pokazaniu okresu i po błędzie wysyłki, zamiast zgadywać z typu wyjątku. Tylko odczyt;
    zamknięcie próby to `zamknij_probe_jpk`."""
    del kontekst
    return uslugi_jpk.otwarte_proby_wysylki(conn, okres, uslugi_jpk.srodowisko_wysylki_jpk(cfg))


def ostrzezenie_jpk_v7k(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str:
    """Zdanie o art. 99 ust. 3a pkt 1 (12 miesięcy od rejestracji) dla JPK_V7K
    za `okres`, albo napis pusty. Strona pokazuje je na ekranie, bo plik idzie
    do pobrania jako załącznik i zdanie by w nim nie dotarło. Odczyt,
    niczego nie zapisuje."""
    return ostrzezenie_kwartalne(cfg, conn, okres, cfg.data_rozpoczecia)


def wykluczenia_jpk_v7k() -> str:
    """Zdanie o wyłączeniach z metody kwartalnej, których program nie sprawdzi
    (art. 99 ust. 3a-3e ustawy o VAT). Tekst stały; strona pokazuje go przy
    podatniku kwartalnym, tak jak okno."""
    return WYKLUCZENIA_KWARTALNE


def generuj_jpk_v7k(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
    data_wytworzenia: str | None = None,
    oczekiwany_sha256: str | None = None,
) -> WynikGeneracjiV7K:
    """JPK_V7K za `okres`. `zwrot_termin` jak przy JPK_V7M, ale dotyczy deklaracji kwartalnej,
    więc działa tylko dla miesiąca będącego ostatnim miesiącem kwartału (inaczej odmowa).
    `data_wytworzenia` i `oczekiwany_sha256` idą z podglądu (`podglad_przed_jpk_v7k`), jak przy JPK_V7M."""
    data, skrot = uslugi_jpk.zapis_z_podgladu(data_wytworzenia, oczekiwany_sha256)
    return uslugi_jpk.generuj_v7k(
        cfg,
        conn,
        okres,
        kontekst=kontekst,
        zwrot_termin=zwrot_termin,
        uzasadnienie=uzasadnienie,
        data_wytworzenia=data,
        oczekiwany_sha256=skrot,
    )


def podglad_przed_jpk_v7k(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
) -> uslugi_jpk.PodgladV7:
    """Podgląd JPK_V7K przed zapisem, jak `podglad_przed_jpk_v7m`: kwoty kwartału z pliku za ostatni miesiąc,
    a za pierwszy i drugi miesiąc bez kwot. Nic nie zapisuje."""
    return uslugi_jpk.przygotuj_v7k(cfg, conn, okres, zwrot_termin=zwrot_termin, uzasadnienie=uzasadnienie)


def generuj_jpk_pkpir(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> WynikGeneracjiPKPIR:
    return uslugi_jpk.generuj_pkpir(cfg, conn, rok, kontekst=kontekst)


def generuj_jpk_st(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> WynikGeneracjiST:
    return uslugi_jpk.generuj_st(cfg, conn, rok, kontekst=kontekst)


def wyslij_jpk_v7k(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji = "dane_autoryzujace",
    client: httpx.Client | None = None,
    oczekiwany_sha256: str | None = None,
) -> WynikWysylkiIZapisu:
    return uslugi_jpk.wyslij_v7k_i_zapisz(
        cfg,
        conn,
        okres,
        kontekst=kontekst,
        srodowisko=srodowisko,
        tryb_autoryzacji=tryb_autoryzacji,
        client=client,
        oczekiwany_sha256=oczekiwany_sha256,
    )


def uzgodnij_kpir_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> RaportUzgodnienia:
    # Uzgodnienie zestawia KPiR, a spółka z o.o. jej nie prowadzi: odmowa przed odczytem rejestru.
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    return jpk_uzgodnienie.uzgodnij(conn, okres)


def podglad_jpk_wygenerowanego(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> PodgladJPK:
    """Podgląd i kontrola pliku JPK_V7M wygenerowanego za `okres` — z SAMEGO
    PLIKU, nie z bazy: widać, co naprawdę pójdzie do urzędu, łącznie z
    rozbieżnościami pól P_ wobec ewidencji."""
    return uslugi_jpk.podglad_v7m_wygenerowanego(cfg, conn, okres)


def sciezka_zapisanego_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, rodzaj: str, kontekst: Kontekst
) -> Path:
    """Ścieżka pliku JPK (`rodzaj` „JPK_V7M” albo „JPK_V7K”) zapisanego przez program za `okres`. Strona oddaje
    ten plik po odmowie generatora, bo wynik odmowy niesie tylko ścieżkę na dysku serwera."""
    return uslugi_jpk.sciezka_zapisanego_pliku(conn, okres, rodzaj)


def sciezka_zapisanego_jpk_st(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst) -> Path:
    """Ścieżka JPK_ST(1) zapisanego przez program za `rok`. Strona oddaje ten plik po ostrzeżeniu generatora, bo wynik
    generacji niesie tylko ścieżkę na dysku serwera."""
    return uslugi_jpk.sciezka_zapisanego_st(cfg, conn, rok)


def generuj_jpk_kr_pd(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres_id: int,
    *,
    kontekst: Kontekst,
    nadpisz: bool = False,
    korekta: bool = False,
) -> WynikGeneracjiKrPd:
    """JPK_KR_PD za zamknięty okres. Odmawia z przyczyną, gdy cokolwiek nie
    przechodzi (okres, dekrety, konta, adres, zera bez potwierdzenia). `korekta`
    wybiera CelZlozenia 2; bez niego plik jest złożeniem pierwszym."""
    return uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst, nadpisz=nadpisz, korekta=korekta)


def wspolnicy_spolki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_spolka.Wspolnik, ...]:
    """Wspólnicy spółki cywilnej z okna, strony i CLI (`uslugi.spolka_cywilna.wspolnicy`)."""
    return uslugi_spolka.wspolnicy(cfg, conn)


def dodaj_wspolnika_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    udzial: str,
    forma_opodatkowania: str,
    obowiazuje_od: str,
) -> uslugi_spolka.Wspolnik:
    """Dodaje wspólnika z udziałem `L/M` i datą początku okresu: ta sama usługa co `spolka wspolnik dodaj`."""
    return uslugi_spolka.dodaj_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst,
        nazwa=nazwa,
        udzial=udzial,
        forma_opodatkowania=forma_opodatkowania,
        obowiazuje_od=obowiazuje_od,
    )


def popraw_wspolnika_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik_id: int,
    udzial: str,
    forma_opodatkowania: str,
    obowiazuje_od: str,
) -> uslugi_spolka.Wspolnik:
    """Poprawka wspólnika (udział, forma, początek okresu): ta sama usługa co `spolka wspolnik popraw`."""
    return uslugi_spolka.popraw_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst,
        wspolnik_id=wspolnik_id,
        udzial=udzial,
        forma_opodatkowania=forma_opodatkowania,
        obowiazuje_od=obowiazuje_od,
    )


def zakoncz_wspolnika_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik_id: int,
    obowiazuje_do: str,
    bez_konca: bool = False,
) -> uslugi_spolka.Wspolnik:
    """Zakończenie udziału wspólnika: ta sama usługa co `spolka wspolnik zakoncz`."""
    return uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst,
        wspolnik_id=wspolnik_id,
        obowiazuje_do=obowiazuje_do,
        bez_konca=bez_konca,
    )


def zapisz_skladki_wspolnika_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik_id: int,
    miesiac: str,
    spoleczne: str,
    zdrowotna: str,
) -> uslugi_spolka.SkladkiWspolnika:
    """Składki wspólnika za miesiąc (społeczne i zdrowotna zapłacone): ta sama usługa co `spolka skladki zapisz`."""
    return uslugi_spolka.zapisz_skladki_z_napisu(
        cfg,
        conn,
        kontekst=kontekst,
        wspolnik_id=wspolnik_id,
        miesiac=miesiac,
        spoleczne=spoleczne,
        zdrowotna=zdrowotna,
    )


def skladki_wspolnika_spolki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wspolnik_id: int, rok: str
) -> tuple[uslugi_spolka.SkladkiWspolnika, ...]:
    """Wpisane składki wspólnika za rok: ta sama usługa co `spolka skladki lista`."""
    return uslugi_spolka.skladki_wspolnika(cfg, conn, wspolnik_id=wspolnik_id, rok=rok)


def usun_wspolnika_spolki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wspolnik_id: int
) -> uslugi_spolka.Wspolnik:
    """Usunięcie wpisu wspólnika dopisanego przez pomyłkę: ta sama usługa co `spolka wspolnik usun`."""
    return uslugi_spolka.usun_wspolnika(cfg, conn, kontekst=kontekst, wspolnik_id=wspolnik_id)


def policz_zaliczki_wspolnikow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, miesiac: str
) -> tuple[ZaliczkaWspolnika, ...]:
    """Liczy i zapisuje zaliczki wspólników za miesiąc: ta sama usługa co `spolka zaliczki policz`."""
    return uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst, miesiac=miesiac)


def cofnij_zaliczki_wspolnikow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, miesiac: str
) -> int:
    """Usuwa zaliczki wspólników za ostatni policzony miesiąc: ta sama usługa co `spolka zaliczki cofnij`."""
    return uslugi_spolka.cofnij_zaliczki(cfg, conn, kontekst=kontekst, miesiac=miesiac)


def zaliczki_wspolnikow(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, *, kontekst: Kontekst
) -> tuple[ZaliczkaWspolnika, ...]:
    """Zapisane zaliczki wspólników za miesiąc (okno, strona, `spolka zaliczki lista`)."""
    return uslugi_spolka.zaliczki(cfg, conn, miesiac)


def zapisz_zdarzenie_podmiotu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data: date,
    kontekst: Kontekst,
    forma: str | None = None,
    kapital: str | None = None,
    udzial: str | None = None,
    oplaty: str | None = None,
    bilans_tekst: str | None = None,
) -> uslugi_zdarzenia.Zdarzenie:
    """Data zdarzenia podmiotu (wpis do KRS, umowa, uchwała, wykreślenie z KRS) z okna, strony i CLI.
    Ta sama usługa co `zdarzenia dodaj`; kwoty i dzień bilansowy jako napisy
    (pusty to brak danej, parsuje usługa), terminy liczy skrzynka z dziennika.
    `cfg` dokłada wątek bazy albo serwer; zdarzenie go nie czyta."""
    return uslugi_zdarzenia.zapisz_zdarzenie(
        conn,
        rodzaj=rodzaj,
        data=data,
        kontekst=kontekst,
        forma=forma,
        kapital=kapital,
        udzial=udzial,
        oplaty=oplaty,
        bilans_tekst=bilans_tekst,
    )


def potwierdz_pkd(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> uslugi_zdarzenia.PotwierdzeniePkd:
    """Potwierdzenie kodu PKD 2025 z konfiguracji z okna, strony i CLI
    (`zdarzenia pkd-potwierdz`)."""
    return uslugi_zdarzenia.potwierdz_pkd(cfg, conn, kontekst=kontekst)


def wycofaj_zdarzenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, wpis_id: int, kontekst: Kontekst
) -> None:
    """Wycofuje zapisaną datę zdarzenia podmiotu: to samo z okna, strony i CLI (`zdarzenia wycofaj`).
    `cfg` dokłada wątek bazy albo serwer; wycofanie go nie czyta."""
    uslugi_zdarzenia.wycofaj(conn, wpis_id=wpis_id, kontekst=kontekst)


def zdarzenia_podmiotu_z_id(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[tuple[int, uslugi_zdarzenia.Zdarzenie], ...]:
    """Zapisane daty zdarzeń z numerem wpisu, do wycofania (okno, strona i CLI `zdarzenia lista`)."""
    return uslugi_zdarzenia.odczytaj_z_id(conn)


def potwierdz_zera_jpk_kr_pd(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, pola: Sequence[str], *, kontekst: Kontekst
) -> StanZer:
    """Zapisuje w dzienniku potwierdzenie zer w podanych polach RPD."""
    return uslugi_jpk_kr_pd.potwierdz_zera(cfg, conn, okres_id, pola, kontekst=kontekst)


def zapisz_zmiane_danych_podmiotu(
    cfg: Konfiguracja, conn: sqlite3.Connection, data_zmiany: date, *, kontekst: Kontekst
) -> str:
    """Wpisuje w dzienniku datę zmiany danych (JDG i spółka cywilna) i zwraca zdanie o terminie zgłoszenia."""
    return uslugi_zmiana_danych.zapisz(cfg, conn, data_zmiany, kontekst=kontekst)


def zapisz_czynnosc_cywilnoprawna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data: date | None,
    wartosc: str,
    pozyczkodawca: str | None,
    kontekst: Kontekst,
) -> uslugi_czynnosci.Czynnosc:
    """Wpis czynności cywilnoprawnej JDG (PCC) z okna, strony i CLI. Ta sama usługa co
    `czynnosci-cywilnoprawne zapisz`; wartość w złotych jako napis, termin liczy skrzynka.
    Dzisiejsza data idzie do usługi z `uslugi_czynnosci.dzisiaj()`, i usługa odmawia daty z przyszłości."""
    return uslugi_czynnosci.zapisz(
        cfg,
        conn,
        rodzaj=rodzaj,
        data=data,
        wartosc=wartosc,
        pozyczkodawca=pozyczkodawca,
        dzisiaj=uslugi_czynnosci.dzisiaj(),
        kontekst=kontekst,
    )


def wycofaj_czynnosc_cywilnoprawna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    czynnosc_id: int,
    kontekst: Kontekst,
) -> uslugi_czynnosci.Czynnosc:
    """Wycofanie błędnie wpisanej czynności cywilnoprawnej z okna, strony i CLI: ta sama usługa co
    `czynnosci-cywilnoprawne wycofaj`. Zwraca usuniętą czynność."""
    return uslugi_czynnosci.wycofaj(cfg, conn, czynnosc_id=czynnosc_id, kontekst=kontekst)


def stan_czynnosci_cywilnoprawnych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_czynnosci.Czynnosc, ...]:
    """Wpisane czynności cywilnoprawne JDG z podatkiem, od najstarszej."""
    return uslugi_czynnosci.czynnosci(conn)


def zapisz_decyzje_podatku_lokalnego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    podatek: str,
    dokument: str,
    raty_tekst: str,
    *,
    kontekst: Kontekst,
    korekta: bool = False,
) -> uslugi_podatki_lokalne.Decyzja:
    """Wpisuje decyzję albo deklarację podatku lokalnego za rok; raty to wiersze `termin;kwota`.
    Zastąpienie wpisu za ten rok i podatek tylko z `korekta=True`."""
    return uslugi_podatki_lokalne.zapisz_decyzje(
        cfg, conn, rok, podatek, dokument, raty_tekst, kontekst=kontekst, korekta=korekta
    )


def stan_podatkow_lokalnych(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> tuple[uslugi_podatki_lokalne.Decyzja, ...]:
    """Wpisane decyzje i deklaracje podatków lokalnych za rok, z ratami."""
    return uslugi_podatki_lokalne.decyzje(conn, rok)


def potwierdz_zakres_jpk_kr_pd(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, zakresy: Sequence[str], *, kontekst: Kontekst
) -> None:
    """Zapisuje w dzienniku potwierdzenie zakresu spółki, którego program nie wykrywa."""
    uslugi_jpk_kr_pd.potwierdz_zakres(cfg, conn, okres_id, zakresy, kontekst=kontekst)


def stan_zer_jpk_kr_pd(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, *, kontekst: Kontekst
) -> StanZer:
    """Które zera RPD czekają na potwierdzenie, a które są już potwierdzone."""
    return uslugi_jpk_kr_pd.stan_zer(cfg, conn, okres_id)


def podglad_jpk_kr_pd(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, *, kontekst: Kontekst
) -> PodgladKrPd:
    """Podgląd wygenerowanego JPK_KR_PD za okres — sumy z samego pliku."""
    return uslugi_jpk_kr_pd.podglad_zapisanego(cfg, conn, okres_id)


def sciezka_jpk_kr_pd(cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, *, kontekst: Kontekst) -> Path:
    """Plik JPK_KR_PD za okres do pobrania. Ścieżka z usługi, nie z formularza; bez zapisu do dziennika."""
    return uslugi_jpk_kr_pd.sciezka_zapisanego(cfg, conn, okres_id)


def podglad_jpk_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nazwa_pliku: str,
    bajty: bytes,
    *,
    kontekst: Kontekst,
) -> PodgladJPK:
    """Podgląd i kontrola pliku JPK_V7M wskazanego przez użytkownika. Okno
    czyta plik po swojej stronie (serwer nie widzi dysku użytkownika) i
    przekazuje bajty; strona woła tę samą funkcję z wgranego pliku.
    `cfg`/`conn` nie są tu używane: każdy adapter przyjmuje je z
    kopiarki wątku (`watek_bazy._wykonaj_zadanie`), a wariant plikowy
    musi przejść tym samym torze co wygenerowany."""
    return uslugi_jpk.podglad_v7m_z_bajtow(nazwa_pliku, bajty)


def podglad_jpk_v7k_wygenerowanego(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> PodgladJPK:
    """Podgląd JPK_V7K wygenerowanego przez program za `okres` — odpowiednik
    `podglad_jpk_wygenerowanego` wyżej, ścieżka z `jpk_v7k_deklaracja`."""
    return uslugi_jpk.podglad_v7k_wygenerowanego(cfg, conn, okres)


def podglad_upo_wysylki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    srodowisko: str = "prod",
) -> PodgladUPO | None:
    """Podgląd UPO ostatniej wysyłki JPK_V7M za `okres` na bramkę `srodowisko`;
    `None`, gdy za ten okres nie ma jeszcze UPO. Domyślnie tylko złożenie produkcyjne."""
    return uslugi_jpk.podglad_upo_wysylki(conn, okres, srodowisko)


def podglad_upo_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nazwa_pliku: str,
    bajty: bytes,
    *,
    kontekst: Kontekst,
) -> PodgladUPO:
    """Podgląd UPO e-Deklaracji wskazanego przez użytkownika (bajty pliku);
    `cfg`/`conn` nieużywane, patrz `podglad_jpk_z_bajtow` wyżej."""
    return uslugi_jpk.podglad_upo_z_bajtow(nazwa_pliku, bajty)


def wyslij_jpk_v7m(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji = "dane_autoryzujace",
    client: httpx.Client | None = None,
    oczekiwany_sha256: str | None = None,
) -> WynikWysylkiIZapisu:
    return uslugi_jpk.wyslij_v7m_i_zapisz(
        cfg,
        conn,
        okres,
        kontekst=kontekst,
        srodowisko=srodowisko,
        tryb_autoryzacji=tryb_autoryzacji,
        client=client,
        oczekiwany_sha256=oczekiwany_sha256,
    )


def skrot_jpk_wygenerowanego(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, rodzaj: str, kontekst: Kontekst
) -> str:
    """Skrót pliku JPK za `okres`, który wysyłka sprawdzi przed wysłaniem. Okno i strona biorą go stąd,
    a nie z własnego odczytu pliku."""
    return uslugi_jpk.skrot_wygenerowanego(conn, okres, rodzaj=rodzaj)


# --- e-Deklaracje: bramka TESTOWA ---
#
# Okno i strona wołają te same funkcje co `edeklaracje wyslij|status`
# (`klienci/edeklaracje_cli.py` -> `uslugi.edeklaracje`). Środowisko jest
# tu na sztywno testowe: produkcję i tak odmawia `edeklaracje.bramka`, a
# okno ani strona nie mają nawet pola, w którym dałoby się ją wybrać.
# Wysyłka testowa nie jest złożeniem (wiersza `zlozenie` nie ma).


@dataclass(frozen=True)
class PlikZeznaniaEDeklaracji:
    """Plik XML zeznania w katalogu deklaracji roku i jego UPO testowe
    (`None`, dopóki bramka testowa go nie wydała)."""

    nazwa: str
    sciezka: Path
    sciezka_upo: Path | None


def rok_kwoty_autoryzujacej_edeklaracji(rok_skladania: int) -> int:
    """Podpowiedź przy polu kwoty: z którego roku jest kwota przychodu
    w danych autoryzujących (to samo zdanie drukuje `edeklaracje wyslij`)."""
    return rok_kwoty_autoryzujacej(rok_skladania)


def wyslij_zeznanie_testowo_edeklaracje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_xml: Path,
    *,
    kontekst: Kontekst,
    kwota_przychodu: str,
    okres: str | None = None,
    teraz: datetime | None = None,
    client: httpx.Client | None = None,
    sha256: str | None = None,
) -> WynikWyslania:
    """`edeklaracje wyslij --srodowisko test`. Kwota przychodu przychodzi
    z formularza okna i idzie wprost do usługi (bez wartości domyślnej;
    pusta to `edeklaracje.dane_autoryzujace` przed jakimkolwiek zapisem). `teraz`
    to chwila składania; bez niej usługa bierze zegar systemowy. `sha256`
    (plik z wydruku kontrolnego) to `oczekiwany_sha256` usługi: inny plik
    na dysku to odmowa bez wysyłki."""
    return uslugi_edeklaracje.wyslij_zeznanie(
        cfg,
        conn,
        sciezka_xml,
        kontekst=kontekst,
        kwota_przychodu=kwota_przychodu,
        srodowisko="test",
        okres=okres,
        teraz=teraz,
        client=client,
        oczekiwany_sha256=sha256,
    )


def sprawdz_status_zeznania_testowo_edeklaracje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    ref_id: str,
    sciezka_xml: Path,
    *,
    kontekst: Kontekst,
    okres: str | None = None,
    client: httpx.Client | None = None,
) -> WynikWyslania:
    """`edeklaracje status --srodowisko test`: jedno `requestUPO`; UPO
    testowe ląduje obok `sciezka_xml`."""
    return uslugi_edeklaracje.sprawdz_status_zeznania(
        conn,
        ref_id,
        sciezka_xml,
        kontekst=kontekst,
        srodowisko="test",
        okres=okres,
        client=client,
    )


def wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_xml: Path,
    *,
    kontekst: Kontekst,
    okres: str | None = None,
    teraz: datetime | None = None,
    client: httpx.Client | None = None,
    sha256: str | None = None,
) -> WynikWyslania:
    """Rodzaj kolejki `edeklaracje_wyslij_test_z_konfiguracji` (strona,
    zadanie niesie tylko plik i okres, a
    kwotę autoryzującą worker bierze z `[jpk] kwota_przychodu_{rok}` (to samo
    źródło co JPK), z rokiem `rok_kwoty_autoryzujacej(rok składania)`. Kwota
    nie trafia więc ani do wiersza kolejki, ani do dziennika. Brak klucza to
    `KonfiguracjaError` z jego nazwą, przed jakimkolwiek zapisem.

    `teraz` to chwila składania: z niej liczy się rok kwoty i ta sama chwila
    idzie do usługi, więc rok klucza i rok w danych autoryzujących nie mogą
    się rozjechać na przełomie roku. Bez niej zegar systemowy (worker).

    `sha256` (strona „Plik XML PIT-36L”) to skrót pliku z wydruku, który
    widział właściciel: worker wczytuje plik raz i wysyła te same bajty,
    których skrót porównał, więc plik nadpisany po zleceniu nie wyjdzie."""
    teraz = teraz or datetime.now()
    rok_kwoty = rok_kwoty_autoryzujacej(teraz.year)
    return wyslij_zeznanie_testowo_edeklaracje(
        cfg,
        conn,
        sciezka_xml,
        kontekst=kontekst,
        kwota_przychodu=cfg.kwota_przychodu_za_rok(rok_kwoty),
        okres=okres,
        teraz=teraz,
        client=client,
        sha256=sha256,
    )


#: Zdanie odmowy przy innym SHA-256 pliku: strona pokazuje je przed
#: kolejką (409), a usługa podnosi je w workerze i w oknie.
PLIK_ZEZNANIA_ZMIENIONY = uslugi_edeklaracje.PLIK_ZEZNANIA_ZMIENIONY

#: Największy plik zeznania przyjmowany ze strony (zeznanie PIT-36L ma
#: kilka kilobajtów; domyślny limit treści strony to 1 MiB).
LIMIT_PLIKU_ZEZNANIA = 512 * 1024

_ZNAKI_ZAKAZANE_W_NAZWIE = re.compile(r'[:<>"|?*\x00-\x1f]')
_NAZWY_ZASTRZEZONE_WINDOWS = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)


def zapisz_plik_zeznania_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    nazwa: str,
    zawartosc: bytes,
    *,
    kontekst: Kontekst,
) -> Path:
    """Strona nie ma `QFileDialog`: przeglądarka oddaje nazwę i bajty pliku
    XML zeznania, a adapter kładzie je w `<biezace>/<rok>/deklaracje/`, tam
    gdzie program trzyma deklaracje, żeby UPO testowe powstało obok. Ten sam
    plik drugi raz to ta sama ścieżka; inna treść pod zajętą nazwą to
    odmowa (plik wygenerowany przez program nie zostanie nadpisany). Nazwa
    to sama nazwa pliku `.xml` bez katalogów; dokument ocenia usługa przy
    wysyłce."""
    czysta = Path(nazwa.replace("\\", "/")).name
    if not czysta.lower().endswith(".xml") or "-UPO-" in czysta or czysta.startswith("."):
        raise ValueError(f"Plik zeznania „{czysta}”: wymagany plik .xml zeznania (nie UPO).")
    # Windows: `:` otwiera strumień NTFS (`a.xml:x.xml`), a CON, NUL, COM1…
    # to urządzenia, także z rozszerzeniem. Odmowa na każdym systemie, żeby
    # nazwa przyjęta na serwerze nie zepsuła się po przeniesieniu na laptop.
    if _ZNAKI_ZAKAZANE_W_NAZWIE.search(czysta) or czysta.split(".")[0].rstrip().upper() in _NAZWY_ZASTRZEZONE_WINDOWS:
        raise ValueError(
            f"Plik zeznania „{czysta}”: nazwa zawiera znak niedozwolony w nazwie pliku "
            "(: < > \" | ? *) albo jest nazwą zastrzeżoną Windows (CON, PRN, AUX, NUL, COM1-9, LPT1-9)."
        )
    if not zawartosc.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        raise ValueError(f"Plik zeznania „{czysta}” nie wygląda na plik XML.")
    if len(zawartosc) > LIMIT_PLIKU_ZEZNANIA:
        raise ValueError(f"Plik zeznania „{czysta}” jest większy niż {LIMIT_PLIKU_ZEZNANIA} bajtów.")
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    sciezka = katalog / czysta
    if sciezka.exists():
        if sciezka.read_bytes() != zawartosc:
            raise ValueError(
                f"W katalogu deklaracji {rok} jest już inny plik „{czysta}”. Zmień nazwę pliku albo "
                "wybierz istniejący z listy."
            )
        return sciezka
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(zawartosc)
    return sciezka


def pliki_zeznan_edeklaracji(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> list[PlikZeznaniaEDeklaracji]:
    """Pliki XML w `<biezace>/<rok>/deklaracje` (tam zapisuje je program)
    bez samych UPO, z UPO testowym obok, jeśli już jest (najnowsze, gdy
    plik wysyłano kilka razy: numer referencyjny jest w nazwie UPO). Nazwę
    UPO układa `uslugi.edeklaracje.sciezka_upo`; tu szuka się jej wzorca
    z numerem zamiast zakładać jedną nazwę. Lista wyboru strony:
    przeglądarka nie poda ścieżki z dysku serwera, więc wybiera plik po
    nazwie z tej listy."""
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    if not katalog.is_dir():
        return []
    wynik = []
    for sciezka in sorted(katalog.glob("*.xml")):
        if "-UPO-" in sciezka.stem:
            continue
        przedrostek = uslugi_edeklaracje.sciezka_upo(sciezka, "test", "0").name.removesuffix("0.xml")
        upo = sorted(katalog.glob(glob_escape(przedrostek) + "*.xml"), key=lambda p: p.stat().st_mtime)
        wynik.append(
            PlikZeznaniaEDeklaracji(nazwa=sciezka.name, sciezka=sciezka, sciezka_upo=upo[-1] if upo else None)
        )
    return wynik


# --- Centrum systemu: Backup ---


def pobierz_stan_kopii(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> StanKopii:
    # `uslugi_backup.stan_kopii` (przez `lista_zrzutow` ->
    # `core_backup.katalog_zrzutow_lokalny`) rzuca opisaną
    # `BackupError` z kodem `backup.konfiguracja`, gdy `[backup]` nie istnieje
    # w config.toml — adapter jej NIE tłumaczy, tylko przepuszcza:
    # `gui.screens.centrum_backup._blad` rozpoznaje ten typ po `isinstance`
    # i pokazuje stan „brak konfiguracji" zamiast okna błędu. Wcześniejsza
    # wersja tego adaptera łapała gołego `KeyError` i ubierała go we
    # własny, gui-lokalny wyjątek (`BrakSekcjiBackupError`) — zbędne od
    # kiedy nazwana odmowa domenowa powstaje u źródła, w `core/backup.py`.
    return uslugi_backup.stan_kopii(cfg, conn)


def ponow_zalegle_pliki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    # Przycisk „Zapisz zaległe pliki” w oknie i na stronie: ta sama usługa co `plik ponow`.
    # Zwraca ścieżki zapisanych plików i komunikaty tych, które znów nie wyszły na dysk.
    zapisane, bledy = uslugi_eksport.ponow_oczekujace_plikow(conn)
    return tuple(str(sciezka) for sciezka in zapisane), tuple(str(blad) for blad in bledy)


def zrob_kopie_zapasowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[ZrzutLokalny, tuple[str, ...]]:
    # Dwa wywołania zamiast jednego, ale dalej zero decyzji: drugie tylko
    # ODCZYTUJE wiersz `backup_retencja`, który to samo polecenie przed
    # chwilą zapisało. Retencja siedzi w `zrob_kopie`, więc ten przycisk
    # KASUJE pliki — konsola wypisywała co zniknęło, okno milczało
    # `_wynik_gotowy` biegnie już w wątku GUI,
    # bez `conn`, więc odczyt musi się odbyć tutaj.
    #
    # Lista idzie z DZIENNIKA, nie z wartości zwróconej przez
    # `zastosuj_retencje`: na ekran ma trafić dokładnie to źródło, które
    # jest dowodem (reguła 3) — patrz `uslugi.backup.usuniete_przez_retencje`.
    zrzut = uslugi_backup.zrob_kopie(cfg, conn, kontekst=kontekst)
    usuniete = uslugi_backup.usuniete_przez_retencje(conn, kontekst.command_id)
    return zrzut, tuple(usuniete)


def sprawdz_integralnosc_bazy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> str:
    return uslugi_backup.sprawdz_integralnosc(cfg, conn, kontekst=kontekst)


def testuj_odtworzenie_kopii(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    katalog_probny: Path | None = None,
    *,
    kontekst: Kontekst,
) -> WynikProbnegoOdtworzenia:
    return uslugi_backup.testuj_odtworzenie(cfg, conn, katalog_probny, kontekst=kontekst)


def wyslij_kopie_do_celow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zrzut: Path,
    *,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    return uslugi_backup.wyslij(cfg, conn, zrzut, kontekst=kontekst)


def wyslij_pliki_do_celow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[str, ...]:
    """Kopia plików do aktywnych celów — ta
    sama usługa co `eliczydlo backup pliki`."""
    return uslugi_backup.wyslij_pliki(cfg, conn, kontekst=kontekst)


def powod_wysylki_plikow(cfg: Konfiguracja) -> str:
    """Powód odmowy wysyłki plików widoczny z configu (strona go pokazuje zamiast
    formularza); pusty napis, gdy wysyłka może ruszyć."""
    return uslugi_backup.powod_wysylki_plikow(cfg)


def powod_wysylki_do_celow(cfg: Konfiguracja) -> str:
    """Powód odmowy wysyłki zrzutu bazy widoczny z configu (strona go pokazuje zamiast
    formularza); pusty napis, gdy wysyłka może ruszyć."""
    return uslugi_backup.powod_wysylki_do_celow(cfg)


def sprawdz_aktualizacje_programu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wersja_okna: str = __version__,
) -> WynikSprawdzenia:
    """`aktualizacja sprawdz` i przycisk okna i strony: jedno zapytanie do
    GitHub Releases o nowa wersje, z wpisem w dzienniku.

    `wersja_okna` to wersja, którą porównuje okno w trybie zdalnym. Zlecenie wykonuje
    serwer, więc bez tego argumentu porównano by wersję serwera, a nie okna."""
    return uslugi_aktualizacje.sprawdz_i_odnotuj(cfg, conn, kontekst=kontekst, lokalna=wersja_okna)


def zrob_kopie_przed_aktualizacja(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wersja_docelowa: str,
    *,
    kontekst: Kontekst,
) -> ZrzutLokalny:
    """`aktualizacja kopia` i przycisk okna: zrzut bazy z wpisem
    `aktualizacja_kopia` przed instalacją nowej wersji."""
    return uslugi_aktualizacje.kopia_przed_aktualizacja(
        cfg, conn, kontekst=kontekst, wersja_docelowa=wersja_docelowa
    )


# --- Centrum systemu: Diagnostyka ---


def pobierz_diagnostyke(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> StanSystemu:
    """`teraz` liczone TU, nie w ekranie — `gui/**` nie liczy niczego samo
; `datetime.now` nie jest wyjątkiem od tej zasady
    tylko dlatego, że nie jest kwotą, ale adapter jest miejscem, gdzie
    ten zegar ma mieszkać, tak samo jak `eksportuj_ksiege` buduje ścieżkę
    pliku, a nie robi tego ekran."""
    return uslugi_diagnostyka.stan_systemu(cfg, conn, teraz=datetime.now(UTC))


# --- Centrum systemu: Podmioty ---


def pobierz_opis_srodowiska(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> OpisSrodowiska:
    return uslugi_podmiot.opis_srodowiska(cfg, conn)


# --- Centrum systemu: Ustawienia firmy ---


def pobierz_dane_firmy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> DaneFirmy:
    """Czyta wyłącznie `config.toml` (nie bazę) — `conn` nieużywany, ale
    obecny w sygnaturze, bo `WatekBazy.wykonaj` woła każde polecenie tym
    samym protokołem (docstring modułu)."""
    return uslugi_ustawienia.dane_firmy(cfg)


def zapisz_ustawienia_firmy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zmiany: tuple[ZmianaUstawienia, ...],
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    oczekiwany_skrot: str,
) -> WynikZapisu:
    """Zapis pól firmy z ekranu, strony i CLI. `oczekiwany_skrot` to `DaneFirmy.skrot_configu` z chwili odczytu:
    gdy plik zmienił się od tej chwili, zapis odmawia."""
    return uslugi_ustawienia.zapisz_dane_firmy(
        cfg,
        conn,
        zmiany,
        kontekst=kontekst,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        oczekiwany_skrot=oczekiwany_skrot,
    )


def zmien_srodowisko_ksef(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    stare: str,
    nowe: str,
    *,
    kontekst: Kontekst,
) -> int:
    """Ekran Ustawienia — ślad przełączenia środowiska KSeF, wołany
    DOPIERO po potwierdzeniu w `dialogi_ksef
    .PotwierdzenieZmianySrodowiskaDialog`. `cfg` nieużywany, obecny w
    sygnaturze z tego samego powodu co `pobierz_dane_firmy` wyżej."""
    return uslugi_ustawienia.zmien_srodowisko_ksef(conn, stare, nowe, kontekst=kontekst)


# --- Zamknięcia: miesiąc i rok ---
#
# Wcześniej `uslugi.kpir.zamknij_miesiac_i_eksportuj` i
# `zamknij_rok_i_eksportuj` były osiągalne WYŁĄCZNIE z `__main__.py`
# (CLI) — nieodwracalne, codzienne operacje, dla których jednoosobowa
# działalność bez terminala nie miała drogi. Adaptery niżej są tą drogą.
# Żaden z nich nie dodaje reguły księgowej: `pobierz_stan_rozliczenia_
# miesiąca` i `pobierz_gotowosc_roku` czytają WYŁĄCZNIE gotowe fakty i
# gotowe komunikaty z bramek, które i tak zawoła operacja mutująca —
# ekran pokazuje je wcześniej, nie liczy ich sam.


def pobierz_stan_rozliczenia_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_rozliczenie.StanRozliczenia:
    """Czysty odczyt — `uslugi.rozliczenie.stan_miesiaca` nie mutuje i nie
    przyjmuje `kontekst`. Zwraca w jednym wywołaniu i listę kontrolną
    siedmiu kroków (`kroki`), i werdykt bramki zamknięcia (`mozna_
    zamknac`/`powod_odmowy_zamkniecia`) — ta sama funkcja, którą wewnątrz
    woła `uslugi.rozliczenie.waliduj_gotowosc_miesiaca`, więc ekran i
    operacja mutująca patrzą na dokładnie ten sam warunek."""
    return uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres)


def oznacz_kontrole_zakonczona(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> None:
    """Ekran Kontrola, krok 3: jedyna mutacja z pięciu ekranów
    procesu „Rozliczenie miesiąca". Odmawia `RozliczenieError` (kod `rozliczenie.kontrola_niegotowa`), gdy
    `stan.kroki[2].problemy` (dokładnie ten sam odczyt, którym ekran
    gestuje przycisk PRZED kliknięciem) jest niepuste — ekran nie
    powtarza tego warunku po swojemu, tylko czyta ten sam `StanRozliczenia`
    co ta funkcja liczy sobie w środku."""
    uslugi_rozliczenie.oznacz_kontrole_zakonczona(cfg, conn, okres, kontekst=kontekst)


# --- Dokumenty ---
#
# `cel_nawigacji="Dokumenty"` w `Problem`-ach kroku 1
# (`uslugi.rozliczenie._problemy_dokumenty`) zakładał ekran o tej
# nazwie, zanim istniał — te sześć adapterów jest tą drogą. Żaden nie
# dopisuje własnego zapytania SQL: każdy jest cienkim opakowaniem
# funkcji `uslugi.dokumenty`, która i tak by je wykonała.


def pobierz_dokumenty_lezace(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[Dokument]:
    """Dokumenty zarejestrowane, nigdzie niezaksięgowane — CAŁY rejestr,
    bez filtra okresu. `uslugi.dokumenty.lezace_bez_ksiegowania` sama nie
    przyjmuje okresu (dokument bez daty należy do każdego, `_problemy_
    dokumenty` filtruje go po swojemu dla bramki jednego miesiąca) —
    filtrowanie go tutaj po dacie powtórzyłoby tę samą regułę drugi raz w
    GUI, więc panel „Leżące" jest świadomie ekranem-rejestrem, nie
    ekranem-jednego-miesiąca, tak jak ekran „Dokumenty" w nawigacji."""
    return uslugi_dokumenty.lezace_bez_ksiegowania(conn)


def pobierz_nierozstrzygniete_duplikaty_okresu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> list[tuple[Dokument, Dokument]]:
    """Pary-kandydatki na duplikat TEGO okresu, którym właściciel jeszcze
    NIE nadał werdyktu — `uslugi.dokumenty.nierozstrzygniete_duplikaty_
    okresu`, NIE `mozliwe_duplikaty_okresu`.

    To rozróżnienie ma znaczenie: `nierozstrzygniete_duplikaty_okresu`
    odfiltrowuje pary już rozstrzygnięte (w obie strony), więc para,
    którą ten ekran przed chwilą oznaczył (`oznacz_dokument_duplikatem`/
    `oznacz_dokumenty_rozne`), znika z listy po odświeżeniu — panel
    pokazuje efekt kliknięcia. Gdyby ten adapter czytał `mozliwe_
    duplikaty_okresu`, para wróciłaby na listę identyczna jak przed
    kliknięciem, mimo zapisanego rozstrzygnięcia w bazie: przycisk
    wyglądałby na martwy. Dokładnie tę pomyłkę ma dziś `uslugi.
    rozliczenie._problemy_duplikatow` (woła `mozliwe_duplikaty_okresu`),
    więc panel „Kontrola kroku 1" na tym ekranie i sekcja „Możliwe
    duplikaty" niżej mogą po rozstrzygnięciu pokazać dwa różne stany dla
    tej samej pary — nie obejście w GUI drugim
    zapytaniem: `stan.kroki[0].problemy` ma zostać jedynym źródłem
    prawdy o bramce, nawet gdy dziś się myli."""
    return uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres=okres)


def porownaj_duplikat_dokumentow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_a_id: int,
    dokument_b_id: int,
    *,
    kontekst: Kontekst,
) -> PorownanieDuplikatu:
    """Czysty odczyt (panel „Porównaj") — `uslugi.dokumenty.
    porownaj_duplikat` sama nie przyjmuje `Kontekst`u, ale adapter go
    mimo to deklaruje: tak woła go `KontekstPowloki.wyslij`, niezależnie
    od tego, czy funkcja pod spodem coś z nim robi (ten sam wzorzec co
    `pobierz_stan_rozliczenia_miesiaca`)."""
    return uslugi_dokumenty.porownaj_duplikat(conn, dokument_a_id, dokument_b_id)


def oznacz_dokument_duplikatem(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_id: int,
    duplikat_z_id: int,
    *,
    kontekst: Kontekst,
) -> None:
    uslugi_dokumenty.oznacz_duplikat(conn, dokument_id, duplikat_z_id, kontekst=kontekst)


def oznacz_dokumenty_rozne(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_id: int,
    porownany_z_id: int,
    *,
    kontekst: Kontekst,
) -> None:
    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, dokument_id, porownany_z_id, kontekst=kontekst
    )


def ustaw_date_dokumentu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_id: int,
    data_dokumentu: str,
    *,
    kontekst: Kontekst,
) -> None:
    uslugi_dokumenty.ustaw_date(
        cfg, conn, dokument_id, data_dokumentu=data_dokumentu, kontekst=kontekst
    )


def pobierz_encje_do_powiazania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj_dokumentu: str,
    encja_typ: str,
    kontekst: Kontekst,
) -> uslugi_dokumenty.ListaEncjiDoPowiazania:
    """Lista encji do wyboru w oknie „Powiąż..." (odczyt, nic nie zapisuje). Pusta, gdy typ encji nie pasuje do
    rodzaju dokumentu. Wynik niesie typ i rodzaj zapytania oraz informację o ucięciu do 500 pozycji. Wybór i zapis
    robi `powiaz_dokument_z_encja`, a okno nie zgaduje id z listy."""
    return uslugi_dokumenty.encje_do_powiazania(conn, rodzaj_dokumentu=rodzaj_dokumentu, encja_typ=encja_typ)


def pobierz_encje_dla_dokumentu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_id: int,
    *,
    encja_typ: str,
    kontekst: Kontekst,
) -> uslugi_dokumenty.ListaEncjiDoPowiazania:
    """Lista encji do wyboru dla dokumentu podanego po id (strona: `GET /dokumenty/encje`). Ta sama odpowiedź co
    `pobierz_encje_do_powiazania`, z rodzajem dokumentu czytanym z rejestru. Odczyt, nic nie zapisuje."""
    return uslugi_dokumenty.encje_dla_dokumentu(conn, dokument_id, encja_typ=encja_typ)


def pobierz_dokumenty_powiazane(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_dokumenty.DokumentPowiazany, ...]:
    """Wszystkie dokumenty już powiązane z encją, do listy „Powiązane” w oknie (odwiązanie przyciskiem). Odczyt."""
    return uslugi_dokumenty.powiazane(conn)


def powiaz_dokument_z_encja(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_id: int,
    *,
    encja_typ: str,
    encja_id: int,
    kontekst: Kontekst,
) -> None:
    """Zamyka: akcja „Powiąż…" dla dokumentu, który MA
    już datę, ale wciąż nie jest zaksięgowany (`encja_typ IS NULL`) —
    stan `dokument_niepowiazany`, różny od `dokument_bez_daty` obok
    (`ustaw_date_dokumentu` wyżej — TA funkcja nigdy nie zdejmuje TEJ
    blokady, tylko przenosi dokument do innego miesiąca, patrz komentarz
    `uslugi.rozliczenie._problemy_dokumenty`, sekcja „Dwa kody, nie
    jeden"). Cienki wrapper na `uslugi.dokumenty.powiaz_z_encja` —
    `ValueError` dokumentu nieistniejącego przechodzi przez ten adapter
    BEZ ZMIAN, złapane dopiero istniejącym `router_bledow`/`_blad`, tak
    jak każdy inny błąd domenowy na tym ekranie (ten sam wzorzec co 
    dla `zatwierdz_dopasowanie`/`oznacz_bez_dopasowania`).

    `encja_typ` — jedna z czterech wartości dopuszczonych przez CHECK
    migracji 0026 (`'faktura_sprzedazy'|'faktura_zakupu'|'wyciag_bankowy'
    |'srodek_trwaly'`); `'srodek_trwaly'` jest tu SZCZEGÓLNIE ważna — to
    ona domyka jedynego dotąd czytelnika bez pisarza w programie
    (`kpir.srodki_trwale.szczegoly_srodka`, pole `dokumenty_powiazane`,
    czyta `dokumenty.model.po_encji(encja_typ="srodek_trwaly", ...)`,
    które bez tego adaptera nigdy nie miało skąd dostać wiersza)."""
    uslugi_dokumenty.powiaz_z_encja(
        conn, dokument_id, encja_typ=encja_typ, encja_id=encja_id, kontekst=kontekst
    )


def odwiaz_dokument_z_encja(
    cfg: Konfiguracja, conn: sqlite3.Connection, dokument_id: int, *, kontekst: Kontekst
) -> None:
    """Zdejmuje błędne powiązanie dokumentu (`dokumenty odwiaz`, przycisk w oknie, POST na stronie). Odmowa, gdy
    zapis w księgach jest oparty na tym dokumencie, zanim cokolwiek zmieni."""
    uslugi_dokumenty.odwiaz(cfg, conn, dokument_id, kontekst=kontekst)


# --- Bank ---
#
# `cel_nawigacji="Bank"` w `Problem`-ach kroku 2 (`uslugi.rozliczenie.
# _problemy_bank`) zakładał ekran o tej nazwie — tak jak „Dokumenty"
# wyżej. Do `bank.dopasowanie` nie miało ŻADNEJ funkcji do ręcznego
# rozstrzygnięcia jednej niepewnej pozycji (`WierszDoPrzejrzenia`) — ani
# CLI, ani ekran nie miały tu nic do zawołania (zgłoszone jako,
# zamiast obejścia w GUI — dokładnie ten sam wzorzec, którym dla
# dokumentów doczekał się własnego rozwiązania w). Od warstwa
# usług ma `zatwierdz_dopasowanie`/`oznacz_bez_dopasowania` — adaptery
# obu funkcji stoją niżej, obok `dopasuj_wyciag_i_eksportuj`.


def pobierz_nierozliczone_pozycje_wyciagu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> tuple[PozycjaNierozliczona, ...]:
    """Czysty odczyt — `uslugi.bank.nierozliczone_pozycje` deleguje do
    `bank.dopasowanie.pozycje_nierozliczone`, tego samego SELECT-a, z
    którego korzysta `dopasuj_wszystkie`, ale bez zapisu."""
    return uslugi_bank.nierozliczone_pozycje(conn, okres)


def pobierz_zaplaty_bez_daty_zlecenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[ZaplataBezDatyZlecenia, ...]:
    """Czysty odczyt zapłat za faktury zakupu bez daty zlecenia przelewu (`uslugi.bank.zaplaty_bez_daty_zlecenia`).
    Okno, strona i `bank bez-daty-zlecenia` pokazują tę samą listę; datę ustawia `ustaw_date_zlecenia`."""
    return uslugi_bank.zaplaty_bez_daty_zlecenia(conn)


def dopasuj_wyciag_i_eksportuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> WynikDopasowania:
    """Jedyna mutacja kroku 2 — GUI-odpowiednik `python -m eliczydlo bank
    dopasuj`. Bez `okres`: `bank.dopasowanie.dopasuj_wszystkie` dopasowuje
    przez CAŁĄ bazę, nie tylko wybrany miesiąc (ten sam zakres co CLI)."""
    return uslugi_bank.dopasuj_i_eksportuj(cfg, conn, kontekst=kontekst)


def zatwierdz_dopasowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    faktura_id: int,
    typ: str,
    kontekst: Kontekst,
    kurs_platnosci: str | None = None,
    zaplata_mpp: bool | None = None,
    kwota_waluty: str | None = None,
    data_zlecenia: str | None = None,
    zgoda_na_nadplate: bool = False,
    potwierdz_srodek_trwaly: bool = False,
) -> WynikRozstrzygniecia:
    """Druga mutacja kroku: rozstrzyga JEDNĄ
    niepewną pozycję (`WierszDoPrzejrzenia`) do KONKRETNEGO kandydata
    wskazanego przez właściciela — `typ` musi być `'sprzedaz'` albo
    `'zakup'`, jak `Kandydat.typ`. Cienki wrapper na
    `uslugi.bank.zatwierdz_dopasowanie` — GUI-odpowiednik `bank
    rozstrzygnij --pozycja ... --faktura-sprzedaz/-zakup ...`.

    Odmowy `bank.pozycja_juz_rozstrzygnieta`/`bank.nieznana_pozycja_wyciagu`
    (`eliczydlo.bledy`) przechodzą przez ten wrapper BEZ
    ZMIAN — ekran łapie je przez zwykły mechanizm `router_bledow`/
    `_blad`, tak jak każdy inny błąd domenowy (`pokaz_blad_domenowy`).
    Pierwsza pozycja rozstrzygnięta w dwóch oknach naraz jest sytuacją
    normalną, nie awarią programu — nic tu nie ma jej łapać wcześniej."""
    return uslugi_bank.zatwierdz_dopasowanie(
        cfg,
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ=typ,
        kontekst=kontekst,
        kurs_platnosci=None if kurs_platnosci is None else parsuj_kwote(kurs_platnosci),
        zaplata_mpp=zaplata_mpp,
        kwota_waluty=None if kwota_waluty is None else parsuj_kwote(kwota_waluty),
        data_zlecenia=None if data_zlecenia is None else _data_zlecenia(data_zlecenia),
        zgoda_na_nadplate=zgoda_na_nadplate,
        potwierdz_srodek_trwaly=potwierdz_srodek_trwaly,
    )


def rozstrzygniecie_wymaga_kursu_nbp(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, typ: str, faktura_id: int, kontekst: Kontekst
) -> bool:
    """Czy `zatwierdz_dopasowanie` z tym typem i fakturą pobierze kurs NBP. Strona tak zleca zapis workerowi
    (rodzaj `bank_rozstrzygnij`), a okno i CLI wołają `zatwierdz_dopasowanie` wprost. Czysty odczyt."""
    del kontekst
    return uslugi_bank.rozstrzygniecie_wymaga_kursu_nbp(cfg, conn, pozycja_id, typ=typ, faktura_id=faktura_id)


def _data_zlecenia(tekst: str) -> date:
    """Data zlecenia przelewu z pola formularza albo okna: RRRR-MM-DD. Zapis spoza tego wzorca to odmowa,
    a nie zgadywanie daty."""
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError:
        raise BankError("Data zlecenia przelewu ma postać RRRR-MM-DD.", kod="bank.data_zlecenia_zle") from None


def ustaw_date_zlecenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, data_zlecenia: str, kontekst: Kontekst
) -> WynikRozstrzygniecia:
    """Data zlecenia przelewu przy zapłacie już dopasowanej do faktury zakupu (np. z dopasowania automatycznego,
    które jej nie ustawia). Okno, strona i `bank zlecenie` wołają tę samą usługę; data w postaci
    RRRR-MM-DD przechodzi przez `_data_zlecenia`, bez zgadywania."""
    return uslugi_bank.ustaw_date_zlecenia(
        cfg, conn, pozycja_id, data_zlecenia=_data_zlecenia(data_zlecenia), kontekst=kontekst
    )


def ustaw_znacznik_mpp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    zaplata_mpp: bool,
    kontekst: Kontekst,
    faktura_id: int | None = None,
) -> WynikRozstrzygniecia:
    """Znacznik MPP przy zapłacie już dopasowanej do faktury zakupu (np. z dopasowania automatycznego, które go nie
    ustawia). Okno, strona i `bank mpp` wołają tę samą usługę `uslugi.bank.ustaw_znacznik_mpp`; odpowiedź
    `zaplata_mpp` przechodzi bez zgadywania, a opis z /VAT/ odmawia odpowiedzi „nie”. Przy zapłacie rozdzielonej na
    faktury `faktura_id` wskazuje przydział."""
    return uslugi_bank.ustaw_znacznik_mpp(
        cfg, conn, pozycja_id, zaplata_mpp=zaplata_mpp, kontekst=kontekst, faktura_id=faktura_id
    )


def pobierz_pary_bez_roznicy_kursowej(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[ParaBezRoznicyKursowej, ...]:
    """Czysty odczyt par z automatu w walucie obcej bez różnicy kursowej: okno, strona i `bank roznica-kursowa pary`
    czytają tę samą listę (`uslugi.bank.pary_bez_roznicy_kursowej`). Wątek bazy przekazuje `kontekst` każdemu poleceniu."""
    del kontekst
    return uslugi_bank.pary_bez_roznicy_kursowej(cfg, conn)


def pobierz_zaplaty_bez_znacznika_mpp(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[ZaplataBezZnacznikaMpp, ...]:
    """Czysty odczyt zapłat za faktury zakupu bez znacznika MPP (`uslugi.bank.zaplaty_bez_znacznika_mpp`). Okno, strona
    i `bank bez-znacznika-mpp` czytają tę samą listę; wątek bazy przekazuje `kontekst` każdemu poleceniu."""
    del cfg, kontekst
    return uslugi_bank.zaplaty_bez_znacznika_mpp(conn)


def uzupelnienie_wymaga_kursu_nbp(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> bool:
    """Czy `uzupelnij_roznice_kursowa` dla tej pozycji pobierze kurs NBP. Strona zleca wtedy rodzajem
    `bank_roznica_uzupelnij`. Czysty odczyt."""
    del kontekst
    return uslugi_bank.uzupelnienie_wymaga_kursu_nbp(cfg, conn, pozycja_id)


def uzupelnij_roznice_kursowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    kurs_platnosci: str | None = None,
    kwota_waluty: str | None = None,
    kontekst: Kontekst,
    potwierdz_srodek_trwaly: bool = False,
) -> WynikRozstrzygniecia:
    """Księguje różnicę kursową dla pary z automatu bez wpisu: CLI `bank roznica-kursowa uzupelnij`, okno i
    strona wołają tę samą usługę `uslugi.bank.uzupelnij_roznice_kursowa`. Kurs i kwota w walucie przechodzą przez
    `parsuj_kwote`, bez zgadywania."""
    return uslugi_bank.uzupelnij_roznice_kursowa(
        cfg,
        conn,
        pozycja_id,
        kurs_platnosci=None if kurs_platnosci is None else parsuj_kwote(kurs_platnosci),
        kwota_waluty=None if kwota_waluty is None else parsuj_kwote(kwota_waluty),
        kontekst=kontekst,
        potwierdz_srodek_trwaly=potwierdz_srodek_trwaly,
    )


def wiersze_roznic_do_poprawy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszDoPoprawy, ...]:
    """Czytane przez okno, stronę i `bank roznica-kursowa lista`: ta sama lista wierszy. Wątek bazy
    przekazuje `kontekst` każdemu poleceniu, więc sygnatura go przyjmuje; `cfg` i `kontekst` są tu nieużywane."""
    del cfg, kontekst
    return uslugi_bank.wiersze_roznic_do_poprawy(conn)


def popraw_kwote_roznicy(
    cfg: Konfiguracja, conn: sqlite3.Connection, roznica_id: int, *, kwota_waluty: str, kontekst: Kontekst
) -> uslugi_bank.WynikPoprawyRoznicy:
    """Poprawia kwotę w walucie faktury wiersza różnicy kursowej: CLI `bank roznica-kursowa popraw`,
    okno i strona wołają tę samą usługę `uslugi.bank.popraw_kwote_roznicy`."""
    return uslugi_bank.popraw_kwote_roznicy(cfg, conn, roznica_id, parsuj_kwote(kwota_waluty), kontekst=kontekst)


def rozdziel_zaplate_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    przydzialy: list[tuple[int, str]],
    kontekst: Kontekst,
    zaplata_mpp: bool | None = None,
    zgoda_na_nadplate: bool = False,
) -> WynikRozstrzygniecia:
    """Rozdział wydatku z wyciągu na kilka faktur zakupu w złotych (`bank rozdziel-zakupu`, okno i strona). Kwoty idą
    jako tekst, jak w `zatwierdz_dopasowanie`. `zaplata_mpp` to odpowiedź na przelew (`None` = brak odpowiedzi, bez
    wartości domyślnej). Cienki wrapper na `uslugi.bank.rozdziel_zaplate_zakupu`: zwraca pliki eksportu i ostrzeżenia."""
    return uslugi_bank.rozdziel_zaplate_zakupu(
        cfg,
        conn,
        pozycja_id,
        przydzialy=[(faktura_id, parsuj_kwote(kwota)) for faktura_id, kwota in przydzialy],
        kontekst=kontekst,
        zaplata_mpp=zaplata_mpp,
        zgoda_na_nadplate=zgoda_na_nadplate,
    )


def cofnij_rozdzial_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> WynikRozstrzygniecia:
    """Cofnięcie rozdziału wydatku na faktury zakupu (`bank cofnij-rozdzial-zakupu`, okno i strona). Cienki wrapper
    na `uslugi.bank.cofnij_rozdzial_zakupu`."""
    return uslugi_bank.cofnij_rozdzial_zakupu(cfg, conn, pozycja_id, kontekst=kontekst)


def oznacz_bez_dopasowania(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> None:
    """Trzecia z trzech odpowiedzi rozstrzygnięcia,
    RÓWNOPRAWNA z `zatwierdz_dopasowanie` wyżej — „brak dopasowania" jest
    .bank
    .oznacz_bez_dopasowania`: bez tego zapisu pozycja wracałaby do
    przejrzenia w nieskończoność). `cfg` nieużywane (sygnatura
    jednolita z resztą wątku roboczego, jak `dezaktywuj_rachunek` obok).

    NIE regeneruje `wyciagi-{rok}.csv` — żadna eksportowana kolumna się
    nie zmienia (zapis idzie do `wyciag_pozycja_bez_dopasowania`, nie do
    `wyciag_pozycja`), więc — inaczej niż `zatwierdz_dopasowanie` — nie
    ma czego zwrócić wołającemu."""
    uslugi_bank.oznacz_bez_dopasowania(conn, pozycja_id, kontekst=kontekst)


def cofnij_brak_dopasowania(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> None:
    """Cofnięcie rozstrzygnięcia „brak dopasowania”: pozycja wyciągu wraca do przejrzenia. Ta sama usługa co
    `bank cofnij-brak`, okno i strona (`uslugi.bank.cofnij_brak_dopasowania`). `cfg` nieużywane (sygnatura jak przy
    `oznacz_bez_dopasowania`). Nie regeneruje `wyciagi-{rok}.csv`, bo eksport nie zmienia się."""
    del cfg
    uslugi_bank.cofnij_brak_dopasowania(conn, pozycja_id, kontekst=kontekst)


def cofnij_przypisanie(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> WynikRozstrzygniecia:
    """Cofnięcie przypisania pozycji wyciągu do faktury (`bank cofnij-przypisanie`, okno i strona). Cienki wrapper
    na `uslugi.bank.cofnij_przypisanie`; zwraca pliki eksportu po cofnięciu i ostrzeżenia, gdy plik się nie zapisał."""
    return uslugi_bank.cofnij_przypisanie(cfg, conn, pozycja_id, kontekst=kontekst)


def rozdziel_wplate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    przydzialy: list[tuple[int, str]],
    kontekst: Kontekst,
    zgoda_na_nadplate: bool = False,
) -> WynikRozstrzygniecia:
    """Rozdział wpłaty z wyciągu na kilka faktur sprzedaży w złotych (`bank rozdziel`, okno i strona). Kwoty idą
    jako tekst, jak w `zatwierdz_dopasowanie`. Cienki wrapper na `uslugi.bank.rozdziel_wplate`."""
    return uslugi_bank.rozdziel_wplate(
        cfg,
        conn,
        pozycja_id,
        przydzialy=[(faktura_id, parsuj_kwote(kwota)) for faktura_id, kwota in przydzialy],
        kontekst=kontekst,
        zgoda_na_nadplate=zgoda_na_nadplate,
    )


def domknij_rozrachunki_z_wyciagu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    od: date | None = None,
    do: date | None = None,
) -> WynikDomkniecia:
    """Ta sama funkcja usługowa, którą woła `ksiegi rozrachunki domknij`
    w wierszu poleceń (reguła 4) — zamienia dopasowania bankowe na
    dekrety wpłat i rozliczenia rozrachunków (`uslugi.ksiegi_dokumenty
    .domknij_rozrachunki_z_wyciagu`, tor ksiąg handlowych,
    `od`/`do` NIE są objęte — to filtr zakresu dat,
    nie decyzja podatkowa; brak granicy znaczy „cały wyciąg", tak samo
    jak w usłudze pod spodem."""
    return uslugi_ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst, od=od, do=do
    )


def rozrachunki_lista(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    na_dzien: date | None = None,
    nip: str | None = None,
    rodzaj: Literal["naleznosc", "zobowiazanie"] | None = None,
    konto_syntetyczne: str | None = None,
    tylko_otwarte: bool = False,
) -> list[uslugi_ksiegi.Rozrachunek]:
    """Rozrachunki ksiąg handlowych: `ksiegi rozrachunki lista`, okno i strona.
    Czysty odczyt."""
    return uslugi_ksiegi.rozrachunki(
        conn,
        na_dzien=na_dzien,
        nip=nip,
        rodzaj=rodzaj,
        konto_syntetyczne=konto_syntetyczne,
        tylko_otwarte=tylko_otwarte,
    )


def rozliczenia_rozrachunku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rozrachunek_id: int,
    *,
    kontekst: Kontekst,
) -> list[uslugi_ksiegi.Rozliczenie]:
    """Rozliczenia jednego rozrachunku: wskazują id, które podaje `cofnij`.
    Czysty odczyt."""
    return uslugi_ksiegi.rozliczenia_rozrachunku(conn, rozrachunek_id)


def wiekowanie_rozrachunkow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    na_dzien: date,
    rodzaj: Literal["naleznosc", "zobowiazanie"],
    konto_syntetyczne: str | None = None,
) -> uslugi_ksiegi.Wiekowanie:
    """Wiekowanie otwartych rozrachunków: `ksiegi rozrachunki wiekowanie`, okno i strona.
    Czysty odczyt."""
    return uslugi_ksiegi.wiekowanie(
        conn, na_dzien=na_dzien, rodzaj=rodzaj, konto_syntetyczne=konto_syntetyczne
    )


def rozlicz_rozrachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rozrachunek_id: int | str,
    zapis_id: int | str,
    kwota: str | None = None,
    wyciag_pozycja_id: int | None = None,
) -> int:
    """Ręczne rozliczenie rozrachunku zapisem wpłaty, kompensaty albo gotówki (`ksiegi rozrachunki rozlicz`,
    okno Bank i dziennika, strona). Numery z formularza przychodzą napisami; napis, który nie jest liczbą, to
    odmowa. `kwota` pusta albo `None` znaczy „ile się da”: mniejszą z reszty rozrachunku i reszty zapisu, jak
    w usłudze. Zwraca id rozliczenia."""
    return uslugi_ksiegi.rozlicz_rozrachunek(
        conn,
        kontekst=kontekst,
        rozrachunek_id=_liczba_ksiegi(str(rozrachunek_id), "rozrachunek"),
        zapis_id=_liczba_ksiegi(str(zapis_id), "zapis"),
        kwota=None if kwota is None or not kwota.strip() else parsuj_kwote(kwota),
        wyciag_pozycja_id=wyciag_pozycja_id,
    )


def cofnij_rozliczenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rozliczenie_id: int | str,
) -> None:
    """Cofnięcie powiązania rozliczenia (`ksiegi rozrachunki cofnij`, okno Bank i dziennika, strona). Numer z
    formularza przychodzi napisem. Nie rusza zapisów, tylko usuwa wskazane powiązanie; rozrachunek znowu jest
    otwarty."""
    uslugi_ksiegi.cofnij_rozliczenie(
        conn, kontekst=kontekst, rozliczenie_id=_liczba_ksiegi(str(rozliczenie_id), "rozliczenie")
    )


def ksieguj_ruch_zaliczki_z_wyciagu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    faktura_id: int,
) -> uslugi_ksiegi_dokumenty.RuchZaliczkiZWyciagu:
    """Zwrot nadpłaty zaliczki albo dopłata do niej z pozycji wyciągu (kwota ujemna to zwrot).
    Ta sama usługa co `ksiegi rozrachunki zaliczka-z-wyciagu`, okno i strona."""
    return uslugi_ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id, faktura_id=faktura_id
    )


def importuj_mt940_wyciagu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    plik: Path,
    *,
    kontekst: Kontekst,
) -> uslugi_bank.WynikImportu:
    """Import wyciągu MT940 z pliku na tym komputerze: wiersz poleceń `bank import-mt940`
    i okno pracujące lokalnie. Plik zostaje w miejscu, jak przy CSV z wiersza poleceń.
    Strona i zdalne okno idą przez `importuj_mt940_z_bajtow`, która kopiuje bajty."""
    return uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, plik, kontekst=kontekst)


def importuj_mt940_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nazwa_pliku: str,
    tresc: bytes,
    *,
    kontekst: Kontekst,
) -> uslugi_bank.WynikImportu:
    """Import wyciągu MT940 przysłanego przez stronę albo okno zdalne: bajty, nie ścieżka
    z dysku użytkownika. Ta sama usługa co CLI `bank import-mt940`
    (`uslugi.bank.importuj_mt940_i_eksportuj`).

    Oryginał zostaje w `20_BIEZACE/bank/wyciagi/` (na serwerze to jedyna
    kopia wyciągu, poza telefonem właściciela, a `20_BIEZACE` jest objęte
    kopią zapasową). Nazwa jest oczyszczona (sama nazwa, bez katalogów i
    `..`, zestaw znaków `A-Za-z0-9._-`), zajęta nazwa dostaje sufiks `_2`,
    `_3`, … i istniejący plik nigdy nie jest nadpisany (`open("xb")`).
    `zrodlo_pliku` w bazie to ta sama, końcowa nazwa. Gdy import się nie
    uda (parser odmawia, błąd bazy), kopia jest usuwana: na dysku nie
    zostaje wyciąg, którego nie ma w bazie."""
    sciezka = _zapisz_kopie_wyciagu(cfg, nazwa_pliku, tresc)
    return uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, sciezka, kontekst=kontekst, kopia=True)


def _zapisz_kopie_wyciagu(cfg: Konfiguracja, nazwa_pliku: str, tresc: bytes) -> Path:
    """Oryginał wyciągu z uploadu w `20_BIEZACE/bank/wyciagi/` (MT940 i CSV ze strony).
    Nazwa jest oczyszczona, zajęta nazwa dostaje sufiks `_2`, `_3`, … i istniejący
    plik nigdy nie jest nadpisany (`open("xb")`)."""
    import re

    szczatek = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(nazwa_pliku.replace("\\", "/")).name).strip("._")
    if not szczatek:
        raise ValueError("Nazwa pliku wyciągu jest pusta po oczyszczeniu.")
    rozszerzenie = Path(szczatek).suffix
    rdzen = szczatek[: len(szczatek) - len(rozszerzenie)][:100] or "wyciag"
    katalog = cfg.sciezka("biezace") / "bank" / "wyciagi"
    katalog.mkdir(parents=True, exist_ok=True)
    numer = 1
    while True:
        sciezka = katalog / (f"{rdzen}{rozszerzenie}" if numer == 1 else f"{rdzen}_{numer}{rozszerzenie}")
        try:
            with sciezka.open("xb") as plik:
                plik.write(tresc)
            return sciezka
        except FileExistsError:
            numer += 1


def importuj_csv_wyciagu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    plik: Path,
    *,
    kontekst: Kontekst,
    rachunek_wlasny: str | None = None,
) -> uslugi_bank.WynikImportu:
    """Import wyciągu CSV z pliku na tym komputerze: wiersz poleceń `bank import-csv`
    i okno pracujące lokalnie. Plik zostaje w miejscu, jak przy MT940 z wiersza poleceń.
    Strona i zdalne okno idą przez `importuj_csv_wyciagu_z_bajtow`, która kopiuje bajty."""
    return uslugi_bank.importuj_csv_i_eksportuj(
        cfg, conn, plik, kontekst=kontekst, rachunek_wlasny=rachunek_wlasny
    )


def importuj_csv_wyciagu_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nazwa: str,
    zawartosc: bytes,
    *,
    kontekst: Kontekst,
    rachunek_wlasny: str | None = None,
) -> uslugi_bank.WynikImportu:
    """Wyciąg CSV przysłany przez stronę albo okno zdalne: bajty, nie ścieżka na dysku
    użytkownika. Oryginał zostaje w `20_BIEZACE/bank/wyciagi/` (jak MT940); gdy import
    odmówi, kopia jest usuwana, żeby na dysku nie został wyciąg, którego nie ma w bazie.
    Zwraca ten sam wynik co `importuj_csv_wyciagu`, bo okno zdalne dostaje wynik zastępcy."""
    sciezka = _zapisz_kopie_wyciagu(cfg, nazwa, zawartosc)
    return uslugi_bank.importuj_csv_i_eksportuj(
        cfg, conn, sciezka, kontekst=kontekst, rachunek_wlasny=rachunek_wlasny, kopia=True
    )


def ustaw_walute_rachunku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rachunek_id: int,
    waluta: str,
    *,
    kontekst: Kontekst,
) -> None:
    """Waluta rachunku własnego, który jej nie ma (wyciąg CSV jej nie podaje). Okno, strona
    i `bank rachunek ustaw-walute` wołają tę samą usługę; znaną walutę usługa zmienia tylko przy rachunku bez pozycji i wyciągu."""
    del cfg
    uslugi_bank.ustaw_walute_rachunku(conn, rachunek_id, waluta, kontekst=kontekst)


# --- Kartoteka płacowa: osoby zgłaszane przez płatnika ---
#
# `uslugi.place` jest jedyną drogą zapisu umów i stopy wypadkowej. Adaptery
# nie odmawiają same: odmowa mieszka w usłudze, a lista zwraca PESEL już
# zamaskowany, bo pełny numer nie wraca do okna ani do strony.


def zapisz_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    imie: str,
    nazwisko: str,
    pesel: str,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    dobrowolne_chorobowe: bool,
    oswiadczenie: str | None = None,
    oswiadczenie_data_tekst: str | None = None,
    ppk_rezygnacja_tekst: str | None = None,
    zarzad_inny_platnik: bool | None = None,
    wymiar_etatu: str | None = None,
    pit2_platnikow: int = 1,
    wniosek_31c: bool = False,
    dzielo_na_rzecz_pracodawcy: bool | None = None,
    naleznosc_umowy_tekst: str | None = None,
    naleznosc_nieokreslona: bool = False,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data: str | None = None,
) -> int:
    """„+ Dodaj umowę płatną”: osoba z kartoteki i jej umowa w jednej
    czynności. Odmowy (kod niezgodny z rodzajem, nakładanie się umów, PPK,
    powołanie w jednoosobowej działalności, brak wymiaru etatu przy umowie o pracę) wychodzą jako wyjątki usługi."""
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie=imie,
        nazwisko=nazwisko,
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        wynagradzany=wynagradzany,
        kod_tytulu=kod_tytulu,
        kup=kup,
        pit2=pit2,
        ppk=ppk,
        dobrowolne_chorobowe=dobrowolne_chorobowe,
        oswiadczenie=oswiadczenie,
        oswiadczenie_data_tekst=oswiadczenie_data_tekst,
        ppk_rezygnacja_tekst=ppk_rezygnacja_tekst,
        zarzad_inny_platnik=zarzad_inny_platnik,
        wymiar_etatu=wymiar_etatu,
        pit2_platnikow=pit2_platnikow,
        wniosek_31c=wniosek_31c,
        dzielo_na_rzecz_pracodawcy=dzielo_na_rzecz_pracodawcy,
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
        naleznosc_nieokreslona=naleznosc_nieokreslona,
        zwolnienie_fp=zwolnienie_fp,
        zwolnienie_fp_data=zwolnienie_fp_data,
    )


def skoryguj_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    dobrowolne_chorobowe: bool,
    oswiadczenie: str | None = None,
    oswiadczenie_data_tekst: str | None = None,
    ppk_rezygnacja_tekst: str | None = None,
    zarzad_inny_platnik: bool | None = None,
    wymiar_etatu: str | None = None,
    pit2_platnikow: int,
    wniosek_31c: bool,
    dzielo_na_rzecz_pracodawcy: bool | None = None,
    naleznosc_umowy_tekst: str | None = None,
    naleznosc_nieokreslona: bool = False,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data: str | None = None,
) -> uslugi_place.WynikKorektyUmowy:
    """„Skoryguj umowę”: pola umowy z tymi samymi odmowami co przy zapisie. Odmowa, gdy zmiana dotyka
    okresu rozliczonego w DRA; zmiana zwolnienia z FP i FGŚP takiej odmowy nie ma, a miesiące z DRA wraca w `uwagi`."""
    return uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        wynagradzany=wynagradzany,
        kod_tytulu=kod_tytulu,
        kup=kup,
        pit2=pit2,
        ppk=ppk,
        dobrowolne_chorobowe=dobrowolne_chorobowe,
        oswiadczenie=oswiadczenie,
        oswiadczenie_data_tekst=oswiadczenie_data_tekst,
        ppk_rezygnacja_tekst=ppk_rezygnacja_tekst,
        zarzad_inny_platnik=zarzad_inny_platnik,
        wymiar_etatu=wymiar_etatu,
        pit2_platnikow=pit2_platnikow,
        wniosek_31c=wniosek_31c,
        dzielo_na_rzecz_pracodawcy=dzielo_na_rzecz_pracodawcy,
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
        naleznosc_nieokreslona=naleznosc_nieokreslona,
        zwolnienie_fp=zwolnienie_fp,
        zwolnienie_fp_data=zwolnienie_fp_data,
    )


def zakoncz_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    obowiazuje_do_tekst: str,
) -> None:
    """„Zakończ umowę”: otwarta umowa dostaje datę końca, nic więcej się nie
    zmienia (historia i składki z okresu zostają)."""
    uslugi_place.zakoncz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
    )


def zapisz_stope_wypadkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    stopa_tekst: str,
    podstawa: str,
) -> int:
    """„+ Dodaj stopę wypadkową”: stopa płatnika z okresem i źródłem."""
    return uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        stopa_tekst=stopa_tekst,
        podstawa=podstawa,
    )


def zakoncz_stope_wypadkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    stopa_id: int,
    obowiazuje_do_tekst: str,
) -> None:
    """„Zakończ stopę”: otwarta stopa dostaje datę końca. Odmowa, gdy dotyka okresu w DRA."""
    uslugi_place.zakoncz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        stopa_id=stopa_id,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
    )


def skoryguj_stope_wypadkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    stopa_id: int,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    stopa_tekst: str,
    podstawa: str,
) -> None:
    """„Popraw stopę”: okres, stopa i źródło. Odmowa, gdy dotyka okresu w DRA."""
    uslugi_place.skoryguj_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        stopa_id=stopa_id,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        stopa_tekst=stopa_tekst,
        podstawa=podstawa,
    )


def lista_umow_placowych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[UmowaPlacowa]:
    """Czysty odczyt kartoteki płacowej dla okna i strony (ta sama usługa co CLI)."""
    return uslugi_place.lista_umow_placowych(conn)


def lista_stop_wypadkowych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[StopaWypadkowa]:
    """Stopy wypadkowe płatnika dla strony i zdalnego odczytu: ta sama usługa co stan okna
    i CLI `place stopa-wypadkowa lista`, bez komunikatu o braku stopy."""
    return uslugi_place.stan_stop_wypadkowych(cfg, conn, dzisiaj=date.today()).stopy


def stan_stop_wypadkowych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> uslugi_place.StanStopWypadkowych:
    """Czysty odczyt stóp płatnika, komunikatu o stopie i zakresu stopy dla okna i strony."""
    return uslugi_place.stan_stop_wypadkowych(cfg, conn, dzisiaj=date.today())


def potwierdz_ciaglosc_zgloszenia_iwa(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok_tekst: str
) -> None:
    """„Potwierdź ciągłość zgłoszenia”: człowiek potwierdza art. 31 ust. 7 dla roku ZUS-IWA."""
    uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(cfg, conn, kontekst=kontekst, rok_tekst=rok_tekst)


def zapisz_status_osoby(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel_tekst: str,
    prawo_emerytury_renty: str,
    stopien_tekst: str,
    od_dnia_tekst: str,
) -> None:
    """„Status osoby”: prawo do emerytury lub renty i stopień niepełnosprawności z karty osoby, od pierwszego dnia
    miesiąca `od_dnia_tekst`. Ta sama funkcja w CLI, oknie i na stronie."""
    uslugi_place.zapisz_status_osoby(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=pesel_tekst,
        prawo_emerytury_renty=prawo_emerytury_renty,
        stopien_tekst=stopien_tekst,
        od_dnia_tekst=od_dnia_tekst,
    )


def dane_zgloszenia_osoby_stan(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel_tekst: str,
) -> dict[str, str]:
    """Zapisane dane do zgłoszenia osoby jako teksty do formularza: okno i strona wczytują je przed zmianą."""
    return uslugi_place.dane_zgloszenia_osoby_stan(conn, pesel_tekst=pesel_tekst)


def zapisz_dane_zgloszenia_osoby(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel_tekst: str,
    nazwisko_rodowe: str | None = None,
    obywatelstwo: str | None = None,
    kod_zawodu: str | None = None,
    kod_oddzialu_nfz: str | None = None,
    zameldowanie_kod: str | None = None,
    zameldowanie_miejscowosc: str | None = None,
    zameldowanie_gmina: str | None = None,
    zameldowanie_ulica: str | None = None,
    zameldowanie_dom: str | None = None,
    zameldowanie_lokal: str | None = None,
    zameldowanie_telefon: str | None = None,
    zamieszkanie_kod: str | None = None,
    zamieszkanie_miejscowosc: str | None = None,
    zamieszkanie_gmina: str | None = None,
    zamieszkanie_ulica: str | None = None,
    zamieszkanie_dom: str | None = None,
    zamieszkanie_lokal: str | None = None,
    zamieszkanie_telefon: str | None = None,
    korespondencja_kod: str | None = None,
    korespondencja_miejscowosc: str | None = None,
    korespondencja_ulica: str | None = None,
    korespondencja_dom: str | None = None,
    korespondencja_lokal: str | None = None,
    korespondencja_telefon: str | None = None,
) -> None:
    """„Dane osoby do zgłoszenia”: dane do bloków ZUA i ZZA z karty osoby (blok IV, kody zawodu i NFZ, adresy).
    Pominięte pole zostaje z kartoteki; formularz okna i strony podaje wszystkie pola wczytane z kartoteki."""
    uslugi_place.zapisz_dane_zgloszenia_osoby(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=pesel_tekst,
        nazwisko_rodowe=nazwisko_rodowe,
        obywatelstwo=obywatelstwo,
        kod_zawodu=kod_zawodu,
        kod_oddzialu_nfz=kod_oddzialu_nfz,
        zameldowanie_kod=zameldowanie_kod,
        zameldowanie_miejscowosc=zameldowanie_miejscowosc,
        zameldowanie_gmina=zameldowanie_gmina,
        zameldowanie_ulica=zameldowanie_ulica,
        zameldowanie_dom=zameldowanie_dom,
        zameldowanie_lokal=zameldowanie_lokal,
        zameldowanie_telefon=zameldowanie_telefon,
        zamieszkanie_kod=zamieszkanie_kod,
        zamieszkanie_miejscowosc=zamieszkanie_miejscowosc,
        zamieszkanie_gmina=zamieszkanie_gmina,
        zamieszkanie_ulica=zamieszkanie_ulica,
        zamieszkanie_dom=zamieszkanie_dom,
        zamieszkanie_lokal=zamieszkanie_lokal,
        zamieszkanie_telefon=zamieszkanie_telefon,
        korespondencja_kod=korespondencja_kod,
        korespondencja_miejscowosc=korespondencja_miejscowosc,
        korespondencja_ulica=korespondencja_ulica,
        korespondencja_dom=korespondencja_dom,
        korespondencja_lokal=korespondencja_lokal,
        korespondencja_telefon=korespondencja_telefon,
    )


def zapisz_znacznik_niepelnosprawnosci(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel_tekst: str,
    stopien_tekst: str,
    od_tekst: str,
    do_tekst: str | None,
    podstawa: str,
) -> int:
    """„Znacznik niepełnosprawności”: orzeczenie pracownika z oknem dat, które wchodzi do wskaźnika zatrudnienia PFRON."""
    return uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=pesel_tekst,
        stopien_tekst=stopien_tekst,
        od_tekst=od_tekst,
        do_tekst=do_tekst,
        podstawa=podstawa,
    )


def lista_znacznikow_niepelnosprawnosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[uslugi_place.ZnacznikNiepelnosprawnosci]:
    """Znaczniki wszystkich osób z numerem, którym zamyka się albo usuwa znacznik."""
    return uslugi_place.lista_znacznikow_niepelnosprawnosci(conn)


def zamknij_znacznik_niepelnosprawnosci(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    znacznik_id: int,
    do_tekst: str,
) -> None:
    """Zamyka znacznik bez końca ostatnim dniem okna. Znacznik z końcem usuwa się i wpisuje nowy."""
    uslugi_place.zamknij_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        znacznik_id=znacznik_id,
        do_tekst=do_tekst,
    )


def usun_znacznik_niepelnosprawnosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, znacznik_id: int, powod: str
) -> None:
    """Usuwa błędny znacznik; ślad w dzienniku trzyma jego dane sprzed usunięcia i powód. Bez powodu odmowa."""
    uslugi_place.usun_znacznik_niepelnosprawnosci(
        cfg, conn, kontekst=kontekst, znacznik_id=znacznik_id, powod=powod
    )


def ustaw_zfss_dobrowolny(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wlaczony: bool
) -> None:
    """„Fundusz na wniosek”: ZFŚS poniżej progu z art. 3 ust. 1 ustawy o ZFŚS, wybór pracodawcy."""
    uslugi_place.ustaw_zfss_dobrowolny(cfg, conn, kontekst=kontekst, wlaczony=wlaczony)


def zestawienie_pfron(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    etaty_wylaczone: str | None,
    etaty_wylaczone_z_orzeczeniem: str | None,
) -> uslugi_place.WplataPfron:
    """Wpłata na PFRON za miesiąc do przepisania do DEK-I-0: tylko odczyt. `etaty_wylaczone` to liczba etatów
    osób wyłączonych ze stanu za miesiąc (art. 21 ust. 5), `etaty_wylaczone_z_orzeczeniem` to z nich też
    osoby z orzeczeniem; oba teksty z pola okna, strony albo CLI."""
    return uslugi_place.zestawienie_pfron(
        conn,
        okres,
        etaty_wylaczone=etaty_wylaczone,
        etaty_wylaczone_z_orzeczeniem=etaty_wylaczone_z_orzeczeniem,
    )


def zestawienie_zfss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzisiaj: date,
    kontekst: Kontekst,
) -> uslugi_place.ZestawienieZfss:
    """Odpis na ZFŚS za rok z kwotami rat: tylko odczyt."""
    return uslugi_place.zestawienie_zfss(conn, rok, dzisiaj=dzisiaj)


def ustaw_zwolnienie_art21_umowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    rodzaj: str | None,
    data_tekst: str | None = None,
    rok_od_tekst: str | None = None,
    dzieci_tekst: str | None = None,
) -> uslugi_place.WynikZmiany:
    """„Zwolnienie z art. 21 pkt 152–154”: rodzaj i data oświadczenia pracownika w umowie.
    `rodzaj` None kasuje zwolnienie. Warunki i odmowy liczy usługa; `uwagi` niesie ostrzeżenia bez odmowy."""
    return uslugi_place.ustaw_zwolnienie_art21(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj=rodzaj,
        data_tekst=data_tekst,
        rok_od_tekst=rok_od_tekst,
        dzieci_tekst=dzieci_tekst,
        skasuj=rodzaj is None,
    )


def utworz_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    miesiac_tekst: str,
    data_wyplaty_tekst: str,
    numer_tekst: str = "",
    nieobecnosci: str = "brak",
) -> int:
    """„Nowa lista płac” (robocza, z datą wypłaty): odmowy miesiąca i daty
    wychodzą jako wyjątki usługi, wiersz powstaje tylko z dziennikiem. `nieobecnosci`
    to oświadczenie „brak” albo „wystepuja” (wtedy nieobecności z 331 wpisuje się przed pozycjami)."""
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac_tekst,
        data_wyplaty_tekst=data_wyplaty_tekst,
        numer_tekst=numer_tekst,
        nieobecnosci=nieobecnosci,
    )


#: Rodzaj nieobecności listy, który okno i strona podają z tej stałej (wynagrodzenie za czas choroby, kod 331).
RODZAJ_NIEOBECNOSCI_CHOROBA = "choroba"


def dodaj_nieobecnosc_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    rodzaj: str,
    okres_od_tekst: str,
    okres_do_tekst: str,
    przyczyna: str | None,
    czas_pracy_tekst: str | None,
    dni_u_innych_platnikow_tekst: str | None,
    podstawa_przejeta_tekst: str | None = None,
) -> uslugi_place.WynikNieobecnosci:
    """Wynagrodzenie za czas choroby (331) na roboczej liście „wystepuja”, przed pozycją tej umowy: ta sama
    funkcja co CLI `place lista nieobecnosc`. Kwotę liczy usługa; okno i strona przekazują napisy z formularza
    bez przeróbki. Odmowa wychodzi wyjątkiem bez wiersza."""
    return uslugi_place.dodaj_nieobecnosc_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        rodzaj=rodzaj,
        okres_od_tekst=okres_od_tekst,
        okres_do_tekst=okres_do_tekst,
        przyczyna=przyczyna,
        czas_pracy_tekst=czas_pracy_tekst,
        dni_u_innych_platnikow_tekst=dni_u_innych_platnikow_tekst,
        podstawa_przejeta_tekst=podstawa_przejeta_tekst,
    )


def zapisz_ewidencje_czasu_pracy_listy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    godziny_przepracowane_tekst: str,
    godziny_wymiaru_tekst: str,
) -> int:
    """Ewidencja czasu pracy pracownika na roboczej liście (art. 149 § 1 Kodeksu pracy): ta sama funkcja co CLI
    `place lista ewidencja`. Okno i strona przekazują napisy z formularza."""
    return uslugi_place.zapisz_ewidencje_czasu_pracy_listy(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        godziny_przepracowane_tekst=godziny_przepracowane_tekst,
        godziny_wymiaru_tekst=godziny_wymiaru_tekst,
    )


def zapisz_ekwiwalent_urlopu_listy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    dni_tekst: str,
    podstawa_miesieczna_tekst: str,
) -> uslugi_place.WynikEkwiwalentu:
    """Ekwiwalent za niewykorzystany urlop na roboczej liście (art. 171 Kodeksu pracy): ta sama funkcja co CLI
    `place lista ekwiwalent`. Okno i strona przekazują napisy z formularza."""
    return uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        dni_tekst=dni_tekst,
        podstawa_miesieczna_tekst=podstawa_miesieczna_tekst,
    )


def usun_nieobecnosc_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nieobecnosc_id: int,
) -> None:
    """Usuwa nieobecność listy, dopóki lista jest robocza: ta sama funkcja co CLI
    `place lista nieobecnosc-usun`. Zatwierdzona lista i pozycja tej umowy to odmowa bez zmiany."""
    uslugi_place.usun_nieobecnosc_listy_plac(
        cfg, conn, kontekst=kontekst, nieobecnosc_id=nieobecnosc_id
    )


def usun_pozycje_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
) -> uslugi_place.WynikZmiany:
    """Usuwa pozycję z roboczej listy: ta sama funkcja co CLI `place lista pozycja-usun`, okno i strona."""
    return uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id)


def ustaw_rodzaj_pozycji_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    rodzaj: str,
) -> None:
    """Wpisuje rodzaj umowy pozycji sprzed migracji 0343: ta sama funkcja co CLI `place lista pozycja-rodzaj`, okno i strona."""
    uslugi_place.ustaw_rodzaj_pozycji_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id, rodzaj=rodzaj)


def ustaw_autorskie_pozycji_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    kwota_tekst: str,
) -> None:
    """Wpisuje brutto z praw autorskich pozycji: ta sama funkcja co CLI `place lista pozycja-autorskie`, okno i strona."""
    uslugi_place.ustaw_autorskie_pozycji_listy_plac(
        cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id, kwota_tekst=kwota_tekst
    )


def ustaw_podstawe_chorobowej_pozycji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    podstawa_tekst: str,
) -> None:
    """Podstawa chorobowa pozycji sprzed migracji 0476: ta sama funkcja co CLI `place lista podstawa-chorobowa`, okno i strona."""
    uslugi_place.ustaw_podstawe_chorobowej_pozycji(
        cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id, podstawa_tekst=podstawa_tekst
    )


def usun_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
) -> uslugi_place.WynikZmiany:
    """Usuwa roboczą listę płac: ta sama funkcja co CLI `place lista usun`, okno i strona."""
    return uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def dodaj_pozycje_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    brutto_tekst: str,
    data_rachunku_tekst: str | None = None,
    godziny_tekst: str | None = None,
    natura_tekst: str = "",
    samochod: str | None = None,
    samochod_dni_tekst: str = "",
    samochod_odplatnosc_tekst: str = "",
    autorskie_tekst: str = "",
    dni_przepracowane_tekst: str | None = None,
    potwierdz_naleznosc_ppk: bool = False,
) -> uslugi_place.WynikPozycjiListy:
    """„Dodaj pozycję listy”: liczy kwoty usługi (bez arytmetyki w kliencie)
    i zapisuje je. Odmowy liczenia (umowa, ryczałt zlecenia, stopy, progi)
    idą z komunikatem do wołającego; uwagi bez odmowy wracają w wyniku."""
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto_tekst,
        data_rachunku_tekst=data_rachunku_tekst,
        godziny_tekst=godziny_tekst,
        dni_przepracowane_tekst=dni_przepracowane_tekst,
        natura_tekst=natura_tekst,
        samochod=samochod,
        samochod_dni_tekst=samochod_dni_tekst,
        samochod_odplatnosc_tekst=samochod_odplatnosc_tekst,
        autorskie_tekst=autorskie_tekst,
        potwierdz_naleznosc_ppk=potwierdz_naleznosc_ppk,
    )


def zatwierdz_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
) -> uslugi_place.WynikZmiany:
    """„Zatwierdź listę”: jedno przejście roboczy → zatwierdzona w transakcji
    z dziennikiem; druga zatwierdzka i edycja zatwierdzonej listy to odmowa. `uwagi` niesie ostrzeżenia o plikach DRA."""
    return uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def ustaw_przekazanie_ppk_listy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    data_tekst: str,
) -> None:
    """„Przekazano PPK”: dzień przekazania wpłat PPK pracodawcy tej listy. Przychód PPK wchodzi do listy
    z wypłatą w miesiącu przekazania; bez wpisu obowiązuje termin z ustawy o PPK."""
    uslugi_place.ustaw_przekazanie_ppk_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, data_tekst=data_tekst
    )


def zaksieguj_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
) -> None:
    """„Zaksięguj listę”: tor (KPiR albo księgi) wybiera usługa, nie adapter.
    Druga próba, lista robocza i zamknięty miesiąc to odmowa bez zapisu."""
    uslugi_place.zaksieguj_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def przelicz_liste_plac(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, lista_id: int
) -> uslugi_place.PlanPrzeliczeniaListy:
    """Podgląd przeliczenia roboczej listy: ta sama funkcja co CLI `place lista przelicz`, okno i strona. Nic nie
    zapisuje, ale bierze blokadę pisarza, więc okno wysyła go na serwer, a nie na kopię tylko do odczytu."""
    return uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def zatwierdz_przeliczenie_listy_plac(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, lista_id: int, kod: str
) -> uslugi_place.WynikPrzeliczeniaListy:
    """Zapisuje przeliczenie z podglądu: ta sama funkcja co CLI `place lista przelicz --zatwierdz`, okno i strona.
    Gdy stan zmienił się od podglądu, odmawia bez zapisu."""
    return uslugi_place.zatwierdz_przeliczenie_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, kod=kod
    )


def zaplac_skladki_platnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    data_tekst: str,
    kwota_tekst: str,
    uwagi: str | None = None,
    plik: Path | None = None,
) -> uslugi_place.WynikWplatyPlatnika:
    """„Wpłata składek”: rejestr wpłat, dekret w spółce, wpis kol. 15 w JDG w miesiącu
    należności (wpłaty w terminie) albo wpłaty (po terminie). Okno, strona i CLI dostają ten sam wynik."""
    return uslugi_place.zaplac_skladki_platnika(
        cfg,
        conn,
        kontekst=kontekst,
        okres=okres,
        data_tekst=data_tekst,
        kwota_tekst=kwota_tekst,
        uwagi=uwagi,
        plik=plik,
    )


def zaplac_skladki_platnika_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    data_tekst: str,
    kwota_tekst: str,
    nazwa: str,
    zawartosc: bytes,
    uwagi: str | None = None,
) -> uslugi_place.WynikWplatyPlatnika:
    """Strona i okno zdalne nie mają ścieżki laptopa: bajty potwierdzenia zapisuje wykonawca w
    `biezace/wplaty-platnika/` pod nazwą `{12 znaków SHA-256}-{nazwa}` (ta sama treść = ta sama
    ścieżka) i wskazuje ten plik usłudze, która kopiuje go do rejestru dokumentów. Nazwa to sama
    nazwa pliku; pusta nazwa albo pusta zawartość to odmowa przed zapisem."""
    czysta = Path(nazwa.replace("\\", "/")).name
    if not czysta or czysta in {".", ".."}:
        raise NieprawidloweDaneError("Potwierdzenie przelewu bez nazwy pliku.", kod="place.wplata")
    if not zawartosc:
        raise NieprawidloweDaneError(f"Potwierdzenie przelewu „{czysta}” jest puste.", kod="place.wplata")
    katalog = cfg.sciezka("biezace") / "wplaty-platnika"
    sciezka = katalog / f"{hashlib.sha256(zawartosc).hexdigest()[:12]}-{czysta}"
    katalog.mkdir(parents=True, exist_ok=True)
    # Zapis atomowy, zawsze: ucięty plik o tej samej nazwie nie może zostać uznany za kompletny.
    uslugi_eksport.zapisz_wejscie_atomowo(sciezka, zawartosc)
    return zaplac_skladki_platnika(
        cfg,
        conn,
        kontekst=kontekst,
        okres=okres,
        data_tekst=data_tekst,
        kwota_tekst=kwota_tekst,
        uwagi=uwagi,
        plik=sciezka,
    )


def ujmij_nkup_skladek_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    dzisiaj: date,
) -> int:
    """„nkup składek”: różnica podatkowa spółki za składki płatnika nieopłacone w terminie.
    Zwraca id różnicy; odmowy wychodzą jako `NieprawidloweDaneError`."""
    return uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst, okres=okres, dzisiaj=dzisiaj
    )


def _z_zbioru(wartosc: str, dozwolone: tuple[Any, ...], pole: str, kod: str) -> Any:
    """Wybór z listy (status, zaliczki, rodzaj różnicy) z napisu formularza. Napis spoza listy
    to odmowa, nigdy wartość domyślna. Zwraca element zbioru, więc typ literału trafia do usługi."""
    for dozwolona in dozwolone:
        if wartosc == dozwolona:
            return dozwolona
    raise NieprawidloweDaneError(
        f"{pole} „{wartosc}” nie jest znany. Dopuszczalne: " + ", ".join(dozwolone) + ".", kod=kod
    )


def dodaj_roznice_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_obrotowy_id: int,
    data_tekst: str,
    rodzaj: str,
    kwota_tekst: str,
    opis: str,
    podstawa_prawna: str,
    dra: str | None,
    dzisiaj: date,
    dekret_id: int | None = None,
    charakter: str | None = None,
    rok_ujecia_w_ksiegach: int | None = None,
    inny_koszt_niz_limit_samochodu: bool = False,
) -> int:
    """Korekta dochodu podatkowego spółki: CLI `cit roznica dodaj`, okno i strona wołają tę samą
    funkcję. Rodzaj wybiera drogę: `nkup` z okresem DRA wiąże się z DRA w jednej transakcji
    (`uslugi.place`), `nkup` bez DRA to zwykła korekta z kontrolą daty (`uslugi.cit`), a okres DRA
    przy innym rodzaju odmawia zamiast go pominąć. Data i kwota przychodzą jako napisy i są
    parsowane tutaj. Zwraca id różnicy; odmowy wychodzą jako `NieprawidloweDaneError`."""
    rodzaj_roznicy = _z_zbioru(rodzaj, get_args(RodzajRoznicy), "Rodzaj różnicy", "cit.roznica")
    try:
        data_ujecia = date.fromisoformat(data_tekst)
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data ujęcia „{data_tekst}” ma postać RRRR-MM-DD.", kod="cit.roznica"
        ) from None
    kwota = parsuj_kwote(kwota_tekst)
    numer_dra = (dra or "").strip() or None
    uslugi_cit.sprawdz_dekret_reczny(
        conn,
        okres_id=okres_obrotowy_id,
        rodzaj=rodzaj_roznicy,
        dekret_id=dekret_id,
        podstawa_prawna=podstawa_prawna.strip(),
        dra=numer_dra is not None,
        inny_koszt_niz_limit_samochodu=inny_koszt_niz_limit_samochodu,
        data_ujecia=data_ujecia,
    )
    if numer_dra is not None and rodzaj_roznicy != "nkup":
        raise NieprawidloweDaneError(
            "Okres DRA dotyczy wyłącznie rodzaju nkup: wiąże się tylko z nkup składek płatnika.",
            kod="cit.roznica",
        )
    if rodzaj_roznicy == "nkup" and (charakter is not None or rok_ujecia_w_ksiegach is not None):
        raise NieprawidloweDaneError(
            "Charakter przychodu i rok ujęcia w księgach nie dotyczą nkup.", kod="cit.roznica"
        )
    if rodzaj_roznicy == "nkup" and numer_dra is None:
        return uslugi_cit.zapisz_nkup_bez_dra(
            conn,
            kontekst=kontekst,
            okres_id=okres_obrotowy_id,
            data_ujecia=data_ujecia,
            kwota=kwota,
            opis=opis,
            podstawa_prawna=podstawa_prawna,
            dekret_id=dekret_id,
            potwierdzenie_innego_kosztu=inny_koszt_niz_limit_samochodu,
        )
    if rodzaj_roznicy == "nkup":
        return uslugi_place.dodaj_nkup_reczny(
            cfg,
            conn,
            kontekst=kontekst,
            okres_obrotowy_id=okres_obrotowy_id,
            data_ujecia=data_ujecia,
            kwota=kwota,
            opis=opis,
            podstawa_prawna=podstawa_prawna,
            dra=numer_dra,
            dzisiaj=dzisiaj,
            dekret_id=dekret_id,
        )
    return uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst,
        okres_id=okres_obrotowy_id,
        data_ujecia=data_ujecia,
        rodzaj=rodzaj_roznicy,
        kwota=kwota,
        opis=opis,
        podstawa_prawna=podstawa_prawna,
        dekret_id=dekret_id,
        charakter=charakter,
        rok_ujecia_w_ksiegach=rok_ujecia_w_ksiegach,
    )


def _emisja_co2(tekst: str) -> int | None:
    """Emisja CO2 z pola formularza: pusta to brak (None), inaczej liczba całkowita g/km."""
    surowy = tekst.strip()
    if not surowy:
        return None
    if not surowy.isdigit():
        raise NieprawidloweDaneError(
            f"Emisja CO2 „{tekst}” nie jest liczbą całkowitą w g/km.", kod="ksiegi.emisja_co2"
        )
    return int(surowy)


def przypis_naped_samochodu(conn: sqlite3.Connection, srodek_trwaly_id: int) -> str | None:
    """Zdanie nad formularzem napędu na karcie składnika, `None` bez formularza. Reguła i treść są w usłudze
    (`uslugi.ksiegi.przypis_formularza_napedu`), a ten adapter tylko je przekazuje."""
    return uslugi_ksiegi.przypis_formularza_napedu(conn, srodek_trwaly_id)


def ustaw_dane_samochodu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    emisja_co2_tekst: str,
    naped: str,
) -> str | None:
    """Rodzaj napędu i emisja CO2 samochodu spółki dla okna i strony (CLI woła tę samą
    funkcję domenową wprost). Emisja przychodzi jako napis i jest parsowana tutaj. Zwraca gotowe
    zdanie o odpisach do dopisania w ewidencji różnic albo `None`."""
    return uslugi_ksiegi.ustaw_dane_samochodu(
        conn,
        kontekst=kontekst,
        srodek_trwaly_id=srodek_trwaly_id,
        emisja_co2=_emisja_co2(emisja_co2_tekst),
        naped=naped,
    )


def plan_naprawy_limitu_samochodu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, srodek_trwaly_id: int
) -> uslugi_ksiegi.PlanNaprawyLimitu:
    """Podgląd naprawy nkup z limitu samochodu dla okna i strony: ta sama usługa co `ksiegi amortyzacja limit-samochodu`
    bez `--zatwierdz`. Czysty odczyt; zapis idzie przez `zatwierdz_naprawe_limitu_samochodu` z kodem z tego podglądu."""
    return uslugi_ksiegi.plan_naprawy_limitu_samochodu(conn, srodek_trwaly_id=srodek_trwaly_id)


def zatwierdz_naprawe_limitu_samochodu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, srodek_trwaly_id: int, kod: str
) -> uslugi_ksiegi.WynikNaprawyLimitu:
    """Zatwierdzenie naprawy z podglądu dla okna i strony: ta sama usługa co `ksiegi amortyzacja limit-samochodu --zatwierdz`.
    Gdy stan zmienił się od podglądu, usługa odmawia bez zapisu."""
    return uslugi_ksiegi.zatwierdz_naprawe_limitu_samochodu(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek_trwaly_id, kod=kod
    )


def pobierz_kandydatow_zlych_dlugow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_cit.KandydatZlegoDlugu, ...]:
    """Rozrachunki z ulgą z art. 18f CIT do wpisu na dzisiejszy dzień. Czysty odczyt dla okna i strony."""
    return uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date.today())


def kwota_zlego_dlugu_tekst(k: uslugi_cit.KandydatZlegoDlugu) -> str:
    """Kwota kandydata z etykietą dla okna, strony i CLI. Etap 'rozliczenie' pokazuje korektę odwrotną do
    ujęcia, bo saldo po zapłacie wynosi zero i nie mówi, ile ująć. Etap 'dzien_90' pokazuje saldo niezapłacone."""
    if k.kwota_do_ujecia is not None:
        return f"korekta odwrotna do ujęcia {formatuj_kwote(k.kwota_do_ujecia)} zł"
    return f"pozostało {formatuj_kwote(k.pozostalo)} zł"


def ujmij_zly_dlug(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rozrachunek_id: int,
    potwierdzam_warunki: bool,
    koszt_tekst: str | None = None,
    zlozenie_zeznania: date | None = None,
) -> int:
    """Wpis korekty z art. 18f CIT na dzisiejszy dzień: ta sama funkcja, co `cit zle-dlugi ujmij`.

    Okno i strona przekazują tu rozrachunek, potwierdzenie warunków i kwotę kosztową wpisaną przez
    człowieka (napis, pusty = brak); etap i kwotę ustala `uslugi.cit.ujmij_zly_dlug`. Odmowa usługi nic nie
    zapisuje."""
    return uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst,
        rozrachunek_id=rozrachunek_id,
        na_dzien=date.today(),
        dzisiaj=date.today(),
        potwierdzam_warunki=potwierdzam_warunki,
        koszt_tekst=koszt_tekst,
        zlozenie_zeznania=zlozenie_zeznania,
    )


def ujmij_koszt_samochodu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_obrotowy_id: int,
    data_tekst: str,
    rodzaj: str,
    kwota_tekst: str,
    opis: str,
    naped: str | None = None,
    emisja_co2_tekst: str = "",
    wartosc_tekst: str = "",
    czesc_tekst: str = "",
) -> int:
    """Nkup z limitu kosztu samochodu, leasing (pkt 49a) albo używanie (pkt 51), dla okna i
    strony. Daty i kwoty przychodzą jako napisy; pola leasingu są puste przy używaniu.
    Zwraca id różnicy."""
    try:
        data_ujecia = date.fromisoformat(data_tekst)
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data ujęcia „{data_tekst}” ma postać RRRR-MM-DD.", kod="cit.samochod_okres"
        ) from None
    return uslugi_cit.ujmij_nkup_samochodu(
        conn,
        kontekst=kontekst,
        okres_id=okres_obrotowy_id,
        data_ujecia=data_ujecia,
        rodzaj=rodzaj,
        kwota=parsuj_kwote(kwota_tekst),
        opis=opis,
        naped=naped or None,
        emisja_co2=_emisja_co2(emisja_co2_tekst),
        wartosc_samochodu=parsuj_kwote(wartosc_tekst) if wartosc_tekst.strip() else None,
        czesc_objeta_limitem=parsuj_kwote(czesc_tekst) if czesc_tekst.strip() else None,
    )


def wydruk_listy_plac(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, lista_id: int
) -> str:
    """Tekst wydruku listy z kwotami z bazy — okno i strona pokazują dokładnie
    ten sam napis co CLI."""
    return uslugi_place.wydruk_listy_plac(cfg, conn, lista_id)


def lista_list_plac_ze_stanem(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[tuple[uslugi_place.ListaPlac, str]]:
    """Czysty odczyt list płac z tekstem stanu księgowania dla okna i strony; stan liczy usługa."""
    return uslugi_place.listy_ze_stanem_ksiegowania(cfg, conn)


def pozycje_listy_plac(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, lista_id: int
) -> list[uslugi_place.PozycjaListy]:
    """Czysty odczyt pozycji jednej listy (kwoty jako Decimal). Wątek okna przekazuje
    `kontekst` każdemu adapterowi, więc parametr jest w sygnaturze mimo braku użycia."""
    return uslugi_place.pozycje_listy_plac(conn, lista_id)


def zapisz_pit4r(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> uslugi_place.PlikPit4R:
    """„Zapisz PIT-4R”: XML za rok z zatwierdzonych list (XSD sprawdzony) i wydruk kontrolny.
    Ta sama usługa co CLI `place pit4r zbuduj`; plik nazwany SHA-256 leży w `biezace/<rok>/pit4r/`.
    Rok bez zakończenia to odmowa z usługi. Dzisiejsza data idzie do usługi tu, nie z formularza."""
    return uslugi_place.zapisz_pit4r(cfg, conn, kontekst=kontekst, rok=rok, dzisiaj=date.today())


def wpisz_przychod_pit8ar(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    wiersz: int,
    miesiac: int,
    kwota: Decimal,
) -> None:
    """„Wpisz przychód PIT-8AR”: kwota za wiersz i miesiąc wypłaty. Ta sama usługa co CLI
    `place pit8ar wpisz`; `cfg` jest tu tylko dla jednolitego kształtu adapterów."""
    uslugi_place.wpisz_przychod_pit8ar(
        conn, kontekst=kontekst, rok=rok, wiersz=wiersz, miesiac=miesiac, kwota=kwota
    )


def usun_przychod_pit8ar(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    wiersz: int,
    miesiac: int,
) -> None:
    """„Usuń wpis PIT-8AR”: kasuje ręczny wpis za wiersz i miesiąc. Ta sama usługa co CLI
    `place pit8ar usun`; `cfg` jest tu tylko dla jednolitego kształtu adapterów."""
    uslugi_place.usun_przychod_pit8ar(conn, kontekst=kontekst, rok=rok, wiersz=wiersz, miesiac=miesiac)


def przychody_pit8ar(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> dict[tuple[int, int], Decimal]:
    """Czysty odczyt wpisanych kwot PIT-8AR za rok: (wiersz, miesiąc) -> kwota."""
    return uslugi_place.przychody_pit8ar(conn, rok)


def zapisz_pit8ar(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int, terminowosc: str | None = None
) -> uslugi_place.PlikPit8ar:
    """„Zapisz PIT-8AR”: XML za rok z wpisanych przychodów (XSD sprawdzony) i wydruk kontrolny.
    Ta sama usługa co CLI `place pit8ar zapisz`; plik nazwany SHA-256 leży w `biezace/<rok>/pit8ar/`.
    Dzisiejsza data idzie do usługi tu, nie z formularza. `terminowosc` to odpowiedź `MM:tak,MM:nie`
    o wpłacie w terminie, potrzebna tylko za miesiące bez zapisanej wpłaty zaliczki PIT-8AR."""
    return uslugi_place.zapisz_pit8ar(
        cfg, conn, kontekst=kontekst, rok=rok, dzisiaj=date.today(), terminowosc=terminowosc
    )


def lista_pit11(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> tuple[uslugi_place.WierszPit11, ...]:
    """Czysty odczyt stanu PIT-11 za rok na osobę (adres, urząd, czy wydana). Bez PESEL-u."""
    return uslugi_place.wiersze_pit11(conn, rok)


def ustaw_adres_pit11(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel: str,
    miejscowosc: str,
    kod_pocztowy: str,
    kod_urzedu: str,
    wojewodztwo: str | None = None,
    powiat: str | None = None,
    gmina: str | None = None,
    ulica: str | None = None,
    nr_domu: str | None = None,
    nr_lokalu: str | None = None,
) -> None:
    """„Adres do PIT-11”: adres zamieszkania i kod urzędu skarbowego osoby.
    Odmowy (brak miejscowości, zły kod, urząd spoza wykazu) wychodzą z usługi."""
    uslugi_place.ustaw_adres_podatnika(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=pesel,
        miejscowosc=miejscowosc,
        kod_pocztowy=kod_pocztowy,
        kod_urzedu=kod_urzedu,
        wojewodztwo=wojewodztwo,
        powiat=powiat,
        gmina=gmina,
        ulica=ulica,
        nr_domu=nr_domu,
        nr_lokalu=nr_lokalu,
    )


def odnotuj_pit4r(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    plik: Path,
    zlozono: str,
) -> int:
    """Odnotowanie złożenia PIT-4R w rejestrze złożeń; zwraca id wpisu."""
    return uslugi_place.odnotuj_pit4r(
        conn, kontekst=kontekst, rok=rok, plik=plik, zlozono=zlozono
    )


def odnotuj_pit4r_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    nazwa: str,
    zawartosc: bytes,
    zlozono: str,
) -> int:
    """Okno/strona nie ma ścieżki laptopa: bajty pliku PIT-4R zapisuje wykonawca w
    `biezace/<rok>/pit4r/` pod nazwą `{12 znaków SHA-256}-{nazwa}` (ta sama treść =
    ta sama ścieżka) i odnotowuje złożenie z tego pliku, więc SHA-256 w rejestrze
    liczy program z bajtów. Nazwa to sama nazwa pliku; rozszerzenie musi być `.xml`."""
    czysta = Path(nazwa.replace("\\", "/")).name
    if not czysta or czysta in {".", ".."} or Path(czysta).suffix.lower() != ".xml":
        raise ValueError(f"Plik PIT-4R „{czysta}”: oczekiwany jest plik .xml.")
    if not zawartosc:
        raise ValueError(f"Plik PIT-4R „{czysta}” jest pusty.")
    katalog = cfg.sciezka("biezace") / str(rok) / "pit4r"
    sciezka = katalog / f"{hashlib.sha256(zawartosc).hexdigest()[:12]}-{czysta}"
    katalog.mkdir(parents=True, exist_ok=True)
    # Zapis atomowy, zawsze: ucięty plik o tej samej nazwie nie może zostać uznany za kompletny.
    uslugi_eksport.zapisz_wejscie_atomowo(sciezka, zawartosc)
    return odnotuj_pit4r(cfg, conn, kontekst=kontekst, rok=rok, plik=sciezka, zlozono=zlozono)


def wystaw_pit11(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    pesel: str | None = None,
    korekta: bool = False,
) -> uslugi_place.WynikWystawieniaPit11:
    """„Wystaw PIT-11”: pliki informacji za rok z zatwierdzonych list (jedna osoba
    po `pesel`, albo wszyscy) w `biezace/<rok>/pit11/`. Wystawienie zbiorcze pomija osoby z już wydaną informacją
    (`pominiete`). Osoba, której pozycji nie da się wykazać, trafia z powodem do `zablokowane`. Żadna nie
    zatrzymuje pozostałych; gdy nikomu nie powstaje plik, jest odmowa z nazwiskami. Partia jest odrzucana w całości,
    gdy któraś osoba nie ma adresu, urzędu albo wzorem nie przechodzi XSD. `korekta` wystawia korektę jednej
    osobie (`pesel`) po zmianie danych. Katalog wybiera
    serwer, bo okno nie zna ścieżek serwera."""
    return uslugi_place.wystaw_pit11(
        cfg,
        conn,
        kontekst=kontekst,
        rok=rok,
        katalog=_katalog_pit11(cfg, rok),
        pesel=pesel,
        korekta=korekta,
    )


def _katalog_pit11(cfg: Konfiguracja, rok: int) -> Path:
    return cfg.sciezka("biezace") / str(rok) / "pit11"


def plik_pit11(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int, ubezpieczony_id: int
) -> Path:
    """Ostatni wystawiony plik PIT-11 osoby, do pobrania. Skrót pliku zgadza się z rejestrem, inaczej odmowa."""
    return uslugi_place.plik_pit11(conn, rok=rok, ubezpieczony_id=ubezpieczony_id, katalog=_katalog_pit11(cfg, rok))


def zapisz_plik_pit11(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    ubezpieczony_id: int,
    cel: Path,
) -> Path:
    """Kopia wystawionego PIT-11 osoby za `rok` do `cel`: bajty pliku z rejestru, bez ponownego liczenia. Ta sama
    funkcja co CLI `place pit11-pobierz`. Odmowa (skrót niezgodny z rejestrem) idzie wyjątkiem, zanim cokolwiek
    zostanie skopiowane."""
    zrodlo = plik_pit11(cfg, conn, kontekst=kontekst, rok=rok, ubezpieczony_id=ubezpieczony_id)
    shutil.copyfile(zrodlo, cel)
    return cel


def zapisz_wniosek_pit11(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    pesel: str,
    data_wniosku: date,
) -> date:
    """„Wniosek o PIT-11”: zapisuje datę wniosku pracownika (art. 39 ust. 2 ustawy o PIT)
    i zwraca termin wystawienia informacji, 14 dni od tej daty. `cfg` jest tu tylko dla
    jednolitego kształtu adapterów; wniosek nie zależy od konfiguracji."""
    return uslugi_place.zapisz_wniosek_pit11(
        conn,
        kontekst=kontekst,
        rok=rok,
        pesel=pesel,
        data_wniosku=data_wniosku,
    )


def cofnij_dywidende(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dywidenda_id: int
) -> None:
    """Cofnięcie błędnie wpisanej dywidendy: CLI `place cofnij-dywidende`, okno i strona. Te same odmowy co
    `place wyplata-usun` (jedna usługa): zamknięty miesiąc, złożony PIT-8AR albo IFT-1R, późniejsze wpisy z podziału."""
    uslugi_dywidenda.usun_wpis(cfg, conn, kontekst=kontekst, tabela="dywidenda", wpis_id=dywidenda_id)


def wpis_dywidendy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dywidenda_id: int
) -> uslugi_dywidenda.WpisWspolnika:
    """Odczyt wpisu dywidendy do potwierdzenia cofnięcia w oknie. Czysty odczyt: zmiany nie robi."""
    return uslugi_dywidenda.wpis_dywidendy(cfg, conn, dywidenda_id)


def zapisz_dywidende(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    wspolnik: str,
    rok_obrotowy: int,
    uchwala: date,
    dzien_dywidendy: date | None,
    kwota: Decimal,
    data_wyplaty: date | None,
    podstawa_zaliczki: Decimal | None = None,
    podzial_id: int | None = None,
    udzial: Decimal | None = None,
    zysk_spoza_ryczaltu: bool = False,
) -> uslugi_dywidenda.WynikDywidendy:
    """„Dywidenda” i „Zaliczka na dywidendę”: wpis wypłaty wspólnikowi, podatek 19 % przy wypłacie
    i termin wpłaty (KSH art. 193-195, PIT art. 30a ust. 1 pkt 4). `cfg` mówi, czy podmiot jest
    spółką z o.o., bo JDG nie ma wspólników (usługa odmawia)."""
    return uslugi_dywidenda.zapisz_dywidende(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj=rodzaj,
        wspolnik=wspolnik,
        rok_obrotowy=rok_obrotowy,
        uchwala=uchwala,
        dzien_dywidendy=dzien_dywidendy,
        kwota=kwota,
        data_wyplaty=data_wyplaty,
        podstawa_zaliczki=podstawa_zaliczki,
        podzial_id=podzial_id,
        udzial=udzial,
        zysk_spoza_ryczaltu=zysk_spoza_ryczaltu,
    )


def stan_ryczaltu_dywidendy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: date, rok: int, kontekst: Kontekst
) -> uslugi_dywidenda.StanRyczaltu:
    """Kartoteka CIT na dzień wypłaty dywidendy i podziały zysku z ryczałtu do wyboru. Okno pokazuje
    pola podziału i udziału tylko wtedy, gdy `pola_podzialu` jest prawdą. Czysty odczyt, `cfg` jak przy dywidendzie."""
    return uslugi_dywidenda.stan_ryczaltu(cfg, conn, na_dzien=na_dzien, rok=rok)


def podzialy_zysku_ryczaltu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int
) -> tuple[uslugi_estonski.Podstawa, ...]:
    """Podziały zysku z ryczałtu za rok, do wyboru przy dywidendzie na stronie. Czysty odczyt, `cfg` jak
    przy dywidendzie."""
    return uslugi_dywidenda.podzialy_zysku_ryczaltu(cfg, conn, rok=rok)


def zapisz_odsetki_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik: str,
    kwota: Decimal,
    data_wyplaty: date | None,
    druga_wyplata: bool = False,
) -> uslugi_dywidenda.WynikOdsetek:
    """„Odsetki od pożyczki wspólnika”: wpis odsetek, które spółka wypłaca wspólnikowi, 19 % przy
    wypłacie (PIT art. 30a ust. 1 pkt 1). `druga_wyplata` potwierdza drugą, odrębną wypłatę tego samego
    dnia i kwoty. `cfg` jak przy dywidendzie."""
    return uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        wspolnik=wspolnik,
        kwota=kwota,
        data_wyplaty=data_wyplaty,
        druga_wyplata=druga_wyplata,
    )


def wpisy_wspolnikow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> tuple[uslugi_dywidenda.WpisWspolnika, ...]:
    """Lista dywidend, zaliczek i odsetek z wypłatą w roku, z numerami do usunięcia. `cfg` jak przy dywidendzie."""
    return uslugi_dywidenda.wpisy_wspolnikow(cfg, conn, rok=rok)


def usun_wpis_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    tabela: str,
    wpis_id: int,
) -> uslugi_dywidenda.WpisWspolnika:
    """Usunięcie wpisu wypłaty wspólnikowi, ze śladem w dzienniku. `cfg` jak przy dywidendzie."""
    return uslugi_dywidenda.usun_wpis(cfg, conn, kontekst=kontekst, tabela=tabela, wpis_id=wpis_id)


def zapisz_rezydencje_odbiorcy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    odbiorca: str,
    osoba: str,
    kraj: str,
    cert_data: date | None = None,
    cert_wazny_do: date | None = None,
    ubezpieczony_id: int | None = None,
    odlacz: bool = False,
) -> uslugi_rezydencja.Rezydencja:
    """Rezydencja podatkowa odbiorcy wypłat (wspólnik albo osoba z umowy): kraj ISO i certyfikat. Program nie
    zgaduje kraju, więc wpisuje go człowiek. `ubezpieczony_id` łączy wpis z osobą z kartoteki płacowej, której
    wypłaty idą z umowy zlecenia albo dzieła; `odlacz` zdejmuje to powiązanie (okno i strona: pole „zdejmij”).
    `cfg` jak przy dywidendzie."""
    return uslugi_rezydencja.ustaw(
        cfg,
        conn,
        kontekst=kontekst,
        odbiorca=odbiorca,
        osoba=osoba,
        kraj=kraj,
        cert_data=cert_data,
        cert_wazny_do=cert_wazny_do,
        ubezpieczony_id=ubezpieczony_id,
        odlacz=odlacz,
    )


def lista_rezydencji_odbiorcow(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> tuple[str, ...]:
    """Lista rezydencji odbiorców wypłat (okno, strona i CLI `place rezydencja lista`): czysty odczyt."""
    return uslugi_rezydencja.linie_listy(uslugi_rezydencja.lista(conn))


def zestawienie_ift1r(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kontekst: Kontekst
) -> tuple[str, ...]:
    """Wiersze zestawienia IFT-1R i IFT-2R do przepisania oraz pytanie o wypłaty bez rezydencji. Czysty odczyt.
    `kontekst` dostaje od wątku bazy każde polecenie, także odczyt."""
    return uslugi_ift.linie_zestawienia(uslugi_ift.zestawienie(cfg, conn, rok))


# --- Estoński CIT (ryczałt od dochodów spółek) ---
#
# Adaptery okna i strony. Każdy woła tę samą funkcję `uslugi.estonski`, co polecenie CLI
# `estonski`, i zaczyna od bramy CIT: podmiot płacący PIT nie wchodzi w ten tor.


def zapisz_oswiadczenia_estonski(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_od: date,
    odpowiedzi: dict[str, bool],
) -> None:
    """Odpowiedzi człowieka na warunki wejścia w ryczałt (art. 28j i 28k ustawy o CIT)."""
    uslugi_cit.wymagaj_cit(cfg)
    uslugi_estonski.zapisz_oswiadczenia(conn, kontekst=kontekst, okres_od=okres_od, odpowiedzi=odpowiedzi)


def oswiadczenia_estonski(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres_od: date, kontekst: Kontekst
) -> dict[str, bool]:
    """Zapisane odpowiedzi na warunki wejścia za okres: ekran i strona zaznaczają je, a brak odpowiedzi to „nie”."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.oswiadczenia(conn, okres_od=okres_od)


def ostatni_okres_oswiadczen_estonski(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kontekst: Kontekst
) -> date | None:
    """Ostatni początek okresu w roku z zapisanymi odpowiedziami: strona podstawia go w pole „od”, a brak to `None`."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.ostatni_okres_oswiadczen(conn, rok=rok)


def zapisz_status_roku_estonski(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    status_stawki: str | None,
) -> uslugi_estonski.StatusRoku:
    """Potwierdzenie stawki ryczałtu za rok („estonski status”): ta sama usługa co CLI i co formularz na
    oknie i stronie. Data rozpoczęcia idzie z konfiguracji, żeby „rozpoczynający” sprawdzał się tu, a nie w kliencie."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.zapisz_status_roku(
        conn, kontekst=kontekst, rok=rok, status_stawki=status_stawki, data_rozpoczecia=cfg.data_rozpoczecia
    )


def zloz_zawiadomienie_estonski(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_od: date,
    data_zlozenia: date,
    status_stawki: str,
    dzisiaj: date,
    czestotliwosc_zaliczek: str | None = None,
) -> uslugi_estonski.Zawiadomienie:
    """Zawiadomienie ZAW-RD: wybór ryczałtu w kartotece CIT, z odmową po terminie. Częstotliwość zaliczek
    podaje się tylko wtedy, gdy spółka zaczyna działalność i nie ma kartoteki CIT przed ryczałtem."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst,
        okres_od=okres_od,
        data_zlozenia=data_zlozenia,
        status_stawki=status_stawki,
        data_rozpoczecia=cfg.data_rozpoczecia,
        dzisiaj=dzisiaj,
        czestotliwosc_zaliczek=czestotliwosc_zaliczek,
    )


def dodaj_podstawe_estonski(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data: date,
    kwota: Decimal,
    rok_zysku: int | None,
    opis: str,
) -> uslugi_estonski.WynikPodstawy:
    """Pozycja podstawy ryczałtu: podział, pokrycie straty, ukryte zyski albo wydatki."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst, rodzaj=rodzaj, data=data, kwota=kwota, rok_zysku=rok_zysku, opis=opis
    )


def zaplac_podstawe_estonski(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    podstawa_id: int,
    kwota_zl: int,
) -> uslugi_estonski.Podstawa:
    """Wpłata ryczałtu od pozycji, w pełnych złotych."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.zaplac(conn, kontekst=kontekst, podstawa_id=podstawa_id, kwota_zl=kwota_zl)


def cofnij_wplate_estonski(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    podstawa_id: int,
    kwota_zl: int,
) -> uslugi_estonski.Podstawa:
    """Cofnięcie błędnie wpisanej wpłaty ryczałtu, w pełnych złotych: okno i strona."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.cofnij_wplate(conn, kontekst=kontekst, podstawa_id=podstawa_id, kwota_zl=kwota_zl)


def usun_podstawe_estonski(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, podstawa_id: int
) -> uslugi_estonski.Podstawa:
    """Usunięcie błędnie wpisanej pozycji podstawy ryczałtu: CLI `estonski podstawa usun`, okno i strona."""
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.usun_podstawe(conn, kontekst=kontekst, podstawa_id=podstawa_id)


def zestawienie_estonski(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kontekst: Kontekst
) -> uslugi_estonski.Zestawienie:
    uslugi_cit.wymagaj_cit(cfg)
    return uslugi_estonski.zestawienie(conn, rok=rok)


def cit8e_estonski(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    imie: str,
    nazwisko: str,
    data_wypelnienia: date,
    nadpisz: bool = False,
) -> uslugi_estonski.WynikCit8E:
    """Deklaracja CIT-8E za rok, zwalidowana schematem MF przed zapisem pliku."""
    return uslugi_estonski.cit8e(
        cfg,
        conn,
        kontekst=kontekst,
        rok=rok,
        imie=imie,
        nazwisko=nazwisko,
        data_wypelnienia=data_wypelnienia,
        nadpisz=nadpisz,
    )


def zapisz_pozyczke_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    kierunek: str,
    wspolnik: str,
    data: date,
    kwota: Decimal,
    oprocentowana: bool | None = None,
) -> uslugi_pozyczka.WynikPozyczkiWspolnika:
    """„Pożyczka między spółką a wspólnikiem”: wpis pożyczki z komunikatem PCC (zwolnienie od
    pożyczki wspólnika, art. 9 pkt 10 lit. i; oprocentowana pożyczka dla wspólnika nie podlega PCC, art. 2 pkt 4
    lit. b, a od nieoprocentowanej ponad próg podatek płaci wspólnik, art. 4 pkt 7 ustawy o PCC).
    `oprocentowana` wymagane przy `dla_wspolnika`. `cfg` jak przy dywidendzie."""
    return uslugi_pozyczka.zapisz_pozyczke_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        kierunek=kierunek,
        wspolnik=wspolnik,
        data=data,
        kwota=kwota,
        oprocentowana=oprocentowana,
    )


def lista_pozyczek_wspolnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_pozyczka.WpisPozyczki, ...]:
    """Rejestr pożyczek między spółką a wspólnikami (okno, strona i CLI `place pozyczka-wspolnika lista`):
    czysty odczyt. `kontekst` przychodzi od wątku roboczego razem z każdym poleceniem."""
    return tuple(uslugi_pozyczka.lista(cfg, conn))


def usun_pozyczke_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
) -> None:
    """„Usuń pożyczkę” (okno i strona): ta sama funkcja co CLI `place pozyczka-wspolnika usun`,
    `uslugi.pozyczka_wspolnika.usun`."""
    uslugi_pozyczka.usun(cfg, conn, kontekst=kontekst, wpis_id=wpis_id)


# --- Rachunki bankowe ---
#
# `uslugi.bank.dodaj_rachunek`/`ustaw_rachunek_domyslny`/`dezaktywuj_
# rachunek`/`wiersze_rachunkow` istniały wcześniej, ale były
# nieosiągalne z okna: osiągalne z CLI (`bank rachunek dodaj/ustaw-domyslny/
# lista/dezaktywuj`), zero wywołań z `gui/**`. Bez domyślnego rachunku
# własnego `faktury.wystaw.wystaw` odmawia KAŻDEJ faktury
# sprzedaży, a jedyną drogą do jego dodania była linia poleceń — te
# cztery adaptery i ekran `gui/screens/rachunki_bankowe.py` są
# pierwszym wołającym z okna.


def pobierz_wiersze_rachunkow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszRachunku, ...]:
    """Czysty odczyt, bez filtra `wlasciciel_typ` — ekran pokazuje
    rachunki własne i kontrahentów w jednej tabeli naraz. Filtr
    „Wszystkich właścicieli" i paginacja (tabela
    „Akcje"/„Skąd bierze dane") zostają DO DOPISANIA — poza zakresem, nie obchodzone tutaj."""
    return uslugi_bank.wiersze_rachunkow(cfg, conn)


def dodaj_rachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wlasciciel_nazwa: str,
    iban: str,
    nazwa_banku: str | None = None,
    waluta: str,
    domyslny: bool = False,
) -> int:
    """`wlasciciel_typ` na stałe `'wlasny'` — ta sama decyzja, którą CLI
    podjęło w (`_polecenie_bank_rachunek_dodaj`, `__main__.py`):
    rachunki KONTRAHENTÓW w tej kartotece rodzą się z importu wyciągu i
    sprawdzenia białej listy (`zrodlo='import_z_banku'`/`'biala_lista'`),
    nie z ręcznego wpisania przez właściciela z tego ekranu — ręczne
    dopisywanie cudzego rachunku nie ma dziś żadnego wołającego nawet w
    warstwie usług poza testami. `wlasciciel_nip` zostaje `None` —
    `uslugi.bank.dodaj_rachunek` sam podstawia `cfg.firma_nip`."""
    return uslugi_bank.dodaj_rachunek(
        cfg,
        conn,
        kontekst=kontekst,
        wlasciciel_typ="wlasny",
        wlasciciel_nazwa=wlasciciel_nazwa,
        iban=iban,
        nazwa_banku=nazwa_banku,
        waluta=waluta,
        zrodlo="recznie",
        domyslny=domyslny,
    )


def ustaw_rachunek_domyslny(
    cfg: Konfiguracja, conn: sqlite3.Connection, rachunek_id: int, *, kontekst: Kontekst
) -> None:
    """Mutacja, której skutek opuszcza ten ekran:
    zmienia rachunek drukowany na KOLEJNEJ wystawianej fakturze
    sprzedaży (`faktury.wystaw._rachunek_wlasny_domyslny`), nie tylko
    stan tej tabeli — ekran pokazuje to zdaniem w oknie potwierdzenia po
    udanej zmianie, nie tylko odświeżeniem wiersza."""
    uslugi_bank.ustaw_rachunek_domyslny(cfg, conn, rachunek_id, kontekst=kontekst)


def dezaktywuj_rachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rachunek_id: int,
    *,
    kontekst: Kontekst,
    powod: str,
) -> None:
    """`bank.rachunki.dezaktywuj_rachunek` odmawia `BankError` z kodem
    `bank.rachunek_bankowy` dla rachunku DOMYŚLNEGO zanim dojdzie do
    CHECK-u schematu
    (`domyslny=0 OR aktywny=1`, migracja 0026 — dowiedzione wprost w
, `test_domyslny_ale_nieaktywny_jest_odrzucany_juz_przez_
    schemat`). Ekran wyłącza przycisk PRZED kliknięciem dla takiego
    wiersza (patrz `EkranRachunkiBankowe._selekcja_zmieniona`, ten sam
    wzorzec co „Zbądź" w `srodki_trwale.py`) — ten wyjątek jest tu
    złapaniem drugiej linii obrony, nie jedyną."""
    uslugi_bank.dezaktywuj_rachunek(cfg, conn, rachunek_id, kontekst=kontekst, powod=powod)


# --- Propozycje wpisów i salda wyciągów (migracja 0059) ---
#
# Okno, strona i CLI wołają te same funkcje `uslugi.bank` co rozstrzygnięcie
# dopasowań wyżej: rozpoznanie liczy `bank.reguly`, rozjazdy sald `bank.salda`
# (oba czyste odczyty), decyzje użytkownika idą przez `zatwierdz_propozycje`/
# `odrzuc_propozycje`. Sieci tu nie ma — kolejka `uslugi.kolejka.zlec` nie
# jest potrzebna.


def pobierz_propozycje_bankowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str | None = None,
    *,
    kontekst: Kontekst,
) -> tuple[bank_reguly.PropozycjaWpisu, ...]:
    """Czysty odczyt propozycji wpisów (`uslugi.bank.propozycje_wpisow`)
    — pozycje wyciągu bez faktury rozpoznane po mikrorachunku, rachunku
    składkowym albo regule tytułu, sygnatura jednolita z resztą
    wątku roboczego."""
    return uslugi_bank.propozycje_wpisow(cfg, conn, okres=okres)


def pobierz_pominiete_propozycje_bankowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str | None = None,
    *,
    kontekst: Kontekst,
) -> tuple[bank_reguly.PominietaPozycja, ...]:
    """Czysty odczyt pozycji, których propozycji nie ma przez rachunek bez złotych, z powodem
    (`uslugi.bank.pominiete_propozycje_wpisow`)."""
    return uslugi_bank.pominiete_propozycje_wpisow(cfg, conn, okres=okres)


def pobierz_decyzje_propozycji_bankowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str | None = None,
    *,
    kontekst: Kontekst,
) -> tuple[uslugi_bank.DecyzjaPropozycji, ...]:
    """Czysty odczyt rozstrzygniętych propozycji (`uslugi.bank.decyzje_propozycji`)
    z tego samego okresu co lista propozycji; ekran pokazuje je z przyciskiem
    cofnięcia."""
    del cfg, kontekst
    return uslugi_bank.decyzje_propozycji(conn, okres=okres)


def pobierz_rozjazdy_sald(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[bank_salda.RozjazdSalda, ...]:
    """Czysty odczyt rozjazdów sald wyciągów (`uslugi.bank.rozjazdy_sald`,
    `bank.salda`)."""
    del cfg
    return uslugi_bank.rozjazdy_sald(conn)


def pobierz_reguly_bankowe(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[bank_reguly.Regula, ...]:
    """Czysty odczyt reguł tytułów (`uslugi.bank.reguly_tytulow`)."""
    del cfg
    return uslugi_bank.reguly_tytulow(conn)


def dodaj_regule_bankowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wzorzec: str,
    rodzaj: str,
    etykieta: str,
) -> int:
    """Mutacja — okno/strona/CLI: `uslugi.bank.dodaj_regule` z wpisem w
    dzienniku. Odmowy pustego/powtórzonego wzorca i nieznanego rodzaju
    przechodzą jak każdy błąd domenowy (`router_bledow`)."""
    return uslugi_bank.dodaj_regule(
        cfg, conn, kontekst=kontekst, wzorzec=wzorzec, rodzaj=rodzaj, etykieta=etykieta
    )


def usun_regule_bankowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, regula_id: int, *, kontekst: Kontekst
) -> None:
    """Mutacja — `uslugi.bank.usun_regule`; nieznane id to odmowa
    `bank.regula_nieznana`, nie ciche nicnierobienie."""
    uslugi_bank.usun_regule(cfg, conn, regula_id, kontekst=kontekst)


def zatwierdz_propozycje_bankowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    kontekst: Kontekst,
    okres: str | None = None,
    rodzaj_wplaty: str | None = None,
    data_wplaty: str | None = None,
    podzial: Mapping[str, str] | None = None,
) -> uslugi_bank.WynikZatwierdzeniaPropozycji:
    """Mutacja — `uslugi.bank.zatwierdz_propozycje`: dla podatku tworzy wpłatę
    (albo dowiązuje istniejącą ręczną) tą samą usługą co `podatki wplata
    dodaj`; dla przelewu ZUS wymaga podziału na rodzaje składek, którego suma jest równa przelewowi. Okres,
    rodzaj i podział nieznane z tytułu są odmawiane z komunikatem, nigdy nie zgadywane.
    Odmowy przechodzą bez zmian przez `router_bledow`."""
    return uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst,
        okres=okres,
        rodzaj_wplaty=rodzaj_wplaty,
        data_wplaty=data_wplaty,
        podzial=podzial,
    )


def odrzuc_propozycje_bankowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> None:
    """Mutacja — `uslugi.bank.odrzuc_propozycje`; odrzucenie wymaga istniejącej
    propozycji (`cfg` potrzebne do jej odczytania)."""
    uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=kontekst)


def cofnij_decyzje_propozycji_bankowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> str | None:
    """Mutacja — `uslugi.bank.cofnij_decyzje_propozycji`: cofa zatwierdzenie
    albo odrzucenie. Wpłatę utworzoną przez zatwierdzenie usuwa, wpłatę tylko
    dowiązaną odpina; pozycja wraca do nierozliczonych. Zwraca zdanie o nkup, jeśli usunięcie wpłat je ma."""
    return uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=kontekst)


def rozstrzygnij_rozjazd_salda_bankowy(
    cfg: Konfiguracja, conn: sqlite3.Connection, wyciag_id: int, *, uzasadnienie: str, kontekst: Kontekst
) -> None:
    """Mutacja — `uslugi.bank.rozstrzygnij_rozjazd_salda`: decyzja użytkownika
    o aktualnym rozjeździe sald wyciągu; pozycje nie są przepinane. `cfg`
    nieużywane, sygnatura jednolita z pozostałymi mutacjami bankowymi."""
    uslugi_bank.rozstrzygnij_rozjazd_salda(conn, wyciag_id, uzasadnienie=uzasadnienie, kontekst=kontekst)


# --- Wyliczenia ---


def pobierz_wyliczenia_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_rozliczenie.WyliczeniaMiesiaca:
    """Czysty odczyt — `uslugi.rozliczenie.wyliczenia_miesiaca` sama nie
    przyjmuje `Kontekst` i niczego nie zapisuje (:
    wyliczenie jest czynnością ulotną, `policzono_ts` zostaje pusty).
    Ekran gestuje WYWOŁANIE tej funkcji, nie jej wnętrze: sprawdza
    `stan.kroki[3]` (z `pobierz_stan_rozliczenia_miesiaca`, już
    istniejącym) PRZED zleceniem tego polecenia — brak stawek (stan 9
    ekranu) i miesiąc poza zakresem księgi (stan 4) nie wołają tej
    funkcji w ogóle, więc `podatki.brak_stawek_dla_roku` nie musi tu być
    łapany osobno."""
    return uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, okres)


# --- Wysyłki ---


def pobierz_wysylki_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_rozliczenie.WysylkiMiesiaca:
    """Czysty odczyt — `uslugi.rozliczenie.wysylki_miesiaca` sama czyta
    `stan_miesiaca` dla `zablokowane`/`powod_blokady`/`cele_nawigacji`,
    więc ekran NIE liczy tych trzech pól drugi raz z osobna. Akcja
    wysyłki (`wyslij_jpk_v7m`) i dane do dialogu potwierdzenia
    (`pobierz_dane_okresu_jpk`) już istnieją — ten adapter jest jedynym
    nowym potrzebnym pod ten ekran."""
    return uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, okres)


def pobierz_zlozenia_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> tuple[uslugi_zlozenia.Zlozenie, ...]:
    """Czysty odczyt rejestru złożeń za okres (ZUS, e-Deklaracje, CEIDG).

    Lista miesiąca pokazuje złożenia za ten miesiąc, roczne za rok, który go obejmuje (PIT-36L za 2026 jest na liście
    każdego miesiąca 2026), i bez okresu (CEIDG-1), bo tych nie wolno ukryć. Tor JPK i KSeF ma na tym ekranie własne
    panele, więc czytamy samą tabelę `zlozenie`, nie widok `v_zlozenie` — inaczej JPK pokazywałby się dwa razy."""
    rok = okres[:4]
    roczne = () if rok == okres else uslugi_zlozenia.lista(conn, okres=rok)
    bez_okresu = tuple(z for z in uslugi_zlozenia.lista(conn) if z.okres is None)
    return uslugi_zlozenia.lista(conn, okres=okres) + roczne + bez_okresu


def odnotuj_zlozenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    kanal: str,
    rodzaj: str,
    zlozono: str,
    status: str,
    okres: str | None,
    identyfikator: str | None,
    kwota: str | None,
    sciezka_potwierdzenia: str | None,
    uwagi: str | None,
) -> int:
    """Odhaczenie dokumentu złożonego poza programem.

    `zrodlo` jest tu na sztywno `'recznie'` i okno nie daje go zmienić:
    wpis z okna powstaje dlatego, że człowiek złożył dokument w cudzym
    portalu. Wartość `'program'` należy do torów, które program wysyła
    sam, i nie wolno jej wyklikać."""
    uslugi_zus.sprawdz_reczne_zlozenie(cfg, conn, kanal=kanal, rodzaj=rodzaj, okres=okres)
    return uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal=kanal,
        rodzaj=rodzaj,
        zlozono=zlozono,
        status=status,
        zrodlo="recznie",
        okres=okres,
        identyfikator=identyfikator,
        kwota=kwota,
        sciezka_potwierdzenia=sciezka_potwierdzenia,
        uwagi=uwagi,
    )


def zmien_status_zlozenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    id_wpisu: int,
    status: str,
    kontekst: Kontekst,
) -> None:
    """Zmiana stanu odnotowanego złożenia (np. `odrzucone` po decyzji urzędu).

    Ta sama funkcja co `zlozenia status` w wierszu poleceń: wpis zostaje w rejestrze,
    a zmiana idzie do dziennika zdarzeń w tej samej transakcji."""
    del cfg
    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst, id_wpisu=id_wpisu, status=status)


def pobierz_platnosci_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_rozliczenie.PlatnosciMiesiaca:
    """Czysty odczyt — `uslugi.rozliczenie.platnosci_miesiaca` (/)
    sama czyta `stan_miesiaca` dla `zablokowane`/`powod_blokady` (krok 5,
    Wysyłki — NIE krok 6, decyzja w jej docstringu), więc ten adapter
    nie liczy nic drugi raz, tak samo jak `pobierz_wyliczenia_miesiaca`/
    `pobierz_wysylki_miesiaca` wyżej.

    Krok 6 „Płatności” (kreator „Rozliczenie miesiąca") korzysta z
    własnej funkcji usługowej, a ten adapter jest jej jedynym wołającym
    poza testami.

    `uslugi.podatki.dane_platnosci`/`Zobowiazanie`/`DanePlatnosci`
    WYGLĄDA jak duplikat (ten sam kształt, ta sama zależność od
    `odbiorca_urzedu_skarbowego`) — ale NIE JEST: tamta obsługuje
    zakładkę `Podatki i deklaracje > Płatności` (ISTNIEJĄCEGO ekranu
    „Podatki”), nie krok 6 tego kreatora.
    Zakładka „Płatności” świadomie NIE pokazuje prawdziwego numeru rachunku
    (`instrukcja_rachunku`, zdanie zamiast numeru — `EkranPodatki`
    już dziś odmawia zgadywania mikrorachunku), podczas gdy krok 6
    świadomie POKAZUJE prawdziwy numer (`podatki.mikrorachunek
    .numer_z_odstepami`) — to są dwa różne, świadome rozstrzygnięcia
    projektowe dla dwóch różnych miejsc w programie, nie dwie drogi do
    tej samej liczby. `dane_platnosci` zostaje NIEPODŁĄCZONA tutaj —
    zakładka „Podatki > Płatności” to osobne, wciąż
    niezrobione zadanie, zgłoszone, nie załatwione przy okazji tego."""
    return uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, okres)


def pobierz_prognoze_gotowki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> uslugi_prognoza_gotowki.PrognozaGotowki:
    """Czysty odczyt prognozy gotówki na 30 i 90 dni (ekran „Prognoza
    gotówki”) — `uslugi.prognoza_gotowki.prognoza_gotowki` czyta
    wyłącznie bazę i woła istniejące wyliczenia programu; ta sama
    funkcja co CLI `prognoza gotowki`."""
    return uslugi_prognoza_gotowki.prognoza_gotowki(cfg, conn)


def pobierz_ile_odlozyc(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> uslugi_ile_odlozyc.DaneIleOdlozyc:
    """Czysty odczyt rezerwy miesiąca dla ekranu „Ile odłożyć” (okno i
    strona): `uslugi.ile_odlozyc.ile_odlozyc`, ta sama funkcja co pod CLI
    `podatki ile-odlozyc`. `dzisiaj` podaje wołający (strona: zegar strony),
    domyślnie zegar systemu."""
    return uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, okres, dzisiaj=dzisiaj)


def pobierz_zestawienie_nalezne_wplacone(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> uslugi_ile_odlozyc.DaneZestawieniaRocznego:
    """Czysty odczyt zestawienia „należne a wpłacone na dziś” za `rok` —
    `uslugi.ile_odlozyc.zestawienie_roczne`, ta sama funkcja co pod CLI
    `podatki ile-odlozyc`. `dzisiaj` jak w `pobierz_ile_odlozyc`."""
    return uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, rok, dzisiaj=dzisiaj)


def pobierz_platnosci_miesiaca_z_kodem(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> tuple[uslugi_rozliczenie.PlatnosciMiesiaca, dict[str, str]]:
    """Krok 6 i przy każdej pozycji powód, dla którego kodu QR nie ma: wynik
    `pobierz_platnosci_miesiaca` i `uslugi.przelew_qr.powody_braku_kodu` (rodzaj
    → powód, pusty, gdy kod powstanie). Okno i strona pokazują przycisk „Kod QR”
    tylko przy pustym powodzie, więc o przycisku nie decydują same."""
    platnosci = pobierz_platnosci_miesiaca(cfg, conn, okres, kontekst=kontekst)
    return platnosci, uslugi_przelew_qr.powody_braku_kodu(cfg, conn, platnosci)


def zapisz_kod_qr_przelewu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    rodzaj: str,
    *,
    kontekst: Kontekst,
) -> uslugi_przelew_qr.KodPrzelewu:
    """Zapis kodu QR przelewu (PNG, standard ZBP 2D) dla JEDNEJ pozycji
    kroku 6 — wspólna droga przycisku „Kod QR” w oknie i przycisku
    pobrania na stronie; CLI (`podatki qr-przelew`) woła
    `uslugi.przelew_qr.generuj` wprost, więc plik w
    `20_BIEZACE/<rok>/przelewy/`, wpis
    `qr_przelew_zapisany` w dzienniku zdarzeń i tekst wyniku
    (`uslugi.przelew_qr.opis_wyniku`) są te same niezależnie od powłoki.
    Ekran podaje `okres`, który ma wpisany w polu, i `rodzaj` pozycji
    z klikniętego wiersza tabeli — adapter niczego nie liczy i niczego
    nie uzupełnia."""
    return uslugi_przelew_qr.generuj(cfg, conn, okres, rodzaj, kontekst=kontekst)


def pobierz_podsumowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> uslugi_podsumowanie.DanePodsumowania:
    """Czysty odczyt podsumowania miesiąca (`uslugi.podsumowanie
    .dane_podsumowania`) — tekst jest w wyniku, więc okno i strona
    pokazują dokładnie ten sam napis co CLI i PDF. `dzisiaj` pozwala
    stronie podać dzień swojego zegara; puste znaczy „dziś”."""
    return uslugi_podsumowanie.dane_podsumowania(cfg, conn, okres, dzisiaj=dzisiaj)


def zapisz_podsumowanie_pdf(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> Path:
    """PDF podsumowania miesiąca (`uslugi.podsumowanie.zapisz_pdf`) —
    wspólna droga przycisku w oknie i POST-u na stronie; CLI woła tę samą
    funkcję wprost, więc plik w `20_BIEZACE/<rok>/podsumowania/`, wpis
    `podsumowanie_pdf_zapisane` w dzienniku zdarzeń i treść dokumentu są
    te same niezależnie od powłoki."""
    return uslugi_podsumowanie.zapisz_pdf(
        cfg, conn, okres, kontekst=kontekst, dzisiaj=dzisiaj
    )


def wyslij_podsumowanie_email(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    odbiorcy: tuple[str, ...],
    *,
    kontekst: Kontekst,
    tresc: str | None = None,
    klient: uslugi_mail.KlientSMTP | None = None,
) -> uslugi_mail.WynikWysylkiWiadomosci:
    """Podsumowanie miesiąca mailem — `uslugi.podsumowanie.wyslij_email`.
    `klient` to transport wstrzykiwany w testach; kolejka i okno go nie
    podają. Strona zleca ten adapter rodzajem `podsumowanie_email` przez
    `uslugi.kolejka.zlec` (strona nie ma sieci), okno i wiersz poleceń
    wołają go wprost — połączenie SMTP następuje wyłącznie na polecenie
    właściciela, rodzaj nie jest nigdzie zaplanowany w tle."""
    return uslugi_podsumowanie.wyslij_email(
        cfg,
        conn,
        okres,
        odbiorcy=odbiorcy,
        kontekst=kontekst,
        tresc=tresc,
        klient=klient,
    )


# --- Płatności ---


def pobierz_dane_platnosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_podatki.DanePlatnosci:
    """Adapter pod zadanie zgłoszone (nie załatwione) przy `pobierz_
    platnosci_miesiaca` wyżej — `uslugi.podatki.dane_platnosci` czekała
    bez ŻADNEGO wołającego poza własnymi testami (/).

    Bliźniak `pobierz_platnosci_miesiaca`, NIE jego zamiennik: obie
    funkcje wołają ten sam `odbiorca_urzedu_skarbowego`, ale ten adapter
    wraca `DanePlatnosci` z `Zobowiazanie.instrukcja_rachunku` (zdanie
    zamiast numeru rachunku) i `status` jako gotowy polski napis — to
    świadomie inny kształt niż krok 6 kreatora (prawdziwy mikrorachunek,
    `Literal` statusu), patrz uzasadnienie w docstringu `uslugi.podatki.
    dane_platnosci` i `pobierz_platnosci_miesiaca` wyżej. Różnicy między
    tymi dwoma miejscami NIE wolno zacierać.

    `dzisiaj=date.today` liczone tutaj, nie w ekranie — `gui/screens/
    **` nie zna dzisiejszej daty, to fakt czasu wykonania polecenia, nie
    dana z formularza (ten sam powód co `na_dzien=... or date.today`
    w `pobierz_dane_profili_podatkowych` wyżej)."""
    return uslugi_podatki.dane_platnosci(cfg, conn, okres, dzisiaj=date.today())


# --- Składka zdrowotna i ZUS ---
#
# Trzy adaptery pod trzy funkcje usługowe, które zostawił świadomie
# NIEPODŁĄCZONE (patrz historia w `dane_platnosci`/`pobierz_dane_platnosci`
# wyżej — ten sam kształt luki: gotowa usługa, zakładka jeszcze nie
# zbudowana). Zakładka teraz istnieje (`gui/screens/podatki.py`), więc te
# trzy przestają czekać.


def pobierz_dane_skladki_zdrowotnej(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, *, kontekst: Kontekst
) -> DaneSkladkiZdrowotnej:
    """Czysty odczyt — komplet danych zakładki „Składka zdrowotna i ZUS”
    jednym poleceniem, tak samo jak `pobierz_dane_
    zaliczki`/`pobierz_dane_platnosci` wyżej dla swoich zakładek.

    `dzisiaj=date.today` liczone tutaj z tego samego powodu co w
    `pobierz_dane_platnosci` wyżej — fakt czasu wykonania, nie dana z
    formularza."""
    return uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, miesiac, dzisiaj=date.today())


def pobierz_regule_obowiazujaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, klucz: str, miesiac: str, *, kontekst: Kontekst
) -> tuple[Regula, ...]:
    """Obsługa linku `Pokaż źródła ›` przy rubryce karty „Jak obliczono
    składkę?”.

    `klucz` przychodzi z `RubrykaWyliczenia.klucz` — ekran go tylko
    PRZENOSI, nie zna jego znaczenia (dokładnie jak już dziś robi to z
    `RubrykaWyliczenia.zrodlo`). Musi tak być: klucz rubryki „Stopa
    składki” zależy od profilu podatkowego miesiąca, nie jest stałą,
    więc `gui/screens/**` nie ma skąd go odtworzyć sam, nawet znając
    etykietę rubryki.

    `na_dzien` liczony tu z `miesiac` (pierwszy dzień) — TA SAMA data,
    na którą `dane_skladki_zdrowotnej` sama odpytała `rejestr_regul` przy
    budowaniu tej rubryki (`uslugi/podatki.py`, `pierwszy_dzien`). Link
    „Pokaż źródła” ma pokazać regułę faktycznie użytą w wyliczeniu, nie
    regułę obowiązującą dziś — dla miesięcy z przeszłości to bywa różnica."""
    na_dzien = date(int(miesiac[:4]), int(miesiac[5:7]), 1)
    return uslugi_podatki.zrodla_reguly(cfg, conn, klucz, na_dzien)


def pobierz_prog_uzasadnienia_korekty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> Decimal:
    """Próg z art. 81 § 2b OP na dziś dla napisu przy polu uzasadnienia korekty w oknie
    i na stronie. Dzień ten sam, na który PIT-36L i JPK sprawdzają nadpłatę, czyli
    data wytworzenia pliku, a ta jest dziś."""
    return uslugi_podatki.prog_uzasadnienia_korekty(cfg, conn, na_dzien=date.today())


def zapisz_wydruk_skladki(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, *, kontekst: Kontekst
) -> Path:
    """Obsługa przycisku `Drukuj podsumowanie` zakładki „Składka zdrowotna
    i ZUS” — wzorzec
    `zapisz_wydruk_zaliczki` wyżej: ekran podaje `miesiac`, który już ma
    wpisany w polu zakładki, adapter wylicza z niego to, czego naprawdę
    potrzebuje wywołanie domenowe (`rok_skladkowy`, `skladka_roczna
    .rok_skladkowy_dla` — ta sama, jedna definicja roku składkowego,
    którą liczy `dane_skladki_zdrowotnej`), zamiast dokładać ekranowi
    drugie pole tylko po to, żeby przepisało to, co już wie."""
    rok_skladkowy = skladka_roczna.rok_skladkowy_dla(miesiac)
    return uslugi_podatki.zapisz_wydruk_skladki(
        cfg, conn, rok_skladkowy=rok_skladkowy, dzis=date.today()
    )


def pobierz_miesiace_roku(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> list[str]:
    """`kpir.zamkniecie_roku.miesiace_roku` rzuca `kpir.rok_niekompletny`
    (nie zwraca pustej listy), gdy rok nie ma JESZCZE żadnego wpisu KPIR
    — stan początku roku, nie awaria. Bez tego złapania każde eager
    odświeżenie tego ekranu na świeżej księdze pokazywałoby okno błędu
    „Rok {rok} nie ma żadnych wpisów KPIR." przy KAŻDYM starcie programu
    (zmierzone: `test_gui_router_bledow.py` na pustej testowej bazie —
    dwa dodatkowe okna zamiast jednego).

    Gdy rok MA choć jeden wpis, zwraca WSZYSTKIE dwanaście miesięcy
    kalendarzowych, nie tylko te z danymi (zmierzone przy) — każdy
    wywołujący, który zakłada "ostatni element = ostatni miesiąc Z
    DANYMI", zakłada źle; `zamkniecia._pokaz_miesiace` bierze `[-1]`
    właśnie jako grudzień, nie jako "ostatni z treścią"."""
    try:
        return kpir_zamkniecie_roku.miesiace_roku(conn, rok)
    except KpirError:
        return []


def zamknij_miesiac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    mimo_ostrzezen: bool = False,
    uzasadnienie: str | None = None,
) -> list[Path]:
    return uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg,
        conn,
        okres,
        kontekst=kontekst,
        mimo_ostrzezen=mimo_ostrzezen,
        uzasadnienie=uzasadnienie,
    )


@dataclass(frozen=True)
class WynikDomknieciaMiesiaca:
    """Skutek kliknięcia „Zamknij miesiąc" w kroku 7 — JEDEN kształt dla
    obu torów księgowych.

    Ekran nie ma prawa pytać o formę prawną po to, żeby wiedzieć, co
    napisać po udanej operacji (reguła twarda 4). Pyta ten adapter, a
    dostaje gotowe zdanie i odpowiedź na jedno pytanie: czy to była
    pieczęć."""

    okres: str
    #: `True` wyłącznie dla pieczęci miesiąca w torze KPiR
    #: (`uslugi.kpir.zamknij_miesiac_i_eksportuj`). Miękkie domknięcie
    #: miesiąca spółki (`uslugi.rozliczenie.domknij_miesiac`, wymaganie
    # jest ODWRACALNE i ekran nie ma prawa nazwać go
    #: nieodwracalnym — dekret do domkniętego miesiąca nadal wolno
    #: dopisać, a księgi zamyka się za OKRES obrotowy (art. 12 ust. 2
    #: ustawy o rachunkowości).
    nieodwracalne: bool
    komunikat: str


def domknij_miesiac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    mimo_ostrzezen: bool = False,
    uzasadnienie: str | None = None,
) -> WynikDomknieciaMiesiaca:
    """WYJĄTEK 5 z pięciu od zasady „zero decyzji" tego pliku (lista
    w nagłówku modułu;, /).

    Krok 7 z siedmiu ma DWIE różne czynności pod jednym przyciskiem:
    w torze KPiR pieczęć miesiąca z sumą kontrolną i eksportami
    audytowymi (`uslugi.kpir.zamknij_miesiac_i_eksportuj`), w torze
    ksiąg rachunkowych MIĘKKIE domknięcie ze śladem w dzienniku
    (`uslugi.rozliczenie.domknij_miesiac`). Żadna z nich
    nie ma prawa zawołać drugiej: obie zaczynają się od własnej bramy,
    a `domknij_miesiac` wprost ODMAWIA torowi KPiR
    (`KonfiguracjaError`).

    Do tej poprawki przycisk kroku 7 wołał BEZWARUNKOWO gałąź KPiR-ową.
    Dla spółki `stan_miesiaca` daje `mozna_zamknac=True`, więc przycisk
    się WŁĄCZAŁ, dialog obiecywał operację „NIEODWRACALNĄ" (dla spółki
    odwracalną), a kliknięcie kończyło się odmową usługi — krok 7 z
    siedmiu był dla spółki w oknie nieosiągalny.

    Pytanie o tor idzie przez `prowadzi_ksiegi_handlowe`, nie przez
    `cfg.rodzaj_ksiegi` — ten sam predykat, co w pozostałych czterech
    wyjątkach i co w wierszu poleceń."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        obchodzone = uslugi_rozliczenie.domknij_miesiac(
            cfg, conn, okres, kontekst=kontekst, mimo_ostrzezen=mimo_ostrzezen, uzasadnienie=uzasadnienie
        )
        komunikat = (
            f"Miesiąc {okres} został domknięty — dowodem jest wpis "
            f"{uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA} w "
            "dzienniku zdarzeń, nie ten komunikat. To NIE jest pieczęć: "
            "dekret do tego miesiąca nadal wolno dopisać, bo księgi "
            "zamyka się za okres obrotowy."
        )
        if obchodzone:
            komunikat += (
                f" Domknięto wbrew {len(obchodzone)} ostrzeżeniom — ich lista "
                "poszła do dziennika razem z uzasadnieniem."
            )
        return WynikDomknieciaMiesiaca(
            okres=okres, nieodwracalne=False, komunikat=komunikat
        )
    pliki = uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, okres, kontekst=kontekst, mimo_ostrzezen=mimo_ostrzezen, uzasadnienie=uzasadnienie
    )
    return WynikDomknieciaMiesiaca(
        okres=okres,
        nieodwracalne=True,
        komunikat=(
            f"Miesiąc {okres} został zamknięty, a eksporty audytowe zapisane "
            f"({len(pliki)} plików)."
        ),
    )


@dataclass(frozen=True)
class GotowoscRoku:
    """Widok „czy wolno zamknąć rok" złożony WYŁĄCZNIE z istniejących
    odczytów (`kpir.zamkniecie_roku.wartosc_remanentu`/`miesiace_roku`,
    `uslugi.zamkniecie_okresu.czy_miesiac_zamkniety`) plus wynik dwóch bramek, które i
    tak zawoła `uslugi.kpir.zamknij_rok_i_eksportuj`
    (`kpir.zamkniecie_roku.waliduj_kompletnosc_roku` przez `zamknij_rok`,
    `uslugi.rozliczenie.waliduj_gotowosc_roku` bezpośrednio). Ten typ
    NICZEGO nie rozstrzyga sam — pakuje gotowe fakty i gotowe komunikaty
    tych bramek pod jeden ekran, żeby dało się pokazać listę warunków ze
    stanem każdego z osobna PRZED kliknięciem (punkt 1
    zadania), zamiast czekać na wyjątek po fakcie."""

    rok: int
    zamkniety: bool
    remanent_poczatkowy_obecny: bool
    remanent_koncowy_obecny: bool
    #: Wartość gotowa do pokazania („45 000,00", `core.kwoty.formatuj_kwote`)
    #: albo pusty napis, gdy remanentu tego typu jeszcze nie ma. Napis, nie
    #: `Decimal` — importu `decimal` w `gui/**` nie wolno (reguła 3), a ekran
    #: i tak tylko wyświetla, nie liczy.
    remanent_poczatkowy_tekst: str
    remanent_koncowy_tekst: str
    #: Powód, dla którego NIE wolno dziś wpisać remanentu początkowego —
    #: pusty, gdy wolno. Jedyny obchodzalny dziś przypadek: rok ma już
    #: wpisy KPIR, a remanentu początkowego wśród nich nie ma (musiałby być
    #: pozycją nr 1 księgi — `kpir.model.zapisz_remanent_poczatkowy`).
    #: Liczone tu, PRZED kliknięciem, żeby ekran pokazał stan, nie okno
    #: błędu po fakcie.
    remanent_poczatkowy_blokada: str
    #: Zdanie, dlaczego remanentu końcowego nie zapisze się na 31.12 (przyszła data albo dzień zakończenia
    #: działalności w roku). Puste, gdy wolno; ekran gasi przycisk tym tekstem.
    remanent_koncowy_blokada: str
    #: (okres, zamkniety) dla każdego miesiąca roku w zakresie księgi.
    miesiace: tuple[tuple[str, bool], ...]
    #: Komunikat `kpir.rok_niekompletny` — puste, gdy rok jest kompletny
    #: (oba remanenty + wszystkie miesiące zamknięte).
    powod_niekompletnosci: str
    #: Komunikat odmowy roku (`rozliczenie.rok_niegotowy`) — puste, gdy nie ma nierozstrzygniętych
    #: blokad w żadnym zamkniętym miesiącu. Sprawdzane TYLKO, gdy rok jest
    #: już kompletny i nie trwa (ta sama kolejność co `zamknij_rok_i_eksportuj`).
    powod_niegotowosci: str
    mozna_zamknac: bool


def pobierz_gotowosc_roku(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> GotowoscRoku:
    zamkniety = kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok)
    wartosc_poczatkowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "poczatkowy")
    wartosc_koncowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "koncowy")
    remanent_poczatkowy_obecny = wartosc_poczatkowy is not None
    remanent_koncowy_obecny = wartosc_koncowy is not None
    remanent_poczatkowy_tekst = (
        formatuj_kwote(wartosc_poczatkowy) if wartosc_poczatkowy is not None else ""
    )
    remanent_koncowy_tekst = (
        formatuj_kwote(wartosc_koncowy) if wartosc_koncowy is not None else ""
    )
    # Ten sam wyjątek co w `pobierz_miesiace_roku` wyżej, złapany
    # osobno tutaj — inny adapter, inne wywołanie `miesiace_roku`.
    try:
        miesiace = tuple(
            (okres, uslugi_zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres))
            for okres in kpir_zamkniecie_roku.miesiace_roku(conn, rok)
        )
    except KpirError:
        miesiace = ()

    remanent_poczatkowy_blokada = ""
    if not remanent_poczatkowy_obecny and miesiace:
        remanent_poczatkowy_blokada = (
            f"W księdze roku {rok} są już wpisy sprzed remanentu — "
            "remanent początkowy musiałby być pozycją nr 1, więc program "
            "odmówi zapisu. Poprawka wymaga zmiany kolejności wpisów, nie "
            "samego formularza."
        )

    powod_niekompletnosci = ""
    if not zamkniety:
        try:
            kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)
        except KpirError as blad:
            powod_niekompletnosci = str(blad)

    powod_niegotowosci = "" if zamkniety else uslugi_kpir.powod_trwania_roku(cfg, conn, rok)
    if not zamkniety and not powod_niekompletnosci and not powod_niegotowosci:
        try:
            uslugi_rozliczenie.waliduj_gotowosc_roku(cfg, conn, rok)
        except RozliczenieError as blad:
            powod_niegotowosci = str(blad)

    remanent_koncowy_blokada = (
        "" if remanent_koncowy_obecny else uslugi_kpir.blokada_remanentu_koncowego(cfg, conn, rok)
    )
    return GotowoscRoku(
        rok=rok,
        zamkniety=zamkniety,
        remanent_poczatkowy_obecny=remanent_poczatkowy_obecny,
        remanent_koncowy_obecny=remanent_koncowy_obecny,
        remanent_poczatkowy_tekst=remanent_poczatkowy_tekst,
        remanent_koncowy_tekst=remanent_koncowy_tekst,
        remanent_poczatkowy_blokada=remanent_poczatkowy_blokada,
        remanent_koncowy_blokada=remanent_koncowy_blokada,
        miesiace=miesiace,
        powod_niekompletnosci=powod_niekompletnosci,
        powod_niegotowosci=powod_niegotowosci,
        mozna_zamknac=(
            not zamkniety and not powod_niekompletnosci and not powod_niegotowosci
        ),
    )


def zamknij_rok(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> uslugi_kpir.WynikZamknieciaRokuIEksportu:
    return uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, rok, kontekst=kontekst)


def zapisz_remanent_poczatkowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    data_spisu: date,
    # Gotowy z `core.kwoty.parsuj_kwote` wywołanego W EKRANIE, nie tutaj.
    wartosc: Decimal,
    *,
    kontekst: Kontekst,
    #: pozycje spisu z natury (ekran je buduje z `core.kwoty.
    # parsuj_kwote`, ten wrapper tylko przekazuje dalej — `kpir_model.
    # PozycjaRemanentu` jest dataclassem, nie `decimal`, więc typ tu jest
    # dozwolony bez łamania reguły 3). `None` (domyślne) — patrz
    # `uslugi.kpir.zapisz_remanent_i_eksportuj`: odmowa zapisu remanentu
    # BEZ pozycji jest zadaniem ekranu/CLI, nie tego wrappera.
    pozycje: list[kpir_model.PozycjaRemanentu] | None = None,
) -> uslugi_kpir.WynikRemanentu:
    return uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=rok,
        data_spisu=data_spisu,
        wartosc=wartosc,
        pozycje=pozycje,
    )


# --- Zakończenie działalności: data, spis z natury na ten dzień, wykaz ---
#
# Te same funkcje co `python -m eliczydlo dzialalnosc ...` (`uslugi.zakonczenie`).
# Spis przyjmuje pozycje jako teksty `NAZWA:ILOSC:JM:CENA:STAWKA_VAT:ZBIOR`, nie obiekty:
# tekst przechodzi przez łącze zdalne bez rejestru typów, a parsuje go ta sama
# funkcja usługi, co w CLI.


def pobierz_stan_zakonczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> uslugi_zakonczenie.StanZakonczenia:
    return uslugi_zakonczenie.stan_zakonczenia(cfg, conn)


def zapisz_zakonczenie_dzialalnosci(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_zakonczenia: date,
    *,
    kontekst: Kontekst,
) -> uslugi_zakonczenie.WynikZakonczenia:
    return uslugi_zakonczenie.zapisz_zakonczenie(cfg, conn, data_zakonczenia, kontekst=kontekst)


def sumy_spisu_zakonczenia(wiersze: tuple[str, ...], *, spis_pusty: bool) -> tuple[Decimal, Decimal]:
    """Wartość i VAT spisu z natury przed zapisem: pytanie w oknie i podgląd na stronie pokazują to, co zapisze usługa.
    Czysty odczyt z wierszy i zgody na spis pusty, bez bazy; odmowa jest ta sama co przy zapisie."""
    return uslugi_zakonczenie.sumy_spisu(wiersze, spis_pusty=spis_pusty)


def zapisz_spis_zakonczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wiersze: tuple[str, ...],
    *,
    kontekst: Kontekst,
    spis_pusty: bool,
) -> uslugi_zakonczenie.WynikSpisu:
    return uslugi_zakonczenie.zapisz_spis_zakonczenia(
        cfg, conn, wiersze, kontekst=kontekst, spis_pusty=spis_pusty
    )


def pobierz_wykaz_zakonczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wyplacone_wspolnikom: str | None = None,
) -> uslugi_zakonczenie.WykazZakonczenia:
    """Kwota wypłaconych wspólnikom przychodzi tekstem z pola okna, strony albo CLI i jest zamieniana
    tu, tak jak kwoty w pozostałych adapterach. Pusty tekst to brak kwoty."""
    kwota = (
        parsuj_kwote(wyplacone_wspolnikom)
        if wyplacone_wspolnikom is not None and wyplacone_wspolnikom.strip()
        else None
    )
    return uslugi_zakonczenie.wykaz_skladnikow(cfg, conn, wyplacone_wspolnikom=kwota)


def pobierz_stan_przeksztalcenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> uslugi_przeksztalcenie.StanPrzeksztalcenia:
    return uslugi_przeksztalcenie.stan(cfg, conn)


def zapisz_przeksztalcenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_wpisu: date,
    *,
    kontekst: Kontekst,
) -> uslugi_przeksztalcenie.WynikPrzeksztalcenia:
    return uslugi_przeksztalcenie.zapisz(cfg, conn, data_wpisu, kontekst=kontekst)


def korekta_przeksztalcenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_wpisu: date,
    *,
    kontekst: Kontekst,
) -> uslugi_przeksztalcenie.WynikKorekty:
    return uslugi_przeksztalcenie.korekta(cfg, conn, data_wpisu, kontekst=kontekst)


def zapisz_spis_przeksztalcenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wiersze: tuple[str, ...],
    *,
    kontekst: Kontekst,
    spis_pusty: bool,
) -> uslugi_zakonczenie.WynikSpisu:
    return uslugi_przeksztalcenie.zapisz_spis(
        cfg, conn, wiersze, kontekst=kontekst, spis_pusty=spis_pusty
    )


def pobierz_wykaz_przeksztalcenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[kpir_srodki_trwale.WierszWykazu, ...]:
    return uslugi_przeksztalcenie.wykaz(cfg, conn)


def tekst_niezgodnosci_ciaglosci(ciaglosc: kpir_model.CiaglaoscRemanentow) -> str:
    """Zdanie o remanencie początkowym niezgodnym z końcowym roku poprzedniego: okno pokazuje ten sam tekst co
    wiersz poleceń (`kpir.model.tekst_niezgodnosci_ciaglosci`), z obiema kwotami i różnicą."""
    return kpir_model.tekst_niezgodnosci_ciaglosci(ciaglosc)


def zapisz_remanent_koncowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    data_spisu: date,
    wartosc: Decimal,  # patrz `zapisz_remanent_poczatkowy` wyżej
    *,
    kontekst: Kontekst,
    pozycje: list[kpir_model.PozycjaRemanentu] | None = None,  # jw.
) -> uslugi_kpir.WynikRemanentuKoncowego:
    return uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=rok,
        data_spisu=data_spisu,
        wartosc=wartosc,
        pozycje=pozycje,
    )


def zapisz_remanent_miesieczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    miesiac: str,
    wartosc: str,  # kwota napisem, jak w oknie i na stronie; parsuje ją tu `core.kwoty.parsuj_kwote`
    *,
    kontekst: Kontekst,
) -> int:
    """Remanent na koniec miesiąca (art. 44 ust. 2 PIT) dla okna i strony. Ta sama usługa co CLI."""
    from eliczydlo.core.kwoty import parsuj_kwote

    return uslugi_kpir.zapisz_remanent_miesieczny(
        cfg, conn, kontekst=kontekst, miesiac=miesiac, wartosc=parsuj_kwote(wartosc)
    )


def wycofaj_remanent_miesieczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    kontekst: Kontekst,
) -> Decimal:
    """Wycofanie błędnie zapisanego remanentu miesięcznego dla okna i strony. Ta sama usługa co CLI."""
    return uslugi_kpir.wycofaj_remanent_miesieczny(cfg, conn, kontekst=kontekst, miesiac=miesiac)


# ---: Księgowość > Remanenty -----------------------


@dataclass(frozen=True)
class WierszRemanentuWidok:
    """Jeden wiersz tabeli ekranu Remanenty — napisy gotowe do pokazania.

    Kolumn `Status` (Szkic/Zamknięty), `Typ = Okresowy` ani `Wpływ na
    dochód` ten typ NIE MA i mieć nie może: pierwsze dwie nie mają
    pokrycia w schemacie (`CHECK (typ IN ('poczatkowy','koncowy'))`, brak
    kolumny statusu), a `Wpływ na dochód` jest wielkością ROCZNĄ liczącą
    oba remanenty razem (art. 24 ust. 2, `pit36l_roczny.korekta_
    remanentowa`) — przypisanie jej pojedynczemu wierszowi byłoby liczbą
    zmyśloną., rozstrzyga to wprost."""

    id: int
    rok: int
    #: „Początkowy" / „Końcowy" — etykieta, nie wartość z bazy.
    typ_tekst: str
    typ: str
    data: str
    #: `core.kwoty.formatuj_kwote` — ekran nie liczy i nie formatuje sam.
    wartosc_tekst: str
    #: Od migracji `0032` to jest liczba PRAWDZIWA, nie zmyślona.
    liczba_pozycji: int
    sciezka_dokumentu: str
    kpir_wpis_id: int | None
    utworzono_ts: str


@dataclass(frozen=True)
class PozycjaRemanentuWidok:
    """Wiersz sekcji „Pozycje remanentu" panelu prawego ekranu Remanenty."""

    lp: int
    nazwa: str
    ilosc: str
    jm: str
    cena_jednostkowa_tekst: str
    wartosc_tekst: str
    zbior_tekst: str


@dataclass(frozen=True)
class RemanentyRoku:
    """Widok ekranu-katalogu Remanentów złożony WYŁĄCZNIE z istniejących
    odczytów, wzorem `GotowoscRoku` wyżej w tym pliku: adapter pakuje
    gotowe fakty i gotowe komunikaty domeny, żeby ekran mógł pokazać stan
    PRZED kliknięciem, zamiast czekać na wyjątek po fakcie.

    Pola `blokada_*` niosą stany 7 i 8 ekranu (blokada regulaminowa i
    okres zamknięty), `brak_eksportu` stan 9."""

    rok: int
    wiersze: tuple[WierszRemanentuWidok, ...]
    #: Kafle: pusty napis, gdy remanentu tego typu NIE MA. Stan 3
    #: ekranu: kafel pokazuje „—", nie „0,00 zł" — brak spisu to co
    #: innego niż spis o wartości zero, który jest dopuszczalny.
    kafel_poczatkowy_tekst: str
    kafel_koncowy_tekst: str
    rok_zamkniety: bool
    #: Powód, dla którego dziś NIE wolno wpisać remanentu tego typu —
    #: pusty, gdy wolno.
    blokada_poczatkowy: str
    blokada_koncowy: str
    #: Stan 9 — brak `cfg.sciezka("eksport")`; pusty, gdy katalog jest.
    brak_eksportu: str
    #: Zapisane remanenty miesięczne roku jako (miesiąc, wartość tekstem), po miesiącu. Ta sama lista co CLI.
    miesieczne: tuple[tuple[str, str], ...]


#: Etykiety kolumny `Typ` — jedyne dwie, które dopuszcza `CHECK` migracji
#: `0003`. Typ „Okresowy” nie ma tu wpisu, bo nie ma go w bazie.
_TYP_REMANENTU_ETYKIETA = {"poczatkowy": "Początkowy", "koncowy": "Końcowy"}


def pobierz_remanenty_roku(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> RemanentyRoku:
    """Składa katalog remanentów roku z gotowych odczytów domeny —
    dokładnie ten sam wzorzec i to samo uzasadnienie co `pobierz_gotowosc_
    roku` wyżej: adapter NICZEGO nie rozstrzyga sam, przekłada wynik
    istniejących bramek na stan widoczny przed kliknięciem.

    Zdania blokad są tu przepisane z domeny (`kpir.model.zapisz_remanent_
    poczatkowy`, `kpir.zamkniecie_roku`) i z, stany 7-9."""
    wiersze_domenowe = kpir_widok.remanenty_roku(conn, rok)
    rok_zamkniety = kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok)

    wiersze = tuple(
        WierszRemanentuWidok(
            id=w.id,
            rok=w.rok,
            typ_tekst=_TYP_REMANENTU_ETYKIETA.get(w.typ, w.typ),
            typ=w.typ,
            data=w.data,
            wartosc_tekst=formatuj_kwote(w.wartosc),
            liczba_pozycji=w.liczba_pozycji,
            sciezka_dokumentu=w.sciezka_dokumentu or "",
            kpir_wpis_id=w.kpir_wpis_id,
            utworzono_ts=w.utworzono_ts,
        )
        for w in wiersze_domenowe
    )
    obecne = {w.typ for w in wiersze_domenowe}
    wartosci = {w.typ: w.wartosc_tekst for w in wiersze}

    if rok_zamkniety:
        blokada_wspolna = (
            f"Rok {rok} jest zamknięty — zmiana remanentu wymaga storna, nie edycji."
        )
        blokada_poczatkowy = blokada_wspolna
        blokada_koncowy = blokada_wspolna
    else:
        blokada_poczatkowy = ""
        blokada_koncowy = ""
        if "poczatkowy" in obecne:
            blokada_poczatkowy = f"Remanent początkowy dla roku {rok} już istnieje."
        elif kpir_widok.miesiace_dostepne(conn, rok):
            # Dosłownie warunek `kpir.model.zapisz_remanent_poczatkowy`:
            # remanent początkowy MUSI być pozycją nr 1 księgi roku.
            blokada_poczatkowy = (
                f"Remanent początkowy musi być pozycją nr 1 księgi roku {rok} — "
                "w księdze są już wcześniejsze wpisy."
            )
        if "koncowy" in obecne:
            blokada_koncowy = f"Remanent końcowy dla roku {rok} już istnieje."
        else:
            # Ta sama funkcja co ekran Zamknięcia i domena: przed 31.12 zdanie o dacie, potem odmowa z przepisu.
            blokada_koncowy = uslugi_kpir.blokada_remanentu_koncowego(cfg, conn, rok)

    try:
        cfg.sciezka("eksport")
    except KeyError:
        brak_eksportu = (
            "Brak katalogu eksportu — remanent zmienia księgę, więc nie zapisze "
            "się bez eksportu audytowego."
        )
    else:
        brak_eksportu = ""

    return RemanentyRoku(
        rok=rok,
        wiersze=wiersze,
        kafel_poczatkowy_tekst=wartosci.get("poczatkowy", ""),
        kafel_koncowy_tekst=wartosci.get("koncowy", ""),
        rok_zamkniety=rok_zamkniety,
        blokada_poczatkowy=blokada_poczatkowy,
        blokada_koncowy=blokada_koncowy,
        brak_eksportu=brak_eksportu,
        miesieczne=tuple(
            (miesiac, formatuj_kwote(wartosc))
            for miesiac, wartosc in uslugi_kpir.zapisane_remanenty_miesieczne(cfg, conn, rok)
        ),
    )


#: Napisy zbiorów dla okna i strony: co składnik znaczy dla remanentu KPiR i dla VAT. To prezentacja,
#: więc leży w kliencie, a nie w domenie. Nieznany zbiór to błąd danych, nie domyślna wartość.
_OPISY_ZBIOROW = {"remanent": "KPiR", "spis_vat": "VAT", "oba": "KPiR i VAT"}


def opis_zbioru(zbior: str) -> str:
    return _OPISY_ZBIOROW[zbior]


def pobierz_pozycje_remanentu(
    cfg: Konfiguracja, conn: sqlite3.Connection, remanent_id: int, *, kontekst: Kontekst
) -> list[PozycjaRemanentuWidok]:
    return [
        PozycjaRemanentuWidok(
            lp=p.lp,
            nazwa=p.nazwa,
            ilosc=p.ilosc,
            jm=p.jm,
            cena_jednostkowa_tekst=formatuj_kwote(p.cena_jednostkowa),
            wartosc_tekst=formatuj_kwote(p.wartosc),
            zbior_tekst=opis_zbioru(p.zbior),
        )
        for p in kpir_widok.pozycje_remanentu(conn, remanent_id)
    ]


def eksportuj_remanenty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> Path | None:
    """Przycisk `Eksportuj` ekranu Remanenty.

    Ta sama funkcja co `eliczydlo kpir eksportuj remanenty`
    (`uslugi.kpir.eksportuj_remanenty`): jeden plik
    `dane/eksport/remanenty.csv` ze WSZYSTKIMI latami, `None`, gdy
    remanentów nie ma. Wcześniej okno wołało `kpir.eksport` wprost i
    pisało drugi plik, `remanenty_{rok}.csv`, obok tego z CLI — rozjazd
    okna i wiersza poleceń (reguła 4 AGENTS.md). Nic nie mutuje w bazie."""
    return uslugi_kpir.eksportuj_remanenty(cfg, conn)


# ---: Rozliczenie miesiąca > Zamknięcie, krok 7 ----


def pobierz_podsumowanie_zamkniecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_rozliczenie.PodsumowanieZamkniecia:
    """Czysty odczyt — komplet ekranu kroku 7 jednym poleceniem, tak samo
    jak `pobierz_wyliczenia_miesiaca`/`pobierz_wysylki_miesiaca` wyżej dla
    kroków 4 i 5."""
    return uslugi_rozliczenie.podsumowanie_zamkniecia(cfg, conn, okres)


def pobierz_artefakty_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> tuple[uslugi_rozliczenie.Artefakt, ...]:
    """Czysty odczyt — pliki, które proces miesiąca zostawia, dla pobrania z listy artefaktów. Bez reszty
    podsumowania, żeby pobranie nie liczyło kroków, których nie potrzebuje."""
    return uslugi_rozliczenie.artefakty_miesiaca(cfg, conn, okres)


# ---: Podatki > Rozliczenie roczne -----------------


def pobierz_dane_rozliczenia_rocznego(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> uslugi_podatki.DaneRozliczeniaRocznego:
    """`dzis=date.today` liczone tutaj z tego samego powodu co w
    `pobierz_dane_platnosci`/`pobierz_dane_skladki_zdrowotnej` wyżej —
    fakt czasu wykonania, nie dana z formularza."""
    return uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, rok, dzis=date.today())


def _data_zalacznika_rocznego(rok: int, data_dokumentu: str) -> str:
    """Data dokumentu załącznika w zapisie RRRR-MM-DD, w roku panelu. Program jej nie zgaduje: człowiek podaje
    datę, a inny rok odmawia, bo dokument wypadłby z listy, z której go dodano."""
    try:
        data = date.fromisoformat(data_dokumentu.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data załącznika „{data_dokumentu}” nie jest datą w zapisie RRRR-MM-DD.",
            kod="dokumenty.data_zalacznika",
        ) from None
    if data.year != rok:
        raise NieprawidloweDaneError(
            f"Załącznik roczny {rok} musi mieć datę dokumentu w roku {rok}, a podano {data.isoformat()}. "
            "Lista załączników roku pokazuje dokumenty po dacie, więc inny rok wypadłby z tego panelu.",
            kod="dokumenty.data_zalacznika",
        )
    return data.isoformat()


def zarejestruj_zalacznik_roczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka: str,
    rok: int,
    data_dokumentu: str,
    *,
    kontekst: Kontekst,
) -> uslugi_dokumenty.WynikRejestracji:
    """Link `⊕ Dodaj załącznik` w oknie: plik z dysku, ten sam komputer co program.

    Bajty idą tą samą drogą co na stronie i w zdalnym oknie
    (`zarejestruj_zalacznik_roczny_z_bajtow`): plik trafia do
    `20_BIEZACE/<rok>/zalaczniki-roczne/`, więc oryginał w dowolnym
    katalogu nie jest wskazywany w rejestrze. Panel pokazuje dokumenty roku
    po `data_dokumentu` (`uslugi.dokumenty.zalaczniki_roku`), więc załącznik
    dostaje datę podaną przez człowieka (okno pyta, strona ma pole), w roku `rok`."""
    plik = Path(sciezka)
    return zarejestruj_zalacznik_roczny_z_bajtow(
        cfg, conn, rok, plik.name, plik.read_bytes(), data_dokumentu, kontekst=kontekst
    )


#: Załączniki roczne wgrywane ze strony: dozwolone rozszerzenia i początek
#: zawartości, który plik danego rozszerzenia MUSI mieć (`None` = plik
#: tekstowy: odrzucany, gdy w pierwszych 8 KiB jest bajt zerowy). Plik z
#: przeglądarki nie ma ścieżki na dysku serwera, więc adapter sam zapisuje
#: bajty; podszywanie się pod PDF (plik `.pdf` z inną zawartością) kończy
#: się odmową, a nie wpisem w rejestrze dokumentów.
_SYGNATURY_ZALACZNIKOW_ROCZNYCH: dict[str, tuple[bytes, ...] | None] = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".zip": (b"PK\x03\x04", b"PK\x05\x06"),
    ".xlsx": (b"PK\x03\x04",),
    ".docx": (b"PK\x03\x04",),
    ".csv": None,
    ".txt": None,
    ".xml": None,
}

#: Rozszerzenia przyjmowane przez `zarejestruj_zalacznik_roczny_z_bajtow`
#: (formularz strony pokazuje ten sam zbiór).
ROZSZERZENIA_ZALACZNIKOW_ROCZNYCH: tuple[str, ...] = tuple(_SYGNATURY_ZALACZNIKOW_ROCZNYCH)


def dodaj_umowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    nazwa: str,
    data_wygasniecia_tekst: str | None,
    bezterminowa: bool,
    kontrahent: str | None = None,
    numer: str | None = None,
    plik: Path | None = None,
    uwagi: str | None = None,
) -> uslugi_umowy.WynikDodania:
    """`umowy dodaj` dla CLI: skan z dysku (`plik`) i ta sama usluga co strona i okno."""
    return uslugi_umowy.dodaj_umowe(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj=rodzaj,
        nazwa=nazwa,
        data_wygasniecia_tekst=data_wygasniecia_tekst,
        bezterminowa=bezterminowa,
        kontrahent=kontrahent,
        numer=numer,
        plik=plik,
        uwagi=uwagi,
    )


def dodaj_umowe_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    nazwa: str,
    data_wygasniecia_tekst: str | None,
    bezterminowa: bool,
    nazwa_pliku: str,
    zawartosc: bytes,
    kontrahent: str | None = None,
    numer: str | None = None,
    uwagi: str | None = None,
) -> uslugi_umowy.WynikDodania:
    """Strona i okno nie maja sciezki na dysku: skan przychodzi bajtami. Bajty ida do pliku
    tymczasowego o nazwie z `nazwa_pliku`, ktory usluga kopiuje do `dane/zalaczniki/`
    (`zarejestruj_kopie`); tymczasowy plik znika zawsze, takze przy odmowie, wiec na dysku nie
    zostaje cos, czego nie ma w rejestrze.
    Umowa bez skanu idzie przez `dodaj_umowe` bez pliku."""
    if not zawartosc:
        raise NieprawidloweDaneError("Plik umowy jest pusty.", kod="umowy.nieprawidlowa")
    # Nazwa pliku z laptopa trafia do rejestru dokumentow jako `<sha16>-<nazwa>`, wiec plik
    # tymczasowy nosi te sama nazwe. Katalog tymczasowy znika razem z plikiem, takze przy odmowie.
    czysta = Path(nazwa_pliku.replace("\\", "/")).name
    if not czysta or czysta in {".", ".."}:
        raise NieprawidloweDaneError("Skan umowy bez nazwy pliku.", kod="umowy.nieprawidlowa")
    with tempfile.TemporaryDirectory() as katalog:
        sciezka = Path(katalog) / czysta
        sciezka.write_bytes(zawartosc)
        return dodaj_umowe(
            cfg,
            conn,
            kontekst=kontekst,
            rodzaj=rodzaj,
            nazwa=nazwa,
            data_wygasniecia_tekst=data_wygasniecia_tekst,
            bezterminowa=bezterminowa,
            kontrahent=kontrahent,
            numer=numer,
            plik=sciezka,
            uwagi=uwagi,
        )


def dodaj_szablon_cykliczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    nabywca_nip: str,
    nabywca_nazwa: str,
    nabywca_adres_l1: str,
    nabywca_adres_l2: str,
    tryb_vat: str,
    miejsce_wystawienia: str,
    sprzedawca_adres_l1: str,
    sprzedawca_adres_l2: str,
    termin_platnosci_dni: int | None,
    pozycje: list[dict[str, Any]],
    co_ile_miesiecy: int,
    dzien_wystawienia: int,
    od: date,
    jst: str | bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: str | bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
    gtu: str = "",
    tp: bool = False,
    usluga_budowlana: bool = False,
    usluga_art19a_5pkt4: bool = False,
    usluga_okresowa: bool = False,
    usluga_art19a_ust3_4: bool = False,
    okres_regula: str | None = None,
) -> int:
    """`faktury cykliczne dodaj`: nowy szablon faktury powtarzanej. Pozycje przychodza gotowa lista
    wierszy (CLI sklada je z `ID:ILOSC` albo `--pozycja`); odmowy robi usluga (np. kody GTU).
    Odpowiedzi „tak”/„nie” na JST i GV sa wymagane, tak jak w formularzu faktury."""
    del cfg
    return uslugi_kartoteka.dodaj_szablon(
        conn,
        nazwa=nazwa,
        nabywca_nip=nabywca_nip,
        nabywca_nazwa=nabywca_nazwa,
        nabywca_adres_l1=nabywca_adres_l1,
        nabywca_adres_l2=nabywca_adres_l2,
        tryb_vat=tryb_vat,
        miejsce_wystawienia=miejsce_wystawienia,
        sprzedawca_adres_l1=sprzedawca_adres_l1,
        sprzedawca_adres_l2=sprzedawca_adres_l2,
        termin_platnosci_dni=termin_platnosci_dni,
        pozycje=pozycje,
        gtu=gtu,
        tp=tp,
        usluga_budowlana=usluga_budowlana,
        usluga_art19a_5pkt4=usluga_art19a_5pkt4,
        usluga_okresowa=usluga_okresowa,
        usluga_art19a_ust3_4=usluga_art19a_ust3_4,
        okres_regula=okres_regula,
        co_ile_miesiecy=co_ile_miesiecy,
        dzien_wystawienia=dzien_wystawienia,
        od=od,
        jst=formularze_faktury._tak_nie("znacznik JST", jst),
        jst_nip=jst_nip,
        jst_nazwa=jst_nazwa,
        gv=formularze_faktury._tak_nie("znacznik GV", gv),
        gv_nip=gv_nip,
        gv_nazwa=gv_nazwa,
        kontekst=kontekst,
    )


def ustaw_znaczniki_szablonu_cyklicznego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    szablon_id: int,
    *,
    kontekst: Kontekst,
    jst: str | bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: str | bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
) -> uslugi_kartoteka.WynikZnacznikow:
    """`faktury cykliczne znaczniki`: odpowiedzi JST i GV szablonu (CLI, okno i strona) oraz plany czekające, które
    je dostały. Zakres i odmowy robi usluga."""
    del cfg
    return uslugi_kartoteka.ustaw_znaczniki_szablonu(
        conn,
        szablon_id,
        jst=formularze_faktury._tak_nie("znacznik JST", jst),
        jst_nip=jst_nip,
        jst_nazwa=jst_nazwa,
        gv=formularze_faktury._tak_nie("znacznik GV", gv),
        gv_nip=gv_nip,
        gv_nazwa=gv_nazwa,
        kontekst=kontekst,
    )


def lista_szablonow_cyklicznych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, tylko_aktywne: bool = False
) -> tuple[fak_kartoteka.SzablonCykliczny, ...]:
    """Szablony faktur cyklicznych do listy (okno, strona). Czysty odczyt."""
    del cfg, kontekst
    return uslugi_kartoteka.lista_szablonow(conn, tylko_aktywne=tylko_aktywne)


def zatrzymaj_szablon_cykliczny(
    cfg: Konfiguracja, conn: sqlite3.Connection, szablon_id: int, *, kontekst: Kontekst
) -> fak_kartoteka.SzablonCykliczny:
    """`faktury cykliczne zatrzymaj`: zapis szablonu zostaje, nowe faktury z niego przestaja
    powstawac. Okno, strona i CLI wolaja te sama usluge."""
    del cfg
    return uslugi_kartoteka.zatrzymaj_szablon(conn, szablon_id, kontekst=kontekst)


def wznow_szablon_cykliczny(
    cfg: Konfiguracja, conn: sqlite3.Connection, szablon_id: int, *, kontekst: Kontekst
) -> fak_kartoteka.SzablonCykliczny:
    """`faktury cykliczne wznow`: powrot zatrzymanego szablonu do uzycia."""
    del cfg
    return uslugi_kartoteka.wznow_szablon(conn, szablon_id, kontekst=kontekst)


def lista_pozycji_kartoteki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, tylko_aktywne: bool = False
) -> tuple[fak_kartoteka.PozycjaKartoteki, ...]:
    """Definicje pozycji kartoteki do listy (okno, strona). Czysty odczyt."""
    del cfg, kontekst
    return uslugi_kartoteka.lista_pozycji(conn, tylko_aktywne=tylko_aktywne)


def dodaj_pozycje_kartoteki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    jm: str,
    cena_netto: str,
    stawka_vat: str,
    zalacznik_15: bool,
    towar_zal15: str | None = None,
    kontekst: Kontekst,
) -> int:
    """`pozycje dodaj`: definicja pozycji kartoteki (nazwa, jm, cena netto, stawka VAT)."""
    del cfg
    return uslugi_kartoteka.dodaj_pozycje(
        conn,
        nazwa=nazwa,
        jm=jm,
        cena_netto=cena_netto,
        stawka_vat=stawka_vat,
        zalacznik_15=zalacznik_15,
        towar_zal15=towar_zal15,
        kontekst=kontekst,
    )


def ustaw_cene_pozycji_kartoteki(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, cena_netto: str, *, kontekst: Kontekst
) -> fak_kartoteka.PozycjaKartoteki:
    """`pozycje cena`: zmiana ceny definicji; wpis przed/po w dzienniku robi usluga."""
    del cfg
    return uslugi_kartoteka.ustaw_cene(conn, pozycja_id, cena_netto, kontekst=kontekst)


def zmien_stan_pozycji_kartoteki(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, aktywna: bool, kontekst: Kontekst
) -> fak_kartoteka.PozycjaKartoteki:
    """`pozycje aktywuj|dezaktywuj`: wycofanie definicji z uzycia albo powrot do uzycia."""
    del cfg
    return uslugi_kartoteka.zmien_stan_pozycji(conn, pozycja_id, aktywna=aktywna, kontekst=kontekst)


def lista_wyposazenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[Wyposazenie, ...]:
    """Ewidencja wyposazenia wg liczby porzadkowej. Czysty odczyt dla okna i strony."""
    del cfg, kontekst
    return uslugi_wyposazenie.lista(conn)


def dodaj_wyposazenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_nabycia: str | None,
    data_przyjecia: str | None,
    numer_dowodu_zakupu: str | None,
    nazwa: str | None,
    cena_nabycia: str | None,
    uwagi: str | None = None,
) -> Wyposazenie:
    """`wyposazenie dodaj`: ewidencja wyposazenia. Zadne pole nie ma wartosci domyslnej; brak pola
    to odmowa uslugi z nazwa pola (ten sam wymog dla okna, strony i CLI)."""
    return uslugi_wyposazenie.dodaj(
        cfg,
        conn,
        kontekst=kontekst,
        data_nabycia=data_nabycia,
        data_przyjecia=data_przyjecia,
        numer_dowodu_zakupu=numer_dowodu_zakupu,
        nazwa=nazwa,
        cena_nabycia=cena_nabycia,
        uwagi=uwagi,
    )


def zlikwiduj_wyposazenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    id_pozycji: int | None,
    data_likwidacji: str | None,
    przyczyna_likwidacji: str | None,
) -> None:
    """`wyposazenie zlikwiduj`: likwidacja pozycji ewidencji. Ta sama usługa co CLI, okno i strona; brak pola
    to odmowa usługi z nazwą pola, bez wartości domyślnej."""
    uslugi_wyposazenie.zlikwiduj(
        cfg,
        conn,
        kontekst=kontekst,
        id_pozycji=id_pozycji,
        data_likwidacji=data_likwidacji,
        przyczyna_likwidacji=przyczyna_likwidacji,
    )


def lista_umow(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> tuple[Umowa, ...]:
    """Rejestr umów i polis (otwarte i zamknięte): odczyt dla okna i strony Dokumenty."""
    del cfg, kontekst
    return uslugi_umowy.lista_umow(conn)


def zamknij_umowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    umowa_id: int,
    *,
    dzisiaj: date,
    kontekst: Kontekst,
) -> Umowa:
    """`umowy zamknij`: umowa odnowiona, wypowiedziana albo wygasla. Ta sama usluga co CLI,
    strona i okno; brak umowy albo juz zamknieta to odmowa uslugi."""
    del cfg
    return uslugi_umowy.zamknij_umowe(conn, umowa_id, dzisiaj=dzisiaj, kontekst=kontekst)


def zarejestruj_zalacznik_roczny_z_bajtow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    nazwa: str,
    zawartosc: bytes,
    data_dokumentu: str,
    *,
    kontekst: Kontekst,
) -> uslugi_dokumenty.WynikRejestracji:
    """Strona i okno nie mają ścieżki na dysku serwera: adapter zapisuje bajty w
    `20_BIEZACE/{rok}/zalaczniki-roczne/` pod nazwą `{12 znaków SHA-256}-
    {nazwa}` (ta sama treść = ta sama ścieżka, inna treść nigdy nie
    nadpisze cudzego pliku) i rejestruje plik z `data_dokumentu`, bo panel
    „Załączniki roczne” wybiera dokumenty po dacie; data spoza `rok` to
    odmowa przed zapisem na dysk. Gdy rejestracja odmówi (duplikat), plik
    zapisany tym wywołaniem jest usuwany. Nazwa to sama nazwa pliku (bez
    katalogów), a rozszerzenie i początek zawartości muszą zgadzać się z
    `_SYGNATURY_ZALACZNIKOW_ROCZNYCH`."""
    data = _data_zalacznika_rocznego(rok, data_dokumentu)
    czysta = Path(nazwa.replace("\\", "/")).name
    rozszerzenie = Path(czysta).suffix.lower()
    if not czysta or czysta in {".", ".."} or rozszerzenie not in _SYGNATURY_ZALACZNIKOW_ROCZNYCH:
        raise ValueError(
            f"Załącznik roczny „{czysta}”: rozszerzenie spoza listy "
            f"({', '.join(ROZSZERZENIA_ZALACZNIKOW_ROCZNYCH)})."
        )
    if not zawartosc:
        raise ValueError(f"Załącznik roczny „{czysta}” jest pusty.")
    sygnatury = _SYGNATURY_ZALACZNIKOW_ROCZNYCH[rozszerzenie]
    if sygnatury is None:
        if b"\x00" in zawartosc[:8192]:
            raise ValueError(f"Załącznik roczny „{czysta}” ({rozszerzenie}) zawiera bajty binarne.")
    elif not zawartosc.startswith(sygnatury):
        raise ValueError(f"Załącznik roczny „{czysta}” nie wygląda na plik {rozszerzenie}: zła zawartość.")
    katalog = cfg.sciezka("biezace") / str(rok) / "zalaczniki-roczne"
    sciezka = katalog / f"{hashlib.sha256(zawartosc).hexdigest()[:12]}-{czysta}"
    katalog.mkdir(parents=True, exist_ok=True)
    # Plik, którego nie było, usuwa się po odmowie rejestracji. Istniejący (ta sama treść) zostaje,
    # a ucięty zapisany wcześniej jest nadpisywany atomowo, zamiast uznawany za kompletny.
    utworzono = not sciezka.exists()
    if utworzono or sciezka.read_bytes() != zawartosc:
        uslugi_eksport.zapisz_wejscie_atomowo(sciezka, zawartosc)
    try:
        # `rodzaj='inny'`: migracja `0019` dopuszcza pięć wartości i żadna z pozostałych nie opisuje zestawienia rocznego.
        return uslugi_dokumenty.zarejestruj_plik(
            conn,
            sciezka,
            rodzaj="inny",
            kontekst=kontekst,
            zrodlo="recznie",
            data_dokumentu=data,
        )
    except Exception:
        if utworzono:
            sciezka.unlink(missing_ok=True)
        raise


# --- Skrzynka pracy i Historia ---
#
# Cztery adaptery, wszystkie CZYSTO ODCZYTOWE. `kontekst` przyjmują, bo
# taki jest kształt każdego polecenia `WatekBazy`, i żaden go nie
# przekazuje dalej — obie warstwy usług (`uslugi.skrzynka`,
# `uslugi.historia`) są bezstanowe i nie mają parametru `kontekst`, bo
# nie mają czego stemplować w dzienniku. To NIE jest przeoczenie: wpis
# „właściciel otworzył skrzynkę" nie jest zdarzeniem księgowym i nie ma
# prawa powstać jako produkt uboczny otwarcia ekranu (docstring
# `uslugi/skrzynka.py`, sekcja „Czysta funkcja stanu bazy").


def pobierz_skrzynke_pracy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
) -> uslugi_skrzynka.Skrzynka:
    """Wszystko, co czeka na — jedno wywołanie.

    Pusty `okres` znaczy „miesiąc bieżący" i jest zamieniany na `None`
    TUTAJ, a nie na ekranie: `uslugi.skrzynka.skrzynka_pracy` bierze
    wtedy dzień z `_dzis()`, a data dzisiejsza jest faktem chwili wykonania,
    nie daną z formularza — ten sam podział, co przy `dzis=date.today`
    w `pobierz_dane_rozliczenia_rocznego` wyżej. `gui/**` nie ma prawa
    czytać zegara, żeby nie stać się drugim miejscem, które rozstrzyga,
    „który to jest miesiąc".

    `rok` idzie z PODANEGO okresu, a nie z zegara, i to jest jedyne
    miejsce, w którym te dwa argumenty `skrzynka_pracy` są wiązane.
    Usługa świadomie ich nie wiąże (oba są tam jawne i niezależne —
    docstring `skrzynka_pracy`), więc samo `okres='2025-03'` dałoby
    problemy marca 2025 razem z zamknięciami i rozliczeniem rocznym roku
    BIEŻĄCEGO — jeden ekran, dwa różne lata, bez śladu w treści wiersza.
    Okres o nierozpoznanym kształcie leci dalej bez tłumaczenia: odmowa
    należy do warstwy domenowej, nie do adaptera."""
    return _skrzynka_pracy(cfg, conn, okres, certyfikat_sprawdzony=True)


def pobierz_skrzynke_pracy_z_kopii(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
) -> uslugi_skrzynka.Skrzynka:
    """Skrzynka z kopii ksiąg: okno bez połączenia z serwerem i serwer MCP (działa na tym komputerze) liczą ją
    tak jak `pobierz_skrzynke_pracy`, ale bez certyfikatu KSeF, który leży w sekretach serwera.
    Źródło certyfikatu wraca w `bledy_zrodel` jako niesprawdzone, więc ekran pokazuje to zdanie zamiast okna błędu.
    Odczyt kopii, więc stoi na `ODCZYTY_LOKALNE`; po przywróceniu połączenia okno wraca do `pobierz_skrzynke_pracy`."""
    return _skrzynka_pracy(cfg, conn, okres, certyfikat_sprawdzony=False)


def _skrzynka_pracy(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, certyfikat_sprawdzony: bool
) -> uslugi_skrzynka.Skrzynka:
    okres = okres.strip()
    if not okres:
        return uslugi_skrzynka.skrzynka_pracy(cfg, conn, certyfikat_sprawdzony=certyfikat_sprawdzony)
    rok = int(okres[:4]) if len(okres) == 7 and okres[:4].isdigit() else None
    return uslugi_skrzynka.skrzynka_pracy(
        cfg, conn, okres=okres, rok=rok, certyfikat_sprawdzony=certyfikat_sprawdzony
    )


def pobierz_strone_historii(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    filtr: uslugi_historia.FiltrHistorii,
    numer: int,
    *,
    kontekst: Kontekst,
) -> uslugi_historia.StronaHistorii:
    """Jedna strona dziennika zdarzeń. Nic nie mutuje — `uslugi.historia`
    nie ma ani jednej instrukcji zapisu (docstring tamtego modułu)."""
    return uslugi_historia.strona(conn, filtr=filtr, numer=numer)


def pobierz_slowniki_historii(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Zawartość czterech rozwijanych list filtrów: okresy, encje,
    operacje, źródła — w tej kolejności.

    JEDNO zlecenie, nie cztery: to są cztery `SELECT DISTINCT` na tej
    samej tabeli, a każde osobne zlecenie to osobna tura przez kolejkę
    wątku roboczego i osobna szansa na to, że ekran złoży listę okresów z
    jednego podmiotu ze źródłami z drugiego (koperta rewizji chroni przed
    POKAZANIEM takiego wyniku, nie przed jego złożeniem)."""
    return (
        uslugi_historia.dostepne_okresy(conn),
        uslugi_historia.dostepne_encje(conn),
        uslugi_historia.dostepne_operacje(conn),
        uslugi_historia.dostepne_zrodla(conn),
    )


def pobierz_wpis_historii(
    cfg: Konfiguracja, conn: sqlite3.Connection, wpis_id: int, *, kontekst: Kontekst
) -> uslugi_historia.WpisHistorii | None:
    """Panel „Szczegóły zdarzenia". `None` znaczy „wpisu nie ma" i nie
    jest awarią — patrz `uslugi.historia.wpis`."""
    return uslugi_historia.wpis(conn, wpis_id)


# ---------------------------------------------------------------------
# Księgi handlowe — trzy odczyty pod trzy ekrany, które w
# nawigacji widzi WYŁĄCZNIE podmiot prowadzący księgi handlowe
# (`okno_glowne.grupy_nawigacji`).
#
# Widoki niżej są napisami, nie `Decimal`-ami i nie `sqlite3.Row`-ami, i
# to nie jest wygoda ekranu. `uslugi.ksiegi.dekrety_okresu` oddaje surowe
# wiersze bazy — obiekt, którego pola nazywa schemat, a nie kontrakt
# odczytu; przepuszczony przez kolejkę wątku roboczego do widżetu
# zrobiłby z okna drugie miejsce, które wie, jak nazywa się kolumna.
# Zaokrąglanie zostaje po tej stronie z tego samego powodu, dla którego
# jest tu przy remanentach: `formatuj_kwote` jest jedną funkcją, a
# `f"{kwota:.2f}"` rozsypane po ekranach byłoby wieloma.
#
# Wybór okresu obrotowego: OSTATNI (najpóźniejsza `data_od`), bez
# przełącznika na ekranie. To jest świadome zawężenie, nie
# przeoczenie — i ekran mówi wprost, KTÓRY okres pokazuje, więc nie
# udaje, że pokazuje wszystkie.
# ---------------------------------------------------------------------


def _okres_ostatni(conn: sqlite3.Connection) -> OkresObrotowy | None:
    """Ostatni okres obrotowy albo `None`, gdy nie ma żadnego.

    `None` jest tu stanem normalnym, nie awarią: świeżo założona spółka
    nie ma okresu, dopóki właściciel go nie otworzy (`ksiegi okres
    otworz`), a ekran ma o tym powiedzieć zdaniem, nie oknem błędu."""
    okresy = uslugi_ksiegi.okresy(conn)
    if not okresy:
        return None
    return max(okresy, key=lambda o: (o.data_od, o.id))


def _okres_wybrany(conn: sqlite3.Connection, okres_id: int | None) -> OkresObrotowy | None:
    """Okres wskazany w oknie albo na stronie, a bez wskazania ostatni.

    Księgi następnego roku otwiera się w styczniu (UoR art. 12 ust. 1 pkt 2), a sprawozdanie za rok
    zakończony powstaje później, więc sam ostatni okres nie wystarcza. Nieznany numer to odmowa, nie
    cichy powrót do ostatniego okresu."""
    if okres_id is None:
        return _okres_ostatni(conn)
    for okres in uslugi_ksiegi.okresy(conn):
        if okres.id == okres_id:
            return okres
    raise KsiegiError(
        f"Nie ma okresu obrotowego nr {okres_id}. Wybierz okres z listy.", kod="ksiegi.okres_nieznany"
    )


@dataclass(frozen=True)
class WierszPlanuKont:
    numer: str
    nazwa: str
    zespol: str
    rodzaj: str
    typ_salda: str
    znacznik_jpk_kr: str
    sprawozdanie_jak: str
    obowiazuje_od: str
    obowiazuje_do: str


def pobierz_plan_kont(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszPlanuKont, ...]:
    """Plan kont w całości — także konta zamknięte.

    `na_dzien=None` (czyli BEZ filtra dat) jest wyborem: konto wychodzi z
    użycia przez `obowiazuje_do`, nigdy nie znika, a ekran planu kont ma
    pokazywać plan, nie jego dzisiejszy wycinek. Data zamknięcia stoi w
    osobnej kolumnie i to ona mówi, że konta już się nie używa."""
    return tuple(
        WierszPlanuKont(
            numer=konto.numer,
            nazwa=konto.nazwa,
            zespol=str(konto.zespol),
            rodzaj=konto.rodzaj,
            typ_salda=konto.typ_salda,
            znacznik_jpk_kr=konto.znacznik_jpk_kr or "—",
            sprawozdanie_jak=konto.sprawozdanie_jak or "—",
            obowiazuje_od=konto.obowiazuje_od.isoformat(),
            obowiazuje_do=(
                konto.obowiazuje_do.isoformat() if konto.obowiazuje_do else ""
            ),
        )
        for konto in uslugi_ksiegi.konta(conn)
    )


def _wymagany(tekst: str, pole: str) -> str:
    wartosc = tekst.strip()
    if not wartosc:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” jest wymagane. Program nie wpisuje za jednostkę wartości domyślnej.",
            kod="ksiegi.pole_wymagane",
        )
    return wartosc


def _wybor_z_listy(pole: str, wartosc: str, dozwolone: tuple[str, ...]) -> str:
    if wartosc not in dozwolone:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” wymaga wyboru z listy: {', '.join(dozwolone)}.",
            kod="ksiegi.wybor_z_listy",
        )
    return wartosc


def zasiej_plan_kont(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, obowiazuje_od_tekst: str
) -> int:
    """Zakłada wzorcowy plan kont z pliku dostarczonego z programem; zwraca liczbę kont.

    Ten sam zapis co `ksiegi konto zasiej --od`. Zasianie działa tylko na pustym planie,
    więc powtórka odmawia zamiast dublować konta."""
    return uslugi_ksiegi.zasiej_plan_kont(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_data_z_napisu(obowiazuje_od_tekst, "obowiązuje od"),
    )


def dodaj_konto(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    nazwa: str,
    rodzaj: str,
    typ_salda: str,
    obowiazuje_od_tekst: str,
    znacznik_jpk_kr: str = "",
) -> int:
    """Dodaje konto do planu. Ten sam zapis co `ksiegi konto dodaj`.

    Rodzaj i typ salda są wyborami z listy: wartość spoza niej to odmowa przed zapisem.
    Znacznik JPK_KR jest opcjonalny; pusty znaczy brak znacznika, nie wartość domyślną."""
    return uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=kontekst,
        numer=_wymagany(numer, "numer konta"),
        nazwa=_wymagany(nazwa, "nazwa konta"),
        rodzaj=cast(
            ksiegi_model.RodzajKonta,
            _wybor_z_listy("rodzaj", rodzaj, ("bilansowe", "wynikowe", "pozabilansowe")),
        ),
        typ_salda=cast(
            ksiegi_model.TypSalda,
            _wybor_z_listy("typ salda", typ_salda, ("Wn", "Ma", "dwustronne")),
        ),
        obowiazuje_od=_data_z_napisu(obowiazuje_od_tekst, "obowiązuje od"),
        znacznik_jpk_kr=znacznik_jpk_kr.strip() or None,
    )


def zamknij_konto(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    obowiazuje_do_tekst: str,
) -> None:
    """Wycofuje konto z użycia datą. Konto z zapisami zostaje w planie (ten sam zapis co
    `ksiegi konto zamknij --do`)."""
    uslugi_ksiegi.zamknij_konto(
        conn,
        kontekst=kontekst,
        numer=_wymagany(numer, "numer konta"),
        obowiazuje_do=_data_z_napisu(obowiazuje_do_tekst, "zamknięte z dniem"),
    )


def ustaw_znacznik_jpk_kr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, numer: str, znacznik: str
) -> None:
    """Przypisuje kontu znacznik JPK_KR_PD. Ten sam zapis co `ksiegi konto znacznik`; pusty
    znacznik to odmowa, bo samo przypisanie bez wartości nic nie znaczy."""
    uslugi_ksiegi.ustaw_znacznik_jpk_kr(
        conn,
        kontekst=kontekst,
        numer=_wymagany(numer, "numer konta"),
        znacznik=_wymagany(znacznik, "znacznik JPK_KR"),
    )


def ustaw_konto_sprawozdania(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, numer: str, jak: str
) -> None:
    """Konto dodane przez jednostkę idzie w sprawozdaniu tam, gdzie konto wzorcowe `jak`.
    Ten sam zapis co `ksiegi konto sprawozdanie`."""
    uslugi_ksiegi.ustaw_konto_sprawozdania(
        conn,
        kontekst=kontekst,
        numer=_wymagany(numer, "numer konta"),
        jak=_wymagany(jak, "konto wzorcowe"),
    )


def ustaw_status_roku_poprzedniego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int | None,
    kategoria: str,
    osoba: str,
    dzien: str,
) -> None:
    """Status jednostki w roku poprzedzającym okres, gdy księgi nie mają wszystkich lat od początku działalności.
    Ten sam zapis co `ksiegi status-roku`: okno, strona i CLI wołają tę samą usługę."""
    okres = _okres_jawny(conn, okres_id)
    uslugi_ksiegi.ustaw_status_roku_poprzedniego(
        conn,
        kontekst=kontekst,
        okres_id=okres.id,
        kategoria=_wymagany(kategoria, "status roku poprzedniego"),
        osoba=_wymagany(osoba, "osoba ustalająca status"),
        dzien=_data_z_napisu(dzien, "dzień ustalenia statusu"),
    )


def _liczba_ksiegi(tekst: str, pole: str) -> int:
    try:
        return int(tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” musi być liczbą całkowitą, jest {tekst!r}.", kod="ksiegi.liczba"
        ) from None


def _pozycje_dekretu(pozycje: list[dict[str, str]]) -> list[PozycjaDekretu]:
    """Pozycje z formularza (konto, strona, kwota, opis) na pozycje dekretu.

    Strona spoza Wn i Ma oraz pusta kwota to odmowa przed zapisem. Kwota ujemna zostaje,
    bo znaczy storno czerwone. Zbilansowania nie liczy tu nikt: odmawia usługa."""
    wynik: list[PozycjaDekretu] = []
    for numer, pozycja in enumerate(pozycje, start=1):
        strona = _wybor_z_listy(f"strona (pozycja {numer})", pozycja.get("strona", ""), ("Wn", "Ma"))
        wynik.append(
            PozycjaDekretu(
                konto_numer=_wymagany(pozycja.get("konto", ""), f"konto (pozycja {numer})"),
                strona=cast(ksiegi_model.Strona, strona),
                kwota=parsuj_kwote(_wymagany(pozycja.get("kwota", ""), f"kwota (pozycja {numer})")),
                opis=pozycja.get("opis", "").strip() or None,
            )
        )
    return wynik


#: Typy dowodu dekretu do list wyboru w oknie i na stronie; ta sama lista, co walidacja usługi.
TYPY_DOWODU_DEKRETU: tuple[str, ...] = ksiegi_model.TYPY_DOWODU


def _typ_dowodu(tekst: str) -> ksiegi_model.TypDowodu | None:
    if not tekst.strip():
        return None
    return cast(
        ksiegi_model.TypDowodu,
        _wybor_z_listy("typ dowodu", tekst.strip(), TYPY_DOWODU_DEKRETU),
    )


def zaksieguj_dekret(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji_tekst: str,
    data_zaksiegowania_tekst: str,
    opis_dekretu: str,
    pozycje: list[dict[str, str]],
    dokument_id_tekst: str = "",
    typ_dowodu: str = "",
    uzasadnienie_dowodu: str = "",
    wykaz_dowodow: str = "",
    numer_dowodu: str = "",
    data_dowodu_tekst: str = "",
) -> int:
    """Dekret i jego zatwierdzenie w jednej operacji; ten sam zapis co `ksiegi dekret ksieguj`.

    `numer_dowodu` i `data_dowodu_tekst` tylko dla dekretu bez dokumentu w kartotece: pusty znaczy brak wpisu.

    Dekret niezbilansowany dostaje odmowę usługi i nie zostawia w bazie ani wiersza.
    Pusty typ dowodu znaczy „nie wskazano”, bo tak go przyjmuje usługa, a nie domyślna wartość."""
    dokument = dokument_id_tekst.strip()
    dekret_id, _eksport = uslugi_ksiegi.zaksieguj_dekret_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        data_operacji=_data_z_napisu(data_operacji_tekst, "data operacji"),
        data_zaksiegowania=_data_z_napisu(data_zaksiegowania_tekst, "data zaksięgowania"),
        opis=_wymagany(opis_dekretu, "opis dekretu"),
        pozycje=_pozycje_dekretu(pozycje),
        dokument_id=None if not dokument else _liczba_ksiegi(dokument, "dokument"),
        typ_dowodu=_typ_dowodu(typ_dowodu),
        uzasadnienie_dowodu=uzasadnienie_dowodu.strip() or None,
        wykaz_dowodow=wykaz_dowodow.strip() or None,
        numer_dowodu=numer_dowodu.strip() or None,
        data_dowodu=None if not data_dowodu_tekst.strip() else _data_z_napisu(data_dowodu_tekst, "data dowodu"),
    )
    return dekret_id


def stornuj_dekret(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dekret_id_tekst: str,
    data_zaksiegowania_tekst: str,
    opis_storna: str,
) -> int:
    """Storno czerwone zatwierdzonego dekretu; ten sam zapis co `ksiegi dekret storno`.

    To jedyna korekta w programie: kwoty idą ujemne po tych samych stronach, a obroty nie rosną."""
    storno_id, _eksport = uslugi_ksiegi.stornuj_dekret_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        dekret_id=_liczba_ksiegi(dekret_id_tekst, "dekret"),
        data_zaksiegowania=_data_z_napisu(data_zaksiegowania_tekst, "data zaksięgowania"),
        opis=_wymagany(opis_storna, "opis storna"),
    )
    return storno_id


def wycofaj_wiersz_vat_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dekret_id_tekst: str
) -> int:
    """Wycofuje wiersz rejestru VAT zakupu po stornie dekretu; ten sam zapis co `ksiegi dekret wycofaj-vat`, okno i strona.
    Zwraca id usuniętego wiersza rejestru."""
    wiersz_id, _eksport = uslugi_ksiegi_dokumenty.wycofaj_wiersz_vat_zakupu_i_eksportuj(
        cfg, conn, kontekst=kontekst, dekret_id=_liczba_ksiegi(dekret_id_tekst, "dekret")
    )
    return wiersz_id


def uzupelnij_dowod_dekretu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dekret_id_tekst: str,
    numer_dowodu: str,
    data_dowodu_tekst: str,
    typ_dowodu: str,
) -> None:
    """Uzupełnienie numeru, daty i typu dowodu zatwierdzonego dekretu; ten sam zapis co `ksiegi dekret uzupelnij-dowod`.

    Wszystkie trzy pola są wymagane: pusty typ albo numer to odmowa, a nie wartość domyślna. Pole, które
    dekret już ma, musi mieć tę samą wartość."""
    uslugi_ksiegi.uzupelnij_dowod_dekretu_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        dekret_id=_liczba_ksiegi(dekret_id_tekst, "dekret"),
        numer_dowodu=_wymagany(numer_dowodu, "numer dowodu"),
        data_dowodu=_data_z_napisu(data_dowodu_tekst, "data dowodu"),
        typ_dowodu=cast(
            ksiegi_model.TypDowodu,
            _wybor_z_listy("typ dowodu", _wymagany(typ_dowodu, "typ dowodu"), TYPY_DOWODU_DEKRETU),
        ),
    )


def wprowadz_bilans_otwarcia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id_tekst: str,
    pozycje: list[dict[str, str]],
    opis_bilansu: str = "",
) -> int:
    """Bilans otwarcia jako pierwszy dekret spółki; ten sam zapis co `ksiegi bilans-otwarcia`.

    Pusty opis to opis z usługi („Bilans otwarcia”), a nie wartość wpisana za jednostkę.
    Okres musi być pierwszym okresem spółki; inny odmawia usługa."""
    return uslugi_ksiegi.wprowadz_bilans_otwarcia_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        okres_id=_liczba_ksiegi(okres_id_tekst, "okres"),
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer=p.konto_numer, strona=p.strona, kwota=p.kwota)
            for p in _pozycje_dekretu(pozycje)
        ],
        opis=opis_bilansu.strip() or "Bilans otwarcia",
    )


def ustal_stawke_amortyzacji_bilansowej(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id_tekst: str,
    stawka_tekst: str,
) -> None:
    """Roczna stawka amortyzacji BILANSOWEJ składnika; ten sam zapis co `ksiegi amortyzacja stawka`.

    Stawka ułamkowa: 0,20 znaczy 20 % rocznie. Program nie podstawia tu stawki podatkowej."""
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst,
        srodek_trwaly_id=_liczba_ksiegi(srodek_trwaly_id_tekst, "składnik"),
        stawka=parsuj_kwote(_wymagany(stawka_tekst, "stawka roczna")),
    )


@dataclass(frozen=True)
class RozliczenieRozrachunku:
    id: int
    zapis_id: int
    kwota: str
    #: Pusty napis: rozliczenie bez dowodu z wyciągu (kompensata, gotówka, storno).
    wyciag_pozycja_id: str


@dataclass(frozen=True)
class WierszRozrachunku:
    id: int
    zapis_id: int
    #: Numer w dzienniku okresu; `None` dla zapisu z bilansu otwarcia.
    numer_dekretu: int | None
    konto: str
    nip: str
    rodzaj: str
    termin: str
    kwota: str
    rozliczono: str
    pozostalo: str
    opis: str
    rozliczenia: tuple[RozliczenieRozrachunku, ...]


@dataclass(frozen=True)
class WierszZapisuDoRozliczenia:
    id: int
    konto: str
    strona: str
    data_operacji: str
    kwota: str
    wolne: str
    opis: str


def lista_rozrachunkow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszRozrachunku, ...]:
    """Rozrachunki ksiąg handlowych z ich rozliczeniami jako wiersze napisowe dla dziennika ksiąg (okno i strona).
    Te same dane co `rozrachunki_lista` i `rozliczenia_rozrachunku`, które woła CLI. Każde rozliczenie ma
    identyfikator, którym cofa się je przez `cofnij_rozliczenie`. Rozliczenia wszystkich rozrachunków
    czyta jedno zapytanie, a nie jedno na rozrachunek. Czysty odczyt."""
    slownik = uslugi_ksiegi.rozliczenia_wszystkich(conn)
    return tuple(
        WierszRozrachunku(
            id=r.id,
            zapis_id=r.zapis_id,
            numer_dekretu=r.numer_dekretu,
            konto=r.konto_numer,
            nip=r.kontrahent_nip,
            rodzaj=r.rodzaj,
            termin=r.termin.isoformat(),
            kwota=str(r.kwota),
            rozliczono=str(r.rozliczono),
            pozostalo=str(r.pozostalo),
            opis=r.opis,
            rozliczenia=tuple(
                RozliczenieRozrachunku(
                    id=z.id,
                    zapis_id=z.zapis_id,
                    kwota=str(z.kwota),
                    wyciag_pozycja_id="" if z.wyciag_pozycja_id is None else str(z.wyciag_pozycja_id),
                )
                for z in slownik.get(r.id, [])
            ),
        )
        for r in rozrachunki_lista(cfg, conn, kontekst=kontekst)
    )


def lista_zapisow_do_rozliczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszZapisuDoRozliczenia, ...]:
    """Zapisy, którymi płaci się rozrachunek albo które można otworzyć jako rozrachunek: wpłata z wyciągu,
    kompensata, gotówka albo faktura (okno, strona i CLI `ksiegi rozrachunki lista`). Czysty odczyt."""
    return tuple(
        WierszZapisuDoRozliczenia(
            id=z.id,
            konto=z.konto_numer,
            strona=z.strona,
            data_operacji=z.data_operacji.isoformat(),
            kwota=str(z.kwota),
            wolne=str(z.wolne),
            opis=z.opis,
        )
        for z in uslugi_ksiegi.zapisy_do_rozliczenia(conn)
    )


def rozrachunki_i_zapisy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[tuple[WierszRozrachunku, ...], tuple[WierszZapisuDoRozliczenia, ...]]:
    """Okno „Rozrachunki…”: rozrachunki i zapisy do rozliczenia z jednego odczytu na tym samym połączeniu,
    więc obie listy pochodzą z tego samego stanu bazy. Czysty odczyt, bez zapisu."""
    return (
        lista_rozrachunkow(cfg, conn, kontekst=kontekst),
        lista_zapisow_do_rozliczenia(cfg, conn, kontekst=kontekst),
    )


def otworz_rozrachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    zapis_id_tekst: str,
    termin_tekst: str,
) -> int:
    """Nazywa zapis na koncie kontrahenta rozrachunkiem z terminem płatności (okno, strona i CLI
    `ksiegi rozrachunki otworz`). Nie tworzy zapisu w księgach. Zwraca id rozrachunku."""
    return uslugi_ksiegi.otworz_rozrachunek(
        conn,
        kontekst=kontekst,
        zapis_id=_liczba_ksiegi(zapis_id_tekst, "zapis"),
        termin=_data_z_napisu(termin_tekst, "termin płatności"),
    )


@dataclass(frozen=True)
class WierszDziennika:
    id: int
    numer: str
    data_operacji: str
    data_zaksiegowania: str
    opis: str
    status: str
    dokument: str


@dataclass(frozen=True)
class DziennikOkresu:
    #: Pusty napis znaczy „nie ma żadnego okresu obrotowego" — stan
    #: normalny świeżej spółki, nie awaria.
    okres_nazwa: str
    okres_zakres: str
    okres_status: str
    wiersze: tuple[WierszDziennika, ...]
    #: Identyfikator okresu, na który wskazuje ekran (bilans otwarcia wymaga pierwszego okresu).
    okres_id: int | None = None
    #: Czy pokazany okres jest pierwszym okresem spółki: tylko on przyjmuje bilans otwarcia.
    okres_pierwszy: bool = False


def pobierz_dziennik(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None = None
) -> DziennikOkresu:
    """Dziennik księgowań okresu wskazanego na ekranie (bez wskazania ostatniego). Okno i strona
    podają `okres_id` z listy okresów, więc zapis z nowego roku nie chowa się przed starym."""
    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        return DziennikOkresu("", "", "", ())
    wiersze = tuple(
        WierszDziennika(
            id=int(wiersz["id"]),
            numer="-" if wiersz["nr_w_dzienniku"] is None else str(wiersz["nr_w_dzienniku"]),
            data_operacji=str(wiersz["data_operacji"]),
            data_zaksiegowania=str(wiersz["data_zaksiegowania"]),
            opis=str(wiersz["opis"]),
            status=str(wiersz["status"]),
            dokument=(
                "" if wiersz["dokument_id"] is None else str(wiersz["dokument_id"])
            ),
        )
        for wiersz in uslugi_ksiegi.dekrety_okresu(conn, okres.id)
    )
    return DziennikOkresu(
        okres_nazwa=okres.nazwa,
        okres_zakres=f"{okres.data_od.isoformat()} — {okres.data_do.isoformat()}",
        okres_status=okres.status,
        wiersze=wiersze,
        okres_id=okres.id,
        okres_pierwszy=not any(o.data_od < okres.data_od for o in uslugi_ksiegi.okresy(conn)),
    )


@dataclass(frozen=True)
class WierszObrotow:
    konto_numer: str
    konto_nazwa: str
    bo_wn: str
    bo_ma: str
    obroty_wn: str
    obroty_ma: str
    saldo_wn: str
    saldo_ma: str
    obroty_wn_okres: str
    obroty_ma_okres: str


@dataclass(frozen=True)
class ObrotyISalda:
    #: Pusty napis znaczy „nie ma żadnego okresu obrotowego".
    okres_nazwa: str
    na_dzien: str
    wiersze: tuple[WierszObrotow, ...]
    #: Wiersz sum — `None`, gdy nie ma czego sumować.
    sumy: WierszObrotow | None
    #: `Zestawienie.zgadza_sie` — WŁAŚCIWOŚĆ, nie `sprawdz`. Ekran ma
    #: pokazać niezgodność jako werdykt, a nie dostać wyjątek zamiast
    #: widoku: zestawienie, które się nie domyka, jest właśnie tym, po co
    #: się je robi (patrz `uslugi.ksiegi.obroty_i_salda`).
    zgadza_sie: bool
    #: Okres, którego dotyczy zestawienie; `None`, gdy okresu nie ma.
    okres_id: int | None
    #: `ZestawienieObrotowISald.ostrzezenie` bez zmian: ekran i strona pokazują ten sam tekst co CLI.
    ostrzezenie: str | None = None


def zapisz_zestawienie_obrotow_csv(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int | None = None,
    na_dzien: date | None = None,
    syntetycznie: bool = False,
) -> Path:
    """Zrzut zestawienia obrotów i sald do `dane/eksport/`: ta sama funkcja co CLI
    `ksiegi obroty --okres --csv` i co przycisk na ekranie obrotów. Bez `okres_id` bierze
    ostatni okres obrotowy, tak jak `pobierz_obroty_i_salda`."""
    if okres_id is None:
        okres = _okres_ostatni(conn)
        if okres is None:
            raise RuntimeError(
                "Nie ma żadnego okresu obrotowego, więc nie ma czego eksportować — okres zakłada "
                "polecenie `ksiegi okres otworz`."
            )
        okres_id = okres.id
    zestawienie = uslugi_ksiegi.obroty_i_salda(
        conn, okres_id=okres_id, na_dzien=na_dzien, syntetycznie=syntetycznie
    )
    return uslugi_ksiegi.eksportuj_zestawienie(cfg, conn, zestawienie)


def zapisz_ksiege_glowna_csv(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int | None = None,
    konto_numer: str,
    na_dzien: date | None = None,
    z_analityka: bool = False,
) -> Path:
    """Zrzut księgi głównej jednego konta do `dane/eksport/`: ta sama funkcja co CLI
    `ksiegi ksiega --okres --konto --csv` i co pole na ekranie obrotów. Bez `okres_id`
    bierze ostatni okres obrotowy."""
    if okres_id is None:
        okres = _okres_ostatni(conn)
        if okres is None:
            raise RuntimeError(
                "Nie ma żadnego okresu obrotowego, więc nie ma czego eksportować — okres zakłada "
                "polecenie `ksiegi okres otworz`."
            )
        okres_id = okres.id
    ksiega = uslugi_ksiegi.ksiega_glowna(
        conn, okres_id=okres_id, konto_numer=konto_numer, na_dzien=na_dzien, z_analityka=z_analityka
    )
    return uslugi_ksiegi.eksportuj_ksiege_glowna(cfg, conn, ksiega)


def pobierz_obroty_i_salda(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None = None
) -> ObrotyISalda:
    """Zestawienie obrotów i sald okresu wskazanego na ekranie (bez wskazania ostatniego)."""
    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        return ObrotyISalda("", "", (), None, True, None)
    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id)
    wiersze = tuple(
        WierszObrotow(
            konto_numer=wiersz.konto_numer,
            konto_nazwa=wiersz.konto_nazwa,
            bo_wn=formatuj_kwote(wiersz.bo_wn),
            bo_ma=formatuj_kwote(wiersz.bo_ma),
            obroty_wn=formatuj_kwote(wiersz.obroty_wn),
            obroty_ma=formatuj_kwote(wiersz.obroty_ma),
            saldo_wn=formatuj_kwote(wiersz.saldo_wn),
            saldo_ma=formatuj_kwote(wiersz.saldo_ma),
            obroty_wn_okres=formatuj_kwote(wiersz.obroty_wn_okres),
            obroty_ma_okres=formatuj_kwote(wiersz.obroty_ma_okres),
        )
        for wiersz in zestawienie.wiersze
    )
    sumy = (
        WierszObrotow(
            konto_numer="",
            konto_nazwa="RAZEM",
            bo_wn=formatuj_kwote(zestawienie.suma_bo_wn),
            bo_ma=formatuj_kwote(zestawienie.suma_bo_ma),
            obroty_wn=formatuj_kwote(zestawienie.suma_obrotow_wn),
            obroty_ma=formatuj_kwote(zestawienie.suma_obrotow_ma),
            saldo_wn=formatuj_kwote(zestawienie.suma_sald_wn),
            saldo_ma=formatuj_kwote(zestawienie.suma_sald_ma),
            obroty_wn_okres=formatuj_kwote(zestawienie.suma_obrotow_okres_wn),
            obroty_ma_okres=formatuj_kwote(zestawienie.suma_obrotow_okres_ma),
        )
        if wiersze
        else None
    )
    return ObrotyISalda(
        okres_nazwa=okres.nazwa,
        na_dzien=zestawienie.na_dzien.isoformat(),
        wiersze=wiersze,
        sumy=sumy,
        zgadza_sie=zestawienie.zgadza_sie,
        okres_id=okres.id,
        ostrzezenie=zestawienie.ostrzezenie,
    )


@dataclass(frozen=True)
class WierszSprawozdania:
    pozycja: str
    tytul: str
    kwota: str
    #: "brak", gdy nie ma roku porównawczego (pierwszy okres ksiąg).
    kwota_poprzedni: str


@dataclass(frozen=True)
class DaneSprawozdania:
    #: Pusty napis znaczy „nie ma żadnego okresu obrotowego" — ten sam
    #: sentynel, co w `ObrotyISalda`.
    okres_nazwa: str
    na_dzien: str
    zalacznik: str
    wariant_rzis: str
    aktywa: tuple[WierszSprawozdania, ...]
    pasywa: tuple[WierszSprawozdania, ...]
    rzis: tuple[WierszSprawozdania, ...]
    wynik_netto: str
    wynik_z_sald: str
    suma_aktywow: str
    suma_pasywow: str
    #: `Sprawozdanie.zgadza_sie` — WŁAŚCIWOŚĆ, nie `sprawdz`, z tego
    #: samego powodu, co przy `ObrotyISalda.zgadza_sie`: niezgodność jest
    #: treścią, po którą ekran istnieje, a nie stanem do zablokowania.
    zgadza_sie: bool
    #: Nazwa okresu roku poprzedniego; pusty napis znaczy brak roku porównawczego.
    okres_poprzedni: str = ""
    #: Zdania o układzie i o kredytach (`Sprawozdanie.uwagi`), rozdzielone spacją.
    uwagi: str = ""


def _wiersze_sprawozdania(
    zrodlo: tuple[WierszSprawozdaniaDomeny, ...],
) -> tuple[WierszSprawozdania, ...]:
    return tuple(
        WierszSprawozdania(
            pozycja=wiersz.pozycja,
            tytul=wiersz.tytul,
            kwota=formatuj_kwote(wiersz.kwota),
            kwota_poprzedni=(
                "brak"
                if wiersz.kwota_poprzedni is None
                else formatuj_kwote(wiersz.kwota_poprzedni)
            ),
        )
        for wiersz in zrodlo
    )


def pobierz_sprawozdanie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None = None
) -> DaneSprawozdania:
    """Bilans i rachunek zysków i strat wybranego okresu obrotowego (bez wyboru ostatniego), na
    jego ostatni dzień — sentynel z pustym `okres_nazwa`, gdy nie ma
    żadnego okresu (świeża spółka przed `ksiegi okres otworz`)."""
    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        return DaneSprawozdania("", "", "", "", (), (), (), "", "", "", "", True)
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres.id)
    return DaneSprawozdania(
        okres_nazwa=sprawozdanie.okres.nazwa,
        na_dzien=sprawozdanie.na_dzien.isoformat(),
        zalacznik=str(sprawozdanie.zalacznik),
        wariant_rzis=str(sprawozdanie.wariant_rzis),
        aktywa=_wiersze_sprawozdania(sprawozdanie.aktywa),
        pasywa=_wiersze_sprawozdania(sprawozdanie.pasywa),
        rzis=_wiersze_sprawozdania(sprawozdanie.rzis),
        wynik_netto=formatuj_kwote(sprawozdanie.wynik_netto),
        wynik_z_sald=formatuj_kwote(sprawozdanie.wynik_z_sald),
        suma_aktywow=formatuj_kwote(sprawozdanie.suma_aktywow),
        suma_pasywow=formatuj_kwote(sprawozdanie.suma_pasywow),
        zgadza_sie=sprawozdanie.zgadza_sie,
        okres_poprzedni=(
            "" if sprawozdanie.okres_poprzedni is None else sprawozdanie.okres_poprzedni.nazwa
        ),
        uwagi=" ".join(sprawozdanie.uwagi),
    )


def eksportuj_sprawozdanie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None
) -> Path:
    """Ten sam wydruk, co CLI `ksiegi sprawozdanie --wydruk`
    (`uslugi.ksiegi.eksportuj_sprawozdanie`, `20_BIEZACE/{rok}/
    sprawozdanie/`, NIE `dane/eksport/` — uzasadnienie w tamtej funkcji).

    Liczy sprawozdanie OD NOWA zamiast brać to, co już wisi na ekranie:
    ekran mógł być otwarty dawno, a wydruk ma iść do urzędu z aktualnym
    stanem ksiąg, nie ze zrzutem sprzed odświeżenia.

    Koperty `with operacja(conn, kontekst)` tu NIE MA (
    od zakłada ją sama usługa
    (`uslugi.ksiegi.eksportuj_sprawozdanie`), więc druga, adapterowa
    koperta była podwójna. Wpis `sprawozdanie_eksport` i tak nosi
    `command_id`/`source` z koperty okna — stempluje go usługa tą samą
    `Kontekst`, którą tu przekazujemy dalej."""
    okres = _okres_jawny(conn, okres_id)
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres.id)
    return uslugi_ksiegi.eksportuj_sprawozdanie(
        cfg, conn, sprawozdanie, kontekst=kontekst
    )


def ustal_osobe_odpowiedzialna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    okres_id: int | None = None,
    od: str = "",
) -> str:
    """Osoba odpowiedzialna za zapisy na ekranie, na stronie i w CLI (UoR art. 14 ust. 4). Bez wskazania okresu
    bierze ostatni. `od` to dzień obowiązywania w formacie RRRR-MM-DD; pusty napis znaczy początek okresu,
    a zmiana osoby w trakcie okresu podaje dzień zmiany. Tak samo działa `ksiegi osoba ustal --od`."""
    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        raise RuntimeError(
            "Nie ma żadnego okresu obrotowego, więc nie ma komu przypisać zapisów. "
            "Okres zakłada polecenie `ksiegi okres otworz`."
        )
    dzien = _data_z_napisu(od, "obowiązuje od") if od.strip() else okres.data_od
    if not okres.data_od <= dzien <= okres.data_do:
        # Osoba wpisana przed początkiem okresu albo po jego końcu nie obowiązuje w żadnym dekrecie tego okresu.
        raise KsiegiError(
            f"Data „obowiązuje od” {dzien.isoformat()} jest poza okresem {okres.nazwa} "
            f"({okres.data_od.isoformat()}–{okres.data_do.isoformat()}). Wybierz dzień z okresu.",
            kod="ksiegi.osoba_poza_okresem",
        )
    uslugi_ksiegi.ustal_osobe_ksiag(conn, kontekst=kontekst, nazwa=nazwa, od=dzien)
    return f"Osoba odpowiedzialna za zapisy od {dzien.isoformat()}: {nazwa.strip()}."


def wydruk_dziennika(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None = None
) -> Path:
    """Wydruk dziennika okresu wskazanego na ekranie, z datą dzisiejszą jako datą sporządzenia
    (art. 13 ust. 4 pkt 2). Ten sam plik co CLI `ksiegi wydruk-dziennika`."""
    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        raise RuntimeError(
            "Nie ma żadnego okresu obrotowego, więc nie ma czego drukować. "
            "Okres zakłada polecenie `ksiegi okres otworz`."
        )
    return uslugi_ksiegi.eksportuj_wydruk_dziennika(
        cfg, conn, kontekst=kontekst, okres_id=okres.id, data_sporzadzenia=date.today()
    )


def wydruk_dokumentacji_polityki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, na_dzien: date
) -> Path:
    """Dokumentacja polityki rachunkowości (UoR art. 10) na dzień. Ten sam plik co
    CLI `ksiegi polityka dokumentacja` i przycisk na ekranie sprawozdania."""
    return uslugi_ksiegi.eksportuj_dokumentacje_polityki(
        cfg, conn, kontekst=kontekst, na_dzien=na_dzien
    )


def dzien_dokumentacji_polityki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None = None
) -> str:
    """Dzień (RRRR-MM-DD), na który ekran i strona drukują dokumentację polityki: koniec wybranego okresu
    obrotowego (bez wyboru ostatniego), jak `na_dzien` w `pobierz_sprawozdanie`. Pusty napis znaczy brak okresu, ten sam
    sentynel co w `DaneSprawozdania`.

    Sygnatura `(cfg, conn, *, kontekst)` jak u każdego odczytu, który wątek okna i zdalny wątek
    wołają z configiem. `cfg` i `kontekst` tu nie są potrzebne.

    Nie liczy sprawozdania, więc odmowa sprawozdania (np. brak roku poprzedniego) tego dnia
    nie blokuje: polityka nie zależy od bilansu."""
    okres = _okres_wybrany(conn, okres_id)
    return "" if okres is None else okres.data_do.isoformat()


# ---------------------------------------------------------------------
# Sprawozdanie: progi, zatrudnienie i podpis — adaptery nad `uslugi.ksiegi`
# dla okna i strony. Liczby i daty przychodzą jako napisy, tu się parsują,
# więc ekran i strona nie widzą `Decimal` ani `date`. Dotyczą wybranego
# okresu obrotowego (bez wyboru ostatniego), tak jak `pobierz_sprawozdanie`.
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class DaneProgowSprawozdania:
    """Kategoria jednostki i pozycje do zrobienia, już jako napisy. Pusty
    `okres_nazwa` znaczy „nie ma okresu obrotowego", jak w `DaneSprawozdania`."""

    okres_nazwa: str
    kategoria: str
    rok_biezacy: str
    rok_poprzedni: str
    badanie: str
    pozycje: tuple[str, ...]


def _data_z_napisu(tekst: str, pole: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” nie jest datą: {tekst!r}.\nCO ZROBIĆ: wpisz datę w formacie RRRR-MM-DD.",
            kod="ksiegi.zla_data",
        ) from blad


def _data_opcjonalna(tekst: str, pole: str) -> date | None:
    return None if not tekst.strip() else _data_z_napisu(tekst, pole)


def pobierz_progi(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None = None, kurs_eur: str = ""
) -> DaneProgowSprawozdania:
    """Kategoria jednostki i pozycje do zrobienia dla wybranego okresu.

    `kurs_eur` to kurs NBP z dnia bilansowego roku poprzedniego; pusty oznacza brak, a wtedy
    badanie nie jest oceniane (`uslugi.ksiegi.progi_jednostki`)."""
    from eliczydlo.core.kwoty import formatuj_kwote

    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        return DaneProgowSprawozdania("", "", "", "", "", ())
    kurs = None if not kurs_eur.strip() else liczba_dziesietna(kurs_eur, "kurs EUR")
    ocena = uslugi_ksiegi.progi_jednostki(cfg, conn, okres_id=okres.id, kurs_eur=kurs)
    biezacy = ocena.biezacy
    rok_biezacy = (
        f"aktywa {formatuj_kwote(biezacy.aktywa)}, przychody {formatuj_kwote(biezacy.przychody)}, "
        f"zatrudnienie {biezacy.zatrudnienie} (źródło: {ocena.zrodlo_zatrudnienia})"
    )
    rok_poprzedni = ""
    if ocena.poprzedni is not None:
        rok_poprzedni = (
            f"aktywa {formatuj_kwote(ocena.poprzedni.aktywa)}, przychody "
            f"{formatuj_kwote(ocena.poprzedni.przychody)}, zatrudnienie {ocena.poprzedni.zatrudnienie} "
            f"(źródło: {ocena.zrodlo_zatrudnienia_poprzedniego})"
        )
    badanie = {True: "tak", False: "nie", None: "nie ustalono (brak kursu)"}[ocena.obowiazek_badania]
    return DaneProgowSprawozdania(
        okres_nazwa=okres.nazwa,
        kategoria=ocena.kategoria,
        rok_biezacy=rok_biezacy,
        rok_poprzedni=rok_poprzedni,
        badanie=badanie,
        pozycje=ocena.pozycje,
    )


def _okres_jawny(conn: sqlite3.Connection, okres_id: int | None) -> OkresObrotowy:
    """Zapisy i wydruki sprawozdania idą tylko do okresu, który wskazał właściciel. Bez wyboru odmowa:
    obok otwartego okresu roku bieżącego może być już otwarty okres następnego roku i zapis trafiłby
    w jego sprawozdanie."""
    if okres_id is None and _okres_ostatni(conn) is not None:
        raise KsiegiError(
            "Wybierz okres obrotowy, którego ma dotyczyć zapis. Program nie wybiera go za ciebie.",
            kod="sprawozdanie.brak_wyboru_okresu",
        )
    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        raise KsiegiError(
            "Nie ma żadnego okresu obrotowego, więc nie ma czego zapisać. Okres zakłada "
            "polecenie `ksiegi okres otworz`.",
            kod="ksiegi.brak_okresu",
        )
    return okres


def zapisz_zatrudnienie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    etaty: str,
    oswiadczyl: str,
    dzien: str,
    okres_id: int | None,
) -> None:
    """Oświadczenie kierownika o średnim zatrudnieniu, gdy kartoteka płac nie ma umów o pracę."""
    okres = _okres_jawny(conn, okres_id)
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=kontekst,
        okres_id=okres.id,
        zatrudnienie=liczba_dziesietna(etaty, "zatrudnienie w etatach"),
        oswiadczyl=oswiadczyl,
        dzien=_data_z_napisu(dzien, "data oświadczenia"),
    )


ZARZADY_PODPISU: tuple[str, ...] = ("", "jednoosobowy", "wieloosobowy")


def czlonkowie_zarzadu_z_tekstu(tekst: str) -> tuple[uslugi_ksiegi.CzlonekZarzadu, ...]:
    """Jeden członek na wiersz, w postaci `NAZWISKO:oswiadczenie` albo `NAZWISKO:odmowa`.
    Puste wiersze się pomijają."""
    return tuple(
        uslugi_ksiegi.czlonek_zarzadu_z_wpisu(wiersz)
        for wiersz in tekst.splitlines()
        if wiersz.strip()
    )


def pola_podpisu_i_tekstow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None = None
) -> tuple[dict[str, str], dict[str, str]]:
    """Zapisany podpis i teksty e-Sprawozdania jako napisy pod nazwami parametrów `zapisz_podpis`
    i `zapisz_teksty_sprawozdania`. Zapis zastępuje całość, więc formularz zaczyna od tego, co już jest."""
    okres = _okres_wybrany(conn, okres_id)
    if okres is None:
        return {}, {}
    return uslugi_ksiegi.pola_podpisu(conn, okres_id=okres.id), uslugi_ksiegi.pola_tekstow(conn, rok=okres.data_do.year)


def zapisz_podpis(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    podpisal: str,
    dzien: str,
    dzialalnosc_dzien: str = "",
    badanie_firma: str = "",
    badanie_umowa_dzien: str = "",
    zarzad: str = "",
    czlonkowie_tekst: str = "",
    okres_id: int | None,
) -> None:
    """Podpis, data sprawozdania z działalności, umowa o badanie i zarząd.

    `zarzad` to jeden z `ZARZADY_PODPISU`: pusty znaczy „nie wpisano”. `czlonkowie_tekst`
    to pozostali członkowie zarządu wieloosobowego, po jednym w wierszu."""
    if zarzad not in ZARZADY_PODPISU:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj zarządu {zarzad!r}.\nCO ZROBIĆ: wybierz jeden z: {', '.join(ZARZADY_PODPISU[1:])}.",
            kod="ksiegi.zarzad_nieznany",
        )
    okres = _okres_jawny(conn, okres_id)
    uslugi_ksiegi.zapisz_podpis_i_badanie(
        conn,
        kontekst=kontekst,
        okres_id=okres.id,
        podpisal=podpisal,
        data_podpisu=_data_z_napisu(dzien, "data podpisu"),
        dzialalnosc_data=_data_opcjonalna(dzialalnosc_dzien, "data sprawozdania z działalności"),
        badanie_firma=badanie_firma.strip() or None,
        badanie_umowa_data=_data_opcjonalna(badanie_umowa_dzien, "data umowy o badanie"),
        zarzad_jednoosobowy={"": None, "jednoosobowy": True, "wieloosobowy": False}[zarzad],
        czlonkowie=czlonkowie_zarzadu_z_tekstu(czlonkowie_tekst),
    )


# ---------------------------------------------------------------------
# CIT — pięć adapterów
# nad `uslugi.cit`, wyłącznie dla podmiotu na księgach handlowych.
# ---------------------------------------------------------------------

#: Etykiety statusu podatnika CIT — mapowanie WYŁĄCZNIE nazw, bez żadnej
#: stawki: stawka (9%/19%) przychodzi już policzona z `rejestr_regul`
#: przez `uslugi.cit.zaliczka`/`ewidencja_roczna`, nigdy z tego słownika.
WYBORY_STATUSU_CIT: dict[str, str] = {
    "maly": "Mały podatnik",
    "rozpoczynajacy": "Podatnik rozpoczynający działalność",
    "pozostaly": "Pozostały podatnik",
    "ryczalt": "Ryczałt od dochodów spółek (estoński CIT)",
}

WYBORY_ZALICZEK_CIT: dict[str, str] = {
    "miesieczna": "Miesięczna",
    "kwartalna": "Kwartalna",
}

_ETYKIETY_DZIALALNOSCI_38AE: dict[str | None, str] = {
    "tak": "tak",
    "nie": "nie",
    None: "brak odpowiedzi",
}

_ETYKIETY_KIERUNKU_ROZNICY: dict[str, str] = {
    "zwieksza": "zwiększa dochód",
    "zmniejsza": "zmniejsza dochód",
}

#: Wybory formularzy okna i strony (wartość usługi -> napis dla człowieka): kartoteka CIT i rodzaj korekty.
#: Okno i strona nie mają własnych list, więc nowy rodzaj pojawia się w obu naraz.
WYBORY_RODZAJU_ROZNICY_CIT: dict[str, str] = {rodzaj: opis.nazwa for rodzaj, opis in RODZAJE_ROZNIC.items()}


@dataclass(frozen=True)
class DaneProfiluCit:
    """Kartoteka podatkowa spółki obowiązująca dziś. Pusty napis w
    `obowiazuje_od` znaczy „nie ma kartoteki" — ten sam sentynel, co w
    `DaneSprawozdania`, żeby ekran wiedział bez łapania wyjątku."""

    id: int
    obowiazuje_od: str
    status_podatnika: str
    czestotliwosc_zaliczek: str
    podstawa: str
    #: „tak”, „nie” albo „brak odpowiedzi”: odpowiedź o działalności z art. 38ae ust. 4 pkt 1.
    dzialalnosc_38ae: str


@dataclass(frozen=True)
class DaneKursuRokuCit:
    """Kurs NBP z ostatniego dnia roboczego roku, z którego liczy się próg art. 38ae,
    już jako napisy dla okna i strony."""

    okres_id: int
    dzien_kursu: str
    kurs: str
    tabela: str
    data_publikacji: str


@dataclass(frozen=True)
class DanePotwierdzeniaStawkiCit:
    """Ostatnie potwierdzenie warunków stawki 9% okresu, już jako napisy dla
    okna i strony: liczby z dziennika (kurs) klient dostaje w postaci tekstu,
    bez przeliczania po swojej stronie."""

    ust_1a: bool
    ust_1c: bool
    zyski_kapitalowe: bool
    dzien_kursu: str
    kurs: str
    tabela: str
    data_publikacji: str


@dataclass(frozen=True)
class WierszHistoriiCit:
    obowiazuje_od: str
    obowiazuje_do: str
    status_podatnika: str
    czestotliwosc_zaliczek: str
    podstawa: str


@dataclass(frozen=True)
class WierszRoznicyCit:
    id: int
    data_ujecia: str
    kwota: str
    kierunek: str
    rodzaj: str
    opis: str
    podstawa_prawna: str
    #: Co jeszcze trzeba wpisać do wiersza sprzed migracji 0336: "charakter", "rok" albo "" (nic). Pyta o to
    #: `uzupelnij_roznice_cit`.
    czego_brakuje: str = ""


@dataclass(frozen=True)
class DaneRoznicCit:
    #: Pusty napis znaczy „nie ma żadnego okresu obrotowego" — ten sam
    #: sentynel, co w `DaneSprawozdania`.
    okres_nazwa: str
    wiersze: tuple[WierszRoznicyCit, ...]
    #: Okres, którego dotyczą wiersze; `None` przy braku okresu. Formularz nkup na ekranie
    #: wiąże nkup z tym okresem, więc ekran nie zgaduje go po nazwie.
    okres_id: int | None


@dataclass(frozen=True)
class DaneZaliczkiCit:
    miesiac: str
    status_podatnika: str
    stawka: str
    wynik_rachunkowy: str
    suma_korekt: str
    dochod: str
    #: Strata z lat ubiegłych odliczona w roku okresu, przed podstawą.
    odliczona_strata: str
    podstawa: str
    podatek_narastajaco: str
    zaplacono: str
    do_zaplaty: str
    #: Miesiące z planem bez odpisu w księgach, po przecinku, albo „brak”.
    miesiace_do_zaksiegowania: str
    wersja_regul: str


@dataclass(frozen=True)
class WierszEwidencjiCit:
    pozycja: str
    tytul: str
    kwota: str


@dataclass(frozen=True)
class DaneEwidencjiRocznejCit:
    okres_nazwa: str
    status_podatnika: str
    czestotliwosc_zaliczek: str
    podstawa_statusu: str
    stawka: str
    dochod: str
    podstawa_opodatkowania: str
    podatek_nalezny: str
    zaliczki_zaplacone: str
    do_zaplaty: str
    nadplata: str
    strata_podatkowa: str
    wersja_regul: str
    wiersze: tuple[WierszEwidencjiCit, ...]


def ustal_profil_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    status_podatnika: str,
    czestotliwosc_zaliczek: str,
    podstawa: str,
) -> int:
    """Kartoteka podatkowa spółki od wskazanego dnia: CLI `cit profil ustal`, okno i strona wołają
    tę samą funkcję. Data i wybory przychodzą jako napisy i są sprawdzane tutaj, bez wartości
    domyślnej. Zwraca id kartoteki; brak podstawy i nakładanie się kartotek odmawiają w usłudze."""
    try:
        obowiazuje_od = date.fromisoformat(obowiazuje_od_tekst)
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data „{obowiazuje_od_tekst}” ma postać RRRR-MM-DD.", kod="cit.profil"
        ) from None
    return uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=obowiazuje_od,
        status_podatnika=_z_zbioru(
            status_podatnika, get_args(StatusPodatnika), "Status podatnika", "cit.profil"
        ),
        czestotliwosc_zaliczek=_z_zbioru(
            czestotliwosc_zaliczek, get_args(CzestotliwoscZaliczek), "Częstotliwość zaliczek", "cit.profil"
        ),
        podstawa=podstawa,
    )


def pobierz_profil_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> DaneProfiluCit | None:
    """Kartoteka podatkowa obowiązująca dziś, albo `None`, gdy spółka
    jeszcze jej nie zapisała — `None` jest odpowiedzią PRAWDZIWĄ (ten sam
    wzorzec, co `uslugi.cit.profil_lub_brak`), a nie stanem do ukrycia."""
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=date.today())
    if profil is None:
        return None
    return DaneProfiluCit(
        id=profil.id,
        obowiazuje_od=profil.obowiazuje_od.isoformat(),
        status_podatnika=WYBORY_STATUSU_CIT[profil.status_podatnika],
        czestotliwosc_zaliczek=WYBORY_ZALICZEK_CIT[
            profil.czestotliwosc_zaliczek
        ],
        podstawa=profil.podstawa,
        dzialalnosc_38ae=_ETYKIETY_DZIALALNOSCI_38AE[profil.dzialalnosc_38ae],
    )


def _dane_potwierdzenia_cit(p: PotwierdzenieStawki) -> DanePotwierdzeniaStawkiCit:
    return DanePotwierdzeniaStawkiCit(
        ust_1a=p.ust_1a,
        ust_1c=p.ust_1c,
        zyski_kapitalowe=p.zyski_kapitalowe,
        dzien_kursu=p.dzien_kursu.isoformat(),
        kurs=str(p.kurs).replace(".", ","),
        tabela=p.tabela,
        data_publikacji=p.data_publikacji.isoformat(),
    )


def pobierz_potwierdzenie_stawki_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int
) -> DanePotwierdzeniaStawkiCit | None:
    """Ostatnie potwierdzenie warunków stawki 9% okresu albo `None`, gdy go
    jeszcze nie ma. Czysty odczyt."""
    wynik = uslugi_cit.potwierdzenie_stawki(conn, okres_id=okres_id)
    return None if wynik is None else _dane_potwierdzenia_cit(wynik)


def potwierdz_stawke_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    ust_1a: bool,
    ust_1c: bool,
    zyski_kapitalowe: bool,
    client: httpx.Client | None = None,
) -> DanePotwierdzeniaStawkiCit:
    """Zapis odpowiedzi człowieka na warunki stawki 9% i kursu NBP z pierwszego
    dnia roboczego roku podatkowego — ten sam zapis co CLI `cit stawka
    potwierdz`. Brak kursu odmawia i nic nie zapisuje."""
    return _dane_potwierdzenia_cit(
        uslugi_cit.potwierdz_stawke(
            conn,
            kontekst=kontekst,
            okres_id=okres_id,
            ust_1a=ust_1a,
            ust_1c=ust_1c,
            zyski_kapitalowe=zyski_kapitalowe,
            client=client,
        )
    )


def _dane_kursu_roku_cit(kurs: uslugi_cit.KursRokuPodatkowego) -> DaneKursuRokuCit:
    return DaneKursuRokuCit(
        okres_id=kurs.okres_id,
        dzien_kursu=kurs.dzien_kursu.isoformat(),
        kurs=str(kurs.kurs).replace(".", ","),
        tabela=kurs.tabela,
        data_publikacji=kurs.data_publikacji.isoformat(),
    )


def pobierz_kurs_roku_art38ae_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int
) -> DaneKursuRokuCit | None:
    """Ostatni zapisany kurs roku z art. 38ae albo `None`, gdy go jeszcze nie ma. Czysty odczyt."""
    wynik = uslugi_cit.kurs_roku_art38ae(conn, okres_id=okres_id)
    return None if wynik is None else _dane_kursu_roku_cit(wynik)


def zapisz_kurs_roku_art38ae_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    client: httpx.Client | None = None,
) -> DaneKursuRokuCit:
    """Pobranie kursu NBP z ostatniego dnia roboczego roku i zapis w dzienniku. Ta sama
    funkcja co CLI `cit art38ae kurs`; sieć rusza tu, na polecenie, a odmowa NBP nic nie zapisuje."""
    return _dane_kursu_roku_cit(
        uslugi_cit.zapisz_kurs_roku_art38ae(
            conn, kontekst=kontekst, okres_id=okres_id, client=client
        )
    )


def ustaw_dzialalnosc_art38ae_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    profil_id: int,
    odpowiedz: str,
) -> None:
    """Odpowiedź „tak” albo „nie” o działalności z art. 38ae ust. 4 pkt 1 w kartotece CIT.
    Ta sama funkcja co CLI `cit art38ae odpowiedz`, okno i strona; bez sieci."""
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst, profil_id=profil_id, odpowiedz=odpowiedz
    )


def pobierz_historie_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszHistoriiCit, ...]:
    """Wszystkie kartoteki podatkowe spółki, od najstarszej — historia
    ma zostać czytelna stawką, która wtedy obowiązywała."""
    return tuple(
        WierszHistoriiCit(
            obowiazuje_od=p.obowiazuje_od.isoformat(),
            obowiazuje_do="—" if p.obowiazuje_do is None else p.obowiazuje_do.isoformat(),
            status_podatnika=WYBORY_STATUSU_CIT[p.status_podatnika],
            czestotliwosc_zaliczek=WYBORY_ZALICZEK_CIT[
                p.czestotliwosc_zaliczek
            ],
            podstawa=p.podstawa,
        )
        for p in uslugi_cit.historia_profili(conn)
    )


def pobierz_roznice_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_obrotowy_id: int | None,
) -> DaneRoznicCit:
    """Ewidencja różnic WSKAZANEGO okresu obrotowego. Bez wskazania (`None`) sentynel z pustym
    `okres_nazwa`: program nie zgaduje okresu, bo korekta w złym okresie trafia do złego roku
    podatkowego (reguła 5 AGENTS.md). Nieznany numer okresu to odmowa, nie cichy powrót do ostatniego."""
    okres = None if okres_obrotowy_id is None else _okres_wybrany(conn, okres_obrotowy_id)
    if okres is None:
        return DaneRoznicCit("", (), None)
    wiersze = tuple(
        WierszRoznicyCit(
            id=r.id,
            data_ujecia=r.data_ujecia.isoformat(),
            kwota=formatuj_kwote(r.kwota),
            kierunek=_ETYKIETY_KIERUNKU_ROZNICY[r.kierunek],
            rodzaj=RODZAJE_ROZNIC[r.rodzaj].nazwa,
            opis=r.opis,
            podstawa_prawna=r.podstawa_prawna,
            czego_brakuje=r.czego_brakuje,
        )
        for r in uslugi_cit.roznice(conn, okres_id=okres.id)
    )
    return DaneRoznicCit(okres.nazwa, wiersze, okres.id)


def usun_roznice_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, roznica_id: int
) -> None:
    """Usunięcie wpisu ewidencji różnic: CLI `cit roznica usun`, okno i strona wołają tę samą
    funkcję. Wolno bez storna, bo ewidencja to rejestr pomocniczy; po złożeniu CIT-8 za rok okresu usługa odmawia."""
    uslugi_cit.usun_roznice(conn, kontekst=kontekst, roznica_id=roznica_id)


def uzupelnij_roznice_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    roznica_id: int,
    charakter_tekst: str,
    rok_tekst: str,
    nieujety_w_ksiegach: bool = False,
) -> None:
    """Odpowiedź na wpis ewidencji różnic sprzed migracji 0336: CLI `cit roznica uzupelnij`, okno i strona wołają
    tę samą funkcję. Dokładnie jedna z trzech: charakter (`trwaly`, `przejsciowy`), rok ujęcia w księgach albo
    `nieujety_w_ksiegach` (koszt K_8). Napisy są parsowane tutaj, a nie w adapterach; puste pole to brak odpowiedzi,
    a zła postać to odmowa."""
    charakter = charakter_tekst.strip() or None
    tekst_roku = rok_tekst.strip()
    if tekst_roku and not tekst_roku.isdigit():
        raise NieprawidloweDaneError(
            f"Rok ujęcia w księgach „{tekst_roku}” ma postać RRRR.", kod="cit.roznica_uzupelnij"
        )
    rok = int(tekst_roku) if tekst_roku else None
    uslugi_cit.uzupelnij_roznice(
        conn,
        kontekst=kontekst,
        roznica_id=roznica_id,
        charakter=charakter,
        rok_ujecia_w_ksiegach=rok,
        nieujety_w_ksiegach=nieujety_w_ksiegach,
    )


def policz_zaliczke_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, miesiac: str
) -> DaneZaliczkiCit:
    """Zaliczka CIT narastająco do wskazanego miesiąca — ten sam wynik,
    co CLI `cit zaliczka --miesiac`. `miesiac` jest napisem BEZ wartości
    domyślnej: program nie zgaduje, za który miesiąc liczyć zobowiązanie
    idące do urzędu (reguła 5 AGENTS.md).

    Okres obrotowy jest ROZWIĄZYWANY Z MIESIĄCA (`uslugi.zamkniecie_okresu
    .okres_obrotowy_miesiaca`, ta sama funkcja co w `uslugi.rozliczenie`), a nie brany jako „ostatni
    otwarty". Przedtem trzy powłoki dawały
    trzy różne odpowiedzi na to samo pytanie: okno brało `_okres_ostatni`
    (`max` po `data_od`), wiersz poleceń wymagał `--okres` jawnie, a
    `uslugi.rozliczenie` rozwiązywał okres z miesiąca. Zaliczka za
    styczeń policzona w okresie 2027, bo ten był „ostatni", jest kwotą
    z innego roku podatkowego niż ta, o którą właściciel pytał."""
    okres = uslugi_zamkniecie_okresu.okres_obrotowy_miesiaca(conn, miesiac)
    if okres is None:
        raise RuntimeError(
            f"Miesiąc {miesiac} nie należy do żadnego okresu obrotowego, więc "
            "nie ma okresu, za który liczyłaby się zaliczka CIT narastająco — "
            "okres zakłada polecenie `ksiegi okres otworz`."
        )
    wynik = uslugi_cit.zaliczka(cfg, conn, okres_id=okres.id, miesiac=miesiac)
    miesiace = uslugi_cit.miesiace_do_zaksiegowania(conn, okres_id=okres.id, miesiac=miesiac)
    return DaneZaliczkiCit(
        miesiac=wynik.miesiac,
        status_podatnika=WYBORY_STATUSU_CIT[wynik.status_podatnika],
        stawka=formatuj_procent(wynik.stawka),
        wynik_rachunkowy=formatuj_kwote(wynik.dochod.wynik_rachunkowy),
        suma_korekt=formatuj_kwote(wynik.dochod.suma_korekt),
        dochod=formatuj_kwote(wynik.dochod.dochod),
        odliczona_strata=formatuj_kwote(wynik.odliczenie_straty),
        podstawa=formatuj_kwote(wynik.podstawa),
        podatek_narastajaco=formatuj_kwote(wynik.podatek_narastajaco),
        zaplacono=formatuj_kwote(wynik.zaplacono),
        do_zaplaty=formatuj_kwote(wynik.do_zaplaty),
        miesiace_do_zaksiegowania=", ".join(miesiace) or "brak",
        wersja_regul=wynik.wersja_regul,
    )


@dataclass(frozen=True)
class WierszOkresuObrotowego:
    """Jedna pozycja listy okresów obrotowych na ekranie — identyfikator
    i gotowa etykieta. Ekran nie składa etykiety sam i nie zna dat."""

    okres_id: int
    etykieta: str
    #: Dane okresu do wypełnienia poprawy w oknie (wybór okresu kopiuje je do pól); etykietę ekran składa z gotowej.
    nazwa: str
    data_od: date
    data_do: date
    pierwszy_po_zmianie_roku: bool
    poczatek_roku_obrotowego: date | None
    podstawa_zamkniecia: str | None


def pobierz_okresy_obrotowe(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[WierszOkresuObrotowego, ...]:
    """Wszystkie okresy obrotowe, od najnowszego — do listy wyboru na
    ekranie CIT (zestawienie roczne).

    Kolejność jest odwrotna do `uslugi.ksiegi.okresy`, bo lista ma na
    górze okres, o który właściciel pyta najczęściej. Kolejność NIE jest
    wartością początkową: ekran zaczyna od pozycji „— wybierz okres —",
    wzorem `PoleDatyBezWartosciPoczatkowej` (reguła 5)."""
    return tuple(
        WierszOkresuObrotowego(
            okres_id=o.id,
            etykieta=(
                f"{o.nazwa} ({o.data_od.isoformat()}–{o.data_do.isoformat()}, "
                f"{o.status}{_dopisek_podstawy_zamkniecia(o.podstawa_zamkniecia)})"
            ),
            nazwa=o.nazwa,
            data_od=o.data_od,
            data_do=o.data_do,
            pierwszy_po_zmianie_roku=o.pierwszy_po_zmianie_roku,
            poczatek_roku_obrotowego=o.poczatek_roku_obrotowego,
            podstawa_zamkniecia=o.podstawa_zamkniecia,
        )
        for o in sorted(uslugi_ksiegi.okresy(conn), key=lambda o: (o.data_od, o.id), reverse=True)
    )


# --- Okres obrotowy spółki: okno, strona i CLI wołają te same funkcje ---

#: Podstawy zamknięcia ksiąg w połowie miesiąca (art. 12 ust. 2 pkt 2–6 UoR). Okno, strona i CLI biorą listę stąd,
#: żeby mieć te same nazwy i opisy.
PODSTAWY_ZAMKNIECIA_OKRESU: dict[str, str] = ksiegi_model.PODSTAWY_ZAMKNIECIA


def _dopisek_podstawy_zamkniecia(podstawa: str | None) -> str:
    """Etykieta okresu na liście (okno, strona, CIT, JPK, dziennik) pokazuje krótką nazwę podstawy zamknięcia.
    Bez podstawy dopisku nie ma. Kod spoza listy to błąd danych, więc słownik rzuca wyjątkiem, nie zgaduje."""
    if podstawa is None:
        return ""
    return f", zamknięcie: {ksiegi_model.PODSTAWY_ZAMKNIECIA_KROTKO[podstawa]}"


def liczba_miesiecy_okresu(data_od: date, data_do: date) -> int:
    """Okno pokazuje w potwierdzeniu, ile miesięcy obejmuje okres (`uslugi.ksiegi.miesiace_okresu`)."""
    return uslugi_ksiegi.miesiace_okresu(data_od, data_do)


def otworz_okres_obrotowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nazwa: str,
    data_od: date,
    data_do: date,
    *,
    kontekst: Kontekst,
    podstawa: str | None = None,
    pierwszy_po_zmianie_roku: bool = False,
    poczatek_roku_obrotowego: date | None = None,
    podstawa_zamkniecia: str | None = None,
) -> int:
    """„Otwórz okres obrotowy” (okno, strona, CLI): ta sama funkcja co `ksiegi okres otworz`,
    `uslugi.ksiegi.otworz_okres_obrotowy`. Zwraca identyfikator nowego okresu; odmowa jest
    wyjątkiem bez zapisu."""
    return uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa=nazwa,
        data_od=data_od,
        data_do=data_do,
        podstawa=podstawa,
        pierwszy_po_zmianie_roku=pierwszy_po_zmianie_roku,
        poczatek_roku_obrotowego=poczatek_roku_obrotowego,
        podstawa_zamkniecia=podstawa_zamkniecia,
        cfg=cfg,
    )


def popraw_okres_obrotowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres_id: int,
    nazwa: str,
    data_od: date,
    data_do: date,
    *,
    kontekst: Kontekst,
    podstawa: str | None = None,
    pierwszy_po_zmianie_roku: bool | None = None,
    poczatek_roku_obrotowego: date | None = None,
    bez_poczatku_roku_obrotowego: bool = False,
    podstawa_zamkniecia: str | None = None,
    bez_podstawy_zamkniecia: bool = False,
) -> None:
    """„Popraw okres obrotowy” (okno, strona, CLI): ta sama funkcja co `ksiegi okres popraw`,
    `uslugi.ksiegi.popraw_okres_obrotowy`. Dotyczy tylko okresu bez dekretów i powiązań. Pola roku obrotowego
    bez wyboru zostają zapisane (szczegóły w `uslugi.ksiegi.popraw_okres_obrotowy`)."""
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        nazwa=nazwa,
        data_od=data_od,
        data_do=data_do,
        podstawa=podstawa,
        pierwszy_po_zmianie_roku=pierwszy_po_zmianie_roku,
        poczatek_roku_obrotowego=poczatek_roku_obrotowego,
        bez_poczatku_roku_obrotowego=bez_poczatku_roku_obrotowego,
        podstawa_zamkniecia=podstawa_zamkniecia,
        bez_podstawy_zamkniecia=bez_podstawy_zamkniecia,
        cfg=cfg,
    )


def usun_okres_obrotowy(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, *, kontekst: Kontekst
) -> None:
    """„Usuń okres obrotowy” (okno, strona, CLI): ta sama funkcja co `ksiegi okres usun`.
    Odmowa, gdy okres ma dekrety, jest zamknięty albo leży między dwoma okresami."""
    uslugi_ksiegi.usun_okres_obrotowy(conn, kontekst=kontekst, okres_id=okres_id)


def zamknij_okres(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres_id: int,
    *,
    data_zatwierdzenia: date | None,
    kontekst: Kontekst,
    bez_zatwierdzenia: bool = False,
) -> WynikZamknieciaOkresu:
    """„Zamknij okres” (okno, strona, CLI): ta sama funkcja co `ksiegi zamknij`.
    NIEODWRACALNE: wynik idzie na 860, okres dostaje pieczęć i przestaje przyjmować dekrety.
    Wynik niesie pieczęć, żeby ekran mogł ją pokazać. `data_zatwierdzenia` to dzień zatwierdzenia
    sprawozdania, wymagany przed każdą bramką.

    Bramkę i pieczęć składa `uslugi.rozliczenie.zamknij_okres_obrotowy`, więc odmowa jest ta sama
    z każdego klienta. Ten adapter tylko przekazuje wynik dalej."""
    return uslugi_rozliczenie.zamknij_okres_obrotowy(
        cfg,
        conn,
        okres_id,
        data_zatwierdzenia=data_zatwierdzenia,
        kontekst=kontekst,
        bez_zatwierdzenia=bez_zatwierdzenia,
    )


def wycen_zobowiazania_walutowe(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, *, kontekst: Kontekst
) -> WynikWyceny:
    """„Wyceń zobowiązania walutowe” (okno, strona, CLI): ta sama funkcja co `ksiegi wycena zobowiazania`.

    Kurs średni NBP obowiązujący na dzień bilansowy okresu (ostatnia tabela ogłoszona nie później niż ten
    dzień) pobiera się tu, na polecenie. Brak kursu odmawia bez zapisu."""
    return uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst, okres_id=okres_id, pobierz_kurs=kurs_obowiazujacy
    )


def cofnij_wycene_zobowiazania(
    cfg: Konfiguracja, conn: sqlite3.Connection, wycena_id: int, *, kontekst: Kontekst
) -> Wycena:
    """„Cofnij wycenę” (okno, strona, CLI): storno wyceny razem z jej odwróceniem i ewidencją CIT."""
    return uslugi_ksiegi.cofnij_wycene_zobowiazania(conn, kontekst=kontekst, wycena_id=wycena_id)


def wyceny_zobowiazan(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int, *, kontekst: Kontekst
) -> list[Wycena]:
    """Wyceny zapisane na dzień bilansowy okresu (okno, strona, CLI). Odczyt bez zapisu."""
    return uslugi_ksiegi.wyceny_zobowiazan(conn, okres_id=okres_id)


def rozlicz_wynik_finansowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_operacji: date,
    konto_docelowe: str,
    opis: str,
    *,
    kontekst: Kontekst,
) -> int:
    """„Rozlicz wynik finansowy” (okno, strona, CLI): ta sama funkcja co `ksiegi wynik-rozlicz`,
    `uslugi.ksiegi.rozlicz_wynik_finansowy`. `konto_docelowe` to 820 albo 801 i nie ma wartości
    domyślnej: podział wyniku jest decyzją organu zatwierdzającego."""
    return uslugi_ksiegi.rozlicz_wynik_finansowy(
        conn,
        kontekst=kontekst,
        data_operacji=data_operacji,
        konto_docelowe=konto_docelowe,
        opis=opis,
    )


# --- Polityka rachunkowości spółki: okno, strona i CLI wołają te same funkcje ---

#: Wybory polityki jako pary (wartość zapisywana, etykieta). Zbiory są te same,
#: co w `ksiegi.polityka` i w `CHECK` migracji 0036. Amortyzacja bilansowa ma w
#: formularzu tylko „własna”: dla spółki kapitałowej równanie do podatkowej
#: odmawia usługa (UoR art. 32 ust. 7 i 8 pkt 2), więc pokazywanie drugiej
#: wartości byłoby zapraszaniem do odmowy.
WYBORY_POLITYKI: dict[str, tuple[tuple[str, str], ...]] = {
    "zalacznik_sprawozdania": (("1", "Załącznik nr 1"), ("4", "Załącznik nr 4"), ("5", "Załącznik nr 5")),
    "wariant_rzis": (("porownawczy", "porównawczy"), ("kalkulacyjny", "kalkulacyjny")),
    "odroczony_podatek": (("ustalany", "ustalany"), ("pominiety", "pominięty")),
    "amortyzacja_bilansowa": (("wlasna", "własna"),),
    "leasing": (("podatkowy", "według przepisów podatkowych"), ("bilansowy", "według przepisów o rachunkowości")),
    "rachunek_przeplywow": (("sporzadzany", "sporządzany"), ("pominiety", "pominięty")),
}


@dataclass(frozen=True)
class WierszPolityki:
    """Jedna wersja polityki rachunkowości na ekranie. Pola są gotowymi
    napisami: okno i strona nie formatują dat, kwot ani wyborów."""

    id: int
    obowiazuje_od: str
    obowiazuje_do: str
    uchwala: str
    zalacznik: str
    wariant_rzis: str
    odroczony_podatek: str
    amortyzacja_bilansowa: str
    leasing: str
    rachunek_przeplywow: str
    prog_rmk: str
    konto_emerytalne: str
    metoda_wyceny: str
    uproszczenia: tuple[str, ...]


@dataclass(frozen=True)
class DanePolityki:
    """Historia polityki od najstarszej i komunikat o tej, która obowiązuje na dzień.
    `biezaca_id` to `None`, gdy na ten dzień polityki nie ma; program wtedy nie wybiera
    wariantu za jednostkę, a komunikat mówi to wprost."""

    wiersze: tuple[WierszPolityki, ...]
    biezaca_id: int | None
    komunikat_biezaca: str


def _wybor_polityki(pole: str, wartosc: str) -> str:
    dozwolone = tuple(wartosc_wyboru for wartosc_wyboru, _ in WYBORY_POLITYKI[pole])
    if wartosc not in dozwolone:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” polityki rachunkowości wymaga wyboru z listy. Program nie wybiera "
            "tej wartości za jednostkę.",
            kod="ksiegi.polityka_wybor",
        )
    return wartosc


def _data_polityki(tekst: str, pole: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” musi mieć postać RRRR-MM-DD.", kod="ksiegi.polityka_data"
        ) from None


def _wiersz_polityki(p: uslugi_ksiegi.PolitykaRachunkowosci) -> WierszPolityki:
    def etykieta(pole: str, wartosc: str) -> str:
        return dict(WYBORY_POLITYKI[pole]).get(wartosc, wartosc)

    return WierszPolityki(
        id=p.id,
        obowiazuje_od=p.obowiazuje_od.isoformat(),
        obowiazuje_do="nadal" if p.obowiazuje_do is None else p.obowiazuje_do.isoformat(),
        uchwala=f"{p.uchwala_oznaczenie} z {p.uchwala_data.isoformat()}",
        zalacznik=etykieta("zalacznik_sprawozdania", p.zalacznik_sprawozdania),
        wariant_rzis=etykieta("wariant_rzis", p.wariant_rzis),
        odroczony_podatek=etykieta("odroczony_podatek", p.odroczony_podatek),
        amortyzacja_bilansowa=etykieta("amortyzacja_bilansowa", p.amortyzacja_bilansowa),
        leasing=etykieta("leasing", p.leasing),
        rachunek_przeplywow=etykieta("rachunek_przeplywow", p.rachunek_przeplywow),
        prog_rmk=f"{formatuj_kwote(p.prog_istotnosci_rmk)} zł",
        konto_emerytalne=p.konto_emerytalne or "—",
        metoda_wyceny=p.metoda_wyceny or "—",
        uproszczenia=p.uproszczenia,
    )


def pobierz_polityke_rachunkowosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, na_dzien: date | None = None
) -> DanePolityki:
    """Historia polityki rachunkowości i ta obowiązująca na dzień (domyślnie dziś):
    ta sama usługa co CLI `ksiegi polityka pokaz`. Brak polityki na dzień to dane,
    nie wyjątek, bo ekran ma to pokazać zdaniem, a nie oknem błędu."""
    dzien = date.today() if na_dzien is None else na_dzien
    biezaca = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=dzien)
    if biezaca is None:
        komunikat = (
            f"Na dzień {dzien.isoformat()} nie ma ustalonej polityki rachunkowości. Program nie "
            "wybiera wariantu sprawozdania ani zakresu uproszczeń za jednostkę."
        )
    else:
        komunikat = (
            f"Na dzień {dzien.isoformat()} obowiązuje polityka nr {biezaca.id}, "
            f"od {biezaca.obowiazuje_od.isoformat()}."
        )
    return DanePolityki(
        wiersze=tuple(_wiersz_polityki(p) for p in uslugi_ksiegi.historia_polityki(conn)),
        biezaca_id=None if biezaca is None else biezaca.id,
        komunikat_biezaca=komunikat,
    )


def ustal_polityke_rachunkowosci(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    uchwala_data_tekst: str,
    uchwala_oznaczenie: str,
    zalacznik_sprawozdania: str,
    wariant_rzis: str,
    odroczony_podatek: str,
    amortyzacja_bilansowa: str,
    prog_istotnosci_tekst: str,
    leasing: str,
    rachunek_przeplywow: str,
    konto_emerytalne: str | None = None,
    metoda_wyceny: str | None = None,
) -> int:
    """„Ustal politykę rachunkowości” z okna, strony i CLI, ta sama usługa co
    `ksiegi polityka ustal`. Adapter nie podstawia żadnej pozycji: pusty albo spoza
    zbioru wybór to odmowa przed zapisem. Domknięcie poprzedniej polityki robi usługa."""
    konto = (konto_emerytalne or "").strip() or None
    return uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_data_polityki(obowiazuje_od_tekst, "obowiązuje od"),
        uchwala_data=_data_polityki(uchwala_data_tekst, "data uchwały"),
        uchwala_oznaczenie=uchwala_oznaczenie,
        zalacznik_sprawozdania=cast(
            ksiegi_polityka.ZalacznikSprawozdania, _wybor_polityki("zalacznik_sprawozdania", zalacznik_sprawozdania)
        ),
        wariant_rzis=cast(ksiegi_polityka.WariantRzis, _wybor_polityki("wariant_rzis", wariant_rzis)),
        odroczony_podatek=cast(
            ksiegi_polityka.OdroczonyPodatek, _wybor_polityki("odroczony_podatek", odroczony_podatek)
        ),
        amortyzacja_bilansowa=cast(
            ksiegi_polityka.AmortyzacjaBilansowa, _wybor_polityki("amortyzacja_bilansowa", amortyzacja_bilansowa)
        ),
        prog_istotnosci_rmk=parsuj_kwote(prog_istotnosci_tekst),
        leasing=cast(ksiegi_polityka.Leasing, _wybor_polityki("leasing", leasing)),
        rachunek_przeplywow=cast(
            ksiegi_polityka.RachunekPrzeplywow, _wybor_polityki("rachunek_przeplywow", rachunek_przeplywow)
        ),
        konto_emerytalne=konto,
        metoda_wyceny=(metoda_wyceny or "").strip() or None,
    )


def zapisz_wydruk_ewidencji_rocznej_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int
) -> Path:
    """Wydruk zestawienia danych do CIT-8 za WSKAZANY okres obrotowy w `20_BIEZACE/{rok}/cit/`:
    ta sama funkcja co CLI `cit roczne --okres --wydruk`, okno i strona. Zestawienie nie jest
    deklaracją; wydruk to dane, z których właściciel wypełnia CIT-8."""
    return uslugi_cit.eksportuj_ewidencje_roczna(cfg, uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id))


def pobierz_ewidencje_roczna_cit(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int
) -> DaneEwidencjiRocznejCit:
    """Zestawienie danych do CIT-8 za WSKAZANY okres obrotowy — ten sam
    wynik, co CLI `cit roczne --okres`, bez zapisu pliku (wydruk:
    `zapisz_wydruk_ewidencji_rocznej_cit`).

    `okres_id` przychodzi Z EKRANU, z listy bez wartości początkowej
    Przedtem adapter brał `_okres_ostatni`, czyli
    okno wybierało rok podatkowy za właściciela — a zestawienie roczne
    idzie do CIT-8."""
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    wiersze = tuple(
        WierszEwidencjiCit(pozycja=pozycja, tytul=tytul, kwota=kwota)
        for pozycja, tytul, kwota in uslugi_cit.wiersze_ewidencji(ewidencja)
    )
    return DaneEwidencjiRocznejCit(
        okres_nazwa=ewidencja.okres.nazwa,
        status_podatnika=WYBORY_STATUSU_CIT[ewidencja.status_podatnika],
        czestotliwosc_zaliczek=WYBORY_ZALICZEK_CIT[
            ewidencja.czestotliwosc_zaliczek
        ],
        podstawa_statusu=ewidencja.podstawa_statusu,
        stawka=formatuj_procent(ewidencja.stawka),
        dochod=formatuj_kwote(ewidencja.dochod.dochod),
        podstawa_opodatkowania=formatuj_kwote(ewidencja.podstawa_opodatkowania),
        podatek_nalezny=formatuj_kwote(ewidencja.podatek_nalezny),
        zaliczki_zaplacone=formatuj_kwote(ewidencja.zaliczki_zaplacone),
        do_zaplaty=formatuj_kwote(ewidencja.do_zaplaty),
        nadplata=formatuj_kwote(ewidencja.nadplata),
        strata_podatkowa=formatuj_kwote(ewidencja.strata_podatkowa),
        wersja_regul=ewidencja.wersja_regul,
        wiersze=wiersze,
    )


# --- Strona: odczyty pomocnicze dla ekranów Centrum i Backup ---


@dataclass(frozen=True)
class PodmiotRejestru:
    """Podmiot, na który wolno przełączyć sesję strony: NIP (`entity_id`) i
    nazwa do pokazania."""

    entity_id: str
    nazwa: str


def pobierz_podmioty_rejestru(
    cfg: Konfiguracja, *, rejestr: Path | None = None
) -> tuple[PodmiotRejestru, ...]:
    """Podmioty znane stronie: podmiot głównego configu procesu (pierwszy)
    i wpisy rejestru bez powtórzeń. Czysty odczyt (config i rejestr, nie
    baza), ta sama lista, którą pokazuje nagłówek okna. `rejestr` to spis
    otwarty przez okno; `None` to rejestr z `ELICZYDLO_REJESTR` albo domyślny."""
    firma = cfg.dane_surowe.get("firma", {})
    wynik = [PodmiotRejestru(cfg.firma_nip, str(firma.get("nazwa", "")))]
    for wpis in uslugi_rejestr_podmiotow.wczytaj(rejestr):
        if all(p.entity_id != wpis.entity_id for p in wynik):
            wynik.append(PodmiotRejestru(wpis.entity_id, wpis.nazwa))
    return tuple(wynik)


def pobierz_plik_configu_podmiotu(entity_id: str, *, rejestr: Path | None = None) -> Path | None:
    """Plik `config.toml` podmiotu z rejestru, który okno otwiera przy przełączeniu.
    `None`, gdy rejestr podmiotu nie zna. Czysty odczyt, ten sam spis co lista podmiotów."""
    for wpis in uslugi_rejestr_podmiotow.wczytaj(rejestr):
        if wpis.entity_id == entity_id:
            return wpis.plik_config
    return None


def zaloz_podmiot(
    katalog: Path,
    *,
    kontekst: Kontekst,
    nip: str,
    nazwa: str,
    data_rozpoczecia: date,
    forma_prawna: str | None,
    sekrety_katalog: str = "sekrety",
) -> uslugi_inicjacja.WynikZalozenia:
    """Zakładanie podmiotu dla okna startu i wiersza poleceń (`podmiot zaloz`): obie drogi
    wołają tę samą usługę, `uslugi.inicjacja.zaloz_podmiot`. Przez łącze to odmowa (`LOKALNY_TYLKO`
    w `klienci/zdalne.py`): katalog leży na maszynie okna, przed łączem i przed bazą.
    `kontekst` niesie NIP zakładanego podmiotu i źródło zlecenia; usługa odmawia, gdy NIP się z nim nie zgadza."""
    return uslugi_inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst,
        nip=nip,
        nazwa=nazwa,
        data_rozpoczecia=data_rozpoczecia,
        sekrety_katalog=sekrety_katalog,
        forma_prawna=forma_prawna,
    )


def pobierz_stan_kopii_lokalny(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> StanKopii:
    """Stan kopii dla STRONY: jak `pobierz_stan_kopii`, ale bez uruchamiania
    `rclone listremotes` (proces strony nie wykonuje programów z configu;
    gotowość szyfrowania celu sprawdza worker przy wysyłce). `crypt_gotowy`
    i `powod_blokady_wysylki` są tu węc NIEZBADANE co do remote'u i nie wolno ich pokazywać
    jako werdyktu. Odmowa z configu (cel bez szyfrowania, `sciezka` spoza remote crypt)
    jest w `powod_blokady_wysylki` i jest zbadana."""
    return uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")


def sciezka_zrzutu_kopii(cfg: Konfiguracja, zrzuty: tuple[ZrzutLokalny, ...], nazwa_pliku: str) -> Path:
    """Ścieżka zrzutu wybranego po nazwie z listy `zrzuty` (z
    `pobierz_stan_kopii*`). Nazwa spoza listy to odmowa — ścieżka zrzutu
    nigdy nie pochodzi od użytkownika (wysyłka idzie do kolejki workera)."""
    if all(z.nazwa_pliku != nazwa_pliku for z in zrzuty):
        raise ValueError(f"Nie ma zrzutu {nazwa_pliku!r} wśród kopii lokalnych tego podmiotu.")
    return uslugi_backup.katalog_zrzutow_lokalnych(cfg) / nazwa_pliku


def ostrzezenie_zmiany_srodowiska_ksef(stare: str, nowe: str) -> str | None:
    """Zdanie o skutku przełączenia środowiska KSeF (`None`, gdy nic się
    nie zmienia) — jedno źródło dla okna, wiersza poleceń i strony."""
    return uslugi_ustawienia.ostrzezenie_zmiany_srodowiska(stare, nowe)


# --- Straty z lat ubiegłych (art. 9 ust. 3 PIT) ---
#
# Okno i strona wołają te same funkcje co CLI `straty` (reguła 4 AGENTS.md).
# Każda funkcja to przełożenie argumentów na `uslugi.straty`; limity, okres i
# sumę sprawdza `podatki.straty`, nie adapter.


def pobierz_straty_na_rok(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kontekst: Kontekst
) -> tuple[WierszStraty, ...]:
    """Ewidencja dla okna i strony: straty z odliczeniami i najwyższymi kwotami za `rok`."""
    return uslugi_straty.wiersze_roku(cfg, conn, rok)


def wskazowka_strat(rok: int) -> str:
    """Zdanie o limitach nad tabelą strat za `rok` dla okna i strony: liczby z rejestru reguł."""
    return uslugi_straty.wskazowka_strat(rok)


def dodaj_strate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok_powstania: int,
    kwota: str | None,
    odliczono_przed: str | None,
    jednorazowe_przed_programem: str | None,
    uwagi: str | None,
    kontekst: Kontekst,
) -> int:
    """Strata przepisana z zeznania: ta sama funkcja co `straty dodaj`."""
    return uslugi_straty.dodaj_strate(
        cfg,
        conn,
        kontekst=kontekst,
        rok_powstania=rok_powstania,
        kwota_tekst=kwota,
        odliczono_przed_tekst=odliczono_przed,
        jednorazowe_przed_programem_tekst=jednorazowe_przed_programem,
        uwagi=uwagi,
    )


def wylicz_strate_z_ksiag(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok_powstania: int,
    odliczono_przed: str | None,
    jednorazowe_przed_programem: str | None,
    kontekst: Kontekst,
) -> int:
    """Strata wyliczona z zamkniętych ksiąg roku: ta sama funkcja co `straty z-ksiag`."""
    return uslugi_straty.wylicz_z_ksiag(
        cfg,
        conn,
        kontekst=kontekst,
        rok_powstania=rok_powstania,
        odliczono_przed_tekst=odliczono_przed,
        jednorazowe_przed_programem_tekst=jednorazowe_przed_programem,
    )


def odlicz_strate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    strata_id: int,
    rok: int,
    kwota: str | None,
    jednorazowe: bool,
    kontekst: Kontekst,
) -> int:
    """Odliczenie straty za `rok`: ta sama funkcja co `straty odlicz`."""
    return uslugi_straty.odlicz(
        cfg,
        conn,
        kontekst=kontekst,
        strata_id=strata_id,
        rok=rok,
        kwota_tekst=kwota,
        jednorazowe=jednorazowe,
    )


def usun_odliczenie_straty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, odliczenie_id: int, kontekst: Kontekst
) -> None:
    """Usunięcie błędnie wpisanego odliczenia: ta sama funkcja co `straty usun-odliczenie`."""
    uslugi_straty.usun_odliczenie(cfg, conn, kontekst=kontekst, odliczenie_id=odliczenie_id)


def usun_strate(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, strata_id: int, kontekst: Kontekst
) -> None:
    """Usunięcie straty bez odliczeń: ta sama funkcja co `straty usun`."""
    uslugi_straty.usun_strate(cfg, conn, kontekst=kontekst, strata_id=strata_id)


# --- XML PIT-36L ---


def pokaz_ulgi_pit36(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst
) -> pit36_ulgi.UlgiZeznania:
    """Ulgi wpisane do zeznania PIT-36 za `rok` (okno i strona): czysty odczyt tabel z migracji 0218."""
    return uslugi_podatki.pokaz_ulgi_pit36(cfg, conn, rok)


def wydruk_kontrolny_xml_pit36(wynik: uslugi_podatki.ZeznaniePit36Xml) -> str:
    """Wydruk zapisanego zeznania PIT-36 z usługi: ten sam tekst co CLI `podatki pit36-xml`."""
    return uslugi_podatki.wydruk_zeznania_pit36(wynik)


def dodaj_ulge_pit36(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    rodzaj: str,
    *,
    kontekst: Kontekst,
    imie: str = "",
    nazwisko: str = "",
    data_urodzenia: str = "",
    pesel: str = "",
    miesiace: str = "",
    odlicza: str = "podatnik",
    samotnie_wychowuje: str = "",
    ma_orzeczenie: str = "",
    data_wplaty: str = "",
    kwota: str = "",
    rodzaj_darowizny: str = "",
    nazwa: str = "",
    identyfikator: str = "",
    kraj: str = "PL",
    wydatki: str = "",
    rok_pierwszego: str = "",
) -> None:
    """Wpisuje ulgę do zeznania PIT-36 za `rok`. Napisy z formularza okna i strony, te same
    pola co `podatki pit36-ulgi dodaj`. Pola niepotrzebne dla `rodzaju` są ignorowane."""
    if rodzaj == "dziecko":
        dane: dict[str, object] = {
            "imie": imie,
            "nazwisko": nazwisko,
            "data_urodzenia": data_urodzenia,
            "pesel": pesel or None,
            "miesiace": _liczba_calkowita(miesiace, "liczba miesięcy ulgi"),
            "odlicza": odlicza,
            "samotnie_wychowuje": pit36_ulgi.flaga_z_tekstu(samotnie_wychowuje, "samotne wychowywanie dziecka"),
            "ma_orzeczenie": pit36_ulgi.flaga_z_tekstu(ma_orzeczenie, "orzeczenie dziecka"),
        }
    elif rodzaj == "ikze":
        dane = {"data_wplaty": data_wplaty, "kwota": parsuj_kwote(kwota)}
    elif rodzaj == "darowizna":
        dane = {
            "rodzaj": rodzaj_darowizny,
            "nazwa_obdarowanego": nazwa,
            "identyfikator": identyfikator,
            "kraj": kraj,
            "kwota": parsuj_kwote(kwota),
        }
    else:
        dane = {
            "wydatki": parsuj_kwote(wydatki),
            "rok_pierwszego_odliczenia": _liczba_calkowita(rok_pierwszego, "rok pierwszego odliczenia"),
        }
    uslugi_podatki.dodaj_ulge_pit36(cfg, conn, rok, rodzaj, kontekst=kontekst, **dane)


def usun_ulge_pit36(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    rodzaj: str,
    id_wpisu: int | None = None,
    *,
    kontekst: Kontekst,
) -> None:
    """Usuwa wpis ulgi za `rok` (numer z `pokaz`; internet bez numeru)."""
    uslugi_podatki.usun_ulge_pit36(cfg, conn, rok, rodzaj, id_wpisu, kontekst=kontekst)


def lista_decyzji_organu(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> tuple[DecyzjaOrganu, ...]:
    """Decyzje organu o ratach ze stanem rat (okno, strona i CLI `podatki decyzja lista`):
    czysty odczyt tabel z migracji 0230."""
    return uslugi_decyzje_organu.lista(conn)


def dodaj_decyzje_organu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    zobowiazanie: str,
    okres: str,
    rodzaj: str,
    data_decyzji: str,
    doreczono: str | None,
    kwota: str,
    raty: list[str],
    oplata_prolongacyjna: str | None = None,
    uwagi: str | None = None,
) -> int:
    """Zapisuje decyzję albo umowę z ratami, każda rata jako `RRRR-MM-DD:kwota`. Napisy idą
    wprost do usługi, która je parsuje i odmawia, zanim cokolwiek zapisze: odmowa wygląda
    tak samo w oknie, na stronie i w CLI."""
    return uslugi_decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst,
        zobowiazanie=zobowiazanie,
        okres=okres,
        rodzaj=rodzaj,
        data_decyzji=data_decyzji,
        doreczono=doreczono,
        kwota=kwota,
        raty=uslugi_decyzje_organu.rozbij_rate(raty),
        oplata_prolongacyjna=oplata_prolongacyjna,
        uwagi=uwagi,
    )


def usun_decyzje_organu(cfg: Konfiguracja, conn: sqlite3.Connection, decyzja_id: int, *, kontekst: Kontekst) -> None:
    """Usuwa decyzję wpisaną błędnie; stan z ratami i wpłatami idzie do dziennika."""
    uslugi_decyzje_organu.usun(cfg, conn, kontekst=kontekst, decyzja_id=decyzja_id)


def zaplac_rate_decyzji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    decyzja_id: int,
    rata_nr: int,
    *,
    data_wplaty: str,
    kwota: str,
    kontekst: Kontekst,
) -> None:
    """Rejestruje wpłatę jednej raty decyzji (okno, strona i `podatki decyzja zaplac`)."""
    uslugi_decyzje_organu.zaplac(
        cfg,
        conn,
        kontekst=kontekst,
        decyzja_id=decyzja_id,
        rata_nr=rata_nr,
        data_wplaty=data_wplaty,
        kwota=kwota,
    )


def lista_wnioskow_rachunek_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_rachunek_vat.WniosekRachunekVat, ...]:
    """Wnioski o przekazanie środków z rachunku VAT z terminem postanowienia (okno, strona i CLI
    `podatki rachunek-vat wniosek-lista`). Czysty odczyt tabeli z migracji 0246."""
    return uslugi_rachunek_vat.wnioski(conn)


def dodaj_wniosek_rachunek_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rachunek_vat: str,
    rachunek_docelowy: str,
    kwota: str,
    data_zlozenia: str,
    kontekst: Kontekst,
) -> int:
    """Zapisuje wniosek o przekazanie środków z rachunku VAT (art. 108b ust. 1 i 2 ustawy o VAT)."""
    return uslugi_rachunek_vat.dodaj_wniosek(
        cfg,
        conn,
        kontekst=kontekst,
        rachunek_vat=rachunek_vat,
        rachunek_docelowy=rachunek_docelowy,
        kwota=kwota,
        data_zlozenia=data_zlozenia,
    )


def zapisz_postanowienie_rachunek_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wniosek_id: int,
    *,
    data_postanowienia: str,
    wynik: str,
    kwota_przekazana: str | None,
    kontekst: Kontekst,
) -> None:
    """Zapisuje postanowienie naczelnika (`zgoda`) albo decyzję odmowną (`odmowa`) z dokumentu."""
    uslugi_rachunek_vat.zapisz_postanowienie(
        cfg,
        conn,
        kontekst=kontekst,
        wniosek_id=wniosek_id,
        data_postanowienia=data_postanowienia,
        wynik=wynik,
        kwota_przekazana=kwota_przekazana,
    )


def lista_obnizen_zobowiazania_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[uslugi_rachunek_vat.ObnizenieVat, ...]:
    """Zapłaty podatku z rachunku VAT przed terminem z wyliczonym obniżeniem (art. 108d), okno, strona i CLI."""
    return uslugi_rachunek_vat.obnizenia(cfg, conn)


def dodaj_obnizenie_zobowiazania_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    okres: str,
    zobowiazanie: str,
    data_zaplaty: str,
    stopa_procent: str,
    zrodlo_stopy: str,
    w_calosci_z_rachunku_vat: bool,
    kontekst: Kontekst,
) -> uslugi_rachunek_vat.WynikObnizenia:
    """Zapisuje zapłatę podatku z rachunku VAT przed terminem i liczy obniżenie S (art. 108d ust. 1). Wynik niesie
    numer wpisu i uwagę o korekcie, gdy JPK za okres jest już przyjęty."""
    return uslugi_rachunek_vat.dodaj_obnizenie(
        cfg,
        conn,
        kontekst=kontekst,
        okres=okres,
        zobowiazanie=zobowiazanie,
        data_zaplaty=data_zaplaty,
        stopa_procent=stopa_procent,
        zrodlo_stopy=zrodlo_stopy,
        w_calosci_z_rachunku_vat=w_calosci_z_rachunku_vat,
    )


def usun_obnizenie_zobowiazania_vat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    obnizenie_id: int,
    kontekst: Kontekst,
) -> str:
    """Usuwa wpis obniżenia z art. 108d (pomyłka w okresie, stopie albo kwocie). Ta sama usługa co
    `podatki rachunek-vat obnizenie-usun`; dawna treść zostaje w dzienniku. Zwraca uwagę o korekcie albo pusty napis."""
    return uslugi_rachunek_vat.usun_obnizenie(cfg, conn, kontekst=kontekst, obnizenie_id=obnizenie_id)


def _liczba_calkowita(tekst: str, nazwa: str) -> int:
    try:
        return int(tekst)
    except ValueError:
        raise PodatkiError(f"{nazwa}: podaj liczbę całkowitą.", kod="podatki.pit36_ulgi_dane") from None


ZDANIE_WYSYLKA_XML_PIT36L = uslugi_wydruk_pit36l_xml.ZDANIE_WYSYLKA_WLASCICIELA


def zapisz_xml_pit36l(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    cel_zlozenia: int = 1,
    uzasadnienie: str | None = None,
) -> uslugi_podatki.ZeznaniePit36LXml:
    """Plik XML zeznania PIT-36L za `rok` (okno i strona): ta sama funkcja
    co `eliczydlo.__main__._polecenie_podatki_pit36l_xml` (CLI `podatki
    pit36l-xml --rok`). Zapisuje plik w `20_BIEZACE/<rok>/deklaracje/`,
    waliduje go XSD przed zapisem i niczego nie wysyła. Odmowa
    (`podatki.zeznanie_nieobslugiwane`, brak klucza configu, rok bez wzoru)
    wychodzi wyjątkiem domenowym z komunikatem pod odbiorcę, bez pliku.
    Operacja lokalna — bez sieci, więc bez rodzaju w kolejce."""
    return uslugi_podatki.zeznanie_pit36l_xml(
        cfg, conn, rok, dzis=date.today(), cel_zlozenia=cel_zlozenia, uzasadnienie=uzasadnienie
    )


def wydruk_kontrolny_xml_pit36l(wynik: uslugi_podatki.ZeznaniePit36LXml) -> str:
    """Wydruk kontrolny pliku z `zapisz_xml_pit36l` — ten sam tekst, który
    wypisuje CLI (dane podatnika, urząd, adres i każda pozycja pliku, na
    końcu ścieżka i SHA-256). Czysty odczyt wyniku, niczego nie liczy."""
    return uslugi_wydruk_pit36l_xml.wydruk_kontrolny(wynik)


# --- XML PIT-36 i dane zeznania (adres, małżonek) ---


def zapisz_xml_pit36(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    cel_zlozenia: int = 1,
    uzasadnienie: str | None = None,
) -> uslugi_podatki.ZeznaniePit36Xml:
    """Zeznanie PIT-36 w XML za `rok` (okno i strona): ta sama funkcja co CLI
    `podatki pit36-xml --rok`. Plik trafia do `20_BIEZACE/<rok>/deklaracje/`, przechodzi
    walidację XSD przed zapisem i niczego nie wysyła. Korekta (`cel_zlozenia` 2) idzie
    obok złożonego pliku. Odmowa wychodzi wyjątkiem domenowym."""
    return uslugi_podatki.zeznanie_pit36_xml(
        cfg, conn, rok, dzis=date.today(), cel_zlozenia=cel_zlozenia, uzasadnienie=uzasadnienie
    )


def opis_dane_pit36(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst) -> str:
    """Adres i małżonek zeznania PIT-36 za `rok` jako tekst (to samo co `podatki pit36-dane pokaz`)."""
    return uslugi_podatki.opis_dane_pit36(cfg, conn, rok)


def pola_danych_pit36(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, kontekst: Kontekst) -> dict[str, str]:
    """Zapisane dane zeznania PIT-36 jako napisy pod nazwami parametrów `zapisz_dane_pit36`: formularz
    zastępuje cały wiersz roku, więc musi zacząć od tego, co już jest. Bez wiersza pusty słownik."""
    return uslugi_podatki.pola_danych_pit36(cfg, conn, rok)


def zapisz_dane_pit36(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    wojewodztwo: str,
    powiat: str,
    gmina: str,
    miejscowosc: str,
    kod_pocztowy: str,
    nr_domu: str,
    ulica: str = "",
    nr_lokalu: str = "",
    malzonek_nip: str = "",
    malzonek_imie: str = "",
    malzonek_nazwisko: str = "",
    malzonek_data_urodzenia: str = "",
    malzonek_przychod: str = "",
    malzonek_koszty: str = "",
    malzonek_zaliczka: str = "",
    malzonek_skladki_spoleczne: str = "",
    malzonek_sposob_zaliczek: str = "",
    stan_cywilny: str = "",
    malzonek_osobno_dochod: str = "",
    malzonek_osobno_skladki_spoleczne: str = "",
    usun_malzonka_osobno: str = "",
) -> None:
    """Adres, stan cywilny i małżonek do zeznania PIT-36 za `rok` z napisów formularza (okno, strona
    i CLI `podatki pit36-dane ustaw`). Liczby przychodzą jako napisy, parsuje je usługa."""
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg,
        conn,
        rok,
        kontekst=kontekst,
        wojewodztwo=wojewodztwo,
        powiat=powiat,
        gmina=gmina,
        miejscowosc=miejscowosc,
        kod_pocztowy=kod_pocztowy,
        nr_domu=nr_domu,
        ulica=ulica,
        nr_lokalu=nr_lokalu,
        malzonek_nip=malzonek_nip,
        malzonek_imie=malzonek_imie,
        malzonek_nazwisko=malzonek_nazwisko,
        malzonek_data_urodzenia=malzonek_data_urodzenia,
        malzonek_przychod=malzonek_przychod,
        malzonek_koszty=malzonek_koszty,
        malzonek_zaliczka=malzonek_zaliczka,
        malzonek_skladki_spoleczne=malzonek_skladki_spoleczne,
        malzonek_sposob_zaliczek=malzonek_sposob_zaliczek,
        stan_cywilny=stan_cywilny,
        malzonek_osobno_dochod=malzonek_osobno_dochod,
        malzonek_osobno_skladki_spoleczne=malzonek_osobno_skladki_spoleczne,
        usun_malzonka_osobno=usun_malzonka_osobno,
    )


# --- CIT-8 ---


def zapisz_xml_cit8(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    nadpisz: bool = False,
    oczekiwany_sha256: str | None = None,
) -> uslugi_cit8.Cit8Wynik:
    """Zeznanie CIT-8 za `rok` jako plik XML: ta sama funkcja dla okna, strony
    i CLI `cit cit8 eksport --rok`. Plik trafia do `dane/eksport/`, przechodzi
    walidację XSD przed zapisem. Istniejący plik za rok zostaje, dopóki `nadpisz`
    nie jest prawdą. Odmowa wychodzi wyjątkiem domenowym z komunikatem
    pod odbiorcę, bez pliku. Program pliku do urzędu nie wysyła."""
    return uslugi_cit8.eksport(
        cfg,
        conn,
        kontekst=kontekst,
        rok=rok,
        nadpisz=nadpisz,
        oczekiwany_sha256=oczekiwany_sha256,
    )


def odpowiedz_cit8(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    pole: str,
    wartosc: str,
) -> None:
    """Zapis odpowiedzi człowieka na pole CIT-8 bez źródła w programie (okno, strona, CLI)."""
    uslugi_cit8.odpowiedz(cfg, conn, kontekst=kontekst, rok=rok, pole=pole, wartosc=wartosc)


def odpowiedzi_cit8(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int
) -> dict[str, str]:
    """Odczyt odpowiedzi człowieka za `rok`: pole -> '1' albo '2'."""
    return uslugi_cit8.odpowiedzi(conn, rok=rok)


def zapisz_strate_cit8(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    kwota_tekst: str,
) -> None:
    """Wpis straty spółki z lat ubiegłych (okno, strona, CLI)."""
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst, rok_powstania=rok_powstania, kwota_tekst=kwota_tekst
    )


def odlicz_strate_cit8(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    rok: int,
    kwota_tekst: str,
    jednorazowe: bool,
) -> None:
    """Odliczenie straty z lat ubiegłych za `rok` (okno, strona, CLI)."""
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst,
        rok_powstania=rok_powstania,
        rok=rok,
        kwota_tekst=kwota_tekst,
        jednorazowe=jednorazowe,
    )


def usun_odliczenie_straty_cit8(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    rok: int,
) -> None:
    """Usunięcie odliczenia straty CIT za `rok` (okno, strona, CLI): ta sama funkcja, co `cit cit8 strata usun-odliczenie`."""
    uslugi_cit8.usun_odliczenie_straty(
        cfg, conn, kontekst=kontekst, rok_powstania=rok_powstania, rok=rok
    )


def usun_strate_cit8(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
) -> None:
    """Usunięcie wpisu straty CIT z lat ubiegłych (okno, strona, CLI): ta sama funkcja, co `cit cit8 strata usun`."""
    uslugi_cit8.usun_strate(cfg, conn, kontekst=kontekst, rok_powstania=rok_powstania)


ETYKIETY_ODPOWIEDZI_CIT8 = uslugi_cit8.ETYKIETY_ODPOWIEDZI


def wiersze_strat_cit8(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[tuple[str, str, str, str], ...]:
    """Straty CIT do ekranu i CLI (odczyt): rok powstania, kwota, źródło, odliczenia."""
    return uslugi_cit8.wiersze_strat(conn)


def wydruk_kontrolny_cit8(wynik: uslugi_cit8.Cit8Wynik) -> str:
    """Wydruk kontrolny eksportu CIT-8 — ten sam tekst w CLI, oknie i na stronie."""
    return uslugi_cit8.wydruk_kontrolny(wynik)


# --- DRA w KEDU 5.7 ---

#: Zdanie pod wynikiem i pod odmową w oknie i na stronie (to samo co w konsoli).
ZDANIE_IMPORT_DRA_KEDU = uslugi_zus.ZDANIE_IMPORT_EPLATNIKA


def zapisz_dra_kedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    korekta: bool = False,
    stanowiska_fep_tekst: str = "",
    oczekiwany_sha256: str | None = None,
) -> uslugi_zus.PlikDraKedu | uslugi_zus.PlikDraRcaKedu:
    """Plik KEDU 5.7 z deklaracją ZUS DRA za `okres` ('RRRR-MM') dla okna i
    strony: ta sama funkcja co `eliczydlo.__main__._polecenie_zus_dra_kedu`
    (CLI `zus dra-kedu --okres`). Zapisuje plik w `20_BIEZACE/<rok>/zus/`,
    waliduje go XSD przed zapisem i niczego nie wysyła. Odmowa (inny kod
    tytułu, okres przed działalnością albo bez reguł, brak danych płatnika)
    wychodzi wyjątkiem domenowym bez pliku. Operacja lokalna, bez kolejki. `korekta=True` zapisuje
    korektę z numerem o jeden wyższym niż ostatnia złożona deklaracja (okno i strona pokazują to pole).
    `oczekiwany_sha256` to skrót z podglądu: gdy dane się zmieniły, zapis odmawia bez pliku."""
    return uslugi_zus.zapisz_dra(
        cfg,
        conn,
        okres,
        dzis=date.today(),
        korekta=korekta,
        stanowiska_fep_tekst=stanowiska_fep_tekst,
        oczekiwany_sha256=oczekiwany_sha256,
    )


def podglad_dra_kedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    korekta: bool = False,
    stanowiska_fep_tekst: str = "",
) -> uslugi_zus.PlikDraKedu | uslugi_zus.PlikDraRcaKedu:
    """Pokazanie DRA za `okres` bez zapisu pliku, dla okna i strony: ta sama funkcja co
    `zus dra-kedu --podglad` (`uslugi.zus.podglad_dra`). Kwoty i odmowy są jak przy zapisie, a na dysku
    nic się nie zmienia. Zapis z `oczekiwany_sha256` tego podglądu to osobny krok."""
    return uslugi_zus.podglad_dra(
        cfg, conn, okres, dzis=date.today(), korekta=korekta, stanowiska_fep_tekst=stanowiska_fep_tekst
    )


def wydruk_kontrolny_dra_kedu(
    wynik: uslugi_zus.PlikDraKedu | uslugi_zus.PlikDraRcaKedu, *, zapisano: bool = True
) -> str:
    """Wydruk kontrolny DRA (właściciela albo płatnika) z zapisu, albo podglądu z `podglad_dra_kedu`
    (`zapisano=False`), ten sam tekst co w CLI. Bez PESEL-u i nazwiska: idzie na ekran, do okna i na stronę."""
    return uslugi_zus.opis_wyniku(wynik, zapisano=zapisano)


def odnotuj_zlozenie_dra_kedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    zlozono: str,
    identyfikator: str | None,
    oczekiwany_sha256: str,
) -> str:
    """Wpis w rejestrze złożeń dla pliku DRA za `okres` zaimportowanego do
    ePłatnika: odpowiednik CLI `zlozenia dodaj --kanal zus_dra --rodzaj
    "ZUS DRA" --okres … --plik-zlozony <plik z zus dra-kedu>`. Program sam
    liczy SHA-256 pliku z dysku; `oczekiwany_sha256` to skrót z wydruku,
    który widział właściciel — inny plik na dysku to odmowa
    (`zlozenia.plik_zlozony_zmieniony`) bez wpisu. `zrodlo` na sztywno
    `'recznie'`: import i wysyłkę zrobił człowiek. Odmowa, gdy płatnik ma w tym miesiącu
    osoby zgłoszone albo plik DRA płatnika już leży na dysku: wtedy DRA składa płatnik
    (ta sama kontrola co CLI: `uslugi.zus.sprawdz_reczne_zlozenie`), a odmowa nie zostawia wpisu.
    W miesiącu wakacji składkowych (art. 17a) plik DRA to plik płatnika z dwoma raportami RCA (`dra_rca_kedu_platnika`),
    więc złożenie idzie drogą DRA płatnika: `odnotuj_zlozenie_dra_rca`, z ujęciem V.02 i tym samym SHA-256."""
    # Data złożenia to pole wymagane: pusty tekst z okna to odmowa, a nie data domyślna.
    dzien_zlozenia = _data_z_napisu(zlozono, "data złożenia")
    if uslugi_zus.wakacje_wlasciciela(cfg, conn, okres):
        wynik = uslugi_wynagrodzenie.odnotuj_zlozenie_dra_rca(
            cfg,
            conn,
            kontekst=kontekst,
            okres=okres,
            zlozono=dzien_zlozenia.isoformat(),
            identyfikator=identyfikator,
            oczekiwany_sha256=oczekiwany_sha256,
        )
        return wynik.zdanie
    uslugi_zus.sprawdz_reczne_zlozenie(
        cfg,
        conn,
        kanal=uslugi_zus.KANAL_ZLOZENIA,
        rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        okres=okres,
    )
    zlozenie_id = uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal=uslugi_zus.KANAL_ZLOZENIA,
        rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono=dzien_zlozenia.isoformat(),
        status="wyslane",
        zrodlo="recznie",
        okres=okres,
        identyfikator=identyfikator,
        plik_zlozony=uslugi_zus.sciezka_pliku(
            cfg, okres, uslugi_zus.numer_pliku_do_zlozenia(cfg, okres, oczekiwany_sha256)
        ),
        oczekiwany_sha256=oczekiwany_sha256,
    )
    return f"Odnotowano złożenie ZUS DRA za {okres} (wpis #{zlozenie_id} w rejestrze złożeń)."


# --- Zgłoszenia ZUS w KEDU 5.7: ZUA, ZZA, ZWUA ---

#: Rodzaje zgłoszeń, które okno i strona pokazują jako wybór.
RODZAJE_ZGLOSZEN_ZUS = uslugi_zus.RODZAJE_ZGLOSZEN_ZUS


#: Kody przyczyny wyrejestrowania (ZWUA) do wyboru na ekranie.
KODY_PRZYCZYN_WYREJESTROWANIA = uslugi_zus.KODY_PRZYCZYN_WYREJESTROWANIA


def zapisz_zgloszenie_zus(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    umowa_id: int | None = None,
    kod_przyczyny: str = "",
    wspolnik: bool = False,
    okres_id: int | None = None,
) -> uslugi_zus.PlikZgloszeniaKedu:
    """Plik KEDU 5.7 ze zgłoszeniem ZUA, ZZA albo ZWUA dla okna i strony. Woła tę samą usługę co CLI
    (`uslugi.zus.zgloszenie_zus`). Zapisuje plik w `dane/eksport/`, waliduje XSD i niczego nie wysyła.
    Odmowa wychodzi wyjątkiem domenowym bez pliku. Pola, których rodzaj nie używa, przychodzą puste.
    `wspolnik=True` zgłasza wspólnika jednoosobowej spółki z o.o. (ZUA, ZZA albo ZWUA, bez `umowa_id`). `okres_id` wskazuje
    okres właściciela przy ZWUA zamiast najnowszego zakończonego tytułu."""
    return uslugi_zus.zgloszenie_zus(
        cfg,
        conn,
        rodzaj=rodzaj,
        umowa_id=umowa_id,
        kod_przyczyny=kod_przyczyny,
        dzis=date.today(),
        kontekst=kontekst,
        wspolnik=wspolnik,
        okres_id=okres_id,
    )


def wydruk_kontrolny_zgloszenia_zus(wynik: uslugi_zus.PlikZgloszeniaKedu) -> str:
    """Wydruk kontrolny zgłoszenia z `zapisz_zgloszenie_zus` (rodzaj, kod tytułu, data, termin, ścieżka,
    SHA-256). Ten sam tekst co CLI; bez PESEL-u i nazwiska."""
    return uslugi_zus.opis_zgloszenia(wynik)


# --- DRA i RCA płatnika z osobami zgłoszonymi (KEDU 5.7: ZUSDRA + ZUSRCA) ---

#: Rodzaj zobowiązania kroku 6 dla składek płatnika (rachunek składkowy ZUS): to
#: przekazuje okno i strona do `zapisz_kod_qr_przelewu`, bez własnej stałej.
RODZAJ_QR_SKLADEK_PLATNIKA = podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA


#: Kod świadczenia zasiłku ZUS w ZUSRSA (III.B p2). Okno i strona podają go z tej stałej, nie z ręki.
KOD_ZASILKU_ZUS = uslugi_place.KOD_ZASILKU_ZUS
OPISY_KODOW_ZASILKU_ZUS = uslugi_place.OPISY_KODOW_ZASILKU_ZUS
OPISY_RODZAJOW_OPIEKI = uslugi_place.OPISY_RODZAJOW_OPIEKI
OPISY_PRZYPADKOW_ART_31 = uslugi_place.OPISY_PRZYPADKOW_ART_31
OPISY_PRZYCZYN_ART_11_2 = uslugi_place.OPISY_PRZYCZYN_ART_11_2


def dodaj_nieobecnosc_zus_rsa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    miesiac_naleznosci: str,
    kod_swiadczenia: str,
    okres_od_tekst: str,
    okres_do_tekst: str,
    rodzaj_opieki: str | None = None,
    inni_czlonkowie_moga_opiekowac: bool | None = None,
    wariant_wniosku: str | None = None,
    dziecko_do_2_lat: bool | None = None,
    wniosek_30a_data_tekst: str | None = None,
    data_porodu_tekst: str | None = None,
    przypadek_art_31: str | None = None,
    pobiera_zasilek_dla_bezrobotnych: bool | None = None,
    kwota_zasilku_bezrobotnego_tekst: str | None = None,
    przyczyna_100: str | None = None,
    czas_pracy_tekst: str | None = None,
    podstawa_przejeta_tekst: str | None = None,
    dni_czesci_drugiego_rodzica_tekst: str | None = None,
    wymiar_pracy_tekst: str | None = None,
    nie_wykorzystano_urlopu_rodzicielskiego: bool | None = None,
    wyrownanie_do_100: bool | None = None,
) -> uslugi_place.WynikZasilkuZus:
    """Zasiłek do ZUSRSA płatnika za miesiąc choroby (zasiłek płatnika: za miesiąc należności listy): ta sama funkcja co CLI
    `place zasilek-zus dodaj`. Okno i strona przekazują napisy z formularza bez przeróbki.
    Pola `rodzaj_opieki`, `inni_czlonkowie_moga_opiekowac` i `dziecko_do_2_lat` (312), `wariant_wniosku`
    i `wniosek_30a_data_tekst` oraz `data_porodu_tekst` (311, 319) oraz `przypadek_art_31` (311, 319, 327) idą z formularza,
    a przy innych kodach są puste. Odpowiedź o zasiłku dla bezrobotnych (art. 17c ust. 6) i jej kwota przy „tak” idą z formularza dla 311, 319 i 327.
    Odmowa (kod spoza listy, okres poza miesiącem,
    nakładanie, brak podstawy z 12 list przy płatniku ponad 20 ubezpieczonych, limit art. 33) wychodzi
    wyjątkiem bez wiersza."""
    return uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        miesiac_naleznosci=miesiac_naleznosci,
        kod_swiadczenia=kod_swiadczenia,
        okres_od_tekst=okres_od_tekst,
        okres_do_tekst=okres_do_tekst,
        rodzaj_opieki=rodzaj_opieki,
        inni_czlonkowie_moga_opiekowac=inni_czlonkowie_moga_opiekowac,
        wariant_wniosku=wariant_wniosku,
        dziecko_do_2_lat=dziecko_do_2_lat,
        wniosek_30a_data_tekst=wniosek_30a_data_tekst,
        data_porodu_tekst=data_porodu_tekst,
        przypadek_art_31=przypadek_art_31,
        pobiera_zasilek_dla_bezrobotnych=pobiera_zasilek_dla_bezrobotnych,
        kwota_zasilku_bezrobotnego_tekst=kwota_zasilku_bezrobotnego_tekst,
        przyczyna_100=przyczyna_100,
        czas_pracy_tekst=czas_pracy_tekst,
        podstawa_przejeta_tekst=podstawa_przejeta_tekst,
        dni_czesci_drugiego_rodzica_tekst=dni_czesci_drugiego_rodzica_tekst,
        wymiar_pracy_tekst=wymiar_pracy_tekst,
        nie_wykorzystano_urlopu_rodzicielskiego=nie_wykorzystano_urlopu_rodzicielskiego,
        wyrownanie_do_100=wyrownanie_do_100,
    )


def ustaw_znacznik_fep(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    od_dnia_tekst: str,
    podstawa: str,
) -> None:
    """Znacznik FEP w kartotece osoby z umowy: ta sama funkcja co CLI `place fep ustaw`. Okno i strona
    przekazują napisy z formularza. Bez podstawy albo bez umowy o pracę odmowa bez zapisu."""
    uslugi_place.ustaw_znacznik_fep(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        od_dnia_tekst=od_dnia_tekst,
        podstawa=podstawa,
    )


def zakoncz_znacznik_fep(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    do_dnia_tekst: str,
) -> uslugi_place.WynikZmiany:
    """Zakończenie znacznika FEP w kartotece osoby z umowy: ta sama funkcja co CLI `place fep zakoncz`. Okno i strona przekazują napis z formularza. Bez znacznika, przed jego początkiem albo bez umowy o pracy odmowa bez zapisu.
    `uwagi` wymieniają zatwierdzone listy, których składka FEP zostaje po tym dniu, z miesiącem wypłaty do korekty DRA."""
    return uslugi_place.zakoncz_znacznik_fep(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        do_dnia_tekst=do_dnia_tekst,
    )


def usun_nieobecnosc_zus_rsa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nieobecnosc_id: int,
) -> uslugi_place.WynikZmiany:
    """Usuwa zasiłek ZUS z ZUSRSA: ta sama funkcja co CLI `place zasilek-zus usun`. Odmowa, gdy DRA
    za miesiąc, który zasiłek niesie, jest już złożona."""
    return uslugi_place.usun_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, nieobecnosc_id=nieobecnosc_id
    )


def usun_wniosek_wyrownania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wniosek_id: int,
) -> uslugi_place.WynikZmiany:
    """Cofa wniosek o wyrównanie złożony bez wpisu 311: ta sama funkcja co CLI
    `place zasilek-zus wniosek-wyrownania-usun`, okno i strona."""
    return uslugi_place.usun_wniosek_wyrownania(cfg, conn, kontekst=kontekst, wniosek_id=wniosek_id)


def zloz_wniosek_wyrownania_macierzynskiego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    miesiac_naleznosci: str,
    data_porodu_tekst: str,
) -> uslugi_place.WynikWnioskuWyrownania:
    """Wniosek o wyrównanie do 100 % (art. 31 ust. 4) za miesiąc bez nowego zasiłku 311: ta sama funkcja co CLI
    `place zasilek-zus wniosek-wyrownania`. Okno i strona przekazują napisy z formularza. Zwraca numer wniosku i komunikat."""
    return uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        miesiac_naleznosci=miesiac_naleznosci,
        data_porodu_tekst=data_porodu_tekst,
    )


def nieobecnosci_miesiaca_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> tuple[uslugi_place.WpisNieobecnosci, ...]:
    """Odczyt listy nieobecności, które DRA płatnika za `okres` niesie (331 i zasiłki ZUS), z
    powodem odmowy usunięcia. Ten sam wpis widzi okno i strona; CLI `place nieobecnosci`."""
    return uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, okres)


def miesiac_naleznosci_dla_dra(okres: str) -> str:
    """Podpowiedź miesiąca w formularzu zasiłku: miesiąc DRA, bo zasiłek z ZUS idzie do RSA za miesiąc choroby."""
    return uslugi_zus.miesiac_zasilku_dla_dra(okres)


def miesiac_listy_dla_dra(okres: str) -> str:
    """Podpowiedź miesiąca we wniosku o wyrównanie do 100 %: miesiąc należności listy, którą niesie DRA za `okres`."""
    return uslugi_zus.miesiac_naleznosci_dla_dra(okres)


def wymog_dra_rca_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_zus.WymogDraRca:
    """Czy za `okres` płatnik składa DRA i RCA. `zdanie` (tekst z usługi) idzie na
    okno i stronę bez przeróbki; przy braku osób zgłoszonych podaje powód. Odczyt."""
    return uslugi_zus.wymog_dra_rca(conn, okres, wakacje=uslugi_zus.wakacje_wlasciciela(cfg, conn, okres))


def zapisz_dra_rca_kedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    stanowiska_fep_tekst: str = "",
    oczekiwany_sha256: str | None = None,
) -> uslugi_zus.PlikDraRcaKedu:
    """Plik KEDU 5.7 płatnika z osobami zgłoszonymi za `okres`: ta sama funkcja co CLI
    `zus dra-rca-kedu --okres`. Zapisuje plik w `20_BIEZACE/<rok>/zus/`, waliduje XSD
    i niczego nie wysyła. Odmowa (brak osób, brak zatwierdzonej listy, zła stopa,
    brak VIII.02 przy pracownikach z FEP) wychodzi wyjątkiem bez pliku. `stanowiska_fep_tekst`
    to pole VIII.02 z formularza albo okna, pusty tekst to brak wartości. `oczekiwany_sha256` działa jak przy DRA właściciela."""
    return uslugi_zus.dra_rca_kedu_platnika(
        cfg,
        conn,
        okres,
        dzis=date.today(),
        stanowiska_fep_tekst=stanowiska_fep_tekst,
        oczekiwany_sha256=oczekiwany_sha256,
    )


def podglad_dra_rca_kedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    stanowiska_fep_tekst: str = "",
) -> uslugi_zus.PlikDraRcaKedu:
    """Pokazanie DRA płatnika z osobami zgłoszonymi bez zapisu pliku, dla panelu „DRA i RCA płatnika” (okno i strona).
    Odmowa (brak osób, brak listy, VIII.02) jest ta sama co przy zapisie. Zapis z `oczekiwany_sha256` tego podglądu
    idzie przez `zapisz_dra_rca_kedu`."""
    return uslugi_zus.dra_rca_kedu_platnika(
        cfg, conn, okres, dzis=date.today(), stanowiska_fep_tekst=stanowiska_fep_tekst, zapisz=False
    )


def potwierdz_brak_wyplat_zus(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> None:
    """Potwierdzenie płatnika, że za `okres` nie było wypłat: ta sama funkcja co CLI
    `zus potwierdz-brak-wyplat --okres`. Zapis to wpis w dzienniku zdarzeń; bez niego DRA płatnika z umową
    w tym miesiącu odmawia. Odmowa wychodzi wyjątkiem i nie zostawia wpisu."""
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, okres, kontekst=kontekst)


def odnotuj_zlozenie_dra_rca_kedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    zlozono: str,
    identyfikator: str | None,
    oczekiwany_sha256: str,
) -> uslugi_wynagrodzenie.WynikZlozeniaDra:
    """Wpis w rejestrze złożeń za `okres` dla pliku DRA płatnika zaimportowanego do
    ePłatnika. Ten sam kanał i rodzaj co owner DRA (`ZUS DRA`), więc terminarz widzi
    złożenie. Program liczy SHA-256 z pliku na dysku; inny plik to odmowa bez wpisu."""
    return uslugi_wynagrodzenie.odnotuj_zlozenie_dra_rca(
        cfg,
        conn,
        kontekst=kontekst,
        okres=okres,
        zlozono=zlozono,
        identyfikator=identyfikator,
        oczekiwany_sha256=oczekiwany_sha256,
    )


def wydruk_kod_qr_przelewu(wynik: uslugi_przelew_qr.KodPrzelewu) -> str:
    """Tekst pod kodem QR (`uslugi.przelew_qr.opis_wyniku`): ten sam co CLI."""
    return uslugi_przelew_qr.opis_wyniku(wynik)


# --- VAT-UE i VAT-UEK (art. 100-101 ustawy o VAT) ---


def zapisz_vat_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    rodzaj: str,
    *,
    kontekst: Kontekst,
) -> uslugi_vat_ue.WynikInformacji:
    """Informacja VAT-UE albo korekta VAT-UEK za `okres` ('RRRR-MM'): plik XML
    w `20_BIEZACE/<rok>/vat-ue/`, walidacja XSD przed zapisem, wpis stanu w
    bazie. Ta sama funkcja co CLI `vat-ue generuj`. Nic nie wysyła."""
    return uslugi_vat_ue.generuj(cfg, conn, okres, rodzaj, kontekst=kontekst)


def wydruk_kontrolny_vat_ue(wynik: uslugi_vat_ue.WynikInformacji) -> str:
    """Wydruk kontrolny z kwotami, skrótem SHA-256 i instrukcją składania.
    Ten sam tekst idzie na ekran CLI, do okna i na stronę."""
    linie = [
        f"{wynik.rodzaj} za {wynik.okres}",
        f"Plik: {wynik.sciezka_xml}",
        f"SHA-256: {wynik.sha256}",
    ]
    if wynik.rodzaj == "VAT-UE":
        for (grupa, kraj, nr, flaga), kwota in wynik.stan:
            opis = _opis_pozycji_vat_ue(grupa, kraj, nr, flaga)
            # Wysyłka call-off (grupa 4) nie ma kwoty w VAT-UE: opis bez "zł", inaczej wygląda na usługę za 1 zł.
            linie.append(f"  {opis}" if grupa == "CO" else f"  {opis}: {kwota} zł")
    else:
        for (grupa, kraj, nr, flaga), byl, jest in wynik.zmiany:
            opis = _opis_pozycji_vat_ue(grupa, kraj, nr, flaga)
            if grupa == "CO":
                linie.append(f"  {opis}: BYŁO {byl} szt., JEST {jest} szt.")
            else:
                linie.append(f"  {opis}: BYŁO {byl} zł, JEST {jest} zł")
    linie.extend(f"UWAGA: {o}" for o in wynik.ostrzezenia)
    linie.append(
        "Składanie: e-formularz VAT-UE/VAT-UEK w e-Urzędzie Skarbowym albo e-formularzach MF. "
        "Program niczego nie wysyła. Po złożeniu odnotuj: vat-ue zloz --okres "
        f"{wynik.okres} --sha256 {wynik.sha256} --zlozono RRRR-MM-DD"
    )
    return "\n".join(linie)


def _opis_pozycji_vat_ue(grupa: str, kraj: str, nr: str, flaga: int) -> str:
    """Flaga ma znaczenie przy WDT (1 zwykła, 2 pośrednik) i przy call-off (2 to powrót towaru)."""
    if grupa == "WDT":
        return f"WDT {kraj} {nr} (flaga {flaga})"
    if grupa == "WNT":
        return f"WNT {kraj} {nr}"
    if grupa == "CO":
        # Flaga 2 w grupie 4 to powrót towaru z magazynu (P_Cd = 2), a nie kolejna wysyłka.
        if flaga == 2:
            return f"Powrót z call-off (grupa 4) {kraj} {nr}"
        return f"Wysyłka call-off (grupa 4) {kraj} {nr}"
    return f"USL {kraj} {nr}"


def odnotuj_zlozenie_vat_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    sha256: str,
    zlozono: str,
    *,
    kontekst: Kontekst,
    identyfikator: str | None = None,
) -> int:
    """Odnotowanie złożenia wygenerowanej informacji (rejestr `zlozenie`, kanał
    `inny`, zrodlo `recznie`). Skrót musi zgadzać się z plikiem na dysku, a
    złożona informacja staje się stanem BYŁO dla korekty tego okresu."""
    return uslugi_vat_ue.odnotuj(
        conn,
        kontekst=kontekst,
        okres=okres,
        sha256=sha256,
        zlozono=zlozono,
        identyfikator=identyfikator,
    )


def pobierz_lista_call_off_vat_ue(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> uslugi_vat_ue.ListaCallOff:
    """Pozycje call-off do odnotowania za okres (BYŁO i JEST). Tylko odczyt: okno, strona i CLI pokazują tę samą listę."""
    return uslugi_vat_ue.lista_call_off(conn, okres)


def odnotuj_korekte_call_off_vat_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kod: str,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    """Odnotowanie korekty pozycji call-off (grupa 4) złożonej poza programem. `kod` to kod listy, którą pokazano
    człowiekowi: rejestr zmieniony od tej listy odmawia. Zwraca opisy odnotowanych pozycji. Okno i strona wołają
    ten adapter."""
    return uslugi_vat_ue.odnotuj_korekte_call_off(conn, okres=okres, kod=kod, kontekst=kontekst).opisy()


def pobierz_informacje_vat_ue(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> tuple[uslugi_vat_ue.WpisInformacji, ...]:
    """Wygenerowane informacje za okres i czy złożone. Tylko odczyt."""
    return uslugi_vat_ue.stan(conn, okres)


def zapisz_przemieszczenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data: str,
    kraj: str,
    wartosc: str,
    nr_vat_ue: str = "",
    stawka: str = "",
    odliczenie: str = "",
    proporcja: str = "",
    punkt: str = "",
    data_powrotu: str = "",
    opis: str = "",
    ilosc: str = "",
) -> uslugi_rejestr_vat.WynikPrzemieszczenia:
    """Przemieszczenie własnego towaru bez faktury (WDT z art. 13 ust. 3, WNT z art. 11 ust. 1,
    wyłączenie z art. 13 ust. 4): ta sama funkcja co `rejestr-vat przemieszczenie` i strona.
    `cfg` stoi pierwszy, bo wątek roboczy okna woła każde zlecenie jako `(cfg, conn, ...)`."""
    return uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj=rodzaj,
        data=data,
        kraj=kraj,
        wartosc=wartosc,
        nr_vat_ue=nr_vat_ue,
        stawka=stawka,
        odliczenie=odliczenie,
        proporcja=proporcja,
        punkt=punkt,
        data_powrotu=data_powrotu,
        opis=opis,
        ilosc=ilosc,
    )


def zapisz_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa_nabywcy: str,
    nr_vat_nabywcy: str,
    nr_vat_wlasny: str,
    data_wysylki: str,
    data_wprowadzenia: str,
    wartosc: str,
    adres_magazynu: str,
    opis: str,
    ilosc: str,
) -> tuple[int, str | None]:
    """Wysyłka do magazynu call-off z Polski: ta sama funkcja co `rejestr-vat call-off dodaj`
    i strona. Zwraca (id wysyłki, zdanie o korekcie VAT-UE albo None)."""
    return uslugi_rejestr_vat.zapisz_call_off(
        cfg,
        conn,
        kontekst=kontekst,
        nazwa_nabywcy=nazwa_nabywcy,
        nr_vat_nabywcy=nr_vat_nabywcy,
        nr_vat_wlasny=nr_vat_wlasny,
        data_wysylki=data_wysylki,
        data_wprowadzenia=data_wprowadzenia,
        wartosc=wartosc,
        adres_magazynu=adres_magazynu,
        opis=opis,
        ilosc=ilosc,
    )


def przejecie_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    call_off_id: int,
    data: str,
    wartosc: str = "",
) -> int:
    """Przejęcie towaru z magazynu call-off (całość albo część): ta sama funkcja co `rejestr-vat call-off przejecie`.
    Zwraca numer zdarzenia, po którym idzie anulowanie."""
    return uslugi_rejestr_vat.przejecie_call_off(
        conn, kontekst=kontekst, call_off_id=call_off_id, data=data, wartosc=wartosc
    )


def powrot_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    call_off_id: int,
    data: str,
    wartosc: str = "",
) -> tuple[int, str | None]:
    """Towar z magazynu wrócił do Polski, cały albo częściowo: ta sama funkcja co `rejestr-vat call-off powrot`
    i strona. Zwraca (numer zdarzenia, po którym idzie anulowanie, zdanie o korekcie albo None)."""
    return uslugi_rejestr_vat.powrot_call_off(
        conn, kontekst=kontekst, call_off_id=call_off_id, data=data, wartosc=wartosc
    )


def ustanie_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    call_off_id: int,
    data: str,
    powod: str,
    wartosc: str = "",
    nr_vat_wlasny: str = "",
) -> tuple[int, str, str | None]:
    """Warunki call-off ustły przed terminem dla całego albo części towaru (art. 13k): ta sama funkcja co
    `rejestr-vat call-off ustanie`. Zwraca (id przemieszczenia, numer WEW, zdanie o korekcie albo None)."""
    return uslugi_rejestr_vat.ustanie_call_off(
        cfg,
        conn,
        kontekst=kontekst,
        call_off_id=call_off_id,
        data=data,
        powod=powod,
        wartosc=wartosc,
        nr_vat_wlasny=nr_vat_wlasny,
    )


def anuluj_przemieszczenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, powod: str
) -> str:
    """Anulowanie przemieszczenia WDT, WNT albo wyłączenia po numerze `WEW/RRRR/NNNN`: ta sama funkcja co
    `rejestr-vat przemieszczenie-anuluj`, okno i strona. Cofnięcia nie ma; poprawny wpis wystawia się od nowa."""
    return uslugi_rejestr_vat.anuluj_przemieszczenie(cfg, conn, kontekst=kontekst, dowod=dowod, powod=powod)


def zapisz_dowod_przemieszczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, numer: str, data_otrzymania: str, dokument: str
) -> str:
    """Dowód wywozu WDT z przemieszczenia: ta sama funkcja co `rejestr-vat przemieszczenie-dowod`, okno i strona."""
    return uslugi_rejestr_vat.zapisz_dowod_przemieszczenia(
        conn, kontekst=kontekst, numer=numer, data_otrzymania=data_otrzymania, dokument=dokument
    )


def zapisz_stawke_przemieszczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, numer: str, stawka_vat: str
) -> str:
    """Stawka krajowa dla WDT z przemieszczenia: ta sama funkcja co `rejestr-vat przemieszczenie-stawka`, okno i strona."""
    return uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(
        conn, kontekst=kontekst, numer=numer, stawka_vat=stawka_vat
    )


#: Rodzaje wycofania zakupu spoza KSeF; każde wejście podaje swój, a usługa odmawia przy niezgodności z fakturą.
RODZAJ_DOSTAWA_ART17 = uslugi_rejestr_vat.RODZAJ_DOSTAWA_ART17
RODZAJ_IMPORT_USLUG = uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG


def wycofaj_zakup_poza_ksef(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    data_storna: str,
    powod: str,
    rodzaj: str,
    potwierdzam_inny_rok: bool = False,
) -> str:
    """Wycofanie zakupu spoza KSeF (dostawy z art. 17 albo importu usług) po id faktury zakupu: ta sama funkcja co
    `rejestr-vat dostawa-art17-anuluj` i `rejestr-vat import-uslug-anuluj`, okno i strona. `rodzaj` to polecenie, z którego
    przyszło wycofanie. `potwierdzam_inny_rok` to odpowiedź na pytanie usługi, gdy storno wpada w inny rok niż zakup."""
    return uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_zakupu_id=faktura_zakupu_id,
        data_storna=data_storna,
        powod=powod,
        rodzaj=rodzaj,
        potwierdzam_inny_rok=potwierdzam_inny_rok,
    )


def anuluj_call_off(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, call_off_id: int, powod: str
) -> str:
    """Anulowanie wysyłki call-off bez żywych przejęć, powrotów i WDT: ta sama funkcja co
    `rejestr-vat call-off anuluj`, okno i strona."""
    return uslugi_rejestr_vat.anuluj_call_off(conn, kontekst=kontekst, call_off_id=call_off_id, powod=powod)


def anuluj_zdarzenie_call_off(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, zdarzenie_id: int, powod: str
) -> str:
    """Anulowanie przejęcia albo powrotu z wysyłki call-off: ta sama funkcja co
    `rejestr-vat call-off anuluj-zdarzenie`, okno i strona."""
    return uslugi_rejestr_vat.anuluj_zdarzenie_call_off(
        conn, kontekst=kontekst, zdarzenie_id=zdarzenie_id, powod=powod
    )


def zamknij_wylaczenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, na_dzien: str
) -> str:
    """Zapisuje powrót towaru z wyłączenia z art. 13 ust. 4: ta sama funkcja co `rejestr-vat wylaczenie powrot`,
    okno i strona. `cfg` stoi pierwszy, jak w pozostałych poleceniach rejestru VAT."""
    return uslugi_rejestr_vat.zamknij_wylaczenie(conn, kontekst=kontekst, dowod=dowod, na_dzien=na_dzien)


def ustanie_wylaczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dowod: str,
    na_dzien: str,
    nr_vat_ue: str,
) -> str:
    """Ustanie warunków wyłączenia z art. 13 ust. 4 (WDT z obowiązkiem w dniu ustania): ta sama funkcja co
    `rejestr-vat wylaczenie ustanie`, okno i strona."""
    return uslugi_rejestr_vat.ustanie_wylaczenia(
        cfg, conn, kontekst=kontekst, dowod=dowod, na_dzien=na_dzien, nr_vat_ue=nr_vat_ue
    )


def otwarte_wylaczenia(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> str:
    """Lista wyłączeń bez powrotu i ustania: ta sama funkcja co `rejestr-vat wylaczenie otwarte`, okno i strona.
    `kontekst` dostaje każde zlecenie z okna (`watek_zdalny`), nawet odczyt."""
    return uslugi_rejestr_vat.otwarte_wylaczenia(conn)


def zdarzenia_call_off(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[rv_przemieszczenia.ZdarzenieCallOff, ...]:
    """Przejęcia i powroty z wysyłek call-off z numerami do anulowania, także z wysyłek zamkniętych:
    lista dla CLI, okna i strony."""
    return rv_przemieszczenia.zdarzenia_call_off(conn)


def otwarte_call_off(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[rv_przemieszczenia.WierszCallOff, ...]:
    """Wysyłki, którym można jeszcze przypisać przejęcie, powrót albo ustanie: lista dla okna i strony."""
    return rv_przemieszczenia.otwarte(conn)


def rozlicz_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    call_off_id: int,
    na_dzien: str,
    nr_vat_wlasny: str = "",
) -> tuple[int, str, str | None]:
    """Rozliczenie wysyłki po terminie (WDT z art. 13 ust. 3 dnia następnego po terminie): ta sama
    funkcja co `rejestr-vat call-off rozlicz` i strona. Zwraca (id przemieszczenia, numer WEW, zdanie o korekcie albo None)."""
    return uslugi_rejestr_vat.rozlicz_call_off(
        cfg,
        conn,
        kontekst=kontekst,
        call_off_id=call_off_id,
        na_dzien=na_dzien,
        nr_vat_wlasny=nr_vat_wlasny,
    )


def _data_oss(napis: str, pole: str) -> date:
    """Data z napisu formularza (RRRR-MM-DD); zły format to odmowa, nie data domyślna."""
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(f"{pole}: data ma postać RRRR-MM-DD.") from blad


def zarejestruj_oss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    data_rejestracji: str,
    kontekst: Kontekst,
    potwierdz_zamkniete: bool = False,
) -> str:
    """Rejestracja w procedurze OSS od dnia `data_rejestracji`. Ta sama funkcja co `oss zarejestruj`. Zwraca, co
    zmiana zrobiła z wierszami rejestru VAT (`_tekst_zmiany_dat`)."""
    wynik = uslugi_oss.zarejestruj(
        conn,
        kontekst=kontekst,
        data_rejestracji=_data_oss(data_rejestracji, "data_rejestracji"),
        potwierdz_zamkniete=potwierdz_zamkniete,
    )
    return _tekst_zmiany_dat(wynik)


def _tekst_zmiany_dat(wynik: uslugi_oss.WynikZmianyDat) -> str:
    """Wiersze rejestru VAT, które zmiana dat przeliczyła, i te, które zostawiła w zamkniętym okresie (po potwierdzeniu)."""
    linie: list[str] = []
    if wynik.przeliczone:
        linie.append(f"Przeliczono wierszy rejestru VAT: {len(wynik.przeliczone)}.")
        linie.extend(f"  {zmiana.numer}: OSS {'tak' if zmiana.oss_procedura_po else 'nie'}" for zmiana in wynik.przeliczone)
    if wynik.zostawione:
        linie.append("Zostawiono bez zmian, bo okres jest złożony (zmiana potwierdzona, wpis w dzienniku):")
        linie.extend(f"  {zmiana.numer} (okres {zmiana.okres}): {zmiana.zamkniety}" for zmiana in wynik.zostawione)
    return "\n".join(linie)


def korekta_rejestracji_oss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    data_rejestracji: str | None = None,
    data_zakonczenia: str | None = None,
    usun_zakonczenie: bool = False,
    potwierdz_zamkniete: bool = False,
    kontekst: Kontekst,
) -> str:
    """Korekta daty rejestracji i daty zakończenia identyfikacji w OSS. Pusta data zostaje bez zmiany;
    `usun_zakonczenie` kasuje datę zakończenia. Ta sama funkcja co `oss korekta`. `potwierdz_zamkniete` zgadza się
    na zmianę dat, gdy wiersze leżą w złożonym okresie: wtedy zostają bez zmian i są wypisane w zwróconym tekście."""
    wynik = uslugi_oss.korekta_rejestracji(
        conn,
        kontekst=kontekst,
        data_rejestracji=_data_oss(data_rejestracji, "data_rejestracji") if data_rejestracji and data_rejestracji.strip() else None,
        data_zakonczenia=_data_oss(data_zakonczenia, "data_zakonczenia") if data_zakonczenia and data_zakonczenia.strip() else None,
        usun_zakonczenie=usun_zakonczenie,
        potwierdz_zamkniete=potwierdz_zamkniete,
    )
    return _tekst_zmiany_dat(wynik)


def przelicz_wiersze_oss(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> str:
    """Przelicza wiersze rejestru VAT sprzedaży, których flaga OSS nie zgadza się z datami rejestracji. Ta sama
    funkcja co `oss przelicz-wiersze` i przycisk na oknie i stronie. Zwraca tekst: co przeliczono i co zostało
    w złożonym okresie (korekta idzie poza programem)."""
    przeliczone, pominiete = uslugi_oss.przelicz_wiersze(conn, kontekst=kontekst)
    if not przeliczone and not pominiete:
        return "Wiersze rejestru VAT zgadzają się z datami rejestracji OSS: nic do przeliczenia."
    linie = [f"Przeliczono wierszy rejestru VAT: {len(przeliczone)}."]
    for zmiana in przeliczone:
        linie.append(
            f"  {zmiana.numer}: OSS {'tak' if zmiana.oss_procedura_przed else 'nie'} -> "
            f"{'tak' if zmiana.oss_procedura_po else 'nie'}"
        )
    if pominiete:
        linie.append("Pominięte, bo okres jest złożony albo wiersza nie da się zasilić (korekta idzie poza programem):")
        linie.extend(f"  {zmiana.numer} (okres {zmiana.okres}): {zmiana.zamkniety}" for zmiana in pominiete)
    return "\n".join(linie)


def ustaw_kurs_ebc_oss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    dzien: str,
    kurs: str,
    zrodlo: str,
    kontekst: Kontekst,
) -> None:
    """Kurs EBC z ostatniego dnia kwartału (art. 130c ust. 7). Ta sama funkcja co `oss kurs-ebc`."""
    uslugi_oss.ustaw_kurs_ebc(
        conn,
        kontekst=kontekst,
        dzien=_data_oss(dzien, "dzien"),
        kurs_pln=kurs,
        zrodlo=zrodlo,
    )


def zapisz_kwote_spoza_faktur_oss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kwota: str,
    do_dnia: str,
    kontekst: Kontekst,
) -> None:
    """Roczna kwota sprzedaży WSTO i TBE spoza faktur (paragony, poprzedni program) dla progu OSS. Ta sama funkcja
    co `oss kwota-spoza-faktur`."""
    uslugi_oss.zapisz_kwote_spoza_faktur(
        conn, kontekst=kontekst, rok=rok, kwota=kwota, do_dnia=_data_oss(do_dnia, "do_dnia")
    )


def usun_kwote_spoza_faktur_oss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    do_dnia: str,
    kontekst: Kontekst,
) -> None:
    """Cofa wpis kwoty spoza faktur za `do_dnia` (omyłkowy wpis). Ta sama funkcja co `oss kwota-spoza-faktur-usun`."""
    uslugi_oss.usun_kwote_spoza_faktur(
        conn, kontekst=kontekst, rok=rok, do_dnia=_data_oss(do_dnia, "do_dnia")
    )


def zloz_viu_do(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kwartal: int,
    zlozono: str,
    identyfikator: str | None,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> int:
    """Odnotowanie złożenia VIU-DO za kwartał. Ta sama funkcja co `oss zloz`. Nic nie wysyła.

    `dzisiaj` to zegar wywołującego (strona podaje swój), a bez niego dzień z zegara komputera."""
    return uslugi_oss.zloz_deklaracje(
        conn,
        kontekst=kontekst,
        rok=rok,
        kwartal=kwartal,
        zlozono=_data_oss(zlozono, "zlozono"),
        dzisiaj=zegar.teraz().date() if dzisiaj is None else dzisiaj,
        identyfikator=identyfikator,
    )


def wydruk_viu_do(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kwartal: int, kontekst: Kontekst
) -> str:
    """Kwoty VIU-DO za kwartał do przepisania do e-formularza, tekstem. Ten sam tekst idzie do CLI,
    okna i strony. Tylko odczyt."""
    dekl = uslugi_oss.deklaracja(conn, rok, kwartal)
    termin = terminarz_model.termin_viu_do(rok, kwartal).data
    return uslugi_oss.wydruk_deklaracji(dekl, cfg.firma_nip, termin)


def stan_oss(cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: str, kontekst: Kontekst) -> str:
    """Rejestracja, próg i sumy WSTO/TBE na dzień, tekstem. Tylko odczyt."""
    dzien = _data_oss(na_dzien, "na_dzien")
    stan = uslugi_oss.stan(conn, dzien)
    linie = [
        f"Rejestracja OSS: {stan.rejestracja.isoformat() if stan.rejestracja else 'brak'}",
        f"Próg: {stan.prog_pln} zł (równowartość {rejestr_regul.liczba_tekst(rejestr_regul.OSS_PROG_SPRZEDAZY_EUR, dzien)} euro)",
        f"Suma WSTO i TBE w roku poprzednim: {stan.suma_poprzedni_rok} zł",
        f"Suma WSTO i TBE w roku bieżącym do {na_dzien}: {stan.suma_biezacy_rok} zł",
        "Próg przekroczony: " + ("tak" if stan.przekroczony else "nie"),
    ]
    if stan.zakonczenie is not None:
        linie.insert(1, f"Zakończenie identyfikacji: od {stan.zakonczenie.isoformat()} poza OSS")
    wpisy = uslugi_oss.lista_kwot_spoza_faktur(conn, rok=dzien.year)
    linie += [f"Kwota spoza faktur za {w.rok}: {w.kwota} zł do {w.do_dnia.isoformat()}" for w in wpisy]
    if not wpisy:
        linie.append(f"Kwota spoza faktur: brak wpisów za {dzien.year - 1} i {dzien.year}")
    return "\n".join(linie)


def zarejestruj_ioss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    numer_im: str,
    data_zgloszenia: str,
    posrednik_numer_im: str | None,
    kontekst: Kontekst,
) -> None:
    """Zgłoszenie IOSS (art. 138e ustawy o VAT). Ta sama funkcja co `oss ioss-zgloszenie`."""
    uslugi_oss.zarejestruj_ioss(
        cfg,
        conn,
        kontekst=kontekst,
        numer_im=numer_im,
        data_zgloszenia=_data_oss(data_zgloszenia, "data_zgloszenia"),
        posrednik_numer_im=posrednik_numer_im,
    )


def zloz_ioss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: int,
    zlozono: str,
    identyfikator: str | None,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> int:
    """Odnotowanie złożenia deklaracji IOSS za miesiąc. Ta sama funkcja co `oss ioss-zloz`. Nic nie wysyła.
    `dzisiaj` podaje strona ze swojego zegara; bez niego dzień z zegara programu."""
    return uslugi_oss.zloz_deklaracje_ioss(
        conn,
        kontekst=kontekst,
        rok=rok,
        miesiac=miesiac,
        zlozono=_data_oss(zlozono, "zlozono"),
        dzisiaj=zegar.teraz().date() if dzisiaj is None else dzisiaj,
        identyfikator=identyfikator,
    )


def zapisz_zestawienie_ioss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: int,
    kraj: str,
    stawka_panstwa: str,
    netto: str,
    waluta: str,
    kurs_pln: str | None,
    kontekst: Kontekst,
) -> int:
    """Wpis zestawienia miesięcznego IOSS. Ta sama funkcja co `oss ioss-zestawienie-dodaj`. Nic nie wysyła."""
    return uslugi_oss.zapisz_zestawienie_ioss(
        cfg,
        conn,
        kontekst=kontekst,
        rok=rok,
        miesiac=miesiac,
        kraj=kraj,
        stawka_panstwa=stawka_panstwa,
        netto=netto,
        waluta=waluta,
        kurs_pln=kurs_pln,
    )


def usun_zestawienie_ioss(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, id_wpisu: int, pokazany_opis: str, kontekst: Kontekst
) -> None:
    """Usunięcie wpisu zestawienia IOSS. Ta sama funkcja co `oss ioss-zestawienie-usun`. `pokazany_opis` to opis, który
    użytkownik widział przed zgodą; usługa odmawia, gdy wpis się od niego różni."""
    uslugi_oss.usun_zestawienie_ioss(conn, kontekst=kontekst, id_wpisu=id_wpisu, pokazany_opis=pokazany_opis)


def opis_wpisu_zestawienia_ioss(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, id_wpisu: int, kontekst: Kontekst
) -> str:
    """Opis wpisu zestawienia IOSS przed usunięciem: okno i strona pokazują go w potwierdzeniu. Tylko odczyt."""
    return uslugi_oss.opis_wpisu_zestawienia_ioss(conn, id_wpisu=id_wpisu)


def potwierdz_brak_sprzedazy_ioss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: int,
    potwierdzono: str,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> None:
    """Potwierdzenie, że w miesiącu nie było sprzedaży IOSS. Ta sama funkcja co `oss ioss-brak-sprzedazy`.
    `dzisiaj` podaje strona ze swojego zegara; bez niego dzień z zegara programu."""
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn,
        kontekst=kontekst,
        rok=rok,
        miesiac=miesiac,
        potwierdzono=_data_oss(potwierdzono, "potwierdzono"),
        dzisiaj=zegar.teraz().date() if dzisiaj is None else dzisiaj,
    )


def cofnij_brak_sprzedazy_ioss(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, miesiac: int, kontekst: Kontekst
) -> None:
    """Cofnięcie potwierdzenia braku sprzedaży IOSS. Ta sama funkcja co `oss ioss-brak-sprzedazy-cofnij`."""
    uslugi_oss.cofnij_brak_sprzedazy_ioss(conn, kontekst=kontekst, rok=rok, miesiac=miesiac)


def lista_zestawienia_ioss(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, miesiac: int, kontekst: Kontekst
) -> str:
    """Wpisy zestawienia miesięcznego IOSS za miesiąc, z numerami do usunięcia, tekstem. Tylko odczyt."""
    return uslugi_oss.wydruk_zestawienia_ioss(
        uslugi_oss.zestawienia_ioss(conn, rok, miesiac),
        rok,
        miesiac,
        uslugi_oss.brak_sprzedazy_ioss(conn, rok, miesiac),
    )


def wydruk_ioss(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, miesiac: int, kontekst: Kontekst
) -> str:
    """Kwoty IOSS za miesiąc do przepisania do VIOSS-DO, tekstem. Tylko odczyt."""
    dekl = uslugi_oss.deklaracja_ioss(conn, rok, miesiac)
    termin = terminarz_model.termin_ioss(rok, miesiac).data
    return uslugi_oss.wydruk_deklaracji_ioss(dekl, cfg.firma_nip, termin)


def ewidencja_ioss(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kontekst: Kontekst
) -> str:
    """Zestawienie IOSS za rok: wpisy zestawienia miesięcznego, tekstem. Tylko odczyt."""
    return uslugi_oss.wydruk_ewidencji_ioss(uslugi_oss.zestawienia_ioss(conn, rok), rok)


def stan_ioss(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: str, kontekst: Kontekst
) -> str:
    """Zgłoszenie IOSS i próg przesyłki na rok dnia, tekstem. Tylko odczyt."""
    dzien = _data_oss(na_dzien, "na_dzien")
    zgloszenie, prog = uslugi_oss.stan_ioss(conn, dzien)
    if zgloszenie is None:
        linia_zgloszenia = "Zgłoszenie IOSS: brak"
    else:
        linia_zgloszenia = (
            f"Zgłoszenie IOSS: numer IM {zgloszenie.numer_im}, od {zgloszenie.data_zgloszenia.isoformat()}"
        )
        if zgloszenie.posrednik_numer_im is not None:
            linia_zgloszenia += f", pośrednik {zgloszenie.posrednik_numer_im}"
    if prog is None:
        linia_progu = (
            f"Próg IOSS na {dzien.year}: brak kursu EBC z {uslugi_oss.dzien_kursu_progu_ioss(dzien.year).isoformat()} "
            f"(pierwszy dzień roboczy października {dzien.year - 1}), wpisz go poleceniem `oss kurs-ebc`"
        )
    else:
        linia_progu = f"Próg IOSS na {dzien.year}: {prog} zł (150 euro, kurs EBC z października {dzien.year - 1})"
    return "\n".join([linia_zgloszenia, linia_progu])


def zapisz_wnt_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dowod: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_dostawy: str,
    data_wystawienia: str,
    waluta: str,
    kwota: str,
    stawka_vat: str,
    kurs: str | None,
    tabela_nbp: str | None,
    odliczenie: str | None,
    *,
    srodek_trwaly: str | None,
    kontekst: Kontekst,
    proporcja_szacunkowa: str | None = None,
    potwierdzono_korekte_jpk: bool = False,
    data_zaplaty: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """WNT z faktury dostawcy z UE: rejestr VAT (K_23/K_24, K_42/K_43 wg prawa do odliczenia) i VAT-UE grupa 2."""
    return uslugi_towary_ue.zapisz_wnt(
        conn,
        kontekst=kontekst,
        dowod=dowod,
        nazwa_dostawcy=nazwa_dostawcy,
        kraj_dostawcy=kraj_dostawcy,
        nr_vat_dostawcy=nr_vat_dostawcy,
        data_dostawy=data_dostawy,
        data_wystawienia=data_wystawienia,
        waluta=waluta,
        kwota=kwota,
        stawka_vat=stawka_vat,
        odliczenie=odliczenie,
        kurs=kurs,
        tabela_nbp=tabela_nbp,
        proporcja_szacunkowa=proporcja_szacunkowa,
        srodek_trwaly=srodek_trwaly,
        potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
        data_zaplaty=data_zaplaty,
    )


def zapisz_import_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dowod: str,
    nazwa_dostawcy: str,
    data_dopuszczenia: str,
    kwota: str,
    stawka_vat: str,
    odliczenie: str | None,
    *,
    srodek_trwaly: str | None,
    kontekst: Kontekst,
    proporcja_szacunkowa: str | None = None,
    potwierdzono_korekte_jpk: bool = False,
    data_zaplaty: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """Import towarów z art. 33a: rejestr VAT (K_25/K_26, K_42/K_43 wg prawa do odliczenia)."""
    return uslugi_towary_ue.zapisz_import(
        conn,
        kontekst=kontekst,
        dowod=dowod,
        nazwa_dostawcy=nazwa_dostawcy,
        data_dopuszczenia=data_dopuszczenia,
        kwota=kwota,
        stawka_vat=stawka_vat,
        odliczenie=odliczenie,
        proporcja_szacunkowa=proporcja_szacunkowa,
        srodek_trwaly=srodek_trwaly,
        potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
        data_zaplaty=data_zaplaty,
    )


def ustaw_odliczenie_nabycia_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nabycie_id: int,
    odliczenie: str | None,
    *,
    srodek_trwaly: str | None,
    kontekst: Kontekst,
    proporcja_szacunkowa: str | None = None,
    data_zaplaty: str | None = None,
) -> str:
    """Prawo do odliczenia dla nabycia z UE zapisanego bez niego (sprzed wyboru przy zapisie) albo zmiana.
    Zwraca zdanie o złożonym JPK, który zmiana obejmuje, albo pusty tekst."""
    return uslugi_towary_ue.ustaw_odliczenie(
        conn,
        kontekst=kontekst,
        nabycie_id=nabycie_id,
        odliczenie=odliczenie,
        srodek_trwaly=srodek_trwaly,
        proporcja_szacunkowa=proporcja_szacunkowa,
        data_zaplaty=data_zaplaty,
    )


def usun_nabycie_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nabycie_id: int,
    *,
    kontekst: Kontekst,
) -> str:
    """Usuwa nabycie z UE zapisane po błędzie (CLI, okno i strona). Zwraca okres, za który było."""
    return uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst, nabycie_id=nabycie_id)


def wycofaj_nabycie_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nabycie_id: int,
    uzasadnienie: str,
    *,
    kontekst: Kontekst,
) -> str:
    """Wycofuje nabycie zapisane z błędem, z uzasadnieniem (CLI, okno i strona). Zwraca komunikat o wyniku."""
    return uslugi_towary_ue.wycofaj_nabycie(
        conn, kontekst=kontekst, nabycie_id=nabycie_id, uzasadnienie=uzasadnienie
    )


def wycofaj_dowod_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    uzasadnienie: str,
    *,
    kontekst: Kontekst,
) -> str:
    """Wycofuje dowód wywozu faktury, z uzasadnieniem (CLI, okno i strona). Zwraca komunikat o wyniku."""
    return uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst, faktura_sprzedazy_id=faktura_id, uzasadnienie=uzasadnienie
    )


def opis_nabycia_do_potwierdzenia_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nabycie_id: int,
    *,
    kontekst: Kontekst,
) -> str:
    """Opis nabycia UE przed skasowaniem, o który pyta okno. Tylko odczyt: kontekst nie zapisuje dziennika."""
    return uslugi_towary_ue.opis_nabycia_do_potwierdzenia(conn, nabycie_id=nabycie_id)


def opis_dowodu_do_potwierdzenia_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
) -> str:
    """Opis dowodu wywozu przed wycofaniem, o który pyta okno. Tylko odczyt: kontekst nie zapisuje dziennika."""
    return uslugi_towary_ue.opis_dowodu_do_potwierdzenia(conn, faktura_sprzedazy_id=faktura_id)


def zapisz_dowod_wdt_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    rodzaj: str,
    data_otrzymania: str,
    dokument: str,
    *,
    kontekst: Kontekst,
) -> int:
    """Dowód wywozu dla faktury WDT albo eksportu: stawka 0 % w deklaracji tylko z dowodem do terminu."""
    return uslugi_towary_ue.zapisz_dowod(
        conn,
        kontekst=kontekst,
        faktura_sprzedazy_id=faktura_id,
        rodzaj=rodzaj,
        data_otrzymania=data_otrzymania,
        dokument=dokument,
    )


def zapisz_korekte_nabycia_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nabycie_id: int,
    dowod: str,
    data_wystawienia: str,
    kwota: str,
    *,
    przyczyna_od_wystawienia: str | None,
    data_przyczyny: str | None,
    potwierdzono_korekte_jpk: bool = False,
    kontekst: Kontekst,
) -> rv_nabycie.WynikNabycia:
    """Korekta nabycia z UE: zmniejszenie podstawy w okresie przyczyny (CLI, okno i strona)."""
    return uslugi_towary_ue.zapisz_korekte(
        conn,
        kontekst=kontekst,
        nabycie_id=nabycie_id,
        dowod=dowod,
        data_wystawienia=data_wystawienia,
        kwota=kwota,
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
        potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
    )


def pozycje_wywozu_ue(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, *, kontekst: Kontekst
) -> str:
    """Lista pozycji 0 WDT albo 0 EX faktury do wpisu stawki krajowej. Tylko odczyt."""
    return uslugi_towary_ue.lista_pozycji_wywozu(conn, faktura_sprzedazy_id=faktura_id)


def zapisz_stawke_krajowa_ue(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    stawka_vat: str | None = None,
    *,
    cena: str | None,
    stawki_pozycji: str | None = None,
    kontekst: Kontekst,
) -> None:
    """Stawka krajowa dla dostawy WDT albo eksportu: skrót na całą fakturę albo `ID=STAWKA` na każdą pozycję."""
    uslugi_towary_ue.zapisz_stawke_krajowa(
        conn,
        kontekst=kontekst,
        faktura_sprzedazy_id=faktura_id,
        cena=cena,
        stawka_vat=stawka_vat,
        stawki_pozycji=stawki_pozycji,
    )


# --- Import historii z innego programu ---


def podglad_importu_faktur(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pliki: list[tuple[str, bytes]],
    *,
    kontekst: Kontekst,
) -> uslugi_import_historii.PodgladImportu:
    """Podgląd partii plików FA(3) bez żadnego zapisu — to samo, co
    CLI `import-historii fa3` bez `--zatwierdz`. Okno i strona wołają
    tę samą usługę (`uslugi.import_historii.podglad_faktur_fa3`)."""
    return uslugi_import_historii.podglad_faktur_fa3(cfg, conn, pliki)


def zatwierdz_import_faktur(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pliki: list[tuple[str, bytes]],
    *,
    kontekst: Kontekst,
    oczekiwane_sha256: tuple[str, ...] | None = None,
) -> uslugi_import_historii.WynikZatwierdzenia:
    """Zatwierdzenie podglądu importu FA(3): wstawienie do rejestru
    `faktura_import` z wpisem w `dziennik_zdarzen`. Okno i CLI trzymają te
    same bajty z podglądu. Strona przekazuje skróty SHA-256 z podglądu
    (`oczekiwane_sha256`), więc zatwierdzenie odmawia, gdy wgrano inne pliki."""
    return uslugi_import_historii.zatwierdz_faktury_fa3(
        cfg, conn, pliki, kontekst=kontekst, oczekiwane_sha256=oczekiwane_sha256
    )


def pobierz_import_historii(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int | None,
    *,
    kontekst: Kontekst,
) -> tuple[uslugi_import_historii.WierszImportu, ...]:
    """Rejestr `faktura_import` dla listy w oknie i na stronie; `rok`
    (`None` = wszystkie lata) zawęża jak CLI `import-historii lista`."""
    return uslugi_import_historii.wiersze_importu(conn, rok)


# --- Ewidencja przychodów ryczałtowca (art. 12 ustawy o zryczałtowanym podatku) ---


def pobierz_ewidencje_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
) -> uslugi_ryczalt.EwidencjaRyczaltu:
    """Przychody roku dla listy w oknie i na stronie; CLI `ryczalt ewidencja`
    woła tę samą usługę."""
    return uslugi_ryczalt.ewidencja(conn, rok)


def dodaj_przychod_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    data_uzyskania: date,
    kwota: str,
    punkt: str,
    numer_dowodu: str,
    data_wpisu: date | None = None,
    podmiot_powiazany: bool = False,
    najem_prywatny: bool | None = None,
    mimo_powtorzenia: bool = False,
    kontekst: Kontekst,
) -> uslugi_ryczalt.PrzychodRyczaltu:
    """Wpis przychodu do ewidencji. `kwota` to tekst z formularza (przecinek
    albo kropka). Bez `data_wpisu` wpis dostaje dzisiejszą datę. Punkt 4 wymaga
    `najem_prywatny` (tak albo nie), pozostałe punkty go nie przyjmują. `mimo_powtorzenia` potwierdza drugi wpis tej
    samej faktury (numer, punkt i data uzyskania); bez niego taki wpis odmawia."""
    dzisiaj = date.today()
    return uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst,
        data_uzyskania=data_uzyskania,
        kwota=parsuj_kwote(kwota),
        punkt=punkt,
        numer_dowodu=numer_dowodu,
        data_wpisu=dzisiaj if data_wpisu is None else data_wpisu,
        dzisiaj=dzisiaj,
        podmiot_powiazany=podmiot_powiazany,
        najem_prywatny=najem_prywatny,
        mimo_powtorzenia=mimo_powtorzenia,
    )



def potwierdz_przychod_roku_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kontekst: Kontekst,
) -> None:
    """Potwierdzenie, że ewidencja ryczałtu za `rok` ma cały przychód, mimo pierwszego wpisu po stycznii. Okno, strona
    i CLI `ryczalt przychod-roku potwierdz` wołają tę samą usługę."""
    uslugi_ryczalt.potwierdz_przychod_roku(conn, rok=rok, kontekst=kontekst)


def skoryguj_przychod_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    id_wpisu: int,
    kwota: str,
    numer_dowodu: str,
    data_uzyskania: date,
    data_wpisu: date | None = None,
    kontekst: Kontekst,
) -> tuple[uslugi_ryczalt.PrzychodRyczaltu, ...]:
    """Korekta wpisu ewidencji: wiersze z kwotą ujemną, wskazujące `id_wpisu` (przy podziale punktu 4 jeden na stawkę).
    `kwota` to dodatnia kwota korekty jako tekst z formularza; program zapisuje ją
    ze znakiem minus. Okno, strona i CLI `ryczalt przychod skoryguj` wołają tę samą usługę."""
    dzisiaj = date.today()
    return uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst,
        id_wpisu=id_wpisu,
        kwota=parsuj_kwote(kwota),
        numer_dowodu=numer_dowodu,
        data_uzyskania=data_uzyskania,
        data_wpisu=dzisiaj if data_wpisu is None else data_wpisu,
        dzisiaj=dzisiaj,
    )


def ustaw_najem_prywatny_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    id_wpisu: int,
    najem_prywatny: bool,
    kontekst: Kontekst,
) -> uslugi_ryczalt.PrzychodRyczaltu:
    """Cecha najmu prywatnego wpisu punktu 4 sprzed migracji 0252, której program nie zna. Okno, strona
    i CLI `ryczalt przychod najem-ustaw` wołają tę samą usługę."""
    return uslugi_ryczalt.ustaw_najem_prywatny(
        conn, kontekst=kontekst, id_wpisu=id_wpisu, najem_prywatny=najem_prywatny
    )


def ustaw_dane_kontrahenta_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    id_wpisu: int,
    nr_ksef: str | None,
    kraj: str | None,
    identyfikator: str | None,
    bez_kontrahenta: bool,
    kontekst: Kontekst,
) -> uslugi_ryczalt.PrzychodRyczaltu:
    """Kolumny 5-7 wpisu ewidencji (JPK_EWP od 1.01.2026). Okno, strona i CLI `ryczalt przychod kontrahent`
    wołają tę samą usługę."""
    return uslugi_ryczalt.ustaw_dane_kontrahenta(
        conn,
        kontekst=kontekst,
        id_wpisu=id_wpisu,
        nr_ksef=nr_ksef,
        kraj=kraj,
        identyfikator=identyfikator,
        bez_kontrahenta=bez_kontrahenta,
    )


def zaliczka_ryczalt_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    miesiac: str,
    kontekst: Kontekst,
) -> uslugi_ryczalt.ZaliczkaRyczaltu:
    """Zaliczka ryczałtu za miesiąc z ewidencji (art. 21 ust. 1 i art. 11 ust. 1a). Okno, strona
    i CLI `ryczalt zaliczka` wołają tę samą usługę."""
    return uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac=miesiac)


def zaliczka_kwartalna_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kwartal: int,
    kurs_euro: str | None,
    kontekst: Kontekst,
) -> uslugi_ryczalt.ZaliczkaKwartalnaRyczaltu:
    """Zaliczka ryczałtu za kwartał (art. 21 ust. 1a i 1b). Okno, strona i CLI `ryczalt zaliczka-kwartalna`
    wołają tę samą usługę. Kurs euro podaje człowiek tekstem, z przecinkiem albo kropką, bo
    sprawdzenie limitu 200 000 euro wymaga kursu NBP, a program go nie pobiera sam."""
    return uslugi_ryczalt.zaliczka_kwartalna_z_tekstu(
        cfg, conn, rok=rok, kwartal=kwartal, kurs_euro=kurs_euro
    )


def skladka_zdrowotna_ryczalt_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    miesiac: str,
    kontekst: Kontekst,
) -> uslugi_ryczalt.SkladkaZdrowotnaRyczaltu:
    """Składka zdrowotna ryczałtu za miesiąc (art. 81 ust. 2f). Ta sama usługa co CLI `ryczalt zdrowotna`."""
    return uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac=miesiac)


def rozliczenie_zdrowotnej_ryczalt_roku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiace: int,
    kontekst: Kontekst,
) -> uslugi_ryczalt.RozliczenieZdrowotnejRyczaltu:
    """Roczna składka zdrowotna ryczałtu i dopłata (art. 81 ust. 2e i 2g). Ta sama usługa co CLI
    `ryczalt zdrowotna-roczna`."""
    return uslugi_ryczalt.rozliczenie_zdrowotnej_roku(conn, rok=rok, miesiace=miesiace)


def pit28_ryczalt_roku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kontekst: Kontekst,
) -> uslugi_ryczalt.Pit28Ryczaltu:
    """Dane do PIT-28 za rok z ewidencji ryczałtu. Ta sama usługa co CLI `ryczalt pit28`."""
    return uslugi_ryczalt.pit28_roczny(conn, rok=rok, data_zakonczenia=cfg.data_zakonczenia)


def zeznanie_pit28_ryczalt_xml(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kontekst: Kontekst,
) -> uslugi_ryczalt.ZeznaniePit28Xml:
    """Zeznanie PIT-28(28) w XML za rok do `dane/eksport`. Ta sama usługa co CLI `ryczalt pit28 --xml`."""
    return uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=rok, dzis=date.today())


def zapisz_jpk_ewp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    od: date,
    do: date,
    pierwsze_zlozenie: bool = False,
    korekta: bool = False,
    kontekst: Kontekst,
) -> uslugi_ryczalt.WynikJpkEwp:
    """JPK_EWP(4) za okres [od, do]: generuje, waliduje wobec schematu MF i
    zapisuje plik w katalogu bieżących plików. `pierwsze_zlozenie` daje
    CelZlozenia 1 i działa tylko dla pełnego, zakończonego roku z obowiązkiem.
    `korekta` daje CelZlozenia 2 i wymaga wcześniej zapisanego pierwszego pliku za ten rok.
    Okno, strona i CLI `ryczalt jpk-ewp` wołają tę samą usługę."""
    return uslugi_ryczalt.zapisz_jpk_ewp(
        cfg,
        conn,
        kontekst=kontekst,
        od=od,
        do=do,
        data_wytworzenia=datetime.now(UTC),
        dzisiaj=date.today(),
        pierwsze_zlozenie=pierwsze_zlozenie,
        korekta=korekta,
    )


# --- Kalendarz iCalendar terminów ---


def zapisz_kalendarz(
    cfg: Konfiguracja, conn: sqlite3.Connection, od_tekst: str, do_tekst: str, *, kontekst: Kontekst
) -> uslugi_kalendarz.KalendarzIcs:
    """Plik iCalendar (.ics) z terminami podmiotu od `od_tekst` do `do_tekst`
    ('RRR-MM-DD') dla okna i strony: ta sama funkcja co CLI `rozliczenie
    kalendarz`. Zapisuje plik w `20_BIEZACE/<rok>/kalendarz/` z terminami
    ze Skrzynki pracy (jedno źródło z Pulpitem), kolejny eksport tego
    samego okresu go nadpisuje, i niczego nie wysyła. Odmowa
    (`ValueError`: zły format daty albo `od` po `do`) wychodzi wyjątkiem
    z komunikatem pod odbiorcę, bez pliku. Operacja lokalna, bez kolejki;
    koperta `kontekst` idzie do usługi, bo eksport zostawia wpis
    `kalendarz_zapisany` w dzienniku zdarzeń."""
    return uslugi_kalendarz.zapisz_kalendarz(
        cfg, conn, od_tekst, do_tekst, kontekst=kontekst
    )


# --- Kalendarz publikacji: potwierdzenie przeglądu (zapis) ---


def potwierdz_monitoring(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    identyfikator: str,
    *,
    kontekst: Kontekst,
) -> int:
    """Potwierdzenie przeglądu pozycji kalendarza publikacji z okna i ze strony
    skrzynki. Ślad zostaje w `monitoring_potwierdzenia` i w dzienniku zdarzeń.

    CLI (`monitoring potwierdz`) woła tę samą usługę wprost, jak `rozliczenie
    kalendarz` woła `uslugi.kalendarz`; parytet pilnuje `test_parytet_cli.py`.

    `cfg` idzie do usługi, która rozstrzyga tor księgowy (spółka kalendarza
    nie ma); wątek bazy podaje `cfg, conn` jako dwa pierwsze argumenty
    (`gui/watek_bazy.py`)."""
    return uslugi_monitoring.potwierdz(conn, identyfikator, cfg=cfg, kontekst=kontekst)


# ---------------------------------------------------------------------
# e-Sprawozdanie w XML: teksty roku i eksport. Dotyczą wybranego okresu
# obrotowego (bez wyboru ostatniego), tak jak reszta sprawozdania; okno i strona wołają je zamiast
# CLI `ksiegi sprawozdanie xml` i `ksiegi sprawozdanie tekst`.
# ---------------------------------------------------------------------


def _rok_sprawozdania_xml(okres: OkresObrotowy) -> int:
    """Rok, za który usługa sprawozdania XML i tekstów szuka okresu: ten, który kończy się 31 grudnia.
    Okres kończący się innego dnia usługa nie obsługuje i nie przypisuje go do roku kalendarzowego, bo wtedy
    sprawozdanie powstałoby za inny okres niż wybrany (np. za drugą połowę roku)."""
    if okres.data_do.month != 12 or okres.data_do.day != 31:
        raise KsiegiError(
            f"Okres „{okres.nazwa}” kończy się {okres.data_do.isoformat()}. e-Sprawozdanie XML i teksty program "
            "przygotowuje tylko za okres kończący się 31 grudnia. Wybierz taki okres w polu okresu obrotowego.",
            kod="ksiegi.okres_nie_kalendarzowy",
        )
    return okres.data_do.year


def zapisz_teksty_sprawozdania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    uproszczenia: str,
    kontynuacja: str,
    zagrozenie: str,
    zagrozenie_opis: str,
    informacja_dodatkowa: str,
    okres_id: int | None,
) -> None:
    okres = _okres_jawny(conn, okres_id)
    uslugi_ksiegi.zapisz_teksty_sprawozdania(
        conn,
        kontekst=kontekst,
        rok=_rok_sprawozdania_xml(okres),
        uproszczenia=uproszczenia,
        kontynuacja=kontynuacja,
        zagrozenie=zagrozenie,
        zagrozenie_opis=zagrozenie_opis,
        informacja_dodatkowa=informacja_dodatkowa,
    )


@dataclass(frozen=True)
class WynikXmlSprawozdania:
    """Zapisany plik e-Sprawozdania i polecenie, którym odnotuje się jego złożenie."""

    sciezka: Path
    wskazowka_zlozenia: str


def eksportuj_sprawozdanie_xml(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int | None, kurs_eur: str = ""
) -> WynikXmlSprawozdania:
    """Ten sam zapis, co CLI `ksiegi sprawozdanie xml --rok`, dla roku wybranego okresu.
    Kurs wpisany w polu okna albo strony to tekst, parsuje go usługa."""
    okres = _okres_jawny(conn, okres_id)
    kurs = None if not kurs_eur.strip() else liczba_dziesietna(kurs_eur, "kurs EUR")
    wynik = uslugi_ksiegi.sprawozdanie_xml(
        cfg, conn, rok=_rok_sprawozdania_xml(okres), kurs_eur=kurs, kontekst=kontekst
    )
    return WynikXmlSprawozdania(
        sciezka=wynik.sciezka,
        wskazowka_zlozenia=uslugi_ksiegi.wskazowka_zlozenia(wynik, cfg.spolka_krs),
    )


# ---------------------------------------------------------------------
# Zwolnienie SME (art. 113b ustawy o VAT): numer EX, państwa, kurs euro, informacja kwartalna.
# CLI, okno i strona wołają te same funkcje.
# ---------------------------------------------------------------------


def pobierz_zwolnienie_sme(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> uslugi_sme.Zwolnienie | None:
    """Wpisany numer EX i państwa SME, albo `None`. Czysty odczyt."""
    return uslugi_sme.zwolnienie(conn)


def pobierz_stan_sme(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kontekst: Kontekst
) -> uslugi_sme.StanRoku:
    """Stan SME roku: numer EX, kurs EBC z źródłem, obrót UE wobec limitu. Czysty odczyt dla okna i strony."""
    return uslugi_sme.stan_roku(conn, rok)


def _data_sme(tekst: str, pole: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” musi mieć postać RRRR-MM-DD.", kod="sme.data"
        ) from None


def zapisz_zwolnienie_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    numer_ex: str,
    panstwa_tekst: str,
    od_tekst: str,
    kontekst: Kontekst,
    uprzednie_tekst: str = "",
) -> uslugi_sme.Zwolnienie:
    """Zapisuje numer EX, państwa (kody po przecinku), dzień obowiązywania (art. 113b ust. 4 pkt 1) i dzień uprzedniego
    powiadomienia (ust. 16), jeśli podany. Okno, strona i CLI przekazują napisy; dzieli je i czyta ten adapter. Zwraca
    zapisany wpis, już znormalizowany."""
    return uslugi_sme.zapisz_zwolnienie(
        conn,
        numer_ex=numer_ex,
        panstwa=[kod for kod in panstwa_tekst.split(",") if kod.strip()],
        od=_data_sme(od_tekst, "od"),
        uprzednie_powiadomienie=None if not uprzednie_tekst.strip() else _data_sme(uprzednie_tekst, "uprzednie powiadomienie"),
        kontekst=kontekst,
    )


def ustaw_uprzednie_powiadomienie_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    data_tekst: str,
    kontekst: Kontekst,
) -> uslugi_sme.Zwolnienie:
    """Zapisuje dzień uprzedniego powiadomienia (art. 113b ust. 16) w bieżącym numerze EX. Dla starego profilu bez daty."""
    return uslugi_sme.ustaw_uprzednie_powiadomienie(
        conn, data=_data_sme(data_tekst, "uprzednie powiadomienie"), kontekst=kontekst
    )


def dezaktywuj_numer_ex_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    dzien_tekst: str,
    podstawa: str,
    kontekst: Kontekst,
) -> uslugi_sme.Zwolnienie:
    """Dezaktywacja numeru EX z dniem postanowienia naczelnika (art. 113b ust. 12). Okno, strona i CLI przekazują napisy."""
    return uslugi_sme.dezaktywuj_numer_ex(
        conn,
        dzien=_data_sme(dzien_tekst, "dzień postanowienia"),
        podstawa=podstawa,
        kontekst=kontekst,
    )


def rezygnuj_zwolnienie_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    panstwa_tekst: str,
    zlozono_tekst: str,
    kontekst: Kontekst,
) -> uslugi_sme.Zwolnienie:
    """Rezygnacja ze zwolnienia w państwach (kody po przecinku), zgłoszona dnia `zlozono_tekst` (art. 113b ust. 7 pkt 2
    i ust. 10). Dzień skuteczności liczy usługa z daty zgłoszenia. Okno, strona i CLI przekazują napisy."""
    return uslugi_sme.rezygnuj_zwolnienie(
        conn,
        panstwa=[kod for kod in panstwa_tekst.split(",") if kod.strip()],
        zlozono=_data_sme(zlozono_tekst, "zlozono"),
        kontekst=kontekst,
    )


def zapisz_kurs_euro_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    dzien_kursu_tekst: str,
    kurs_tekst: str,
    zrodlo: str,
    kontekst: Kontekst,
) -> None:
    """Zapisuje kurs euro EBC roku `rok`, którym przelicza się złotówki na euro przy limicie SME.
    Kurs i dzień przychodzą napisami z formularza (jak w `ustal_polityke_rachunkowosci`)."""
    uslugi_sme.zapisz_kurs_euro(
        conn,
        rok=rok,
        dzien_kursu=_data_sme(dzien_kursu_tekst, "dzień kursu"),
        kurs=uslugi_sme.kurs_z_tekstu(kurs_tekst),
        zrodlo=zrodlo,
        kontekst=kontekst,
    )


def zapisz_kurs_waluty_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    waluta: str,
    dzien_kursu_tekst: str,
    kurs_tekst: str,
    zrodlo: str,
    kontekst: Kontekst,
) -> None:
    """Zapisuje kurs EBC waluty innej niż PLN i EUR roku `rok` (art. 113a ust. 8 w zw. z art. 113b ust. 21).
    Bez niego faktury w tej walucie nie wchodzą do obrotu SME. CLI, okno i strona przekazują napisy."""
    uslugi_sme.zapisz_kurs_ebc(
        conn,
        rok=rok,
        waluta=waluta,
        dzien_kursu=_data_sme(dzien_kursu_tekst, "dzień kursu"),
        kurs=uslugi_sme.kurs_z_tekstu(kurs_tekst),
        zrodlo=zrodlo,
        kontekst=kontekst,
    )


def popraw_kurs_euro_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    dzien_kursu_tekst: str,
    kurs_tekst: str,
    zrodlo: str,
    powod: str,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    """Koryguje błędnie wpisany kurs euro EBC roku `rok` z podanym powodem (trafia do dziennika). Zwraca numery
    sprzedaży w złotych tego roku, które mogły dostać numer ze zwolnieniem przy starym kursie: CLI, okno i strona
    ostrzegają o nich tak samo jak przy kursie waluty."""
    return uslugi_sme.popraw_kurs_euro(
        conn,
        rok=rok,
        dzien_kursu=_data_sme(dzien_kursu_tekst, "dzień kursu"),
        kurs=uslugi_sme.kurs_z_tekstu(kurs_tekst),
        zrodlo=zrodlo,
        powod=powod,
        kontekst=kontekst,
    )


def popraw_kurs_waluty_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    waluta: str,
    dzien_kursu_tekst: str,
    kurs_tekst: str,
    zrodlo: str,
    powod: str,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    """Koryguje błędnie wpisany kurs EBC waluty roku `rok` z podanym powodem (trafia do dziennika). Zwraca numery
    faktur tej waluty z roku, które mogły dostać numer ze zwolnieniem przy starym kursie: CLI ostrzega o nich."""
    return uslugi_sme.popraw_kurs_ebc(
        conn,
        rok=rok,
        waluta=waluta,
        dzien_kursu=_data_sme(dzien_kursu_tekst, "dzień kursu"),
        kurs=uslugi_sme.kurs_z_tekstu(kurs_tekst),
        zrodlo=zrodlo,
        powod=powod,
        kontekst=kontekst,
    )


def wydruk_informacji_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kwartal: int,
    kontekst: Kontekst,
) -> str:
    """Zapisuje do katalogu eksportu treść informacji kwartalnej SME (art. 113b ust. 15) i zwraca
    jej ścieżkę jako napis (wynik idzie przez wykonawcę zdalnego). Składa ją człowiek przez
    e-Urząd Skarbowy (ust. 18), program tylko przygotowuje."""
    return str(uslugi_sme.zapisz_wydruk_informacji(cfg, conn, rok=rok, kwartal=kwartal))


def zapisz_zlozenie_informacji_sme(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kwartal: int,
    data_tekst: str,
    kontekst: Kontekst,
) -> None:
    """Odnotowuje złożenie informacji kwartalnej SME (rok, kwartał i dzień złożenia RRRR-MM-DD). Okno, strona
    i CLI wołają tę funkcję; po zapisie pozycja kwartału znika ze Skrzynki."""
    uslugi_sme.zapisz_zlozenie_informacji(
        conn,
        rok=rok,
        kwartal=kwartal,
        data_zlozenia=_data_sme(data_tekst, "data złożenia"),
        kontekst=kontekst,
    )


def wystaw_fakture_rr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rolnik_id: int,
    data_nabycia: date,
    data_wystawienia: date,
    produkt: str,
    klasa_jakosc: str,
    jednostka: str,
    ilosc: str,
    cena: str,
    zwiazane_z_dostawa: bool | None,
    dostawa_ciagla: bool | None,
    kontekst: Kontekst,
) -> uslugi_vat_rr.WynikRR:
    """Faktura VAT RR (art. 116 ustawy o VAT): wystawienie poza KSeF i koszt netto w KPiR z dnia wystawienia.
    `ilosc` i `cena` to tekst z formularza, usługa go parsuje."""
    return uslugi_vat_rr.wystaw_fakture(
        cfg,
        conn,
        kontekst=kontekst,
        rolnik_id=rolnik_id,
        data_nabycia=data_nabycia,
        data_wystawienia=data_wystawienia,
        produkt=produkt,
        klasa_jakosc=klasa_jakosc,
        jednostka=jednostka,
        ilosc=ilosc,
        cena=cena,
        zwiazane_z_dostawa=zwiazane_z_dostawa,
        dostawa_ciagla=dostawa_ciagla,
    )


def zaplac_fakture_rr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_rr_id: int,
    data_zaplaty: date,
    forma: str,
    rachunek: str | None,
    tytul_przelewu: str | None,
    dokument_zaplaty: str | None = None,
    kontekst: Kontekst,
) -> uslugi_vat_rr.WynikZaplatyRR:
    """Zapłata faktury RR: rejestr VAT zakupu i, gdy zwrot nie wchodzi do odliczenia, zwrot w KPiR.
    `tytul_przelewu` niesie numer i datę faktury (art. 116 ust. 6 pkt 3); bez niego zapłata idzie bez odliczenia.
    `dokument_zaplaty` to identyfikator dokumentu zapłaty, który drukuje się na fakturze (drugi wariant pkt 3)."""
    return uslugi_vat_rr.zaplac_fakture(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_rr_id=faktura_rr_id,
        data_zaplaty=data_zaplaty,
        forma=forma,
        rachunek=rachunek,
        tytul_przelewu=tytul_przelewu,
        dokument_zaplaty=dokument_zaplaty,
    )


def cofnij_zaplate_rr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, faktura_rr_id: int
) -> uslugi_vat_rr.WynikCofnieciaZaplatyRR:
    """Cofnięcie błędnie zapisanej zapłaty faktury VAT RR: ta sama usługa co `rr cofnij-zaplate`, okno i strona."""
    return uslugi_vat_rr.cofnij_zaplate(cfg, conn, kontekst=kontekst, faktura_rr_id=faktura_rr_id)


def skoryguj_fakture_rr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_rr_id: int,
    data_wystawienia_korekty: date,
    ilosc: str,
    cena: str,
    oczywista_omylka: bool | None,
    przyczyna: str | None = None,
) -> uslugi_vat_rr.WynikKorektyRR:
    """Faktura VAT RR KOREKTA do faktury pierwotnej: ta sama usługa co `rr korekta`, okno i strona."""
    return uslugi_vat_rr.skoryguj_fakture(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_rr_id=faktura_rr_id,
        data_wystawienia_korekty=data_wystawienia_korekty,
        ilosc=ilosc,
        cena=cena,
        oczywista_omylka=oczywista_omylka,
        przyczyna=przyczyna,
    )


def rozlicz_korekte_rr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    korekta_id: int,
    data_przeplywu: date,
    rachunek: str | None,
    tytul_przelewu: str | None,
    dokument_zaplaty: str | None,
    dokument_ma_numer_korekty: bool,
) -> uslugi_vat_rr.WynikRozliczeniaKorektyRR:
    """Zwrot albo dopłata różnicy zwrotu z korekty faktury zapłaconej z odliczeniem: ta sama usługa co
    `rr rozlicz-korekte`, okno i strona."""
    return uslugi_vat_rr.rozlicz_korekte(
        cfg,
        conn,
        kontekst=kontekst,
        dokument_ma_numer_korekty=dokument_ma_numer_korekty,
        korekta_id=korekta_id,
        data_przeplywu=data_przeplywu,
        rachunek=rachunek,
        tytul_przelewu=tytul_przelewu,
        dokument_zaplaty=dokument_zaplaty,
    )


def dodaj_rolnika_rr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    adres: str,
    pesel: str | None,
    nip: str | None,
    rachunek: str | None,
    data_oswiadczenia: date,
    wskazany_w_ksef: bool,
) -> int:
    """Rolnik ryczałtowy do faktur VAT RR. Wymaga PESEL albo NIP. `cfg` jest tu dla spójności
    sygnatury z pozostałymi adapterami RR; zapis go nie czyta."""
    del cfg
    return uslugi_vat_rr.dodaj_rolnika(
        conn,
        kontekst=kontekst,
        nazwa=nazwa,
        adres=adres,
        pesel=pesel,
        nip=nip,
        rachunek=rachunek,
        data_oswiadczenia=data_oswiadczenia,
        wskazany_w_ksef=wskazany_w_ksef,
    )


def lista_faktur_rr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int | None = None
) -> list[uslugi_vat_rr.WierszRR]:
    """Faktury VAT RR do tabeli w oknie i na stronie, najnowsze pierwsze. Odczyt, ta sama usługa co CLI `rr lista`."""
    del cfg, kontekst
    return uslugi_vat_rr.lista(conn, rok)


def zmien_rolnika_rr(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rolnik_id: int,
    adres: str,
    rachunek: str | None,
    wskazany_w_ksef: bool,
    kontekst: Kontekst,
) -> None:
    """Zmiana adresu, rachunku i flagi wskazania nabywcy w KSeF rolnika (art. 116 ust. 3i). Ta sama usługa co CLI i strona."""
    del cfg
    uslugi_vat_rr.zmien_rolnika(
        conn,
        kontekst=kontekst,
        rolnik_id=rolnik_id,
        adres=adres,
        rachunek=rachunek,
        wskazany_w_ksef=wskazany_w_ksef,
    )


def lista_rolnikow_rr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> list[uslugi_vat_rr.WierszRolnika]:
    """Rolnicy ryczałtowi do wyboru przy fakturze VAT RR w oknie i na stronie. Odczyt."""
    del cfg, kontekst
    return uslugi_vat_rr.lista_rolnikow(conn)


def pdf_faktury_rr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, faktura_rr_id: int
) -> Path:
    """Wydruk faktury VAT RR do `20_BIEZACE/<rok>/vat-rr/`. Ta sama usługa co CLI `rr pdf`."""
    del kontekst
    return uslugi_vat_rr.pdf(cfg, conn, faktura_rr_id=faktura_rr_id)


def zapisz_pelnomocnictwo(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    pelnomocnik: str,
    zakres: str,
    data_od: str,
    data_do: str | None = None,
    numer_crpo: str | None = None,
) -> int:
    """„+ Pełnomocnictwo” (ekran korespondencji z urzędem, strona, CLI `ordynacja pelnomocnictwo dodaj`):
    ta sama funkcja co `uslugi.ordynacja.zapisz_pelnomocnictwo`. Zwraca id wpisu."""
    return uslugi_ordynacja.zapisz_pelnomocnictwo(
        conn,
        kontekst,
        rodzaj=rodzaj,
        pelnomocnik=pelnomocnik,
        zakres=zakres,
        data_od=data_od,
        data_do=data_do,
        numer_crpo=numer_crpo,
    )


def odwolaj_pelnomocnictwo(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, data_odwolania: str
) -> None:
    """„Odwołaj pełnomocnictwo” (ekran, strona, CLI `ordynacja pelnomocnictwo odwolaj`)."""
    uslugi_ordynacja.odwolaj_pelnomocnictwo(conn, kontekst, wpis_id=wpis_id, data_odwolania=data_odwolania)


def lista_pelnomocnictw(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[podatki_ordynacja.Pelnomocnictwo, ...]:
    """Rejestr pełnomocnictw (ekran, strona i CLI): czysty odczyt."""
    return tuple(podatki_ordynacja.lista_pelnomocnictw(conn))


def zapisz_interpretacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    znak: str,
    zakres: str,
    data_zlozenia: str,
    dni_wylaczone: int = 0,
) -> int:
    """„+ Wniosek o interpretację” (ekran, strona, CLI `ordynacja interpretacja dodaj`): ta sama funkcja
    co `uslugi.ordynacja.zapisz_interpretacje`. Zwraca id wpisu."""
    return uslugi_ordynacja.zapisz_interpretacje(
        conn,
        kontekst,
        znak=znak,
        zakres=zakres,
        data_zlozenia=data_zlozenia,
        dni_wylaczone=dni_wylaczone,
    )


def zapisz_doreczenie_interpretacji(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, data_doreczenia: str
) -> None:
    """„Wpisz doręczenie interpretacji” (ekran, strona, CLI `ordynacja interpretacja doreczenie`)."""
    uslugi_ordynacja.zapisz_doreczenie_interpretacji(
        conn, kontekst, wpis_id=wpis_id, data_doreczenia=data_doreczenia
    )


def zapisz_zmiane_interpretacji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
    data_zmiany: str,
    rozliczenie: str,
) -> None:
    """„Wpisz zmianę interpretacji” (ekran, strona, CLI `ordynacja interpretacja zmiana`): od tej daty
    liczy się ochrona z art. 14k-14m Ordynacji."""
    uslugi_ordynacja.zapisz_zmiane_interpretacji(
        conn, kontekst, wpis_id=wpis_id, data_zmiany=data_zmiany, rozliczenie=rozliczenie,
        ksiegi_handlowe=uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg),
    )


def zmien_dni_wylaczone(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, dni_wylaczone: int
) -> None:
    """„Dni wyłączone z art. 139 § 4” (ekran, strona, CLI `ordynacja interpretacja dni`): ta sama funkcja co
    `uslugi.ordynacja.zmien_dni_wylaczone`."""
    uslugi_ordynacja.zmien_dni_wylaczone(conn, kontekst, wpis_id=wpis_id, dni_wylaczone=dni_wylaczone)


def zapisz_wydanie_interpretacji(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, data_wydania: str
) -> None:
    """„Wpisz wydanie interpretacji” (ekran, strona, CLI `ordynacja interpretacja wydanie`)."""
    uslugi_ordynacja.zapisz_wydanie_interpretacji(conn, kontekst, wpis_id=wpis_id, data_wydania=data_wydania)


def zamknij_wniosek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
    zamkniecie: str,
    data_zamkniecia: str,
) -> None:
    """„Zamknij wniosek” (ekran, strona, CLI `ordynacja interpretacja zamknij`): ta sama funkcja co
    `uslugi.ordynacja.zamknij_wniosek`."""
    uslugi_ordynacja.zamknij_wniosek(
        conn, kontekst, wpis_id=wpis_id, zamkniecie=zamkniecie, data_zamkniecia=data_zamkniecia
    )


def lista_interpretacji(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[podatki_ordynacja.Interpretacja, ...]:
    """Rejestr interpretacji indywidualnych (ekran, strona i CLI): czysty odczyt."""
    return tuple(
        podatki_ordynacja.lista_interpretacji(conn, uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg))
    )


def zapisz_pismo_organu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    kierunek: str,
    organ: str,
    znak: str,
    sposob: str,
    data_zdarzenia: str,
    data_odebrania: str | None = None,
    dowod_otrzymania: str | None = None,
    termin_rodzaj: str | None = None,
    termin_liczba: int | None = None,
    odpowiedz_na: int | None = None,
) -> int:
    """„+ Pismo” (ekran, strona, CLI `ordynacja pismo dodaj|odpowiedz`): ta sama funkcja co
    `uslugi.ordynacja.zapisz_pismo_organu`. Zwraca id pisma."""
    return uslugi_ordynacja.zapisz_pismo_organu(
        conn,
        kontekst,
        kierunek=kierunek,
        organ=organ,
        znak=znak,
        sposob=sposob,
        data_zdarzenia=data_zdarzenia,
        data_odebrania=data_odebrania,
        dowod_otrzymania=dowod_otrzymania,
        termin_rodzaj=termin_rodzaj,
        termin_liczba=termin_liczba,
        odpowiedz_na=odpowiedz_na,
    )


def zapisz_odbior_pisma(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, data_odebrania: str
) -> None:
    """„Wpisz odebranie pisma” (ekran, strona, CLI `ordynacja pismo odbior`)."""
    uslugi_ordynacja.zapisz_odbior_pisma(conn, kontekst, wpis_id=wpis_id, data_odebrania=data_odebrania)


def dopisz_dowod_otrzymania(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, data_dowodu: str
) -> None:
    """„Dopisz dowód otrzymania” (ekran, strona, CLI `ordynacja pismo dowod`): ta sama funkcja co
    `uslugi.ordynacja.dopisz_dowod_otrzymania`."""
    uslugi_ordynacja.dopisz_dowod_otrzymania(conn, kontekst, wpis_id=wpis_id, data_dowodu=data_dowodu)


def uniewaznij_wpis(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rejestr: str,
    wpis_id: int,
    data_uniewaznienia: str,
    powod: str,
) -> None:
    """„Unieważnij wpis” (ekran, strona, CLI `ordynacja <rejestr> uniewaznij`)."""
    uslugi_ordynacja.uniewaznij_wpis(
        conn, kontekst, rejestr=rejestr, wpis_id=wpis_id, data_uniewaznienia=data_uniewaznienia, powod=powod
    )


def zalatw_pismo(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
    data_zalatwienia: str,
    powod: str,
) -> None:
    """„Oznacz pismo jako załatwione” (ekran, strona, CLI `ordynacja pismo zalatw`)."""
    uslugi_ordynacja.zalatw_pismo(conn, kontekst, wpis_id=wpis_id, data_zalatwienia=data_zalatwienia, powod=powod)


def lista_pism(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[podatki_ordynacja.Pismo, ...]:
    """Rejestr pism od organu i do organu z terminami (ekran, strona i CLI): czysty odczyt."""
    return tuple(podatki_ordynacja.lista_pism(conn))


def zapisz_mdr_schemat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rola: str,
    data_zdarzenia: str,
    podstawa: str | None = None,
    data_otrzymania: str | None = None,
) -> int:
    """„+ Schemat podatkowy (MDR-1)” (ekran, strona, CLI `ordynacja mdr schemat`): ta sama funkcja co
    `uslugi.ordynacja.zapisz_mdr_schemat`. Zwraca id wpisu."""
    return uslugi_ordynacja.zapisz_mdr_schemat(
        conn, kontekst, rola=rola, data_zdarzenia=data_zdarzenia, podstawa=podstawa,
        data_otrzymania=data_otrzymania,
    )


def zapisz_mdr_otrzymano(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, data_otrzymania: str
) -> None:
    """„Wpisz datę otrzymania informacji o obowiązku” (ekran, strona, CLI `ordynacja mdr otrzymano`): dla
    wpisów sprzed migracji 0428, którym program nie zgadnie daty."""
    uslugi_ordynacja.zapisz_mdr_otrzymano(conn, kontekst, wpis_id=wpis_id, data_otrzymania=data_otrzymania)


def zapisz_mdr_stosowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    koniec_okresu: str,
    nsp: str,
    korzysc: str | None = None,
) -> int:
    """„+ Stosowanie schematu (MDR-3)” (ekran, strona, CLI `ordynacja mdr stosowanie`): ta sama funkcja co
    `uslugi.ordynacja.zapisz_mdr_stosowanie`. `koniec_okresu` to koniec roku podatkowego. Zwraca id wpisu."""
    return uslugi_ordynacja.zapisz_mdr_stosowanie(
        conn, kontekst, koniec_okresu=koniec_okresu, nsp=nsp, korzysc=korzysc
    )


def zapisz_przekazanie_mdr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wpis_id: int, data_przekazania: str
) -> None:
    """„Wpisz przekazanie MDR” (ekran, strona, CLI `ordynacja mdr przekaz`)."""
    uslugi_ordynacja.zapisz_przekazanie_mdr(conn, kontekst, wpis_id=wpis_id, data_przekazania=data_przekazania)


def lista_mdr(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[podatki_ordynacja.Mdr, ...]:
    """Rejestr informacji MDR (ekran, strona i CLI): czysty odczyt."""
    return tuple(podatki_ordynacja.lista_mdr(conn))


def zapisz_daty_interpretacji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
    data_wydania: str | None = None,
    data_doreczenia: str | None = None,
) -> None:
    """„Wpisz daty interpretacji” (trasa w F23): ta sama funkcja co `uslugi.ordynacja.zapisz_daty_interpretacji`."""
    del cfg
    uslugi_ordynacja.zapisz_daty_interpretacji(
        conn, kontekst, wpis_id=wpis_id, data_wydania=data_wydania, data_doreczenia=data_doreczenia
    )


def podglad_pisma(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    sposob: str,
    data_zdarzenia: str,
    data_odebrania: str | None = None,
    termin_rodzaj: str | None = None,
    termin_liczba: int | None = None,
) -> uslugi_ordynacja.PodgladPisma:
    """Podgląd pisma od organu przed zapisem: doręczenie i termin, których zapis by użył. Nic nie zapisuje."""
    del cfg, conn, kontekst
    return uslugi_ordynacja.podglad_pisma(
        sposob=sposob,
        data_zdarzenia=data_zdarzenia,
        data_odebrania=data_odebrania,
        termin_rodzaj=termin_rodzaj,
        termin_liczba=termin_liczba,
    )


def organy_z_pism(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> tuple[str, ...]:
    """Podpowiedź organów do pola „organ” pisma: różne organy z rejestru pism, najnowszy pierwszy."""
    del cfg, kontekst
    return uslugi_ordynacja.organy_z_pism(conn)


def podglad_rat(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    kwota: str,
    raty: Sequence[tuple[str, str]],
) -> uslugi_decyzje_organu.PodgladRat:
    """Podgląd rat dokumentu przed zapisem: suma, różnica do kwoty i terminy po przesunięciu. Nic nie zapisuje."""
    del cfg, conn, kontekst
    return uslugi_decyzje_organu.podglad_rat(kwota=kwota, raty=raty)


def pobierz_sprawy_urzedu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> tuple[uslugi_sprawy_urzedu.Sprawa, ...]:
    """Jedna lista spraw urzędu (ekran „Urząd i sprawy”, strona i CLI `sprawy lista`): ta sama funkcja co
    `uslugi.sprawy_urzedu.lista`. `dzisiaj` domyślnie dzień z zegara komputera."""
    del kontekst
    return uslugi_sprawy_urzedu.lista(cfg, conn, dzisiaj or date.today())


def pobierz_sytuacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> uslugi_sytuacje.Wykryte:
    """Sytuacje podmiotu na dzień (`sytuacje lista`, okno, strona): ta sama funkcja co `uslugi.sytuacje.silnik.wykryj`.
    `dzisiaj` domyślnie dzień z zegara komputera. Czysty odczyt."""
    del kontekst
    return uslugi_sytuacje.wykryj(cfg, conn, dzisiaj=dzisiaj or date.today())


def pobierz_karte_sytuacji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kod: str,
    klucz: str,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> uslugi_sytuacje.WidokKarty:
    """Karta jednej sytuacji (`sytuacje pokaz`, okno, strona): ta sama funkcja co `uslugi.sytuacje.silnik.otworz`.
    Czysty odczyt; bez odpowiedzi człowieka nie ma wyjść, które od nich zależą."""
    del kontekst
    return uslugi_sytuacje.otworz(cfg, conn, kod=kod, klucz=klucz, dzisiaj=dzisiaj or date.today())


def katalog_sytuacji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> tuple[podatki_karty_sytuacji.WpisIndeksu, ...]:
    """Karty pasujące do formy i VAT podmiotu na dzień (okno, strona): ta sama funkcja co `silnik.katalog`. Czysty odczyt."""
    del kontekst
    return uslugi_sytuacje.katalog(cfg, conn, dzisiaj=dzisiaj or date.today())


def zapisz_odpowiedz_sytuacji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    karta: str,
    klucz: str,
    fakt: str,
    wartosc: str,
    dzisiaj: date | None = None,
) -> int:
    """Zapisuje odpowiedź człowieka na pytanie karty sytuacji (`sytuacje odpowiedz`, okno i strona przez łącze).
    Ta sama usługa co `uslugi.sytuacje.zapis.odpowiedz`. `dzisiaj` domyślnie dzień z zegara komputera."""
    return uslugi_sytuacje_zapis.odpowiedz(
        cfg,
        conn,
        kontekst=kontekst,
        karta=karta,
        klucz=klucz,
        fakt=fakt,
        wartosc=wartosc,
        dzisiaj=dzisiaj or date.today(),
    )


def zapisz_decyzje_sytuacji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    karta: str,
    klucz: str,
    kod_stanu: str,
    rodzaj: str,
    wyjscie: str | None,
    uzasadnienie: str,
    przypomnij_od: str | None,
    pokazane: str = "",
    dzisiaj: date | None = None,
) -> int:
    """Zapisuje decyzję człowieka w sprawie sytuacji (`sytuacje wybierz|odloz|nie-dotyczy|zakoncz`, okno i strona).
    Ta sama usługa co `uslugi.sytuacje.zapis.zdecyduj`. `dzisiaj` domyślnie dzień z zegara komputera."""
    return uslugi_sytuacje_zapis.zdecyduj(
        cfg,
        conn,
        kontekst=kontekst,
        karta=karta,
        klucz=klucz,
        kod_stanu=kod_stanu,
        rodzaj=rodzaj,
        wyjscie=wyjscie,
        uzasadnienie=uzasadnienie,
        przypomnij_od=przypomnij_od,
        dzisiaj=dzisiaj or date.today(),
        pokazane=pokazane,
    )
