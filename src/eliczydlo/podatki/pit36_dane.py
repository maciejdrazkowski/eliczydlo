"""Dane zeznania PIT-36(32) za rok, które wpisuje człowiek: adres zamieszkania
podatnika, stan cywilny do progu ulgi na dzieci, małżonek we wspólnym rozliczeniu
(tabela `zeznanie_pit36_dane`, migracje 0120, 0253, 0275, 0344) oraz dochód i składki
małżonka rozliczającego się osobno. Program nie zgaduje tych danych; brak wiersza za
rok to odmowa zeznania, a nie wartość domyślna.

Kwoty małżonka są w groszach (przychód, koszty, składki, dochód osobny) i w pełnych
złotych (zaliczka pobrana przez płatnika), jak w PIT-11 i w pozycjach wzoru."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki.pit36_xml import AdresPolski, DaneMalzonkaP36, DochodMalzonkaOsobnoP36

_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class DanePitZeznania:
    adres: AdresPolski
    malzonek: DaneMalzonkaP36 | None
    #: Stan cywilny do progu ulgi na dzieci (`STANY_CYWILNE`); `None` = nie wpisano.
    stan_cywilny: str | None = None
    #: Dochód i składki małżonka rozliczającego się osobno; `None` gdy takiego nie ma.
    malzonek_osobno: DochodMalzonkaOsobnoP36 | None = None


def wczytaj(conn: sqlite3.Connection, rok: int) -> DanePitZeznania:
    """Dane za `rok`; brak wiersza odmawia z kodem, bez zgadywania adresu."""
    wiersz = conn.execute(
        "SELECT wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, ulica, nr_domu, nr_lokalu, "
        "malzonek_identyfikator, malzonek_imie, malzonek_nazwisko, malzonek_data_urodzenia, "
        "malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl, malzonek_rodzaj_identyfikatora, "
        "malzonek_skladki_spoleczne_grosze, stan_cywilny, malzonek_sposob_zaliczek, "
        "malzonek_osobno_dochod_grosze, malzonek_osobno_skladki_grosze "
        "FROM zeznanie_pit36_dane WHERE rok = ?",
        (rok,),
    ).fetchone()
    if wiersz is None:
        raise PodatkiError(
            f"Brak danych zeznania PIT-36 za {rok}: adresu zamieszkania (i małżonka przy wspólnym "
            "rozliczeniu) nie ma w bazie. Wpisz je w danych zeznania PIT-36 na ekranie Podatki (sekcja PIT-36).",
            kod="podatki.pit36_brak_danych",
        )
    adres = AdresPolski(
        wojewodztwo=wiersz[0],
        powiat=wiersz[1],
        gmina=wiersz[2],
        miejscowosc=wiersz[3],
        kod_pocztowy=wiersz[4],
        ulica=wiersz[5],
        nr_domu=wiersz[6],
        nr_lokalu=wiersz[7],
    )
    malzonek = None
    if wiersz[8] is not None:
        if wiersz[15] not in ("nip", "pesel"):
            raise PodatkiError(
                f"Identyfikator małżonka w zeznaniu za {rok} nie ma rodzaju (NIP to 10 cyfr, PESEL 11). "
                "Program nie zgaduje, który to jest: wpisz dane małżonka ponownie na ekranie Podatki (PIT-36).",
                kod="podatki.pit36_malzonek_rodzaj",
            )
        malzonek = DaneMalzonkaP36(
            identyfikator=wiersz[8],
            rodzaj_identyfikatora=wiersz[15],
            imie=wiersz[9],
            nazwisko=wiersz[10],
            data_urodzenia=date.fromisoformat(wiersz[11]),
            przychod=(Decimal(wiersz[12]) / 100).quantize(_GROSZ),
            koszty=(Decimal(wiersz[13]) / 100).quantize(_GROSZ),
            zaliczka_pobrana=Decimal(wiersz[14]),
            skladki_spoleczne=None if wiersz[16] is None else (Decimal(wiersz[16]) / 100).quantize(_GROSZ),
            sposob_zaliczek=wiersz[18],
        )
    malzonek_osobno = None
    if wiersz[19] is not None and wiersz[20] is not None:
        malzonek_osobno = DochodMalzonkaOsobnoP36(
            dochod=(Decimal(wiersz[19]) / 100).quantize(_GROSZ),
            skladki_spoleczne=(Decimal(wiersz[20]) / 100).quantize(_GROSZ),
        )
    return DanePitZeznania(
        adres=adres, malzonek=malzonek, stan_cywilny=wiersz[17], malzonek_osobno=malzonek_osobno
    )


def zapisany_sposob_malzonka(conn: sqlite3.Connection, rok: int) -> str | None:
    """Sposób zaliczek małżonka zapisany za `rok`; brak wiersza albo wpisu to `None`. Czysty odczyt:
    zapis danych bez tego pola zostawia wartość wpisaną wcześniej, a nie zgaduje nowej."""
    wiersz = conn.execute(
        "SELECT malzonek_sposob_zaliczek FROM zeznanie_pit36_dane WHERE rok = ?", (rok,)
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def zapisz(conn: sqlite3.Connection, rok: int, dane: DanePitZeznania) -> None:
    """Zastępuje wiersz za `rok`. Walidacja (format kodu, kwoty) jest w module
    domenowym przed zapisem, bo tabela pilnuje tylko kształtu."""
    m = dane.malzonek
    o = dane.malzonek_osobno
    conn.execute(
        "INSERT INTO zeznanie_pit36_dane (rok, wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, "
        "ulica, nr_domu, nr_lokalu, malzonek_identyfikator, malzonek_imie, malzonek_nazwisko, "
        "malzonek_data_urodzenia, malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl, "
        "malzonek_rodzaj_identyfikatora, malzonek_skladki_spoleczne_grosze, stan_cywilny, "
        "malzonek_sposob_zaliczek, malzonek_osobno_dochod_grosze, malzonek_osobno_skladki_grosze) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (rok) DO UPDATE SET "
        "wojewodztwo = excluded.wojewodztwo, powiat = excluded.powiat, gmina = excluded.gmina, "
        "miejscowosc = excluded.miejscowosc, kod_pocztowy = excluded.kod_pocztowy, "
        "ulica = excluded.ulica, nr_domu = excluded.nr_domu, nr_lokalu = excluded.nr_lokalu, "
        "malzonek_identyfikator = excluded.malzonek_identyfikator, malzonek_imie = excluded.malzonek_imie, "
        "malzonek_rodzaj_identyfikatora = excluded.malzonek_rodzaj_identyfikatora, "
        "malzonek_nazwisko = excluded.malzonek_nazwisko, "
        "malzonek_data_urodzenia = excluded.malzonek_data_urodzenia, "
        "malzonek_przychod_grosze = excluded.malzonek_przychod_grosze, "
        "malzonek_koszty_grosze = excluded.malzonek_koszty_grosze, "
        "malzonek_zaliczka_zl = excluded.malzonek_zaliczka_zl, "
        "malzonek_skladki_spoleczne_grosze = excluded.malzonek_skladki_spoleczne_grosze, "
        "stan_cywilny = excluded.stan_cywilny, "
        "malzonek_sposob_zaliczek = excluded.malzonek_sposob_zaliczek, "
        "malzonek_osobno_dochod_grosze = excluded.malzonek_osobno_dochod_grosze, "
        "malzonek_osobno_skladki_grosze = excluded.malzonek_osobno_skladki_grosze, "
        "wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
        (
            rok,
            dane.adres.wojewodztwo,
            dane.adres.powiat,
            dane.adres.gmina,
            dane.adres.miejscowosc,
            dane.adres.kod_pocztowy,
            dane.adres.ulica,
            dane.adres.nr_domu,
            dane.adres.nr_lokalu,
            m.identyfikator if m else None,
            m.imie if m else None,
            m.nazwisko if m else None,
            m.data_urodzenia.isoformat() if m else None,
            int((m.przychod / _GROSZ).to_integral_value()) if m else None,
            int((m.koszty / _GROSZ).to_integral_value()) if m else None,
            int(m.zaliczka_pobrana) if m else None,
            m.rodzaj_identyfikatora if m else None,
            int((m.skladki_spoleczne / _GROSZ).to_integral_value())
            if m and m.skladki_spoleczne is not None
            else None,
            dane.stan_cywilny,
            m.sposob_zaliczek if m else None,
            int((o.dochod / _GROSZ).to_integral_value()) if o else None,
            int((o.skladki_spoleczne / _GROSZ).to_integral_value()) if o else None,
        ),
    )
