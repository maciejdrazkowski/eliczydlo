"""Usługa modułu rdzen: założenie firmy, aktualizacja bazy, kopie ksiąg i kopia bazy do pobrania."""

from __future__ import annotations

import errno
import hashlib
import logging
import shutil
import sqlite3
import tempfile
import tomllib
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import assert_never

from eliczydlo.moduly.rdzen.baza import (
    ostatnia_kopia,
    wpis_kopii,
    wstaw_podmiot,
    zapisz_wpis_kopii_w_transakcji,
)
from eliczydlo.moduly.rdzen.baza_wysylki import nip_podmiotu, zrzut_udany
from eliczydlo.moduly.rdzen.dane import (
    NAZWY_OPODATKOWANIA,
    AktualizujBaze,
    OpodatkowanieNowejFirmy,
    StatusCit,
    ZaliczkiCit,
    RodzajKopii,
    UstawMotyw,
    UstawSkroty,
    WpisKopii,
    WyslijKopie,
    WynikAktualizacji,
    WynikMotywu,
    WynikSkrotow,
    WynikWysylkiKopii,
    ZalozFirme,
    ZalozonaFirma,
    ZrobKopie,
)
from eliczydlo.moduly.rdzen import (
    przepisy,
    usluga_kody,
    usluga_kontrahent,
    usluga_firma,
    usluga_kurs,
    usluga_profile,
    usluga_zmiany_firmy,
    usluga_osoby,
    usluga_qr,
    usluga_udzialy_podatek,
    usluga_o_programie,
    usluga_wersja,
    usluga_wplata_podatku,
    usluga_wycena,
    usluga_wystapienie,
    usluga_zamkniecie,
    usluga_zapisy,
    usluga_zlozenia,
)
from eliczydlo.moduly.rdzen.usluga_wplata_podatku import zapisz_wplate_podatku as zapisz_wplate_podatku
from eliczydlo.moduly.rdzen import usluga_rejestr
from eliczydlo.moduly.rdzen.usluga_rejestr import (
    aktualizacja_regon as aktualizacja_regon,
    dane_uzupelniajace as dane_uzupelniajace,
    zlozono_rejestr as zlozono_rejestr,
    zobowiazania_rejestru as zobowiazania_rejestru,
)
from eliczydlo.moduly.rdzen import usluga_dzialalnosc, usluga_koniec, usluga_niewyplacalnosc, usluga_podatek_lokalny
from eliczydlo.moduly.rdzen import usluga_przeksztalcenie
from eliczydlo.moduly.rdzen.usluga_koniec import (
    koniec_pokaz as koniec_pokaz,
    lista_konca as lista_konca,
    podglad_zakoncz as podglad_zakoncz,
    przywroc as przywroc,
    przywroc_w_transakcji as przywroc_w_transakcji,
    sprawdz_zbycie as sprawdz_zbycie,
    zakoncz as zakoncz,
    zakoncz_w_transakcji as zakoncz_w_transakcji,
    zbycie_po_likwidacji as zbycie_po_likwidacji,
)
from eliczydlo.moduly.rdzen.usluga_przeksztalcenie import (
    cofnij_przeksztalcenie as cofnij_przeksztalcenie,
    podglad_popraw_przeksztalcenie as podglad_popraw_przeksztalcenie,
    podglad_przeksztalc as podglad_przeksztalc,
    popraw_przeksztalcenie as popraw_przeksztalcenie,
    przeksztalc as przeksztalc,
    przeksztalcenie as przeksztalcenie,
    zapisane_przeksztalcenie as zapisane_przeksztalcenie,
    zapisz_pochodzenie as zapisz_pochodzenie,
    pochodzenie as pochodzenie,
)
from eliczydlo.moduly.rdzen.usluga_dzialalnosc import (
    dzien_zaprzestania as dzien_zaprzestania,
    lista_zawieszen as lista_zawieszen,
    okresy_opieki as okresy_opieki,
    podglad_wycofaj_zawieszenie as podglad_wycofaj_zawieszenie,
    podglad_zawies as podglad_zawies,
    wycofaj_zawieszenie as wycofaj_zawieszenie,
    wznow as wznow,
    zawieszenia as zawieszenia,
    zawieszenia_z_odpowiedzia as zawieszenia_z_odpowiedzia,
    zawies as zawies,
)
from eliczydlo.moduly.rdzen.usluga_niewyplacalnosc import (
    sprawdz_niewyplacalnosc as sprawdz_niewyplacalnosc,
    sprawdz_odpowiedzialnosc as sprawdz_odpowiedzialnosc,
    sprawdz_termin_decyzji as sprawdz_termin_decyzji,
    zamknij_ostrzezenie as zamknij_ostrzezenie,
    zapisz_ostrzezenie as zapisz_ostrzezenie,
)
from eliczydlo.moduly.rdzen.usluga_zobowiazania import zobowiazania as zobowiazania
from eliczydlo.moduly.rdzen import usluga_zawiazanie
from eliczydlo.moduly.rdzen.usluga_zawiazanie import (
    cofnij_zdarzenie_spolki as cofnij_zdarzenie_spolki,
    wycofaj_zawiazanie as wycofaj_zawiazanie,
    zapisz_umowe_spolki as zapisz_umowe_spolki,
    zapisz_wpis_krs as zapisz_wpis_krs,
    zapisz_zawiazanie as zapisz_zawiazanie,
    zawiazanie as zawiazanie,
)
from eliczydlo.moduly.rdzen import usluga_kapital, usluga_ksiega_udzialow, usluga_obciazenia, usluga_uchwaly_kapital
from eliczydlo.moduly.rdzen import usluga_zaskarzenie
from eliczydlo.moduly.rdzen import usluga_umowy_zarzadu
from eliczydlo.moduly.rdzen.usluga_umowy_zarzadu import (
    jedyny_wspolnik as jedyny_wspolnik,
    sprawdz_umowe_z_zarzadem as sprawdz_umowe_z_zarzadem,
)
from eliczydlo.moduly.rdzen.usluga_kontrahent import kontrahent as kontrahent
from eliczydlo.moduly.rdzen.usluga_ksiega_udzialow import (
    osoba_udzialowca as osoba_udzialowca,
    udzialowiec_spolka as udzialowiec_spolka,
    udzialy_na_dzien as udzialy_na_dzien,
)
from eliczydlo.moduly.rdzen.usluga_kapital import (
    kapital_zakladowy as kapital_zakladowy,
    sprawdz_wyplate as sprawdz_wyplate,
    umorzone_z_zysku as umorzone_z_zysku,
    umowa_z_wzorca as umowa_z_wzorca,
)
from eliczydlo.moduly.rdzen.usluga_uchwaly_kapital import wymagaj_uchwaly as wymagaj_uchwaly
from eliczydlo.moduly.rdzen.usluga_kurs import (
    cofnij_kurs as cofnij_kurs,
    cofnij_kurs_nbp as cofnij_kurs_nbp,
    cofnij_kurs_oss as cofnij_kurs_oss,
    kurs_nbp as kurs_nbp,
    kurs_nbp_dnia as kurs_nbp_dnia,
    kurs_oss as kurs_oss,
    kurs_roku as kurs_roku,
    kursy as kursy,
    pobierz_kurs as pobierz_kurs,
    wpisz_kurs as wpisz_kurs,
    zapisz_kurs_oss as zapisz_kurs_oss,
    zapisz_kurs_roku as zapisz_kurs_roku,
)
from eliczydlo.moduly.rdzen.usluga_profile import (
    podglad_zmien_podatek as podglad_zmien_podatek,
    podglad_zmien_profil_vat as podglad_zmien_profil_vat,
    skutek_wstecz as skutek_wstecz,
    zmien_ksiege as zmien_ksiege,
    zmien_podatek as zmien_podatek,
    zmien_profil_pit as zmien_profil_pit,
    zmien_profil_vat as zmien_profil_vat,
)
from eliczydlo.moduly.rdzen.usluga_odtworzenie import KODY_ODMOW as KODY_ODMOW_ODTWORZENIA
from eliczydlo.moduly.rdzen.usluga_pliki import (
    KODY_ODMOW as KODY_ODMOW_PLIKOW,
    ponow_pliki as ponow_pliki,
    sciezka_na_dysku as sciezka_na_dysku,
    sciezka_pliku as sciezka_pliku,
    stan_plikow as stan_plikow,
    zamiany_korzeni as zamiany_korzeni,
)
from eliczydlo.moduly.rdzen.usluga_pliki_okresu import (
    KODY_ODMOW as KODY_ODMOW_PLIKOW_OKRESU,
    pliki_okresu as pliki_okresu,
    pliki_po_id as pliki_po_id,
)
from eliczydlo.moduly.rdzen.usluga_qr import obraz_qr as obraz_qr, tekst_qr as tekst_qr
from eliczydlo.okno_plik import PLIK_OKNA, BladOkna, zapisz_motyw, zapisz_skroty
from eliczydlo.silnik.nip import suma_kontrolna_ok
from eliczydlo.silnik.rejestr_firm import NAZWA_REJESTRU, WpisFirmy, dopisz_firme, sprawdz_nowy_nip, wczytaj_rejestr
from eliczydlo.przeniesienie import gotowosc
from eliczydlo.silnik.baza import migruj, oczekujace_migracje, otworz
from eliczydlo.silnik.baza import wykonanie as wykonania
from eliczydlo.silnik.baza.kopiowanie import skopiuj_baze
from eliczydlo.silnik.baza.kopia import (
    KATALOG_KOPII,
    katalog_kopii_firmy,
    kopie,
    sprawdz_kopie,
    sprzatnij_robocze,
    zrob_kopie,
)
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu
from eliczydlo.silnik.odmowa import INNE_DANE, Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.porty import BladKopii, CelKopii
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import BladTransakcji, transakcja, zajeta
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, NAZWA_ZNACZNIKA, napraw_znacznik, sciezka_nowej, sciezka_starej

_KODY_USLUGI: tuple[str, ...] = (
    "rdzen.karta_podatkowa",
    "rdzen.nazwa_pusta",
    "rdzen.nazwa_zla",
    "rdzen.katalog_niepusty",
    "rdzen.moduly_niegotowe",
    "rdzen.brak_bazy",
    "rdzen.migracja_nieudana",
    "rdzen.kopia_nieudana",
    "baza.zajeta",
    "operacje.inne_dane",
    "rdzen.nip_zly",
    "rdzen.zestaw_nieobslugiwany",
    "rdzen.ksiega_brak",
    "rdzen.cit_status_brak",
    "rdzen.cit_zaliczki_brak",
    "rdzen.cit_kwartalne_pozostaly",
    "rdzen.cit_pole_zbedne",
    "rdzen.skroty_zapis",
    "rdzen.motyw_zapis",
    "rdzen.brak_firmy",
    "operacje.brak_configu",
    "rdzen.wysylka_nieudana",
    "rdzen.cel_zly",
    "rdzen.cel_brak",
    "rdzen.cel_bez_szyfrowania",
    "rdzen.kopia_brak",
)

# Kody odmów modułu rdzen, także z części tematycznych. Spis czyta tylko tę listę.
KODY_ODMOW: tuple[str, ...] = (
    *_KODY_USLUGI,
    *przepisy.KODY_ODMOW,
    *usluga_kody.KODY_ODMOW,
    *usluga_kontrahent.KODY_ODMOW,
    *usluga_kurs.KODY_ODMOW,
    *usluga_osoby.KODY_ODMOW,
    *usluga_qr.KODY_ODMOW,
    *usluga_udzialy_podatek.KODY_ODMOW,
    *usluga_o_programie.KODY_ODMOW,
    *usluga_wersja.KODY_ODMOW,
    *usluga_wplata_podatku.KODY_ODMOW,
    *usluga_rejestr.KODY_ODMOW,
    *usluga_wycena.KODY_ODMOW,
    *usluga_zamkniecie.KODY_ODMOW,
    *usluga_wystapienie.KODY_ODMOW,
    *usluga_firma.KODY_ODMOW,
    *usluga_profile.KODY_ODMOW,
    *usluga_zmiany_firmy.KODY_ODMOW,
    *usluga_zapisy.KODY_ODMOW,
    *usluga_podatek_lokalny.KODY_ODMOW,
    *usluga_dzialalnosc.KODY_ODMOW,
    *usluga_zlozenia.KODY_ODMOW,
    *usluga_przeksztalcenie.KODY_ODMOW,
    *usluga_zawiazanie.KODY_ODMOW,
    *usluga_kapital.KODY_ODMOW,
    *usluga_ksiega_udzialow.KODY_ODMOW,
    *usluga_obciazenia.KODY_ODMOW,
    *usluga_uchwaly_kapital.KODY_ODMOW,
    *usluga_zaskarzenie.KODY_ODMOW,
    *usluga_umowy_zarzadu.KODY_ODMOW,
    *usluga_niewyplacalnosc.KODY_ODMOW,
    *usluga_koniec.KODY_ODMOW,
    *KODY_ODMOW_ODTWORZENIA,
    *KODY_ODMOW_PLIKOW,
    *KODY_ODMOW_PLIKOW_OKRESU,
)

NAZWA_CONFIGU = "config.toml"
NAZWA_STAREJ_BAZY = "eliczydlo.db"
# Program zapisuje w profilach tylko to, co użytkownik wpisał w formularzu, więc tak je opisuje.
ZRODLO_PROFILU = "Wpisane przy zakładaniu firmy."
_CO_DALEJ_KOPII = "Sprawdź wolne miejsce i uprawnienia katalogu kopii, potem spróbuj ponownie."
_LOG = logging.getLogger(__name__)
_TABELA_KOPII = "kopia_zapasowa"
# Wysyłka idzie poza komputer, więc limit czasu jak dawny rclone: zawieszony cel nie blokuje programu.
LIMIT_WYSYLKI_S = 300
# Kopia zostaje, gdy jest z ostatnich 30 dni albo z 10 najnowszych dni z kopiami. Dzięki temu
# długa przerwa w pracy nie kasuje ostatniej historii, a każdy dzień zostaje z najnowszą kopią.
_DNI_ZACHOWANIA = 30
_NAJNOWSZYCH_DNI = 10


def _tekst_configu(nip: str, nazwa: str) -> str:
    """Treść configu nowej firmy. Sekcja `[firma]` jest, bo kopia do odczytu, start strony i backup szukają w niej NIP-u.

    Config zostaje ze starą nazwą bazy: stan firmy rozstrzyga nowy plik leżący obok, więc nazwa z configu nie wskazuje
    nowej bazy wprost. Nazwa idzie w cudzysłowie z ucieczką ukośnika i cudzysłowu. Znaku nowej linii i znaków
    sterujących ucieczka nie zmienia, więc gotowy tekst sprawdza `tomllib`, a nazwa, która nie wraca bez zmian, to odmowa.
    """
    wartosc = nazwa.replace("\\", "\\\\").replace('"', '\\"')
    tresc = (
        "[firma]\n"
        f'nazwa = "{wartosc}"\n'
        f'nip = "{nip}"\n'
        "\n"
        "[sciezki]\n"
        f'baza_danych = "{NAZWA_STAREJ_BAZY}"\n'
        "\n"
        "[backup]\n"
        f'zrzuty_katalog_lokalny = "{KATALOG_KOPII}"\n'
    )
    try:
        odczytana = tomllib.loads(tresc)["firma"]["nazwa"]
    except tomllib.TOMLDecodeError:
        odczytana = None
    if odczytana != nazwa:
        raise Odmowa(
            kod="rdzen.nazwa_zla",
            komunikat="Nazwy firmy nie da się zapisać w configu: ma znak nowej linii albo znak sterujący.",
            co_dalej="Wpisz nazwę firmy w jednym wierszu, bez znaków sterujących.",
            pole="nazwa",
        )
    return tresc


@dataclass(frozen=True, slots=True)
class Kopia:
    """Kopia nie ma pól: bierze całą bazę otwartej firmy."""


def kopia(k: Kontekst, polecenie: Kopia) -> Plik:
    # Kopię robi API kopii SQLite, a nie przepisanie pliku: zapis w toku nie trafia do połowy kopii.
    with tempfile.TemporaryDirectory() as katalog:
        sciezka = Path(katalog) / "kopia.sqlite"
        try:
            skopiuj_baze(k.conn, sciezka)
        except (OSError, sqlite3.Error) as blad:
            if isinstance(blad, sqlite3.Error) and zajeta(blad):
                raise Odmowa(
                    kod="rdzen.kopia_nieudana",
                    komunikat="Kopia nie powstała: baza jest zajęta przez inny proces.",
                    co_dalej=_CO_DALEJ_KOPII,
                ) from blad
            raise Odmowa(
                kod="rdzen.kopia_nieudana",
                komunikat=f"Kopia nie powstała: {_powod_kopii(blad)}.",
                co_dalej=_CO_DALEJ_KOPII,
            ) from blad
        tresc = sciezka.read_bytes()
    # Nazwę niesie NIP, bo strona po pobraniu sprawdza ją z NIP-em swojej firmy (strona/kopia.py)
    return Plik(
        nazwa=f"eliczydlo-kopia-{nip_podmiotu(k.conn)}.sqlite",
        typ_mime="application/vnd.sqlite3",
        tresc=tresc,
    )


# Operacje programu zapisują wiersz wykonania w bazie firmy, żeby powtórka z tym samym id oddała zapisany wynik.
KLUCZ_ZALOZENIA = "rdzen.firma_zaloz"
KLUCZ_AKTUALIZACJI = "rdzen.baza_aktualizuj"


def _slad_zalozenia(
    k: KontekstProgramu | Kontekst, p: ZalozFirme, zalozona: ZalozonaFirma
) -> Callable[[sqlite3.Connection], None] | None:
    # Bez id nie ma polecenia, do którego wiersz mógłby należeć, więc wołanie bez id nie zostawia śladu.
    if k.id_polecenia is None:
        return None
    return partial(
        wykonania.zapisz_program,
        id_polecenia=k.id_polecenia,
        operacja=KLUCZ_ZALOZENIA,
        wejscie=k.wykonawca.wejscie.name,
        osoba=k.wykonawca.osoba,
        dane_json=do_json(p),
        wynik_json=do_json(zalozona),
        teraz=k.zegar.teraz(),
    )


def _wynik_zapisany[T](wiersz: wykonania.Wiersz, typ: type[T]) -> T:
    if wiersz.wynik_json is None:
        raise ValueError(f"Wiersz {wiersz.operacja} zakończony bez wyniku to błąd programu.")
    return z_json(typ, wiersz.wynik_json)


def zapisany_zalozenie(k: KontekstProgramu, p: ZalozFirme) -> ZalozonaFirma | OpisOdmowy | None:
    """Zapisany wynik zakładania o tym samym id. Szuka go w bazach firm z rejestru, zanim sprawdzi NIP.

    Baza, której nie da się otworzyć, jest pomijana, bo uszkodzona firma nie może blokować zakładania nowej.
    Wpis bez czytelnego configu też jest pomijany, bo nie wskazuje żadnej firmy. Zajęta baza odmawia, bo może trzymać
    ten sam id, a jej pominięcie dałoby drugą firmę. Ten sam id z innymi danymi, także z innym NIP, daje odmowę
    `operacje.inne_dane` i nie zakłada drugiej firmy.
    """
    if k.id_polecenia is None:
        return None
    dane_json = do_json(p)
    for wpis in wczytaj_rejestr(k.katalog_danych / NAZWA_REJESTRU):
        try:
            baza = sciezka_nowej(sciezka_starej(wpis.config))
        except (OSError, ValueError):
            continue
        if not baza.is_file():
            continue
        try:
            with closing(otworz(baza, tylko_odczyt=True)) as conn:
                wiersz = wykonania.czytaj(conn, k.id_polecenia)
        except sqlite3.Error as blad:
            if zajeta(blad):
                raise Odmowa(
                    kod="baza.zajeta",
                    komunikat=f"Baza firmy {wpis.nazwa} jest w użyciu, więc nie wiadomo, czy to polecenie już nie założyło firmy. Nic nie zmieniono.",
                    co_dalej="Zamknij program i pozostałe połączenia do tej firmy, a potem ponów zakładanie z tym samym identyfikatorem polecenia.",
                ) from blad
            continue
        except OSError:
            continue
        if wiersz is None:
            continue
        if wiersz.operacja != KLUCZ_ZALOZENIA or wiersz.skrot_danych != wykonania.skrot_zapisu(dane_json):
            return INNE_DANE
        return _wynik_zapisany(wiersz, ZalozonaFirma)
    return None


def firma_zaloz(k: KontekstProgramu | Kontekst, p: ZalozFirme) -> ZalozonaFirma:
    """Zakłada firmę w nowym katalogu: config, baza z migracjami, podmiot, forma i profile.

    Wszystko, co może odmówić, sprawdza się przed utworzeniem katalogu.
    """
    _sprawdz_karte(p)
    nip = _sprawdz_nip(p.nip)
    if not p.nazwa.strip():
        raise Odmowa(
            kod="rdzen.nazwa_pusta",
            komunikat="Firma nie ma nazwy.",
            co_dalej="Wpisz nazwę firmy.",
            pole="nazwa",
        )
    tresc = _tekst_configu(nip, p.nazwa)
    opodatkowanie = _opodatkowanie(p.opodatkowanie)
    ksiega = _ksiega(p.forma, opodatkowanie, p.vat, p.ksiega)
    profil = _profil_cit(opodatkowanie, p)
    katalog = Path(p.katalog)
    if katalog.exists() and (not katalog.is_dir() or any(katalog.iterdir())):
        raise Odmowa(
            kod="rdzen.katalog_niepusty",
            komunikat=f"Katalog {katalog} nie jest pusty.",
            co_dalej="Wskaż pusty katalog albo nowy, który jeszcze nie istnieje.",
            pole="katalog",
        )
    niegotowe = moduly_niegotowe(p)
    if niegotowe:
        raise Odmowa(
            kod="rdzen.moduly_niegotowe",
            komunikat=komunikat_niegotowych(niegotowe),
            co_dalej=CO_DALEJ_NIEGOTOWYCH,
        )

    utworzono_katalog = not katalog.exists()
    zalozona = ZalozonaFirma(nip=nip, config=str(katalog / NAZWA_CONFIGU))
    try:
        katalog.mkdir(parents=True, exist_ok=True)
        _utworz_baze(
            katalog / NAZWA_NOWEJ_BAZY,
            p,
            nip,
            ksiega,
            opodatkowanie,
            k.zegar.teraz(),
            profil,
            _slad_zalozenia(k, p, zalozona),
        )
        # Firma z nowego programu jest w nowych księgach od razu. Bez znacznika zniknięcie nowego pliku
        # wyglądałoby jak brak firmy, a nie jak firma zagubiona.
        napraw_znacznik(katalog / NAZWA_STAREJ_BAZY)
        zapisz_config_firmy(katalog / NAZWA_CONFIGU, tresc)
    except BaseException:
        # Firma nie jest założona, więc nie zostawiamy po sobie połowy katalogu.
        if utworzono_katalog:
            shutil.rmtree(katalog, ignore_errors=True)
        else:
            for nazwa in (NAZWA_NOWEJ_BAZY, NAZWA_CONFIGU, NAZWA_ZNACZNIKA, NAZWA_ZNACZNIKA + ".tmp"):
                (katalog / nazwa).unlink(missing_ok=True)
        raise
    return zalozona


def zaloz_w_rejestrze(k: KontekstProgramu, p: ZalozFirme) -> ZalozonaFirma:
    """Zakłada firmę i dopisuje ją do rejestru firm. Strona i wiersz poleceń idą tą drogą, więc rejestr jest ten sam."""
    rejestr = k.katalog_danych / NAZWA_REJESTRU
    sprawdz_nowy_nip(rejestr, p.nip)
    zalozona = firma_zaloz(k, p)
    dopisz_firme(rejestr, WpisFirmy(id=zalozona.nip, nazwa=p.nazwa, config=Path(zalozona.config).resolve()))
    return zalozona


# Co dalej, gdy program nie prowadzi modułów firmy. Ekran nowej firmy dokłada do tego przycisk.
CO_DALEJ_NIEGOTOWYCH = "Firmę załóż w dotychczasowym programie."


def moduly_niegotowe(p: ZalozFirme) -> tuple[str, ...]:
    """Moduły, których program jeszcze nie prowadzi dla zakładanej firmy. Pusta krotka, gdy wszystkie są gotowe.

    `firma_zaloz` odmawia z tą listą, a ekran nowej firmy pokazuje ją sam, więc oba wyniki są takie same.
    """
    _sprawdz_karte(p)
    opodatkowanie = _opodatkowanie(p.opodatkowanie)
    ksiega = _ksiega(p.forma, opodatkowanie, p.vat, p.ksiega)
    cechy = Cechy(p.forma, ksiega, opodatkowanie, p.vat)
    firma = Firma(
        id=p.nip,
        nazwa=p.nazwa,
        okresy=(OkresCech(okno=Okno(od=p.data_rozpoczecia, do=None), cechy=cechy),),
    )
    return gotowosc.brakujace(firma, frozenset())


def komunikat_niegotowych(moduly: tuple[str, ...]) -> str:
    return f"Nowy program nie prowadzi jeszcze modułów tej firmy: {', '.join(moduly)}."


def _sprawdz_karte(p: ZalozFirme) -> None:
    if p.opodatkowanie is OpodatkowanieNowejFirmy.KARTA:
        raise Odmowa(
            kod="rdzen.karta_podatkowa",
            komunikat="Program nie prowadzi karty podatkowej.",
            co_dalej=(
                "Rozliczaj kartę poza programem. Gdy firma przejdzie na inną formę opodatkowania, "
                "załóż ją z tą formą."
            ),
            pole="opodatkowanie",
        )


def zapisz_config_firmy(config: Path, tresc: str) -> None:
    """Zapisuje config nowej firmy; tekst układa `_tekst_configu`, który już sprawdził, że da się go odczytać."""
    config.write_text(tresc, encoding="utf-8", newline="\n")


def zapisany_aktualizacji(k: KontekstProgramu, p: AktualizujBaze) -> WynikAktualizacji | OpisOdmowy | None:
    """Zapisany wynik aktualizacji o tym samym id. Bez niego powtórka po migracjach dałaby inny wynik."""
    if k.id_polecenia is None:
        return None
    baza = sciezka_nowej(sciezka_starej(_config_firmy(k.config)))
    if not baza.is_file():
        return None
    try:
        with closing(otworz(baza, tylko_odczyt=True)) as conn:
            wiersz = wykonania.czytaj(conn, k.id_polecenia)
    except sqlite3.DatabaseError:
        # Bazy, której nie da się odczytać, nie ocenia ślad. Zostaje zwykła ścieżka, która sama odmówi albo naprawi.
        return None
    if wiersz is None:
        return None
    if wiersz.operacja != KLUCZ_AKTUALIZACJI or wiersz.skrot_danych != wykonania.skrot_zapisu(do_json(p)):
        return INNE_DANE
    return _wynik_zapisany(wiersz, WynikAktualizacji)


def baza_aktualizuj(k: KontekstProgramu | Kontekst, p: AktualizujBaze) -> WynikAktualizacji:
    """Stosuje oczekujące migracje po sprawdzonej kopii. Bez oczekujących nie robi kopii."""
    config = _config_firmy(k.config)
    stara = sciezka_starej(config)
    baza = sciezka_nowej(stara)
    if not baza.exists():
        raise Odmowa(
            kod="rdzen.brak_bazy",
            komunikat=f"Nie ma bazy firmy: {baza}.",
            co_dalej="Załóż firmę albo wskaż config z istniejącą bazą.",
        )
    # Kopia ksiąg idzie do katalogu kopii firmy, z którego czyta odtworzenie i retencja.
    katalog = katalog_kopii_firmy(config)
    conn = otworz(baza)
    try:
        try:
            oczekuje = oczekujace_migracje(conn)
        except sqlite3.Error as blad:
            # Zajęta baza nie daje się sprawdzić, więc odmowa idzie przed kopią i migracją.
            if zajeta(blad):
                raise Odmowa(
                    kod="baza.zajeta",
                    komunikat="Baza firmy jest w użyciu, więc aktualizacja nie sprawdziła migracji. Nic nie zmieniono.",
                    co_dalej="Zamknij program i pozostałe połączenia do tej firmy, a potem ponów aktualizację z tym samym identyfikatorem polecenia.",
                ) from blad
            raise
        if oczekuje:
            kopia_sprzed = _kopia_przed_aktualizacja(conn, katalog, k.zegar)
            try:
                zastosowane = migruj(conn, teraz=k.zegar.teraz())
            except (Odmowa, sqlite3.Error) as blad:
                raise Odmowa(
                    kod="rdzen.migracja_nieudana",
                    komunikat=(
                        f"Aktualizacja bazy się nie udała: {_powod(blad)}. "
                        f"Kopia sprzed aktualizacji: {kopia_sprzed}."
                    ),
                    co_dalej="Zachowaj ten plik, usuń przyczynę i ponów aktualizację.",
                ) from blad
        else:
            zastosowane = ()
        wynik = WynikAktualizacji(migracje=zastosowane)
        if k.id_polecenia is not None:
            wynik = _zapisz_slad_aktualizacji(conn, k, p, wynik)
    finally:
        conn.close()
    return wynik


def _zapisz_slad_aktualizacji(
    conn: sqlite3.Connection, k: KontekstProgramu | Kontekst, p: AktualizujBaze, wynik: WynikAktualizacji
) -> WynikAktualizacji:
    """Zapisuje wynik pod `id_polecenia`, a zwraca ten, który ma być odpowiedzią.

    Wynik zapisuje się także bez migracji, bo późniejsza migracja z tym samym id nie może zmienić odpowiedzi.
    Ten sam id zapisany przez drugi proces oddaje jego wynik. Po udanych migracjach błąd śladu nie zmienia wyniku,
    bo zmiana już nastąpiła. Bez migracji zajęta baza odmawia, a baza tylko do odczytu zostaje bez śladu.
    """
    id_polecenia = k.id_polecenia
    if id_polecenia is None:
        raise ValueError("Zapis śladu aktualizacji bez id_polecenia to błąd programu.")
    try:
        with transakcja(conn):
            wykonania.zapisz_program(
                conn,
                id_polecenia=id_polecenia,
                operacja=KLUCZ_AKTUALIZACJI,
                wejscie=k.wykonawca.wejscie.name,
                osoba=k.wykonawca.osoba,
                dane_json=do_json(p),
                wynik_json=do_json(wynik),
                teraz=k.zegar.teraz(),
            )
    except sqlite3.IntegrityError:
        wiersz = wykonania.czytaj(conn, id_polecenia)
        if wiersz is None:
            raise
        if wiersz.operacja != KLUCZ_AKTUALIZACJI or wiersz.skrot_danych != wykonania.skrot_zapisu(do_json(p)):
            raise Odmowa(
                kod="operacje.inne_dane",
                komunikat=INNE_DANE.komunikat,
                co_dalej=INNE_DANE.co_dalej,
            )
        return _wynik_zapisany(wiersz, WynikAktualizacji)
    except (sqlite3.Error, OSError, BladTransakcji) as blad:
        if wynik.migracje:
            _LOG.warning("Ślad aktualizacji %s nie zapisany po migracjach: %s", id_polecenia, blad)
            return wynik
        # Kod rozszerzony, np. SQLITE_READONLY_DIRECTORY, nie równa się kodowi podstawowemu, więc maska zostaje.
        if isinstance(blad, sqlite3.OperationalError) and (blad.sqlite_errorcode & 0xFF) == sqlite3.SQLITE_READONLY:
            return wynik
        if isinstance(blad, sqlite3.Error) and zajeta(blad):
            raise Odmowa(
                kod="baza.zajeta",
                komunikat="Baza firmy jest w użyciu, więc aktualizacja nie zapisała śladu. Nic nie zmieniono.",
                co_dalej="Zamknij program i pozostałe połączenia do tej firmy, a potem ponów aktualizację z tym samym identyfikatorem polecenia.",
            ) from blad
        raise
    return wynik


def kopia_zrob(k: Kontekst, p: ZrobKopie) -> WpisKopii:
    """Robi kopię. Z `raz_dziennie` oddaje dzisiejszą udaną kopię, jeśli jej plik jest na dysku."""
    if p.raz_dziennie:
        dzisiejsza = _dzisiejsza_kopia(k, _katalog_kopii(k.config))
        if dzisiejsza is not None:
            return dzisiejsza
    return zrob_kopie_teraz(k)


def zrob_kopie_teraz(k: Kontekst) -> WpisKopii:
    """Tworzy nową kopię, także drugi raz tego samego dnia, i zapisuje jej wpis.

    Wołający nie trzyma transakcji: wpis zapisuje się osobno, już po powstaniu pliku.
    Nieudana kopia zostawia wpis z `udane=False` i powodem.
    """
    katalog = _katalog_kopii(k.config)
    try:
        sprzatnij_robocze(katalog, k.zegar)
        plik = zrob_kopie(k.conn, katalog, k.zegar)
        sprawdz_kopie(plik)
    except (OSError, sqlite3.Error, Odmowa) as blad:
        powod = _powod_kopii(blad)
        with transakcja(k.conn):
            zapisz_wpis_kopii_w_transakcji(
                k,
                RodzajKopii.ZRZUT,
                False,
                nazwa_pliku=None,
                sha256=None,
                rozmiar=None,
                lokalizacja=None,
                szczegoly=powod,
            )
        raise Odmowa(
            kod="rdzen.kopia_nieudana",
            komunikat=f"Kopia nie powstała: {powod}.",
            co_dalej=_CO_DALEJ_KOPII,
        ) from blad
    with transakcja(k.conn):
        wpis = zapisz_wpis_kopii_w_transakcji(
            k,
            RodzajKopii.ZRZUT,
            True,
            nazwa_pliku=plik.name,
            sha256=_sha256(plik),
            rozmiar=plik.stat().st_size,
            lokalizacja=str(plik),
            szczegoly=None,
        )
    return wpis_kopii(k.conn, wpis)


def _kopia_przed_aktualizacja(conn: sqlite3.Connection, katalog: Path, zegar: Zegar) -> Path:
    # Kopia nie zapisuje wpisu: gdy się nie uda, baza ma zostać nietknięta, a wpis by ją zmienił.
    try:
        sprzatnij_robocze(katalog, zegar)
        return zrob_kopie(conn, katalog, zegar)
    except (OSError, sqlite3.Error, Odmowa) as blad:
        raise Odmowa(
            kod="rdzen.kopia_nieudana",
            komunikat=f"Kopia nie powstała: {_powod_kopii(blad)}.",
            co_dalej=_CO_DALEJ_KOPII,
        ) from blad


def _utworz_baze(
    baza: Path,
    p: ZalozFirme,
    nip: str,
    ksiega: Ksiega,
    opodatkowanie: Opodatkowanie,
    teraz: datetime,
    profil_cit: dict[str, str | None] | None,
    slad: Callable[[sqlite3.Connection], None] | None,
) -> None:
    od = p.data_rozpoczecia
    conn = otworz(baza)
    try:
        migruj(conn, teraz=teraz)
        with transakcja(conn):
            wstaw_podmiot(conn, nip, od, teraz)
            zmien_od(conn, "ustawienie", od, {"wartosc": p.nazwa.strip()}, {"klucz": "firma.nazwa"}, teraz=teraz)
            zmien_od(
                conn,
                "forma_prawna",
                od,
                {"forma": p.forma.name, "ksiega": ksiega.name},
                teraz=teraz,
            )
            zmien_od(
                conn,
                "profil_vat",
                od,
                {"status": _status_vat(p.vat), "podstawa": ZRODLO_PROFILU},
                teraz=teraz,
            )
            if p.forma is Forma.JDG:
                zmien_od(conn, "profil_pit", od, {"forma": opodatkowanie.name}, teraz=teraz)
            if profil_cit is not None:
                zmien_od(conn, "profil_cit", od, {**profil_cit, "podstawa": ZRODLO_PROFILU}, teraz=teraz)
            if slad is not None:
                slad(conn)
    finally:
        conn.close()


# Status i zaliczki zwykłego CIT (profil_cit) i kod bazy każdej wartości. Program ich nie zgaduje.
_STATUS_CIT_BAZA: dict[StatusCit, str] = {
    StatusCit.MALY: "maly",
    StatusCit.ROZPOCZYNAJACY: "rozpoczynajacy",
    StatusCit.POZOSTALY: "pozostaly",
}
_ZALICZKI_CIT_BAZA: dict[ZaliczkiCit, str] = {
    ZaliczkiCit.MIESIECZNE: "miesieczna",
    ZaliczkiCit.KWARTALNE: "kwartalna",
}


def _profil_cit(opodatkowanie: Opodatkowanie, p: ZalozFirme) -> dict[str, str | None] | None:
    """Wartości `profil_cit` zakładanej firmy, albo None, gdy firma profilu CIT nie ma.

    Zwykły CIT wymaga obu odpowiedzi, a brak którejkolwiek to odmowa z nazwą pola. Pozostałe formy
    nie przyjmują tych pól, bo zapisanie ich tam byłoby zgadywaniem.
    """
    if opodatkowanie is Opodatkowanie.CIT_ESTONSKI:
        _bez_pol_cit(p)
        return {"status": "ryczalt", "zaliczki": None}
    if opodatkowanie is not Opodatkowanie.CIT:
        _bez_pol_cit(p)
        return None
    if p.status_cit is None:
        raise Odmowa(
            kod="rdzen.cit_status_brak",
            komunikat="Zwykły CIT wymaga statusu podatnika: mały, rozpoczynający działalność albo pozostały.",
            co_dalej="Wybierz status podatnika CIT.",
            pole="status_cit",
        )
    if p.zaliczki_cit is None:
        raise Odmowa(
            kod="rdzen.cit_zaliczki_brak",
            komunikat="Zwykły CIT wymaga sposobu wpłacania zaliczek: miesięczne albo kwartalne.",
            co_dalej="Wybierz sposób wpłacania zaliczek CIT.",
            pole="zaliczki_cit",
        )
    # Zaliczki kwartalne są tylko dla małego i rozpoczynającego w pierwszym roku (art. 25 ust. 1b ustawy o CIT).
    # Firma zakładana od dnia rozpoczęcia jest w pierwszym roku, więc ta reguła zostaje.
    if p.status_cit is StatusCit.POZOSTALY and p.zaliczki_cit is ZaliczkiCit.KWARTALNE:
        raise Odmowa(
            kod="rdzen.cit_kwartalne_pozostaly",
            komunikat="Pozostały podatnik płaci zaliczki miesięcznie. Kwartalne są tylko dla małego i rozpoczynającego (art. 25 ust. 1b ustawy o CIT).",
            co_dalej="Wybierz zaliczki miesięczne albo status mały lub rozpoczynający.",
            pole="zaliczki_cit",
        )
    return {"status": _STATUS_CIT_BAZA[p.status_cit], "zaliczki": _ZALICZKI_CIT_BAZA[p.zaliczki_cit]}


def _bez_pol_cit(p: ZalozFirme) -> None:
    if p.status_cit is not None:
        raise Odmowa(
            kod="rdzen.cit_pole_zbedne",
            komunikat="Status CIT dotyczy tylko zwykłego CIT, a ta firma go nie ma.",
            co_dalej="Zostaw status CIT pusty.",
            pole="status_cit",
        )
    if p.zaliczki_cit is not None:
        raise Odmowa(
            kod="rdzen.cit_pole_zbedne",
            komunikat="Zaliczki CIT dotyczą tylko zwykłego CIT, a ta firma ich nie ma.",
            co_dalej="Zostaw zaliczki CIT puste.",
            pole="zaliczki_cit",
        )


def _sprawdz_nip(nip: str) -> str:
    if len(nip) != 10 or not (nip.isascii() and nip.isdigit()):
        raise Odmowa(
            kod="rdzen.nip_zly",
            komunikat="NIP ma 10 cyfr.",
            co_dalej="Wpisz NIP firmy bez kresek i spacji.",
            pole="nip",
        )
    # Cyfra kontrolna wyłapuje literówkę, zanim NIP trafi do configu, bazy i plików dla urzędu.
    if not suma_kontrolna_ok(nip):
        raise Odmowa(
            kod="rdzen.nip_zly",
            komunikat="Cyfra kontrolna w tym NIP-ie się nie zgadza, więc to nie jest poprawny NIP.",
            co_dalej="Przepisz NIP z dokumentu firmy i wpisz go bez kresek i spacji.",
            pole="nip",
        )
    return nip


def _opodatkowanie(wybor: OpodatkowanieNowejFirmy) -> Opodatkowanie:
    match wybor:
        case OpodatkowanieNowejFirmy.SKALA:
            return Opodatkowanie.SKALA
        case OpodatkowanieNowejFirmy.LINIOWY:
            return Opodatkowanie.LINIOWY
        case OpodatkowanieNowejFirmy.RYCZALT:
            return Opodatkowanie.RYCZALT
        case OpodatkowanieNowejFirmy.CIT:
            return Opodatkowanie.CIT
        case OpodatkowanieNowejFirmy.CIT_ESTONSKI:
            return Opodatkowanie.CIT_ESTONSKI
        case OpodatkowanieNowejFirmy.U_WSPOLNIKOW:
            return Opodatkowanie.U_WSPOLNIKOW
        case OpodatkowanieNowejFirmy.KARTA:
            # Karta jest odrzucana przed mapowaniem, więc tu jej nie ma.
            raise ValueError("Karta podatkowa nie ma odpowiednika w Opodatkowanie.")
        case _:
            assert_never(wybor)


# Księga, gdy użytkownik jej nie wybrał. Spółka cywilna nie ma domyślnej, bo wybiera ją sama.
_KSIEGA_DOMYSLNA: dict[tuple[Forma, Opodatkowanie], Ksiega] = {
    (Forma.JDG, Opodatkowanie.SKALA): Ksiega.KPIR,
    (Forma.JDG, Opodatkowanie.LINIOWY): Ksiega.KPIR,
    (Forma.JDG, Opodatkowanie.RYCZALT): Ksiega.EWIDENCJA_RYCZALTU,
    (Forma.SPOLKA_ZOO, Opodatkowanie.CIT): Ksiega.KSIEGI_RACHUNKOWE,
    (Forma.SPOLKA_ZOO, Opodatkowanie.CIT_ESTONSKI): Ksiega.KSIEGI_RACHUNKOWE,
}


def _dopuszczalne_opodatkowania(forma: Forma) -> str:
    """Etykiety opodatkowań, które `DOPUSZCZALNE` dopuszcza dla tej formy, w kolejności `NAZWY_OPODATKOWANIA`."""
    dozwolone = {cechy.opodatkowanie for cechy in DOPUSZCZALNE if cechy.forma is forma}
    return ", ".join(
        etykieta
        for wybor, etykieta in NAZWY_OPODATKOWANIA
        if wybor is not OpodatkowanieNowejFirmy.KARTA and _opodatkowanie(wybor) in dozwolone
    )


def _ksiega(forma: Forma, opodatkowanie: Opodatkowanie, vat: StatusVat, wybor: Ksiega | None) -> Ksiega:
    # Bez układu dla tej formy pola Księga nie ma, więc odmowa idzie na Opodatkowanie, przed księgą.
    if not any(cechy.forma is forma and cechy.opodatkowanie is opodatkowanie for cechy in DOPUSZCZALNE):
        raise Odmowa(
            kod="rdzen.zestaw_nieobslugiwany",
            komunikat=(
                "Program nie zakłada firmy z tym opodatkowaniem. "
                f"Dopuszczalne opodatkowania tej formy: {_dopuszczalne_opodatkowania(forma)}."
            ),
            co_dalej="Wybierz jedno z tych opodatkowań w polu Opodatkowanie.",
            pole="opodatkowanie",
        )
    # O księdze spółki cywilnej decyduje opodatkowanie wspólników i limit przychodów, więc program pyta.
    # Wybór, który nie jest w DOPUSZCZALNE dla tego zestawu, odmawia; program nie przepisuje go na inny.
    if wybor is None and forma is Forma.SPOLKA_CYWILNA:
        raise Odmowa(
            kod="rdzen.ksiega_brak",
            komunikat="Nie wybrano księgi spółki cywilnej.",
            co_dalej="Wybierz księgę: KPiR, ewidencję ryczałtu albo księgi rachunkowe.",
            pole="ksiega",
        )
    ksiega = wybor if wybor is not None else _KSIEGA_DOMYSLNA.get((forma, opodatkowanie))
    if ksiega is None or Cechy(forma, ksiega, opodatkowanie, vat) not in DOPUSZCZALNE:
        raise Odmowa(
            kod="rdzen.zestaw_nieobslugiwany",
            komunikat="Program nie zakłada firmy z tą formą i opodatkowaniem.",
            co_dalej="Wybierz formę i opodatkowanie, które program zakłada przy pierwszym uruchomieniu.",
            pole="opodatkowanie",
        )
    return ksiega


def _status_vat(vat: StatusVat) -> str:
    match vat:
        case StatusVat.CZYNNY:
            return "czynny"
        case StatusVat.ZWOLNIONY:
            return "zwolniony"
        case _:
            assert_never(vat)


def skroty_ustaw(k: KontekstProgramu, p: UstawSkroty) -> WynikSkrotow:
    """Zapisuje skróty jednoznakowe w `okno.toml` obok danych programu. Ustawienie dotyczy komputera, nie firmy."""
    plik = k.katalog_danych / PLIK_OKNA
    try:
        zapisz_skroty(plik, p.wlaczone)
    except (BladOkna, OSError) as blad:
        raise Odmowa(
            kod="rdzen.skroty_zapis",
            komunikat=f"Nie udało się zapisać skrótów w {plik}: {_powod(blad)}.",
            co_dalej="Popraw plik okno.toml ręcznie i ponów zmianę. Program w nim niczego nie nadpisał.",
        ) from blad
    return WynikSkrotow(wlaczone=p.wlaczone)


def motyw_ustaw(k: KontekstProgramu, p: UstawMotyw) -> WynikMotywu:
    """Zapisuje motyw w `okno.toml` obok danych programu. Ustawienie dotyczy komputera, nie firmy."""
    plik = k.katalog_danych / PLIK_OKNA
    try:
        zapisz_motyw(plik, p.motyw.value)
    except (BladOkna, OSError) as blad:
        raise Odmowa(
            kod="rdzen.motyw_zapis",
            komunikat=f"Nie udało się zapisać motywu w {plik}: {_powod(blad)}.",
            co_dalej="Popraw plik okno.toml ręcznie i ponów zmianę. Program w nim niczego nie nadpisał.",
        ) from blad
    return WynikMotywu(motyw=p.motyw)


def _config_firmy(config: Path | None) -> Path:
    if config is None:
        raise Odmowa(
            kod="rdzen.brak_firmy",
            komunikat="Nie wskazano firmy.",
            co_dalej="Podaj config firmy, na której ma działać polecenie.",
        )
    if not config.is_file():
        raise Odmowa(
            # Ten sam kod co w operacje/srodowisko.py (KOD_BRAK_CONFIGU). Usługa nie importuje warstwy operacji.
            kod="operacje.brak_configu",
            komunikat=f"Nie ma configu firmy: {config}.",
            co_dalej="Wskaż config istniejącej firmy.",
        )
    return config


def _katalog_kopii(config: Path) -> Path:
    return katalog_kopii_firmy(_config_firmy(config))


def _powod(blad: BaseException) -> str:
    tekst = blad.komunikat if isinstance(blad, Odmowa) else str(blad)
    return tekst.rstrip(".") or type(blad).__name__


def _powod_kopii(blad: BaseException) -> str:
    # Zdanie dla użytkownika: co jest nie tak z katalogiem kopii i co poprawić. Surowy błąd systemu idzie do logu.
    if isinstance(blad, Odmowa):
        return blad.komunikat.rstrip(".") or type(blad).__name__
    _LOG.warning("Kopia nie powstała: %r", blad, exc_info=blad)
    if isinstance(blad, PermissionError):
        return "brak praw do zapisu w katalogu kopii, popraw uprawnienia tego katalogu"
    if isinstance(blad, (FileExistsError, NotADirectoryError)):
        return "w miejscu katalogu kopii jest plik, a nie katalog; usuń albo przenieś ten plik"
    # Pełny dysk to ENOSPC systemu albo SQLITE_FULL, gdy SQLite nie ma już miejsca na zapis.
    pelny_dysk = (isinstance(blad, OSError) and blad.errno == errno.ENOSPC) or (
        isinstance(blad, sqlite3.Error) and blad.sqlite_errorcode == sqlite3.SQLITE_FULL
    )
    if pelny_dysk:
        return "na dysku zabrakło miejsca, zwolnij je"
    return "nie udało się zapisać kopii, szczegóły są w logu programu"


def _sha256(plik: Path) -> str:
    skrot = hashlib.sha256()
    with plik.open("rb") as wejscie:
        while porcja := wejscie.read(1 << 20):
            skrot.update(porcja)
    return skrot.hexdigest()


def cele_kopii(config: Path) -> tuple[CelKopii, ...]:
    """Aktywne cele wysyłki z `[[backup.cele]]`. Nie łączy się z siecią i nie używa portu."""
    return tuple(cel for cel, aktywny in _cele_z_configu(config) if aktywny)


def wyslij_kopie(
    k: Kontekst, p: WyslijKopie, przy_zamiarze: Callable[[], None] | None = None
) -> WynikWysylkiKopii:
    """Wysyła kopię do aktywnych celów i kasuje stare kopie lokalne.

    Odmowy zgłaszane są przed pierwszą wysyłką. `przy_zamiarze` działa w transakcji przed nową kopią,
    więc jego wyjątek nie zostawia kopii ani wpisu. Sieć idzie przez `k.porty` poza transakcją.
    """
    cele = cele_kopii(k.config)
    _sprawdz_cele(cele)
    katalog = _katalog_kopii(k.config)
    wybrana = _wybierz_kopie(k, p, katalog)
    with transakcja(k.conn):
        if przy_zamiarze is not None:
            przy_zamiarze()
    kopia = zrob_kopie_teraz(k) if wybrana is None else wybrana
    nazwa = nazwa_pliku_kopii(kopia)
    nip = nip_podmiotu(k.conn)
    with transakcja(k.conn):
        dziennik.zapisz(
            k,
            "rdzen.kopia_wyslij_zamiar",
            _TABELA_KOPII,
            kopia.id,
            None,
            _ZamiarWysylki(plik=nazwa, cele=tuple(cel.nazwa for cel in cele)),
        )
    wyslane: list[str] = []
    try:
        for cel in cele:
            k.porty.kopia_zdalna.wyslij_katalog(
                cel, katalog, f"{nip}/db", limit_s=LIMIT_WYSYLKI_S, tylko=nazwa
            )
            wyslane.append(cel.nazwa)
    except (BladKopii, OSError) as blad:
        powod = _powod(blad)
        _zapisz_wysylke(
            k,
            kopia,
            nazwa,
            udane=False,
            wyslane=wyslane,
            szczegoly=f"Błąd: {powod}. {_co_juz_wyslano(wyslane)}",
            powod=powod,
        )
        raise Odmowa(
            kod="rdzen.wysylka_nieudana",
            komunikat=f"Kopia {nazwa} nie doszła do wszystkich celów: {powod}. {_co_juz_wyslano(wyslane)}",
            co_dalej="Kopia lokalna zostaje. Sprawdź połączenie z celem i ponów wysyłkę.",
        ) from blad
    _zapisz_wysylke(
        k,
        kopia,
        nazwa,
        udane=True,
        wyslane=wyslane,
        szczegoly=f"Wysłano do: {', '.join(wyslane)}.",
        powod=None,
    )
    skasowane, uwagi = _zastosuj_retencje(k, katalog, kopia)
    return WynikWysylkiKopii(nazwa=nazwa, cele=tuple(wyslane), skasowane=skasowane, uwagi=uwagi)


def _cele_z_configu(config: Path) -> tuple[tuple[CelKopii, bool], ...]:
    dane = _czytaj_config(config)
    backup = dane.get("backup", {})
    if not isinstance(backup, dict):
        raise _cel_zly(config, "backup")
    wpisy = backup.get("cele", [])
    if not isinstance(wpisy, list):
        raise _cel_zly(config, "cele")
    wynik: list[tuple[CelKopii, bool]] = []
    for wpis in wpisy:
        if not isinstance(wpis, dict):
            raise _cel_zly(config, "cele")
        cel = CelKopii(
            nazwa=_pole_tekst(wpis, "nazwa", config),
            sciezka=_pole_tekst(wpis, "sciezka", config),
            szyfrowanie_wymagane=_pole_bool(wpis, "szyfrowanie_wymagane", config),
        )
        wynik.append((cel, _pole_bool(wpis, "aktywny", config)))
    return tuple(wynik)


def _czytaj_config(config: Path) -> dict[str, object]:
    _config_firmy(config)
    with config.open("rb") as plik:
        return tomllib.load(plik)


def _pole_tekst(wpis: dict[str, object], klucz: str, config: Path) -> str:
    wartosc = wpis.get(klucz)
    if not isinstance(wartosc, str) or not wartosc.strip():
        raise _cel_zly(config, klucz)
    return wartosc


def _pole_bool(wpis: dict[str, object], klucz: str, config: Path) -> bool:
    # Brak pola nie znaczy `false`: wysyłka nie zgaduje, czy cel ma być szyfrowany albo aktywny.
    wartosc = wpis.get(klucz)
    if not isinstance(wartosc, bool):
        raise _cel_zly(config, klucz)
    return wartosc


def _cel_zly(config: Path, klucz: str) -> Odmowa:
    return Odmowa(
        kod="rdzen.cel_zly",
        komunikat=f"W {config.name} [[backup.cele]] brak poprawnego pola {klucz}.",
        co_dalej="Uzupełnij cel w configu. Program nie zgaduje ustawień wysyłki.",
    )


def _sprawdz_cele(cele: tuple[CelKopii, ...]) -> None:
    if not cele:
        raise Odmowa(
            kod="rdzen.cel_brak",
            komunikat="W config.toml nie ma celu wysyłki.",
            co_dalej="Dodaj w config.toml [[backup.cele]] aktywny cel z szyfrowaniem.",
        )
    for cel in cele:
        if not cel.szyfrowanie_wymagane:
            raise Odmowa(
                kod="rdzen.cel_bez_szyfrowania",
                komunikat=f"Cel {cel.nazwa} nie szyfruje kopii, więc wysyłka odmowiona.",
                co_dalej="Ustaw szyfrowanie_wymagane = true albo wyłącz cel (aktywny = false).",
            )


def _wybierz_kopie(k: Kontekst, p: WyslijKopie, katalog: Path) -> WpisKopii | None:
    """Udana kopia do wysłania bez nowej: wskazana `kopia_id` albo dzisiejsza przy `raz_dziennie`.

    `None` oznacza, że trzeba zrobić nową kopię.
    """
    if p.kopia_id is not None:
        wpis = zrzut_udany(k.conn, p.kopia_id)
        if wpis is None or not (katalog / nazwa_pliku_kopii(wpis)).is_file():
            raise Odmowa(
                kod="rdzen.kopia_brak",
                komunikat=f"Kopii numer {p.kopia_id} nie ma na dysku.",
                co_dalej="Wybierz kopię z listy kopii.",
                pole="kopia_id",
            )
        return wpis
    if p.raz_dziennie:
        return _dzisiejsza_kopia(k, katalog)
    return None


def _dzisiejsza_kopia(k: Kontekst, katalog: Path) -> WpisKopii | None:
    """Dzisiejsza udana kopia, jeśli jej plik leży w katalogu. Wpis bez pliku nie jest kopią, więc daje `None`."""
    ostatnia = ostatnia_kopia(k, RodzajKopii.ZRZUT)
    if ostatnia is None or _dzien(ostatnia.wykonano) != k.zegar.dzis():
        return None
    if not (katalog / nazwa_pliku_kopii(ostatnia)).is_file():
        return None
    return ostatnia


def nazwa_pliku_kopii(kopia: WpisKopii) -> str:
    if kopia.nazwa_pliku is None:
        raise ValueError("Udana kopia bez nazwy pliku to błąd programu.")
    return kopia.nazwa_pliku


def _dzien(chwila: datetime) -> date:
    return chwila.astimezone(WARSZAWA).date()


def _co_juz_wyslano(wyslane: list[str]) -> str:
    if not wyslane:
        return "Do żadnego celu nie wysłano."
    return f"Już wysłano do: {', '.join(wyslane)}."


# Ślad dziennika składa kodek z dataclass, a nie ze słownika, więc kształt zapisu nazywa pola.
@dataclass(frozen=True, slots=True)
class _ZamiarWysylki:
    plik: str
    cele: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _WynikWysylki:
    udane: bool
    cele: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ZamiarSkasowania:
    pliki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _WynikSkasowania:
    skasowane: tuple[str, ...]
    uwagi: tuple[str, ...]


def _zapisz_wysylke(
    k: Kontekst,
    kopia: WpisKopii,
    nazwa: str,
    *,
    udane: bool,
    wyslane: list[str],
    szczegoly: str,
    powod: str | None,
) -> None:
    """Dopisuje wiersz jednej próby wysyłki i wpis wyniku w tej samej transakcji."""
    with transakcja(k.conn):
        wpis_id = zapisz_wpis_kopii_w_transakcji(
            k,
            RodzajKopii.WYSYLKA,
            udane,
            nazwa_pliku=nazwa,
            sha256=kopia.sha256,
            rozmiar=kopia.rozmiar,
            lokalizacja=None,
            szczegoly=szczegoly,
        )
        dziennik.zapisz(
            k,
            "rdzen.kopia_wyslij_wynik",
            _TABELA_KOPII,
            wpis_id,
            None,
            _WynikWysylki(udane=udane, cele=tuple(wyslane)),
            powod=powod,
        )


def _zastosuj_retencje(
    k: Kontekst, katalog: Path, wyslana: WpisKopii
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Kasuje kopie lokalne spoza okna zachowania i zwraca skasowane pliki oraz uwagi.

    Najnowszy dzień z kopią zawsze mieści się w 10 najnowszych dniach, więc ostatniej kopii nie kasuje.
    Nieudane kasowanie zostaje uwagą i nie zatrzymuje wysyłki.
    """
    lokalne = kopie(katalog)
    dni = {_dzien(kopia.utworzono) for kopia in lokalne}
    zachowaj = set(sorted(dni, reverse=True)[:_NAJNOWSZYCH_DNI])
    zachowaj |= {dzien for dzien in dni if dzien > k.zegar.dzis() - timedelta(days=_DNI_ZACHOWANIA)}
    do_skasowania = tuple(kopia for kopia in lokalne if _dzien(kopia.utworzono) not in zachowaj)
    if not do_skasowania:
        return (), ()
    with transakcja(k.conn):
        dziennik.zapisz(
            k,
            "rdzen.kopia_skasuj_zamiar",
            _TABELA_KOPII,
            wyslana.id,
            None,
            _ZamiarSkasowania(pliki=tuple(kopia.nazwa for kopia in do_skasowania)),
        )
    skasowane: list[str] = []
    uwagi: list[str] = []
    for kopia in do_skasowania:
        try:
            kopia.plik.unlink()
        except OSError as blad:
            uwagi.append(f"Nie udało się skasować {kopia.nazwa}: {blad.strerror or blad}.")
        else:
            skasowane.append(kopia.nazwa)
    with transakcja(k.conn):
        dziennik.zapisz(
            k,
            "rdzen.kopia_skasuj_wynik",
            _TABELA_KOPII,
            wyslana.id,
            None,
            _WynikSkasowania(skasowane=tuple(skasowane), uwagi=tuple(uwagi)),
        )
    return tuple(skasowane), tuple(uwagi)
